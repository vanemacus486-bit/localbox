# 2026-11-12 第二轮：导航焦点与漫游历史

总体目标继续 active。本轮生产改动仅在 douyin_lib.py 的漫游后退、focusFirst、子分类切换及全局组合键守卫，已重建 douyin_data/Bridge.html。

## 先复现后修复

### 漫游历史

命令：`venv\Scripts\python.exe test_roam_history.py`。初始最小6项中1绿5红，重复两次同样结果，无浏览器错误。

确证原因：roamPrevFor 直接返回紧邻历史，不验证可播状态、不验证当前播放池成员关系，也不继续寻找更早有效条目。

修复：沿历史倒序检查，只返回属于当前 roamPool 且 playable 的条目。保持正常历史顺序，全部无效时返回 null。补充临时失败TTL过期复活、真实stepPlay连续后退和搜索页边界，最终9/9通过。

### 导航焦点与组合键

命令：`venv\Scripts\python.exe test_navigation_context.py`。初始17项中9绿8红，子代理两次及主代理运行结果一致。

- switchCatKey 无条件focusFirst使第3张往返后变第1张；搜索词恢复时可出现无高亮。现在保留visible中的有效焦点，否则取可见首条或null。
- focusFirst原取批次首条，搜索第2页没有高亮，首次J仅到第1张。现在从visible取首条，按钮及PageDown一致。
- 真实Ctrl+J、Meta+J被当作普通J移动卡片且preventDefault。全局keydown在单键操作之前排除Ctrl/Meta；不推断OS浏览器窗口实际动作。

最终17/17通过。正常边界包含同分类no-op、独立查询、返回首页、300/300/5分页上下界、单命中、零命中和输入框Ctrl+A。

## 验证范围

两份新增测试已登记run_tests.py。均使用当前生产HTML模板、合成数据、临时真实Edge context，网络请求拦截，不读账户和profile。

完整命令：

```powershell
.\venv\Scripts\python.exe douyin_lib.py --no-covers
.\venv\Scripts\python.exe run_tests.py
```

结果：12个脚本全部通过，详见test_report.json和_runs各脚本.out。涵盖JS、页面渲染、旋转记忆、设置、作者模式、搜索播放边界、漫游历史、导航交互、输入法/搜索扫描、UI验收、真实漫游和长会话。旧桌面测试仍按既有策略跳过，不代表已经覆盖所有交互。

额外性能采样：27,000条合成库，100条历史，50次prevForPlay调用，返回均正确；P95约8.9ms，最大约24.8ms。仅为函数处理样本，不代表端到端媒体加载时间。上一轮每键一次全库扫描断言保持通过。

## 下一轮

- 为快速切条、晚到响应、预载和关闭播放层建立受控媒体回归，减少外部直链波动对验收的影响。
- 继续追踪第一轮偶发直链取不到；本轮真实播放通过不代表根因已消除。
- 继续测大库首屏、搜索渲染及长会话资源回收，先记录基线再优化。
- 没有整体质量完成的充分证据，保留总体目标进行中。
