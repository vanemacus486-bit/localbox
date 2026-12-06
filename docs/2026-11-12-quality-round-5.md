# 2026-11-12 第五轮：搜索导航工作量与全屏视频复用

总体目标继续active。本轮仅局部修改douyin_lib.py的搜索结果复用及playing事件；两份新测试已登记runner。

## 大库搜索导航

新增test_search_navigation_work.py，当前HTML模板、27,000条合成数据、全网络拦截、临时Edge。首先修正测试自身的隐藏搜索框操作与move函数名，再取得实际产品红灯：同一查询20次move触发20次全库filter，下一页触发3次。两次基线一致；移动P95样本分别6.3ms、6.1ms。

改动：hitAll仅缓存最近一次查询结果，键为当前viewKey、DATA数组身份、trim+lowercase查询。空查询清缓存，不累积查询。当前页面两条移出路径都替换DATA数组，因此数组身份使其自动失效；未来若加入原地改标题/作者/数组内容，必须显式失效或引入数据版本。

结果：同一查询20次移动0次新filter，翻页0次新filter，P95样本1.2ms（本机函数耗时，不代表所有机器/总交互时间）。8项回归通过：移动结果、分页焦点、查询变化、查询规范化、实际dropRow移出、跨视图、数据源替换与恢复。既有输入交互10/10仍绿，连续输入fixture的P95 15.9ms，7次输入仍7次filter，无新输入延迟策略。

## 全屏video复用

新增test_video_reuse.py。canvas/MediaRecorder现场生成VP8 WebM，videoWidth=64、readyState=4，真实键盘手势进入原生video.requestFullscreen，执行openPlay A→B→A同一元素。

基线：监听器2→3→4，B的恢复日志错误归属A；旧闭包先消费stallAt，不是重复输出多条recover。最终完整基线11/15；收敛A→B及禁用预载仍6/9，单变量移除旧监听器探针9/9，定位到showVideo中的匿名playing addEventListener。

修复：恢复块并入原有onplaying属性赋值，删除匿名addEventListener；更换aid时清掉旧stallAt。最终15/15通过，监听器恒1，合成及isTrusted原生playing的恢复日志归属正确，点击暂停/继续、状态与像素解码通过。最终脚本已删所有干预探针/模拟fullscreenElement回退；原生全屏失败直接判红。详细证据见2026-11-12-quality-round-5-video-reuse.md。

## 验收

```powershell
.\venv\Scripts\python.exe test_search_navigation_work.py
.\venv\Scripts\python.exe test_video_reuse.py
.\venv\Scripts\python.exe diagnostics_ui_interactions_offline.py --output _runs/ui_interactions_round5.json
.\venv\Scripts\python.exe douyin_lib.py --no-covers
.\venv\Scripts\python.exe run_tests.py
```

全矩阵：2026-11-12 11:16:04（Asia/Shanghai）18/18脚本通过，退出0，页面已重建。test_report.json及_runs各脚本输出为持久证据；旧桌面脚本继续按既有策略跳过。

## 继续方向

- 预载计划在播放模式/播放池变化时的有效性、preSelf资源回收。
- 大库首屏渲染、重复切换DOM创建与长会话资源基线。
- 审核现有导航/作者模式边界，保留已建立的离线和真实媒体对照。
- 外部直链偶发失败仍未确定根因，整体质量目标尚未满足完成条件。
