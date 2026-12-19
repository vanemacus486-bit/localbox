# Bridge 主界面 UI 改造规划

**版本**：1.0  
**日期**：2026-12-02  
**范围**：assets/frontend（bridge.html、bridge.js、bridge.css）+ 视觉参考（proto/redesign.html）  
**约束**：功能只增不减；不引入新依赖；旧生成页能迁移；性能保证首屏 DOM 规模

---

## 现状小结

### 侧栏结构与标签切换
- **现有实现**：`initLibrarySidebar()`（bridge.js:50-200 范围）遍历 `.tab` 按钮与 `#tabs` 容器
- **标签数据**：`TABS = ['fav','hot','like','bin','follow']`，对应标签名存在 LABEL 对象
- **当前问题**：热门分类（`tab="hot"`）作为并列标签与"收藏/喜欢/回收"混在一起，无分组
- **分类管理**：`CAT_KEYS` 存分类 key 列表（如 `['hot','dance_only',...]`）；分类标签行由 `.cat-tabs-inner` 承载，当前隐藏（`#catTabs[hidden]`）
- **切换机制**：`setTab(t)` 改 `body[data-tab]` 属性；`switchCatKey(k)` 改分类 key；两者各自维护 `ST[tab]` 和 `CAT_ST[catKey]` 的批次/焦点/搜索状态

### 季度批次与卡片渲染
- **批次数据结构**：`BATCHES[viewKey()]` = `[{name, q, part, parts, count, items:[...]}, ...]`，每批约 400~600 条，按新→旧排列
- **当前导航**：顶部"年份→季度→批次"三级菜单（`#posPop` 三列），点击会 `jumpQuarter()` 和 `setBatch()` 切批
- **性能**：`reconcileCards()` 用 keyed diff 增量刷新 `#grid`，避免全量重排；`content-visibility:auto` 配合 `contain-intrinsic-size` 做虚拟滚动
- **卡片信息**：`.card` 承载封面/时间窗/作者/时长/打赞数，无封面时显示时间窗标签，有封面时用图片
- **当前视图**：单一批次网格，用户必须手工切批才能看跨季度内容

### 主题与文案
- **主题变量**：CSS 自定义属性 `--bg`/`--s-1-4`/`--ink`/`--line` 等，`data-theme="dark|light"` 控制
- **应用时机**：首屏脚本（bridge.html:17-26）读 localStorage 决定初始主题；运行时 `readTheme()` 和 `applyTheme(mode)` 管理切换
- **文案**：`initConciseCopy()` 更新设置面板内容；`paintCounts()` 刷新各标签的 `#n-{tab}` 计数
- **快捷键**：`/ 聚焦搜索`、`[ ] 换批`、`{ } 换季`、`1-5 切标签`、`J/K 移动`、`O 播放`、`X 移出`

---

## 五项需求与改法

### 1. 侧栏重排（三段：库/分类/同步）

**改法**：

| 步骤 | 文件 | 函数/选择器 | 具体操作 | 风险与验证 |
|------|------|-----------|--------|----------|
| 1a | bridge.js | `initLibrarySidebar()` 85~140 行 | 新增 HTML 结构：`.sidebar-top` → `.sidebar-heading`/`.sidebar-tools`，然后 `.sidebar-nav` 追加 `#tabs`；再插新 `<div class="sidebar-divider"></div>`（淡线）；最后 `.sidebar-bottom` |  |
| 1b | bridge.css | 新增选择器 `.sidebar-divider` | `height:1px; background:var(--line); margin:12px 0; opacity:0.6;` | 视觉参考 proto/redesign.html 中的分界线（约 `#F1EFEC` 浅色/`#141416` 深色上的 1px）|
| 1c | bridge.js | `initLibrarySidebar()` 新增循环 | 在 `.sidebar-nav` 插入 `.sidebar-categories` 容器，遍历 `CAT_KEYS` 生成按钮，同现有 `.tab` 结构（icon + 名字 + 计数），加 `.cat-nav-item` 类 | 分类计数由 `paintCounts()` 更新；关注作者后需同步刷新 |
| 1d | bridge.js | `switchCatKey()` | 改 `.cat-nav-item` 的 `.on` 类绑定，改用 `catKey` 对标 | 确保分类按钮和顶部 `.cat-tabs` 同步高亮 |
| 1e | bridge.css | 新增选择器 `.sidebar-categories`、`.cat-nav-item` | 结构同 `#tabs` 下的 `.tab`，间距 `gap:5px`；`.cat-nav-item` 样式同 `.tab` 但需独立 hover/on 态 |  |

**影响面**：
- `initLibrarySidebar()` 返回语法不变；旧页生成时 `#tabs` 本来就独立，新增分类容器不改 `#tabs` 位置
- 旧页升级：需检查 `#catTabs` 在新布局中是否还需要（侧栏移入后 `.cat-tabs-scroll` 可能作废）
- 分类切换、关注/取消关注时刷新 `paintCounts()` 确保侧栏计数同步

**验证**：浏览器中打开 proto/redesign.html，对照左侧三段布局是否一致；实际桌面打开 Bridge 确认分类按钮响应；运行 `test_sidebar_*.py` 验证新容器存在且点击路由正确

---

### 2. 季度贯通滚动

**改法**：

| 步骤 | 文件 | 函数/选择器 | 具体操作 | 风险与验证 |
|------|------|-----------|--------|----------|
| 2a | bridge.js | `render()` 核心逻辑（约 1200 行） | 现在 `render()` 只渲 `pool()` 单批。改为：<br>1. 若非搜索态且非分类浏览，遍历所有批次而不止当前批<br>2. 对每批，输出 `<section class="batch-section" data-batch={i}>` 包含 `<h3 class="batch-head">{name} {meta}</h3>` 和 `<div class="grid">{cards}</div>`<br>3. 保留 reconcileCards 的 keyed diff（按 aweme_id），但颗粒度从单批改为跨批汇总 | 首屏 DOM 爆炸：需要前 N 个 section 只挂载到 DOM，其余延迟加载；见下 2c |
| 2b | bridge.css | 新增 `.batch-section` | 样式参考 proto 的 `<section class="batch">`：`margin-bottom:40px; animation:fadeInUp 0.4s ease-out;`（淡入+上移） | 保持 `--card-gap: 20px`；批头 `<h3>` 的字号/颜色同现有 `.tab`/`.pos` 一档（`12px`/`font-weight:600`） |
| 2c | bridge.js | 新增函数 `renderBatchSections()`，改 `reconcileCards()` | **前置挂载策略**：<br>1. 计算视口高度 `vh = window.innerHeight`<br>2. 只挂载前 M 个 section（使总 DOM 高度 < 2*vh）<br>3. 滚动到某批次时，预判下一批是否需要挂载，调 `IntersectionObserver` 触发（或简单 scroll 事件 + 位置计算）<br>4. 不可见的批次 section 仍在 HTML 树（占位）但子 `.grid` 为空或 `display:none`<br>**keyed diff 改进**：`reconcileCards(batch_i)` 只走局部更新，全图数据比对用 Map(aweme_id → batch_index) 快速定位移动 | 滚动性能：关键是 O(卡片数) 的 DOM 操作不能在主线程阻塞。可用 `requestIdleCallback` 做批挂载，或者改用虚拟列表库（但题目禁止新依赖，放弃）；降低方案：前 50 张卡片立刻挂，之后每滚 20px 增量挂 10 张 |
| 2d | bridge.js | 新增 `BatchAnimQueue` 或类似管理器 | 控制新 section 入屏的动画播放时机：<br>1. 每个 section 记"首次入屏"时间戳<br>2. 入屏才开始 `animation:fadeInUp 0.4s`<br>3. 最多同时 N 个动画跑（避免 600 张卡全动画卡顿） | 检查 Chrome DevTools Performance 录制 1 秒内帧率，确保 60fps；测试用 1000+ 条大库 |
| 2e | bridge.js | 改 `setTab()`/`switchCatKey()` | 切标签/分类后调 `setBatch(0)` + `render()` 完全重新生成季度堆栈；搜索时仍用单批（搜索是筛东西，跨批堆栈没有意义） |  |

**影响面**：
- `pool()` 保留，但调用点从 `render()` 改成"当前批的 items"；新增"全库所有批"的遍历
- 旧回归测试 `test_playback_*.py` 中"切批后渲网格"断言需更新为"某批已挂 DOM 且卡片可见"
- 播放时 `gotoPlay()` 会自动 `setBatch()` 切到播放条所在的批，网格跟着滚到该批（需确保 Intersection 触发）

**验证**：
- 浏览器开发者工具查看 HTML，确认只有前 N 个 `.batch-section` 的 `.grid` 有 `.card` 子元素，后续批为空
- 录制 Performance，1000 条库手动滚 10 秒，帧率保持 ≥50 fps（非 60 也可接受，参考 reconcileCards 优化完成度）
- 点播放条跳远批次，确认网格自动滚入该批且动画淡入

---

### 3. 四档快排（最新/最早/最热/最长）

**改法**：

| 步骤 | 文件 | 函数/选择器 | 具体操作 | 风险与验证 |
|------|------|-----------|--------|----------|
| 3a | bridge.html | 顶栏搜索框下方，新增 `.sort-bar` | HTML：`<div class="sort-bar"><div class="seg" id="sort-seg"><button data-sort="new">最新</button>…</div></div>`（参考 proto/redesign.html filters 行） |  |
| 3b | bridge.css | `.sort-bar` + `.seg button` | `.sort-bar` 样式：`padding:8px 32px 0; display:flex; gap:12px; align-items:center;`<br>`.seg` 参考现有时长筛选：`display:inline-flex; gap:2px; padding:3px; background:var(--s-2);`<br>`.seg button`：`padding:7px 12px; border-radius:var(--r-2); font-size:12px; color:var(--dim); border:0;`<br>`.on`：`background:var(--mark-bg); color:var(--ink);` | 参考时长按钮的 hover/on 态样式；确保宽屏下与搜索框对齐 |
| 3c | bridge.js | 新增变量 `sortMode = 'new'` | 全局状态，代表当前排序方向 | 初始值 'new'（时间新→旧） |
| 3d | bridge.js | 新增函数 `setSortMode(mode)` | 1. 更新 `sortMode`<br>2. 更新 UI：`.seg button` 切换 `.on` 类<br>3. 调用 `sortAndRender()` 重新排序 + 渲网格<br>4. 重置搜索页数 `ST[tab].spage = 0`<br>5. 滚回顶 `window.scrollTo({top:0})` | 简化起见，不做"记住最后选择"（localStorage 可后续增补） |
| 3e | bridge.js | 新增函数 `sortAndRender()`  | 语义：<br>- **new**（默认）：时间新→旧（`publish` 降序）<br>- **old**：时间旧→新（`publish` 升序）<br>- **hot**：点赞降序（`digg` 降序）<br>- **long**：时长降序（`duration_ms` 降序）<br><br>实现：在 `hitAll(q)` 或全库 `DATA[viewKey()]` 上按指定字段排序；若启用季度堆栈（2 号需求），排序跨季生效但仍按季分组（不是一个长列表）<br>即：先按 `sortMode` 排序全部条目，再按季分组输出为 N 个 section | 决策：**跨季排序但按季分组输出**。理由：用户如果选"最热"是想看"最受欢迎的视频排在前面"，但仍希望看到"这些热视频分别来自哪些季度"；纯一个长列表会失去时间维度 |
| 3f | bridge.js | 改 `pool()` 返回值 | 若启用 2b 的贯通滚动，`pool()` 在单批模式下返回当前批的 items；在贯通模式下改名 `batchItems(batchIndex)` 返回单批 |  |
| 3g | bridge.js | #sort-seg 事件监听 | `document.getElementById('sort-seg').addEventListener('click', e => { const btn = e.target.closest('[data-sort]'); if (btn) setSortMode(btn.dataset.sort); });` |  |

**影响面**：
- 若不启用 2 号的贯通滚动，快排仍在单批内起效（排单批的 items 再分页）——但用户体验会很割裂（"最热"却看不到跨月的最热）；建议 2 号必须先落地
- 搜索态下快排仍在筛结果上起效（同搜索大小限制 300 条）
- 旧页升级：`.sort-bar` 是新容器，不影响既有按钮

**验证**：
- 点"最热"按钮，确认网格重新排列（点赞数从高到低）
- 滚到另一个季度，确认仍按"最热"排序（不是按"新→旧"的默认）
- 搜索某词后选"最长"，确认结果按时长降序，且不超过 300 条

---

### 4. 右上角日/夜快切按钮

**改法**：

| 步骤 | 文件 | 函数/选择器 | 具体操作 | 风险与验证 |
|------|------|-----------|--------|----------|
| 4a | bridge.html | 顶栏右侧（`.bar-r` 内），新增按钮 | `<button id="themeToggle" class="icon" title="切换主题（深色/浅色）">` + SVG icon（参考 proto:moon icon） |  |
| 4b | bridge.css | `#themeToggle` | `.icon` 基础样式已有（width/height/border-radius）；可选加 `transition:transform 0.2s` 做旋转动画 |  |
| 4c | bridge.js | 现有函数 `readTheme()` + `applyTheme()` 保留 | 只需新增点击处理器 |  |
| 4d | bridge.js | 新增按钮事件 | `document.getElementById('themeToggle').addEventListener('click', () => { const current = localStorage.getItem('bridge.theme') || 'dark'; const next = current === 'dark' ? 'light' : 'dark'; localStorage.setItem('bridge.theme', next); applyTheme(next); });` | 注意：点击后立即切换，localStorage 也更新，刷新后保持 |
| 4e | bridge.js | 改 `initDesktopCaption()` | 在初始化时让桌面宿主也能监听主题变化（可选，桌面端 C# 也可自行监听 `storage` 事件） |  |

**影响面**：
- 仅新增一个按钮，不改既有逻辑
- localStorage 操作与现有 `readTheme()` 逻辑一致

**验证**：
- 点按钮，确认 CSS 类 `data-theme` 在 `<html>` 切换
- 刷新页面，确认主题保持
- 打开两个标签页，一个切深色，另一个也自动跟随（`storage` 事件跨标签同步）

---

### 5. 搜索行重设计

**改法**：

| 步骤 | 文件 | 函数/选择器 | 具体操作 | 风险与验证 |
|------|------|-----------|--------|----------|
| 5a | bridge.html | `.searchline` 结构改进 | 参考 proto/redesign.html 的 `.search`：<br>- 搜索框前加 icon（放大镜，已有）<br>- 搜索框后改用 `.chip` 样式承载"时长"和"有封面"两个快选（原来是单独的 `.duration-menu` dropdown）<br>- 右侧 icon 按钮改用 `#themeToggle`、`#updateBtn`、`#settingsBtn` 替换现有零散按钮 | 结构不兼容旧页生成时的 `.searchline` 单一输入框形态；需决定旧页升级策略 |
| 5b | bridge.css | `.searchline` 新布局 | 若 `#searchline` 展开：`display:flex; gap:8px; align-items:center; height:auto; min-height:40px;`<br>搜索框部分独立为 `.search-input`：`flex:1; min-width:200px;`<br>两个 chip 按钮合成 `.search-chips`：`display:flex; gap:6px; flex:0 0 auto;` |  |
| 5c | bridge.html | 新增 chip 按钮（原 duration-menu 折叠形式） | `<button class="chip" id="durationChip" aria-pressed="false"><span>时长</span> <span class="value">全部</span></button>`<br>`<button class="chip" id="thumbnailChip" aria-pressed="false">有封面</button>`<br>（原 `#durationMenu` dropdown 改为点 chip 展开下拉，或改成 popover；`#coverFilter` 改为简单 toggle） |  |
| 5d | bridge.js | 时长与有封面筛选改写 | 保留原 `setDuration(range)` 逻辑；新增 `setThumbnailFilter(on)` 切换"只看有缩图"<br>Chip 点击时展开/收起弹层（和 popover 一样） | 现有 `#durationFilter` 和 `#durationMenu` 逻辑保留，只是 trigger 改成点 chip |
| 5e | bridge.js | icon 按钮集成 | 顶栏右侧按钮顺序：（原有更新进度条）→ `#themeToggle`（4 号新增）→ `#updateBtn` → `#settingsBtn` → 窗口控制（桌面）<br>点击分别触发 `toggleTheme()` / `showUpdatePanel()` / `toggleSettings()` |  |
| 5f | bridge.js | 保留所有快捷键 | `/` 聚焦搜索框仍用 `#search` ID；`Esc` 清空搜索；无新快捷键冲突 |  |

**影响面**：
- 顶栏重排后原有按钮顺序和宽度可能变化，需重新验证窄屏（<680px）对齐
- 旧页生成时 `.searchline` 若仍是单 `<input>`，新 chip 按钮需后插或改用 JS 追加（见下 bridging 策略）
- 新增"有封面"筛选需要在 card 生成时检查是否有封面（`d.cover_url` 或 `d.images` 存在）

**验证**：
- 在浏览器宽屏上打开，确认搜索框、time/cover chip、三个 icon 按钮水平排列无折行
- 窄屏（<680px）下确认能折行或收成 icon 条，不让 `.searchline` 挤出屏幕
- 点 duration chip 展开列表；点 cover chip 切换筛选；搜索框仍可输入
- `/` 仍聚焦搜索框；`Esc` 清空搜索并关闭搜索态

---

## 落地顺序与依赖关系

```
Step 1: 侧栏重排（1）
   └─ 新增分类导航在侧栏下半段
   └─ 淡线分界
   └─ 不影响既有 #tabs，只是前后移位

Step 2: 季度贯通滚动（2）
   └─ 改 render()，遍历所有批次而非单批
   └─ 实现前 N 个 section 挂载 + 滚动时增量加载
   └─ 保留 reconcileCards keyed diff
   ├─ 依赖：无
   └─ 阻塞：Step 3（快排需要遍历全库而非单批）

Step 3: 四档快排（3）
   └─ 新增 .sort-bar 和 setSortMode()
   └─ 在全库排序上起效（跨季但按季分组）
   ├─ 依赖：Step 2 完成
   └─ 可并行：Step 4、5

Step 4: 日/夜快切（4）
   └─ 新增 #themeToggle 按钮
   └─ 点击调 localStorage + applyTheme()
   ├─ 依赖：无（独立功能）
   └─ 可并行：所有步骤

Step 5: 搜索行重设计（5）
   └─ 改 .searchline 布局，加 chip 按钮
   └─ 新增"有封面"筛选
   ├─ 依赖：无（新增 UI，逻辑原地保留）
   └─ 可并行：所有步骤
```

**优先级**：
1. **必须先做**：Step 2（季度贯通滚动）→ Step 3（快排才能遍历全库）
2. **可立即做**：Step 1、4、5（互不阻塞）
3. **推荐顺序**（性能平衡）：1 → 2 → 3 → 4/5 并行

**每步工作量估计**：
- Step 1：30 分钟（HTML 重组 + CSS）
- Step 2：2~3 小时（DOM 虚拟挂载 + 交集观察器，性能调优需测试）
- Step 3：1 小时（排序函数 + UI）
- Step 4：15 分钟
- Step 5：1 小时（input 重布局 + chip 交互）

---

## 旧页升级策略

**问题**：已有生成页（douyin_data/Bridge.html）内嵌了运行数据（`__DATA__`、`__BATCHES__` 等）；改 assets/frontend 后旧页能否自动适应？

**方案**（遵循 BR-0012 / BR-0031）：

1. **不动旧数据**：保留 `__DATA__` 和 `__BATCHES__` 内嵌结构，新代码按既有契约读取
2. **侧栏兼容**：`initLibrarySidebar()` 若 `#tabs` 已存在则复用，新增 `.sidebar-categories` 由新 JS 动态生成
3. **季度堆栈**：旧页首次打开时用新 `render()`；若用户 localStorage 记录了"单批浏览"偏好，仍可临时降级到单批视图（可选 feature flag）
4. **主题持久化**：localStorage 已支持跨刷新；无需特殊处理
5. **新增筛选**：有封面 chip 若旧卡片无 `d.cover_url`，自动按"无"处理（无 UI 卡顿）

**验证旧页迁移**：
- 修改前保存旧 Bridge.html 副本
- 修改 assets/frontend 后用 `refresh_bridge_page.py` 更新 `douyin_data/Bridge.html`
- 对比 HTML hash；运行页读取数据并渲网格，确认卡片、功能无崩溃

---

## 回归清单与验收标准

### 自动化测试（Playwright）

| 测试套件 | 检查项 | 预期结果 |
|---------|--------|---------|
| `test_sidebar_structure.py` | 新增 `.sidebar-categories` 存在；分类按钮点击路由到分类视图 | 20+ assertions 通过 |
| `test_batch_stack_rendering.py` | 加载库后确认 N 个 `.batch-section` 在 DOM；滚动触发增量挂载 | 首屏 ≤2 页 DOM，滚 10 秒后 ≥50 个 section 挂 |
| `test_sort_modes.py` | 点快排按钮，确认网格重排（点赞降序/时长降序等） | 4 个排序模式各验 1 次，结果正确 |
| `test_theme_toggle.py` | 点主题按钮，`data-theme` 切换；localStorage 更新 | CSS 应用正确；刷新后主题保持 |
| `test_search_redesign.py` | 搜索框仍可输入；duration/cover chip 点击展开/切换；icon 按钮响应 | 输入框焦点、chip 下拉、按钮点击各通过 |
| `test_playback_across_batches.py` | 播放某条视频，网格自动滚到其所在批次；← / → 仍跨批翻页 | 播放链接正确；导航按钮不崩溃 |
| `test_keyboard_shortcuts.py` | `/` 聚焦搜索；`[ ] { }` 仍换批/季；`1-5` 切标签 | 6+ 快捷键各测一次 |

### 桌面验收（WebView2 手工）

| 场景 | 操作 | 预期 |
|------|------|------|
| 冷启动 | 打开 Bridge.exe | 侧栏显示三段（库+分类+同步）；顶栏有日/夜快切按钮 |
| 滚动 | 进"收藏"标签，向下滚 10 秒 | 多个季度 section 依次淡入；无卡顿（≥30fps） |
| 快排 | 点"最热"按钮 | 网格重排；卡片点赞数从高到低 |
| 搜索 | 输入关键词，点"时长"chip | 搜索结果过滤；筛选框展开 |
| 主题 | 点右上角月亮图标 | 界面深→浅；再点浅→深 |
| 播放 | 点卡片播放视频 | 播放器展开；网格自动滚到该视频所在的季度 |
| 播放导航 | 播放中按 `←` / `→` | 上/下条视频切换；网格跟随（如在不同批次） |

### 性能指标

| 指标 | 阈值 | 测试方法 |
|------|------|---------|
| 首屏加载时间 | <2s | 1000 条库冷启 Chrome/DevTools |
| 滚动帧率 | ≥50 fps | 录制 10 秒滚动，Performance 检查 |
| 季度 section 动画不卡顿 | ≥30 fps，同时 ≤5 个动画跑 | 快速滚动到多个新 section，FPS monitor |
| 单个卡片 hover 延迟 | <100ms | 性能分析工具量测 hover→repaint 时间 |

### 生成页数据校验

| 检查 | 方法 |
|------|------|
| 运行数据 hash | 修改前后 SHA256 对比 `douyin_data/Bridge.html` 中的 `__DATA__` / `__BATCHES__` 段，应一致 |
| 页面幂等性 | 刷新 2 次，页面 HTML 结构（剔除动态状态）应无变化 |

---

## 不做清单

- **不改卡片视觉**：保留 `.card` 信息结构（封面/时长/作者/打赞数）；仅可加季度 section 外壳，不改卡片本身尺寸/排版
- **不新增依赖**：虚拟滚动库、UI 框架一律不引入；用 Intersection Observer + 条件渲染
- **不改播放逻辑**：直链/iframe 兜底、图集/实况、键盘快捷键全部保留
- **不动账本结构**：收藏/喜欢数据、移出规则、关注状态文件无改
- **不删旧按钮**：所有控件（搜索、时长、更新、设置）仍在，仅重排位置
- **不重写 CSS**：沿用现有 token 体系（`--bg`/`--s-1-4`/`--ink`/`--line`），仅加新选择器
- **不移除搜索分页**：搜索大于 300 条仍分页；新快排在分页结果上起效
- **不改分类规则编辑**：`.cat-tabs` 下的"规则"按钮、分类弹层逻辑保留

---

## 验收标志

✅ **完成条件**：
1. 所有 Playwright 断言通过（no pending/skip）
2. 桌面验收 7 个场景全部通过
3. 性能指标达标
4. 旧页迁移 hash 校验通过
5. 代码 diff 无新依赖引入，无 framework 变更

---

## 参考文档

- **现有实现**：
  - bridge.js: `initLibrarySidebar()`（侧栏）、`render()` / `reconcileCards()`（渲染）、`setSortMode()`（新函数）
  - bridge.css: `.tab`/`.icon`/`.chip` 基础类、主题 token
  - bridge.html: `.bar-r` / `.searchline` 容器

- **视觉参考**：
  - proto/redesign.html: `.rail` 三段布局、`.batch` 季度分组、`.seg` 快排按钮、`.chip` 筛选样式

- **错题及约束**：
  - BR-0002：桌面界面改动需 exe 重打包 + WebView2 验收
  - BR-0007：漫游/关注等动态视图重建时需同步 ROAMB、播放锚点
  - BR-0031：控件移入 detached 侧栏后需保存 ID 引用

---

**下一步**：按"落地顺序"章节依次实施；每步完成后运行对应回归测试确保无退行。
