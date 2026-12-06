# 2026-11-12 第三轮：播放与预载异步生命周期

总体目标继续active。本轮生产改动集中于douyin_lib.py的关闭与预载失效控制，已重建douyin_data/Bridge.html。

## 已复现与修复

1. ensurePreload只比较playId；关闭后ID未变、清理后没有任务失效标记，旧响应会回灌隐藏媒体。最小回路：ensurePreload→closePlay/clearPreload→释放Deferred响应。初始4项1绿3红，重复两次一致。修复为预载代次和播放会话双校验；clearPreload递增代次，旧then、重试和Promise.all状态更新均失效。
2. closePlay未递增playToken；成功响应晚到会重新建video，解析失败或网络拒绝晚到会重新建iframe，弹层却已关闭。受控真实浏览器初始扩展9项6绿3红。修复为dropAuthorMode之后递增playToken、置playId为null、取消watchdog，再执行现有清屏和清预载。ST焦点单独保留。

## 确定性回归

- test_preload_lifecycle.py：6/6通过。覆盖关闭、清理、同id重开、正常预载、旧批次晚回不得覆盖新批次、20轮关闭后隐藏媒体为0。使用合成模板、Promise接缝和内存图片；没有真实媒体解码。
- test_playback_races.py：10/10通过。真实Edge全路由拦截，媒体请求保持Deferred，覆盖A→B晚A成功/失败/拒绝、关闭后晚到三种结果、同id重开两种完成顺序、DOM身份与焦点、无JS错误。验证解析/JS门禁，不等同真实视频解码验收。
- 两个脚本登记run_tests.py，无调试probe留在生产或最终测试中。

命令：

```powershell
.\venv\Scripts\python.exe test_preload_lifecycle.py
.\venv\Scripts\python.exe test_playback_races.py
.\venv\Scripts\python.exe douyin_lib.py --no-covers
.\venv\Scripts\python.exe run_tests.py
```

完整矩阵结果：2026-11-12 10:33:16（Asia/Shanghai）14/14脚本通过，退出0，详见test_report.json及_runs各脚本.out。此前已有的真实漫游、长会话、作者模式、搜索和交互回归均通过；旧桌面脚本仍按既有策略跳过。

## 下一轮

- 检查主画面移除video/audio是否主动停止并释放src，而非仅移出DOM；需要受控可解码媒体证据。
- 检查watchdog/media重试响应是否也需要token与元素身份守卫，尤其同id重新打开。
- 检查preSelf及模式/播放池变化时的预载计划有效性。
- 继续大库首屏与长会话性能基线，仍不将偶发外部直链问题判定为消除。
