# UI 改造落地进度（2026-12-06）

按"强模型规划 → 我照改"推进。规划：`docs/ui-redesign-plan.md`（初版）、`docs/ui-redesign-spec-b.md`（B 块函数级）。
强模型有坑已纠正：①凭空加"有封面"筛选（生产无此数据）→ 砍掉；②误判 reconcileCards "无需改"（section 嵌套会破坏节点身份快路）→ 改走独立 stack 渲染器；③ `publish.localeCompare` 排序不稳 → 改按季度标签字典序。

## 已完成（全绿验证过）
- **侧栏三段**（库 / 淡横线 / 分类区）：筛选(hot) 从库段挪到侧栏下半"分类"区，功能不减。
  `initLibrarySidebar` + `#sidebarCatsInner` + `gotoCat/paintCatSidebar` + CSS `.sidebar-divider/.sidebar-cats/.cat-nav`。
- **右上角日夜快切** `#themeToggle`：html[data-theme] 切图标，auto 跟随系统。
- **四档快排 + 季度贯通（opt-in 跨季视图）**：
  - 默认 `ST[tab].sort=null` = 现状单批原序 + reconcileCards 快路，**零行为变化，所有既有闸全绿**。
  - 点"最新/最早" = 全季度按新季/老季在上堆叠下滑（section 间淡横线+季度标题、IntersectionObserver 懒挂、`content-visibility`、入屏淡入上移）。
  - 点"最热/最长" = 跨全季度全局平铺（点赞/时长降序）。
  - 搜索态整组禁用、自动回默认；`#sortReset` 还原；播放/漫游在快排下走 `stackList` 顺序自然续走。
  - 核心：`stackList/renderStacked/stkSection/paintSortbar/setSort/initSortBar` + `render()` opt-in 分支 + `focusFirst/move/playList` stack 分支 + CSS `#grid.stack/.qsec/.qsec-head`。
  - 修了一个真 bug：搜索/换批残留 `.stack` → 经典路径防御性清 `.stack`+断连懒挂哨兵。
- **搜索行重设计（B3，视觉层）**：搜索行加 `/` kbd 提示；时长下拉 chip 化（圆角胶囊+淡边框）。纯 CSS，不改 ID/结构/显示闸。

## 回归验证
- 默认模型 4 硬闸全绿：frontend_optimizations / search_navigation_work / navigation_context / column_layout。
- 跨季冒烟 `_runs/_diag_stack.py` 8/8 PASS（默认不堆叠、点档堆叠+分隔、老季在上、hot/long 平铺、J 焦点、搜索回落、还原、无 pageerror）。
- 性能 `diagnostics_render_performance` 4/4 structural（基线，默认快路不回退）。
- duration_filter 红点 `test_cache_empty...`（librarySidebar 拦指针）= **动手前既有 8 红之一**，非本次引入。

## 未做 / 下一轮
- 纯下滑贯通（不点档就跨季堆叠）：牵动播放/漫游跨季深度续播 + 惰性挂载性能重测，单独立项。
- 桌面 WebView2 人工验收（BR-0002 需 exe 重打包 + 桌面点按钮）。
- "有封面"筛选：生产无 cover_url 数据，**不做**（用户参考图里有，但明确"图只是参考"）。
