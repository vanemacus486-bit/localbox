# 导航与侧栏改造规划（nav + sidebar）

- 日期：2026-12-12
- 角色：Planner（只读规划，未改任何代码/CSS/测试/数据）
- 状态：待用户拍板（见 §7）。行号仅作辅助，文件/函数为准。
- 硬约束：改 `assets/frontend/*` 后**必须重跑** `venv/Scripts/python.exe douyin_lib.py --no-covers` 才会生成新页面（SHELL 版本变 → 浏览器整页重载）。

## 0. 现状基线（已读核对）

- 当前工作树是未提交的 UI 改造 WIP：`assets/frontend/*` 已改，但 `douyin_data/Bridge.html` 仍是旧「五标签含 hot」版本（源码已删 hot 按钮）。任何结论以 `assets/frontend` 为准。
- 页面是 `file://`，**自己不写文件**（用户三轮否决）。用户态写入一律走本地解析服务 `127.0.0.1:9021` → Python 模块 → `douyin_data/*.json`；页面本地偏好用 `localStorage`（主题/列数/音量/旋转/关注/侧栏折叠）。
- **现成范式**：`关注(follow)` 就是「localStorage 里存一组 uid → 运行时 `rebuildFollowing()` 生成 `DATA.follow`/`BATCHES.follow`、按账号作用域建键、`applyPayload` 末尾重建」。「最近播放」「收藏夹」应完全照此范式，**不进构建载荷**。

## 1. 现状锚点表

| 需求 | 文件 | 函数 / 选择器 | 行号(辅) | 现在的行为 |
|---|---|---|---|---|
| 1 侧栏结构 | `assets/frontend/bridge.js` | `initLibrarySidebar()` IIFE | 25–142 | 动态建 `.library-sidebar`：`.sidebar-top` / `.sidebar-updates` / `.sidebar-nav` / `.sidebar-divider` / `.sidebar-cats`（标题「分类」+`#sidebarCatsInner`）/ `.sidebar-bottom`；用 innerHTML 拼骨架 36–41 |
| 1 标签集合 | `bridge.js` | `#tabs` 搬入 `.sidebar-nav` | 77 | `sidebar-nav.append(document.getElementById('tabs'))`（整套 `#tabs` 节点搬入，保留监听） |
| 1 关注按钮 | `bridge.js` | `followTab` 创建 + append | 18–23 | JS `createElement('button')` 造关注按钮塞进 `#tabs`（HTML 里没有） |
| 1 回收文案 | `bridge.js` | 遍历 `.tab` 改文案 | 81–85 | `bin` 的文本节点被改成「回收」，并前置 SVG 图标 |
| 1 回收/设置在底 | `bridge.js` | `settings` 搬 `.sidebar-bottom` | 87–91 | `#setopen`（header 58 行）加 `.sidebar-settings`、「设置」字样、append 进 `.sidebar-bottom` |
| 1 标签 HTML | `assets/frontend/bridge.html` | `#tabs` | 78–81 | 只有 fav/like/bin 三个 `<button class="tab">`；hot 已在 WIP 删除 |
| 1 侧栏 CSS | `assets/frontend/bridge.css` | `.library-sidebar` / `.sidebar-nav` / `.sidebar-bottom` / `#tabs .tab` | 1107 / 1136 / 1175 / 1138–1150 | 竖排 flex；`.sidebar-bottom{margin-top:auto}` 把设置钉底 |
| 1 移动端折叠 | `bridge.js` | `.sidebar-nav` / `.sidebar-cats` 点击 + `setCollapsed` | 130–136, 113–128 | 窄屏（≤760）点 tab/分类后自动收起侧栏 |
| 1 ＋标签按钮(现状) | `bridge.html` / `bridge.js` | `#catAdd`（在顶部 `.cat-tabs`） | html 92–96 / js `catAdd.onclick`2581 | ＋在顶部横排 `.cat-tabs`（仅 hot tab 显示），点击 `openCatRule(null)`；**不在侧栏** |
| 1 分类渲染 | `bridge.js` | `paintCatSidebar()` | 2289–2310 | 读 `CAT_KEYS`/`CAT_META`/`DATA[k]` 渲染 `#sidebarCatsInner`，`renderCatSidebarKey` 判重 |
| 1 规则面板 | `bridge.js` | `openCatRule(k)` | 2416 | `k=null` → 新建；`k=key` → 编辑；落盘走 `/cats`（`bridge_categories.py`→`categories.json`→重建） |
| 2 方向键(现状) | `bridge.js` | 捕获阶段 arrow keydown | 3387–3398 | `Arrow*` 在**任何焦点**下先 `preventDefault+stopImmediatePropagation`；仅当 `playBox.on` 才动作（←→换条、↑↓音量）；**浏览态被吞掉但无动作** |
| 2 批次/季度切换 | `bridge.js` | `setBatch(i)` / `jump(δ)` / `jumpQuarter(dir)` | 2257 / 2271 / 2659 | 键盘 `[`/`]`→`jump`，`{`/`}`→`jumpQuarter`；`setBatch` 在贯通视图转 `feedGoTo`；端部 `clamp`/`return` 不循环 |
| 2 主键盘入口 | `bridge.js` | `document.addEventListener('keydown')`（冒泡） | 3416–3493 | 处理 j/k/o/x/`[`/`]`/`{`/`}`/1-5/,//PageUp/Down；弹层/输入有守卫；**方向键不在此处**（已被 capture 吞） |
| 3 最近播放(无现成) | `play_log.py` / `douyin_data/play_log.jsonl` | `plog(ev,...)` | — | 只有性能事件（open/ready/first_play/stall/fail…），8MB 轮转、可重复、依赖 resolver 在线；**不是有序去重清单** |
| 3 播放位置账本 | `bridge_playback_state.py` | `_read/_write` | — | 账号作用域、只存「可续播位置」（finished 会掉）、`MAX_ENTRIES=512`、30 天过期；**不适用「最近播放」** |
| 3 播放钩子 | `bridge.js` | `openPlay(id)` / `stepPlay` / `openVideo` | 1879 / 1947 / 2151 | `openPlay` 设 `playId`、`playMedia`、dispatch `bridge:playchange`；记录最近播放应挂这里 |
| 3 follow 范式 | `bridge.js` | `FOLLOW_KEY` / `readFollowing` / `DATA.follow=[]` / `rebuildFollowing` / `updateFollowing` / `storage` 监听 | 8 / 9–14 / 16 / 463–510 / 525–543 / 545–549 | localStorage→运行时派生 DATA/BATCHES；按 id 锚点重定位 focus/batch；账号键 `bridge.account.<id>.<FOLLOW_KEY>`（546） |
| 3 标签状态表 | `bridge.js` | `TABS` / `TABS.concat(CAT_KEYS)` / `ST`/`CAT_ST` / `LABEL` / render 标题映射 | 7 / 216 / 228–232 / 174–176 / 2681 | 初始化 IDX/BATCHES/ST；新增运行时 tab 需在此登记 |
| 4 位置胶囊弹层 | `bridge.js`/`bridge.html` | `#posPop`(`#sYears`/`#sQuarters`/`#strip`) / `buildNav` / `buildStrip` / `openPos` | html 118 / js 2607–2648 / 2650–2679 / 3521 | 年→季→批三级；`navIndex()`(2591) 从 `BATCHES.q` 分组；点击 `setBatch(first)` |
| 4 当前位置单一状态 | `bridge.js` | `ST[tab].batch` + `paintWhere()` | 3086 | `render`/`feedSync`/`setBatch` 都调 `paintWhere`→写 `#where`+`#posPop` 高亮；**时间轴 scroll-spy 应挂这里** |
| 4 贯通滚动判定 | `bridge.js` | `feedSync()` 内 `currentAt()` | 3122–3152 | 滚动时重算当前批→`ST[tab].batch`→`paintWhere`（有 `feedLock/feedHold` 冻结期） |
| 4 窄窗断点 | `bridge.css` | `@media` | 727(760) / 1057(960) / 1065(760) | 现有响应式断点，时间轴隐藏可复用 |

**待核实（静态读得，需实跑确认）**：`test_sidebar.py` L30 断言 `#tabs .tab == ['fav','hot','like','bin','follow']`，但当前 `assets/frontend/bridge.html` 已无 hot 按钮（`#tabs` 仅 fav/like/bin，follow 由 JS 追加=4 个）。`test_navigation_context.py` / `test_category_rules.py` 亦点击 `.tab[data-tab=hot]`。→ 现存量测试与新布局可能已不一致，本次改造需一并更新（先跑一次确认红/绿）。

## 2. 数据模型设计

### 2.1 最近播放

| 项 | 结论 |
|---|---|
| 数据来源 | 无现成有序清单（`play_log.jsonl` 是性能日志；`playback-state.json` 只留可续播位置）。**新建**一份本地「最近播放」清单 |
| 存储位置 | `localStorage`，**账号作用域键**：`bridge.account.<BRIDGE_ACCOUNT.id>.bridge.recent`（`legacy` 账号用 `bridge.recent`），沿用 follow 的 `physicalKey` 方案（bridge.js 546 行） |
| 结构 | `[{ id: "<aweme_id>", t: <epoch 秒> }]`；按 id 去重（再次播放＝移到最前并更新 `t`）；容量上限 200（可配） |
| 为何不走构建载荷 | 游玩/自建数据不能进 `Bridge-data.js`（会写进载荷、且 20s 重建才更新，违背「最近」即时性） |
| 为何不用 douyin_data 用户态文件 | 需 resolver 在线 + 重建才可见；加重 Python 耦合。localStorage 已用于 follow，**跨整页重载 + 热换均保留**，页内点击即时 |
| 渲染 | 运行时 `rebuildRecent()`：用 `IDX/ANYIDX` 把 id → row，生成 `DATA.recent` + `BATCHES.recent`（按播放日倒序；建议单批或按天分小批）|
| 失效条目 | id 不在 `IDX/ANYIDX`（被回收/库里没了）→ 渲染时**跳过**，记录保留（是否自动清理见 §7） |
| 记录时机 | `openPlay(id)` 成功取到 `d` 后 push（1879 行）|
| 热换合并 | `applyPayload` 末尾（4471 行 `rebuildFollowing()` 处）追加 `rebuildRecent()`；启动处（4185 行）同 |

### 2.2 收藏夹（clips）

| 项 | 结论 |
|---|---|
| 存储位置 | `localStorage` account-scoped：`bridge.account.<id>.bridge.clips` |
| 结构 | `{ version:1, folders:[{id:"f_xxx", name, order, createdAt}], items:[{vid:"<aweme_id>", folderId:"f_xxx", addedAt}] }` |
| 多夹 | 同一 `vid` 可有多条（不同 `folderId`）→ 一视频进多夹；与「收藏(fav)」**完全独立**，不改 `favorites.json`、不写载荷 |
| 稳定键 | `vid = aweme_id`（**绝不用批次下标**，见 BR-0042）；folderId 用生成的 `f_` 前缀 |
| 失效条目 | `vid` 不在 `IDX/ANYIDX` → 该条显示「已失效/已移出」占位或跳过，另计 missing 数（是否自动清理见 §7） |
| 渲染模型（建议） | 二选一，倾向 **A**：<br>**A. 复用分类子标签范式** — `tab="clips"`，`clipKey=当前夹子`，`DATA[folderId]`/`BATCHES[folderId]` 运行时构建（像 `CAT_ST`/`catKey`）；<br>**B. 两级列表** — clips tab 先列夹子，点夹子进详情（`DATA.clips` 全量按 folderId 过滤） |
| 加入/移出动作 | 卡片「加入收藏夹」入口（右键菜单 / 播放面板按钮 / hover ＋，见 §7 开放问题）|
| 热换合并 | 同最近播放：`rebuildClips()` 在 4185/4471 接入；`ST.clips`/各夹 `batch`/`focus` 按 **id 锚点**重定位 |

### 2.3 关键原则（强调）

- **用户自建数据不进构建载荷**：`douyin_lib.py` 的 `payload = {build,shell,data,batches,cats}`（799 行）只含收藏/喜欢/回收/分类，不得加入 recent/clips。
- **`applyPayload` 合并策略**：第 3 步会用 `p.batches` 覆盖 `BATCHES[t]`（recent/clips 会变空）；必须在第 7 步后（现 `rebuildFollowing()` 处）补 `rebuildRecent()`/`rebuildClips()`：从 localStorage 读回 → 用**新** `IDX/ANYIDX` 重新把 `vid → row` 解析 → 重建 DATA/BATCHES → 卡片按 id keyed-diff（`fillCards` 已按 id 复用，已解码封面/节点引用尽量保留）→ `ST.*` 的 batch/focus 用 `id` 锚点重映射（照 `rebuildFollowing` 的 anchor 逻辑，不能用下标）。
- 跨窗口：仿 `storage` 监听（546 行）为 recent/clips 建监听，变更时 `updateRecent()`/`updateClips()`。

## 3. UI / 交互设计

### 3.1 侧栏新结构（DOM 顺序）

```
.library-sidebar (flex column)
├ .sidebar-top      标题 + 工具(搜索 / 收起)
├ .sidebar-updates  同步
├ .sidebar-nav      #tabs → 收藏 · 喜欢 · 关注 · 最近播放 · 收藏夹
├ .sidebar-divider
├ .sidebar-cats     标题「分类」+ [＋]   → #sidebarCatsInner
└ .sidebar-bottom   回收 (settings 之上) · 设置
```

- 回收：把原 `#tabs` 里的 `bin` 节点**移动**到 `.sidebar-bottom` 顶部、`#setopen` 之上；保留 `.tab` class（全局 `.tab` 点击绑定在 3496 行仍生效）。`.sidebar-bottom` 改为竖排容纳 回收+设置。
- ＋ 按钮落点：`.sidebar-cats-title` 行右侧新增 `.sidebar-cats-tools`（一个 `＋` icon 按钮），点击 `openCatRule(null)`；与顶部 `#catAdd` 共用同一入口函数（可只在侧栏保留，顶部可逐步弃用，见 §7）。
- 关注 / 最近播放 / 收藏夹：JS 运行时 append（照 `followTab`），`data-tab=follow|recent|clips`。
- 计数：`paintCounts()` 增加 `n-recent` / `n-clips`（可选，按 `DATA[t].length`）。

### 3.2 方向键优先级与冲突

| 场景 | ↑ / ↓ | ← / → | 说明 |
|---|---|---|---|
| 浏览态（无弹层、非输入、非播放层） | 上/下 批 = `jump(-1/+1)` | 上/下 **季度** = `jumpQuarter(-1/+1)`（**已定：粒度只到季度，不做月**，§7-1） | 新增分支加在 3387 捕获处理器内；到端 **不循环**（`setBatch` clamp / `jumpQuarter` 端部 return） |
| 搜索框聚焦（INPUT） | 原生光标 | 原生光标 | 现有 composedPath 守卫已排除输入，不拦截 |
| 设置/modal/modal2/modal3/catrule 开 | 不响应 | 不响应 | 现有守卫（3394 行）已 return |
| 播放层开（`playBox.on`） | 音量 ↑↓ | 上一条/下一条 ←→ | **保持现状**，播放层优先，不得被浏览态抢 |
| posPop / 其它弹层开 | 交给弹层或忽略 | 同 | 需新增守卫，避免在弹层打开时切批 |
| 长按 | 节流（建议 ≥120ms 最小间隔，`setBatch` 幂等兜底） | 同 | 防自动重复狂刷 |

- 实施位置：**必须**放在 3387 的 capture handler（它已 `preventDefault+stopImmediatePropagation`），否则冒泡 handler 收不到。改法：`if (!playBox.on)` 时按上表执行浏览导航，其余保持 return。

### 3.3 右侧时间轴（短横线）

- 形态：`body` 右侧固定 `<aside class="nav-timeline">` 一列短横线。
  - 默认态：每行＝一个「年」节点（当前年高亮）。
  - 悬停/点击某年 → 展开该年季度横线（**已定：只到季度，不再往下展开月**，§7-1）。
  - 点击任一横线 = `setBatch(该年/季 的第一批)`。
- 状态源：与顶部胶囊 `#where`/`#posPop`、键盘**共用** `ST[tab].batch` 这一「当前位置」；分组复用 `navIndex()`（2591）。
- scroll-spy：`paintWhere()`（3086）是所有「当前批变化」的汇聚点（`render`/`feedSync`/`setBatch` 都调）→ 在其末尾调 `paintTimeline()` 高亮当前年/季/月，不另起 rect 判定（避免与 `feedHold` 冻结期打架，见 BR-0040）。
- 窄窗隐藏：`@media (max-width:960px)` 隐藏（复用现有断点），与顶部胶囊并存（用户认可保留）。
- 依赖：数据 batch 只有「季+分片」；「月」需从 `row.publish` 派生（见 §7）。

## 4. 实施顺序（每步可独立验收）

> 每步都：改 `assets/frontend/*` → `node --check` 桥脚本 → 无头 Edge 行为闸。前 6 步可分别回滚（新增符号为主，不动老路径）。

| 步 | 主题 | 改动文件 | 验收点 | 回滚 |
|---|---|---|---|---|
| **1** | **数据层（必须最先）** | `bridge.js`：新增 `readRecent/saveRecent/rebuildRecent`、`readClips/saveClips/rebuildClips`（含夹子 CRUD 纯函数）；`openPlay` 记录钩子；`TABS`/`DATA`/`ST` 登记 recent/clips；`applyPayload`(4471) 与启动(4185) 接入重建 | 合成页面：播放→localStorage 有记录；`rebuildRecent/Clips` 生成 DATA/BATCHES；`applyPayload` 后按 id 保住、失效 vid 跳过；`node --check` 通过、无 pageerror | 删除新增函数与调用即回到现状 |
| **2** | 侧栏重排 + ＋ | `bridge.js initLibrarySidebar`（顺序：follow/recent/clips append；`bin` 移 `.sidebar-bottom` 于 settings 前）；`.sidebar-cats` 加 ＋；`bridge.css`（`.sidebar-bottom` 竖排、`.sidebar-cats-tools`） | 浏览器+WebView2：侧栏顺序=收藏/喜欢/关注/最近播放/收藏夹；回收在底部、设置在回收下；＋ 打开 catrule；窄屏折叠仍生效、无溢出 | 还原该 IIFE 段与 CSS |
| **3** | 方向键导航 | `bridge.js` 3387 捕获 handler 加浏览分支 + 节流 + 弹层守卫 | 浏览态 ↑↓ 换批、←→ 换月/季；播放层方向键不变；输入/设置/posPop 不拦截；到端不循环 | 删浏览分支 |
| **4** | 最近播放 tab | `setTab`/`render` 标题/空态/`paintCounts` 支持 `recent` | 播放数条→切最近播放→倒序/去重/上限/失效跳过；`applyPayload` 后保留 | 移除 tab 渲染分支 |
| **5** | 收藏夹 tab + 夹子管理 | 文件夹 UI、加入/移出动作、渲染（模型 A 或 B） | 建夹/加入/一 vid 多夹/删夹/失效表现；`favorites.json` 不变、payload 不含 clips | 移除 clips 相关 UI |
| **6** | 右侧时间轴 | 新 `<aside>` + `bridge.css` + `paintTimeline` 接入 `paintWhere` + 点击跳转 + 窄窗隐藏 | 与胶囊/键盘同步高亮；点击跳；scroll-spy；窄窗隐藏 | 移除 aside 与调用 |
| **7** | 构建 + 全量回归 | 重跑 `douyin_lib.py --no-covers`；`run_tests.py`；更新存量测试 | `run_tests` 绿；`douyin_data/Bridge.html` 更新；SHELL 变触发整页重载 | 回退到上一步构建产物 |

## 5. 风险与错题

### 5.1 相关错题（读 `索引录.md` / `错题集.md`）

| 编号 | 要点（对本次的约束） |
|---|---|
| BR-0007 | 重建动态视图必须同步缓存/播放池/焦点/批次/返回快照；按 **id 锚点**重定位，不能只用下标 → recent/clips 重建照 `rebuildFollowing` 写 |
| BR-0009 | 界面扩展后测试仍限旧位置/数量 → 本次须同步 `test_sidebar` 等 |
| BR-0031 | 控件移入 detached 侧栏后 `getElementById` 会 null；**先持引用再移动**（回收/setopen 搬家注意）|
| BR-0036 | 新增控件会被播放快捷键抢空格/方向键 → 方向键新增必须明确「播放层优先」，并测按下/松开 |
| BR-0039 | 前端未成套迁移导致 pages=0 → 改 `assets/frontend/*` 必须重跑 `douyin_lib.py` 成套生成 |
| BR-0040 | 贯通滚动「几何 vs 状态」互相覆盖 → 时间轴 scroll-spy 只挂 `paintWhere`，复用冻结期逻辑 |
| BR-0041 | 换数据锚点用 `#grid .card`（`querySelectorAll`），不是直接子节点 |
| BR-0042 | 「批次下标」不稳定，必须用卡 id 认人重映射 → recent/clips 的 key 必须是 `aweme_id` |
| BR-0008 | 长回归超时太短 → 按历史耗时给足时限，超时不算完成 |

### 5.2 新预判风险

| 风险 | 缓解 |
|---|---|
| 事件监听被重复绑定（每次 `applyPayload` 都重建） | 重建只换数据、不重复 `addEventListener`；交互用事件委托挂一次 |
| 节点被搬走后旧监听失效 / 旧引用失效 | 先持节点引用再移动（BR-0031）；移动后不再 `getElementById` |
| 方向键与播放层抢键 | 只在 `!playBox.on` 的浏览分支处理；播放层保持原逻辑 |
| localStorage 与多账号快照互串 | 一律 account-scoped 键（`bridge.account.<id>.*`，仿 546 行） |
| 收藏夹 vid 与 fav 不联动、回收后失效 | 独立存储；渲染时按 `IDX/ANYIDX` 解析，失效占位/清理（§7） |
| 跨窗口不同步 | recent/clips 加 `storage` 监听，仿 follow |
| 侧栏 flex 高度/`margin-top:auto` 被破坏 | 加按钮后复核 `.sidebar-nav`/`.sidebar-cats`/`.sidebar-bottom` 溢出与窄窗 |
| 时间轴与 posPop 两份「当前位置」不同步 | 统一以 `ST[tab].batch` 为唯一状态，都经 `paintWhere` 重画 |

## 6. 测试计划

### 6.1 现有测试要更新

| 文件 | 更新点 |
|---|---|
| `test_sidebar.py` | L30 的 `['fav','hot','like','bin','follow']` 改为新顺序（收藏/喜欢/关注/最近播放/收藏夹）；`.tab[data-tab=hot]` 改走侧栏 `.cat-nav` 或数字键；几何断言（`sync.bottom<tabs.top`、`settings.top>tabs.bottom`）按新结构复核；新增断言：回收在 `.sidebar-bottom`、`.sidebar-cats-tools` 有 ＋ |
| `test_navigation_context.py` / `test_category_rules.py` | `.tab[data-tab=hot]` 已不存在 → 改为侧栏分类区点击 `.cat-nav[data-cat-key=...]` 或按键 `2` |
| `test_hot_reload.py` | 增用例：`applyPayload` 后 recent/clips 按 id 重定位、失效 vid 处理（仿 BR-0042「新批插最前」用例） |
| `test_build_payload.py` | 断言 `Bridge-data.js` **不含** recent/clips 等用户自建数据 |
| `test_following.py` | 作为 recent/clips 测试的模板（`fixture_html` + `localStorage` 注入 + 可选 WebView2） |

### 6.2 新增行为闸（无头 Edge）

| 新脚本 | 覆盖 |
|---|---|
| `test_recent_played.py` | 播放→记录→切 tab→倒序/去重/上限/失效跳过；`applyPayload` 保留；账号键隔离 |
| `test_clips.py` | 建夹/加入/一 vid 多夹/删夹/失效表现/`favorites.json` 不变 |
| `test_arrow_nav.py` | 浏览态 ↑↓ 批次、←→ 月/季；播放层方向键不变；输入/设置/posPop 守卫；到端不循环；节流 |
| `test_timeline.py` | 时间轴渲染、点击跳转、scroll-spy 高亮、窄窗隐藏、与 `#where` 同步 |

### 6.3 构建约定

- 测试侧（`load_template()` 直接读 `assets/frontend`）不需要重建；**真机页面**必须 `venv/Scripts/python.exe douyin_lib.py --no-covers`。改 `bridge.js/html/css` 会使 SHELL 变化 → 打开中的页面整页重载。
- 每步先 `node --check` 桥脚本，再 `run_tests.py --only <脚本>`，最后全量 `run_tests.py`（给足时限，参照 BR-0008）。

## 7. 已拍板的决定（2026-12-12 用户确认）

> 2026-12-12 23:5x 用户就三项关键选择答复，以下为**锁定值**，实施按此执行，不再回头问。

| # | 问题 | 决定 | 落地影响 |
|---|---|---|---|
| 1 | 时间轴 / ←→ 的粒度 | **只到季度**，不做「月」 | `←/→` 直接复用 `jumpQuarter(±1)`；时间轴做「年 → 季度」两级，不展开月；不动 `douyin_lib.py` 分批逻辑 |
| 2 | 失效条目（库已无 / 被回收的 vid） | **保留占位，可手动删** | 最近播放与收藏夹渲染时，解析不到的 vid 输出灰卡「已失效」+ 删除按钮；不做静默清理；另在夹子头部显示 `n 条失效` |
| 3 | 收藏夹入口 | **侧栏一级 tab + 卡片右键** | 侧栏 `data-tab=clips` 作一级入口（夹子列表 → 夹子内网格）；卡片右键/长按菜单加「加入收藏夹…」，播放面板也复用同一动作；夹子内条目可移除 |

### 仍按默认值执行（无需再问）

4. 最近播放上限 **200 条**（常量 `RECENT_MAX`，好改）；**不**额外落盘到 `douyin_data`，纯 localStorage（账号作用域）。
5. 数字键 **保持旧习惯**：`1` 收藏、`2` 分类、`3` 喜欢、`4` 回收、`5` 关注；新增 `6` 最近播放、`7` 收藏夹。回收虽移到底部，键位不变。
6. 收藏夹 **不** 让 Python 感知；`Bridge-data.js` 里绝不含 recent/clips（测试闸 `test_build_payload.py` 断言）。
