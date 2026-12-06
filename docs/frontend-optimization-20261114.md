# 前端优化验收记录 — 2026-11-14

本次落实搜索渲染、卡片更新、作者入口、键盘操作、窄窗口布局和前端源码拆分。保留现有暗色视觉、手选列数、播放逻辑及单文件 HTML 分发。

## 改动

- 前端结构、样式、交互分别位于 `assets/frontend/bridge.html`、`bridge.css`、`bridge.js`。`bridge_frontend.load_template()` 构建时内嵌资源，浏览器仍打开 `douyin_data/Bridge.html`，无需额外加载 JS/CSS。
- 搜索合并 100ms 内的快速输入，缓存标准化搜索文本；中文候选阶段不提交，候选结束、回车或导航时完成更新。搜索不重建无变化的年份、季度、批次节点。
- 卡片以作品 ID 复用当前网格节点；内容或查询变化时替换受影响卡片；单条移出保留其他卡片与已加载封面。不保留跨全库 DOM 缓存。
- 作者名统一进入作者浏览；分类卡片有独立「移出作者」按钮，确认后执行。作者模式保留只读保护。
- 封面、标题、作者和分类标签使用原生按钮。J/K 同步逻辑焦点与 DOM 焦点；播放弹层 Tab 循环；关闭返回入口；移出聚焦卡后聚焦相邻卡。
- 指针按下到释放期间暂缓搜索 DOM 提交，防止首次点击被重绘吞掉；输入法候选取消后也提交最终查询。
- 元信息字号与对比度提高。按卡片实际宽度依次收起点赞、来源、日期，优先保留作者和标题。小窗口导航与搜索分行，触屏操作常显；保留减少动效设置。
- 构建指纹包含完整组装模板，等长源码修改也触发重建。现有模板提取测试和桌面适配脚本已迁移。

## 验证

完整离线及桌面回归命令：

```powershell
venv\Scripts\python.exe run_tests.py --offline --desktop
```

结果为 24/24 脚本通过，包含播放、预载、倍速、搜索、分类、模板、原生桌面宿主与生命周期回归。见 `_runs/frontend-regression-final.txt`。

新增 `test_frontend_optimizations.py` 使用隔离的真实 Edge headless 与合成数据，18 个场景、105 项行为断言通过。覆盖 320/390/680/760/960/1536px 视口 × 4/5/6/8 列、容器信息层级、原生鼠标键盘、输入法事件、搜索合并与竞态、作者浏览/管理、节点保留、缺封面回退、触屏与减少动效。未捕获页面脚本错误或意外写请求。证据见 `_runs/frontend-optimizations.json`。验证采用 DOM 与计算样式，未作目视截图验收。

生成页面经 `check_bridge_js.py` 语法检查。纯模板加载器 5 项测试通过。`git diff --check` 通过。

## 同机性能对比

`diagnostics_render_performance.py --cold-runs 2 --cycles 3`，合成 27000 条喜欢数据，每批 600 卡。数字为同步 JavaScript 中位毫秒；样本用于本机前后比较，不代表所有设备或实际视频播放延迟。

| 场景 | 优化前 | 优化后 |
|---|---:|---:|
| 标签往返渲染 | 37.60 | 28.35 |
| 不变结果重新 render | 39.80 | 1.30 |
| 分类不变结果重新 render | 61.50 | 1.20 |

后两项的首卡节点从被替换变为原节点保留。前后四项结构检查均通过。原始报告见 `_runs/frontend-before.txt` 与 `_runs/frontend-after.txt`。

## 重建

```powershell
venv\Scripts\python.exe douyin_lib.py --no-covers
```

编辑源码后需重建生成页面。源码不会直接热更新。分发重建能力时需携带 `bridge_frontend.py` 与完整 `assets/frontend/`。
