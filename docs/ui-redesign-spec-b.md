# Bridge UI Redesign Spec - B1/B2/B3

> **版本**: 2026-11-20  
> **作者**: 前端架构师  
> **目标**: 季度贯通滚动 + 四档快排 + 搜索行重设计  
> **约束**: 只改 `assets/frontend/bridge.js` / `assets/frontend/bridge.css`；只增不减；不碰后端/数据结构

---

## 0. 总体策略

**核心原则**：
- B1/B2/B3 三块**完全解耦**，各自独立实现，避免级联修改
- 所有新增逻辑用**卫函数**或**分支分支**包裹，旧逻辑路径保持不变
- 新增功能默认**关闭**（通过 `ST[tab].layout` 或 `ST[tab].sort` 控制），用户显式触发才启用
- 所有 DOM 操作集中到 `render()` → `renderLayoutX()` 分支，保证可回滚

**关键状态字段**（新引入）：
```js
// ST[tab].layout: 'stack' | 'classic'  // B1 控制：季度堆叠 vs 原有批次结构
// ST[tab].sort: 'new' | 'old' | 'hot' | 'long'  // B2 控制：四档排序
```

---

## 1. B1 季度贯通滚动

### 1.1 实现方案选择

**方案 A：新增 `view='stack'` 分支（推荐）**  
在 `render()` 中根据 `ST[tab].layout === 'stack'` 走新分支 `renderStackView()`，保留原有 `renderClassicView()` 路径。

**方案 B：改造 `reconcileCards()` 支持 section 外壳（风险高）**  
需要重写卡片插入逻辑，改动面大。

**选择：方案 A**  
- 理由：改动可控，可独立开关，旧路径零影响
- 成本：新增约 150 行 `renderStackView()` + `createQuarterSection()` + `lazyLoadHandler`

### 1.2 修改清单

#### 1.2.1 JS 修改 (`bridge.js`)

| 位置 | 函数 | 修改内容 | 风险 | 验证方式 |
|------|------|----------|------|----------|
| ~215 | `ST` 初始化 | 新增 `layout:'classic'`（默认值） | 低 | 刷新页面布局不变 |
| ~220 | `CAT_ST` 初始化 | 新增 `layout:'classic'` | 低 | 分类页默认 classic |
| ~2576 | `render()` | 分支：`if (ST[tab].layout === 'stack') renderStackView(); else renderClassicView();` | 中 | 点开新页面验证 |
| 新增 | `renderStackView()` | 新函数：按季度分组渲染 + 惰性挂载 | 中 | 手工滚动测试 |
| 新增 | `createQuarterSection(q, items)` | 返回 `<section class="quarter">` DOM | 低 | 检查 DOM 结构 |
| 新增 | `lazyLoadHandler = new IntersectionObserver(...)` | 滚动触发惰性挂载 | 高 | 关闭 JS 检查是否全挂载 |
| ~2664 | `cardSignature()` | 无需改（card 结构不变） | - | - |
| ~2668 | `reconcileCards()` | 无需改（section 内仍 keyed diff） | - | - |

#### 1.2.2 `renderStackView()` 伪代码

```js
function renderStackView() {
  const vk = viewKey();
  const hits = visible(searchMatches); // 复用 hitAll/visible 逻辑
  const qGroups = groupByQuarter(hits); // { '2026Q4': [...], '2026Q3': [...] }
  
  // 计算首屏需要挂载的 quarter 数（≈ 1-2 个）
  const visibleQuarters = calculateVisibleQuarters();
  const quartersToRender = Object.keys(qGroups).slice(0, visibleQuarters);
  
  const g = document.getElementById('grid');
  g.classList.add('stack-view');
  
  // 移除旧的 quarter section（保留卡片本身）
  Array.from(g.children).forEach(child => {
    if (child.tagName === 'SECTION' && child.classList.contains('quarter')) {
      child.remove();
    }
  });
  
  // 按顺序渲染 quarter sections
  let accumulatedCount = 0;
  quartersToRender.forEach(q => {
    const items = qGroups[q];
    accumulatedCount += items.length;
    const section = createQuarterSection(q, items, {
      firstInViewport: accumulatedCount <= INITIAL_THRESHOLD,
      lazyLoad: accumulatedCount > INITIAL_THRESHOLD
    });
    g.appendChild(section);
  });
  
  // 后续 quarter 只挂空容器（带 data-q 标识，IntersectionObserver 触发时填充）
  Object.keys(qGroups).slice(visibleQuarters).forEach(q => {
    const placeholder = document.createElement('section');
    placeholder.className = 'quarter lazy';
    placeholder.dataset.q = q;
    g.appendChild(placeholder);
  });
  
  // 初始化/更新 IntersectionObserver（若未初始化）
  if (!lazyLoadObserver) initLazyLoadObserver();
}
```

#### 1.2.3 CSS 修改 (`bridge.css`)

| 锚点 | 选择器 | 样式 | 说明 |
|------|--------|------|------|
| ~353 | `#grid.stack-view` | `display: flex; flex-direction: column; gap: 18px;` | Quarter section 垂直堆叠 |
| 新增 | `.quarter` | `display: flex; flex-direction: column; gap: 14px;` |Quarter 容器 |
| 新增 | `.quarter::before` | `content: ""; display: block; height: 1px; background: var(--line); opacity: .12;` | 季度分隔线（淡） |
| 新增 | `.quarter-head` | `display: flex; align-items: baseline; gap: 10px; padding: 2px 0 8px;` | 季度标题行 |
| 新增 | `.quarter-title` | `font-size: 14px; font-weight: 650; letter-spacing: -.01em; color: var(--ink);` | 季度标签 |
| 新增 | `.quarter.lazy` | `opacity: .001; height: 0; overflow: hidden; transition: height .3s ease-out;` | 惰性加载前的隐藏态 |
| 新增 | `.quarter[data-anim="in"]` | `animation: fadeIn .4s ease-out;` | 首入视口动画 |

#### 1.2.4 动画 keyframes

```css
/* 在 @keyframes fadeIn 后追加 */
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: none; }
}
```

### 1.3 与现有功能的耦合处理

| 功能 | 影响 | 处理方式 |
|------|------|----------|
| `setBatch()` | 切换批次会清搜索、调 `focusFirst()` | Stack 模式下 `setBatch()` 仍切换，但不刷新（因季度堆叠无需批次导航） |
| `jumpQuarter(dir)` | `{ }` 键跳相邻季 | 改造为：只读取当前视口的第一个 quarter，跳相邻 quarter（通过 DOM 顺序） |
| `playList()` | 播放池构建 | 保持不变（`pool()`/`hitAll()` 仍返回 flat 数组） |
| `roamPool()` | 漫游池 | 保持不变（遍历 `DATA[key]` 即可） |
| `focusFirst()` | 聚焦第一条 | 遍历 `#grid .card:not(.hidden)` 取第一条 |
| 播放跨季度 | `nextForPlay()` / `prevForPlay()` | 无需改（跨季本就是 flat 列表） |

### 1.4 风险点

| 风险 | 缓解措施 |
|------|----------|
| IntersectionObserver 兼容性（旧版 Edge） | 加 `if ('IntersectionObserver' in window)` 守护，降级为全挂载 |
| 惰性挂载时焦点丢失 | 记录滚动位置 `window.scrollY`，挂载后 `scrollTo(0, prevSy)` |
| 动画性能（100+ quarter） | 限制 `animation-duration <= 5`（CSS `reduced-motion` 已兜底） |
| 搜索 + Stack 混用时 DOM 状态混乱 | `renderClassicView()` 中清空所有 quarter（防止残留） |

---

## 2. B2 四档快排

### 2.1 实现方案选择

**方案 A：在 `render()` 中对 `hits` 排序（推荐）**  
不改 `BATCHES`/`DATA` 结构，只在渲染前对 `visible()` 的结果排序。

**方案 B：预排序 `BATCHES`（破坏原始数据）**  
需额外 storage 保存排序状态，且搜索态下需重新排序。

**选择：方案 A**  
- 理由：保持 `DATA`/`BATCHES` 不变，搜索/分类/漫游不受影响
- 成本：新增约 80 行排序逻辑 + 4 个按钮 UI

### 2.2 修改清单

#### 2.2.1 JS 修改 (`bridge.js`)

| 位置 | 函数 | 修改内容 | 风险 | 验证方式 |
|------|------|----------|------|----------|
| ~215 | `ST` 初始化 | 新增 `sort:'new'`（默认值） | 低 | 刷新页面默认最新 |
| ~220 | `CAT_ST` 初始化 | 新增 `sort:'new'` | 低 | 分类页默认最新 |
| ~328 | `hitAll(q)` | 返回结果前排序（当 `ST[tab].sort !== 'new'`） | 中 | 搜索 + 排序组合验证 |
| ~339 | `visible(matches)` | 无影响（已排序结果直接分页） | - | - |
| ~2576 | `render()` | 分支：`if (ST[tab].layout === 'classic') renderClassicView(); else renderStackView();` | 低 | 各模式切换验证 |
| 新增 | `sortHits(hits, sortMode)` | 按 sortMode 排序（默认 new=时间降序） | 中 | 各模式结果对比 |
| 新增 | `buildSortBar()` | 顶栏下方绘制四档按钮组 | 低 | 检查 DOM |
| ~288 | `viewKey()` | 无需改 | - | - |

#### 2.2.2 排序逻辑

```js
function sortHits(hits, sortMode) {
  if (!hits || hits.length <= 1) return hits;
  const copy = hits.slice(); // 避免修改原数组
  
  switch (sortMode) {
    case 'new': // 最新（默认）= 按 publish 时间降序
      copy.sort((a, b) => String(b.publish || '').localeCompare(String(a.publish || '')));
      break;
    case 'old': // 最早 = 按 publish 时间升序
      copy.sort((a, b) => String(a.publish || '').localeCompare(String(b.publish || '')));
      break;
    case 'hot': // 最热 = 按 digg 降序
      copy.sort((a, b) => (b.digg || 0) - (a.digg || 0));
      break;
    case 'long': // 最长 = 按 duration_ms 降序
      copy.sort((a, b) => (b.duration_ms || 0) - (a.duration_ms || 0));
      break;
    default:
      // fallback to 'new'
      copy.sort((a, b) => String(b.publish || '').localeCompare(String(a.publish || '')));
  }
  return copy;
}
```

> **注意**：`hitAll()` 返回的 `searchHitsCache` **不排序**，仅缓存过滤结果。排序在 `visible()` 或 `render()` 层执行。

#### 2.2.3 CSS 修改 (`bridge.css`)

| 锚点 | 选择器 | 样式 | 说明 |
|------|--------|------|------|
| ~262 | `.duration-bar` | 新增 `display: flex; align-items: center; gap: 8px;` | 原时长条 + 新增四档按钮 |
| 新增 | `.sort-bar` | `display: flex; gap: 4px; padding: 2px; border-radius: var(--r-2); background: var(--inset);` | 四档容器 |
| 新增 | `.sort-btn` | `padding: 4px 10px; border-radius: var(--r-1); font-size: 11px; color: var(--dim); transition: ...;` | 单个按钮 |
| 新增 | `.sort-btn.on` | `color: var(--ink); background: var(--mark-bg); box-shadow: inset 0 0 0 1px rgba(var(--mark-rgb),.2);` | 选中态 |
| 新增 | `.sort-btn:hover` | `color: var(--ink);` | Hover 态 |

#### 2.2.4 DOM 结构（插入到 `.duration-bar` 后）

```html
<div class="sort-bar" id="sortBar">
  <button class="sort-btn on" data-sort="new">最新</button>
  <button class="sort-btn" data-sort="old">最早</button>
  <button class="sort-btn" data-sort="hot">最热</button>
  <button class="sort-btn" data-sort="long">最长</button>
</div>
<span class="sp"></span>  <!-- 填充 -->
<span class="count"><b id="shown">0</b> / <b id="total">0</b> 条</span>
```

### 2.3 交互矩阵

| 模式 | 搜索态 | 非搜索态 | `]`/`[` 批导航 | `{`/`}` 季度跳 |
|------|--------|----------|---------------|---------------|
| `new` | 四档作用于 `hitAll()` 结果 | 四档作用于 `pool()` 结果 | **禁用**（搜索）/ **可用**（非搜索） | **禁用**（搜索）/ **可用**（非搜索，堆叠视图） |
| `old` | 同上 | 同上 | 同上 | 同上 |
| `hot` | 跨季平铺，季度标签在卡片上 | 同上 | 同上 | 同上（堆叠视图） |
| `long` | 同上 | 同上 | 同上 | 同上（堆叠视图） |

> **说明**：`{`/`}` 在 `hot`/`long` 模式下跳到相邻 quarter section（通过 DOM 顺序定位）

### 2.4 风险点

| 风险 | 缓解措施 |
|------|----------|
| 搜索 + 排序卡顿（1000+ 条） | `sort()` 用 `Array.prototype.sort`（原生，已优化）；超过 5000 条分页建议 |
| `hot`/`long` 模式下季度标签重复 | 卡片 `.q` 标签保留，不做额外分组展示 |
| 排序状态丢失（切标签） | `ST[tab].sort` 按 tab 独立存储，切回还原 |
| 初始渲染时未排序 | 默认 `'new'`，或从 `localStorage` 读取用户上次选择 |

---

## 3. B3 搜索行重设计

### 3.1 方案选择

**方案 A：复用现有控件，只重排布局（推荐）**  
不引入新 UI 库，用现有 `.icon`/`.iconbtn` 做 chip 化。

**方案 B：完全重绘（风险高）** | 不采纳 |

**选择：方案 A**  
- 理由：零依赖，保持一致性，快捷键全兼容

### 3.2 修改清单

#### 3.2.1 DOM 结构 (`bridge.js`)

| 原控件 | 新布局 | 说明 |
|--------|--------|------|
| `.search` | `#searchLine`（主 input） | 保留，宽度 `flex: 1` |
| `#durationMenu` | `#durChip`（chip） | 复用 `.chip`，点击展开 dropdown |
| `#searchBtn` | `#searchLine` 内 `.iconbtn` | 保留，点击聚焦 |
| `#themeToggle` | `#themeChip` | 保留（已就位） |
| `#upd` / `#updfull` | `#updateBtn` | 保留，`.icon` 样式 |
| `#setopen` | `#settingsBtn` | 保留，`.icon` 样式 |
| `#search` | 无变化 | 输入框本身不变 |

#### 3.2.2 CSS 修改 (`bridge.css`)

| 锚点 | 选择器 | 样式 | 说明 |
|------|--------|------|------|
| ~262 | `.bar-r` | `gap: 4px` → `gap: 8px` | 控件间距加大 |
| 新增 | `.chip` | `display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 10px; border-radius: 99px; background: var(--s-2); box-shadow: inset 0 0 0 1px var(--line); color: var(--ink-2); transition: ...;` | Chip 基础样式 |
| 新增 | `.chip:hover` | `background: var(--hover); box-shadow: inset 0 0 0 1px var(--line-2);` | Hover 态 |
| 新增 | `.chip.on` | `background: var(--ink); color: var(--bg); box-shadow: none;` | 选中态（如 `durationChip` 展开时） |
| 新增 | `.chip .v` | `font-family: var(--mono); font-size: 11px; opacity: .7;` | Chip 内值显示 |
| 新增 | `.searchline .icon` | `width: 28px; height: 28px;` | 搜索框内图标略小 |

### 3.3 交互不变项

| 快捷键 | 功能 | 是否受影响 |
|--------|------|-----------|
| `/` | 聚焦搜索框 | 否（`.searchline:focus-within` 守护） |
| `Esc` | 清空搜索 + 收起搜索行 | 否（`escSearch()` 不变） |
| `[` / `]` | 批导航 | 否（搜索态禁用，见现有逻辑） |
| `{` / `}` | 季度跳 | 否（搜索态禁用） |
| `1-5` | 切标签 | 否 |
| `J` / `K` | 移动卡片 | 否 |
| `O` / `X` | 播放/移出 | 否 |

### 3.4 风险点

| 风险 | 缓解措施 |
|------|----------|
| 旧版 Bridge.html 无 `.chip` class | 用 `class="icon"` 降级，样式自适应 |
| 高 contrast 主题下 chip 对比度 | 用 `var(--line)` / `var(--line-2)` 边框色 |

---

## 4. 落地顺序

### 阶段 0：准备（验证环境）
- [ ] 本地运行 `python -m http.server`，打开 `Bridge.html`
- [ ] 检查 `window.ST` 初始化（`layout`/`sort` 字段）
- [ ] 确认 `localStorage` 无残留冲突数据

### 阶段 1：B1 季度贯通（最小可用）
1. [ ] 新增 `ST[tab].layout` 字段（默认 `'classic'`）
2. [ ] `render()` 增加 `if (ST[tab].layout === 'stack') renderStackView(); else renderClassicView();`
3. [ ] `renderStackView()`：季度分组 + 前 2 个 quarter 全挂载 + 后续 lazy
4. [ ] CSS：`.quarter` + `.quarter::before` + `fadeIn` 动画
5. [ ] 手动测试：
  - 滚动到第三季，确认 lazy load 触发
  - `reduced-motion` 下动画降级
  - 搜索 + Stack 切换不残留 DOM

### 阶段 2：B2 四档快排
1. [ ] 新增 `ST[tab].sort` 字段（默认 `'new'`）
2. [ ] `sortHits(hits, sortMode)` 函数
3. [ ] `buildSortBar()` 生成四档按钮
4. [ ] 点击按钮更新 `ST[tab].sort` + 重新 render
5. [ ] 测试组合：
  - 最新 + 搜索
  - 最热 + 分类
  - 最长 + 漫游
  - `{`/`}` 在 hot/long 模式下跳 quarter

### 阶段 3：B3 搜索行重排
1. [ ] `#searchLine` DOM 调整（`.search` + `.icon` + `.chip` 组合）
2. [ ] CSS `.chip` 样式 + `.chip .v` 定位
3. [ ] 检查所有快捷键仍生效
4. [ ] 窄屏（<600px）下 `.chip` 折叠为图标

### 阶段 4：集成测试
1. [ ] `layout=stack` + `sort=hot` + 搜索
2. [ ] `layout=classic` + `sort=long` + 分类
3. [ ] 所有模式下播放/漫游跨季度正常
4. [ ] `reduced-motion` 降级验证

---

## 5. 回归清单

### 5.1 Playwright 断言扩展（`test_*.py`）

| 测试文件 | 新增断言 | 说明 |
|----------|----------|------|
| `test_library_api.py` | `page.locator('#grid .quarter').count() >= 1` | B1：季度分组 |
| `test_library_api.py` | `page.locator('#sortBar .sort-btn.on').get_attribute('data-sort')` | B2：当前排序模式 |
| `test_search_navigation_work.py` | `page.locator('#searchLine').is_visible()` | B3：搜索行 DOM |
| `test_ui_polish.py` | `page.evaluate(() => ST['fav'].layout)` | 状态持久化 |
| `test_ui_polish.py` | `page.evaluate(() => ST['fav'].sort)` | 状态持久化 |
| `test_fullscreen.py` | 播放跨季度 `nextIdOf()` 正常 | B1/B2 播放池不变 |

### 5.2 手动验收项

| 场景 | 验证点 |
|------|--------|
| **B1** | |
| 滚动第 1 季 → 第 2 季 | 有淡入动画 + 上移效果 |
| 首屏 DOM 数量 | `#grid .card` ≤ 20（≈ 2 个 quarter × 10 条） |
| 关 JS → 开 JS | Lazy quarter 自动挂载 |
| `reduced-motion: reduce` | 无动画（opacity=1） |
| **B2** | |
| 点「最热」 | 卡片按 digg 降序 |
| 搜索 + 最长 | 按时长降序显示命中结果 |
| `{`/`}` 在 hot 模式 | 跳到相邻 quarter section |
| 切标签 → 切回 | sort 状态保留 |
| **B3** | |
| `/` 聚焦搜索框 | 输入框高亮 |
| `Esc` 清空搜索 | 搜索行收起 |
| `.chip` 宽高一致 | `height: 32px` |

### 5.3 性能指标（`diagnostics_render_performance.py`）

| 指标 | 当前 | 新增 |
|------|------|------|
| `render_time_ms` | 记录 `render()` 耗时 | 记录 `renderStackView()` 分段耗时 |
| `dom_nodes` | `#grid > *` 数量 | `#grid .quarter` 数量 |
| `lazy_loaded` | - | Lazy quarter 挂载次数 |
| `first_paint_ms` | 首屏时间 | 首屏 quarter 数 |

---

## 6. "不做"清单（明确不碰的）

| 项目 | 说明 |
|------|------|
| **有封面筛选** | `proto/redesign.html` 有 `有封面` chip，但真实数据无 `cover_url` 字段，跳过 |
| **卡片重设计** | `.card` 结构、`.shot`/`.body` 布局保持不变（仅加 `.quarter` 外壳） |
| **后端 API 修改** | 不改 `douyin_lib.py`/`play_resolve.py` |
| **新依赖引入** | 不用 React/Vue，只用原生 JS |
| **动画库** | 不用 AOS/Lottie，CSS `@keyframes` 即可 |
| **跨页状态同步** | 不用 `localStorage` 存 sort/layout，用 `ST` 内存（刷新即重置为默认） |
| **服务端渲染** | 不改 Python 生成逻辑，`Bridge.html` 仍是单页 |

---

## 7. 验证方式（给老板的快速检查表）

**1 分钟快验（浏览器控制台）**：

```js
// B1：季度堆叠启用？
> ST['fav'].layout = 'stack'; render(); 
// → 查看 DOM 是否出现 <section class="quarter">，首屏 DOM ≤ 20

// B2：四档快排生效？
> ST['fav'].sort = 'hot'; render();
// → 查看 #sortBar 有 4 个按钮，点击切换数据排序

// B3：搜索行重排？
> document.querySelector('#searchLine').innerHTML
// → 应含 .icon + #search + .chip 元素
```

**性能速检**：

```js
// 滚动时是否 lazy load？
> performance.measure('scroll'); window.scrollTo(0, 5000);
// → 在 Network 标签看是否有额外 card HTML 加载

// 动画是否降级？
> matchMedia('(prefers-reduced-motion: reduce)').matches
// → true 时无 transition
```

---

**文档结束**  
下次迭代：C1/C2/C3（加载优化/空状态/快捷键提示）
