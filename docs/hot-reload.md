# 库更新后的热换数据（2026-12-12）

## 解决的是什么

以前库一重建，页面就在 20 秒内 `location.reload()`：要重新解析内嵌的十几 MB 数据、
重建索引、补前后批次，中间白闪一下再跳回原位置。用户的原话是「每次更新页面就会突然卡一下」。

## 现在怎么走

```
douyin_lib.py 重建
  ├─ douyin_data/Bridge.html      页面外壳（数据仍内嵌，首屏照旧，不额外发请求）
  ├─ douyin_data/Bridge-data.js   window.__BRIDGE_DATA = {build, shell, data, batches, cats, snapshot}
  └─ douyin_data/stamp.png        尺寸里编码 build（页面唯一的"读文件"通道，file:// 下 fetch 被 CORS 拦）
```

页面侧（`assets/frontend/bridge.js`）：

1. `checkFresh()` 每 20 秒读一次 `stamp.png`，发现 `build > dataBuild` 就交给 `requestRefresh()`。
2. `requestRefresh()` **不马上动页面**：
   - 用户正忙（在滚、在按、在看视频、在看设置、更新还在跑）→ 只弹右下角胶囊「库已更新 · 点这里载入」，
     并每 1.5 秒看一次是否空闲；
   - 空闲（3.5 秒没有输入）或页面在后台 → 直接换。
3. `applyPendingRefresh()` 动态插入 `Bridge-data.js?v=<build>`：
   - 载荷里的 `shell` 和页面的 `SHELL_VER` 不同 → 页面代码变了，换数据救不了，走 `fullReload()`；
   - 加载失败或读到的 build 没前进（缓存）→ 同样退回 `fullReload()`，并用 `stamp.try` 防死循环。
4. `applyPayload()` 就地替换 `DATA/IDX/BATCHES/CAT_META/ANYIDX`，然后：
   - 没变的行**沿用旧对象引用**，这样段内 keyed-diff 能保住卡片节点和已解码的封面；
   - 重新套用本会话里「移出」过的 id（`EXC`），否则它们会随新数据复活；
   - 贯通视图的段按「段里第一张卡」认人，重映射到新库里的批次下标（新批插在最前时下标会整体后移）；
   - 记录「视口里第一张卡」的位置，`render()` 之后按差值 `scrollBy` 补偿，位置不跳。
5. 只有壳（模板内联的 CSS/JS）变了才整页重载：`html.booting body{opacity:0}` 先藏住首帧，
   `restoreSpot()` 还原完批次/滚动再淡入，不再"先看到顶部再啪地跳回去"。

`__SHELL__` 是模板占位符，由 `bridge_security.render_page` 注入（12 位哈希，`douyin_lib.shell_version`
对装配后的模板取 sha1）。数据不参与这个哈希，所以只改数据不会触发整页重载。

## 实测数字（2026-12-12，本机 Edge 无头，17.2 MB 载荷）

| 场景 | 耗时 |
|---|---|
| 整页重载（旧行为） | DOMContentLoaded ~1.0–1.1 s，load ~1.1–1.4 s，外加白闪和位置回跳 |
| 热换数据：解析 `Bridge-data.js` | ~325–366 ms（n=3） |

换数据的那 300 多毫秒只在**空闲或页面在后台**时发生，用户正在操作时只会看到胶囊，所以不会和
滚动/点击抢主线程。想再往下压，得把载荷按 tab 拆开按需加载（未做，见下）。

## 没做的部分

- 载荷仍是一整份（15 MB），没有按 tab/批次拆分。真要再快，得让页面按需拉当前 tab 的数据，
  并把大 tab 的批次改成按需装载 —— 那是一次更大的改动，先不动。
- 首屏仍内嵌数据（不额外发请求），所以 `Bridge.html` 还是约 16.8 MB。改成外链会让首屏多一次
  文件加载、失败时页面空白，收益不明确。

## 怎么验

```powershell
venv\Scripts\python.exe run_tests.py --only test_hot_reload.py     # 页面行为（无头 Edge）
venv\Scripts\python.exe run_tests.py --only test_build_payload.py  # 构建产物（沙箱 BRIDGE_HOME）
venv\Scripts\python.exe check_bridge_js.py                          # 生成页面的语法体检
```

`test_hot_reload.py` 覆盖：忙时只弹胶囊不换数据、空闲时换数据且有且只有一次导航、
锚点卡片位移 ≤ 2 px、`scrollY` 不变、已移出的条目不复活、新批插在最前时当前批下标跟着后移、
壳版本不同必须整页重载。

相关的两个坑记在 [错题集](../错题集.md)：BR-0041（锚点取 `#grid` 直接子节点）、
BR-0042（把批次下标当稳定键）。
