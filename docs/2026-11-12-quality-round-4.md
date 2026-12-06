# 2026-11-12 第四轮：媒体重置与恢复请求竞态

总体目标继续active，仍需大库渲染、完整视频解码/全屏及长会话资源测量。生产改动在douyin_lib.py，runner登记两份新回归。

## 媒体释放

新增test_media_release.py：Python标准库现场生成30秒静音WAV，通过真实Edge路由本地提供给audio/video元素。先确认readyState=4、paused=false、currentTime>0.05，再调用真实clearScreen或closePlay。两次基线4/4失败：DOM已移除且浏览器暂停，但src保留、readyState=4。这个结果证明显式重置缺失，不把它夸大为已测得内存泄漏。

修复：清理媒体on事件、pause、removeAttribute('src')、load后再remove。最终4/4通过，src消失、paused=true、readyState=0、元素断开；无JS错误。WAV在video元素里只验证媒体解码及生命周期，不证明视频像素解码。

## 恢复异步请求

新增test_recovery_races.py：当前HTML模板、合成2条数据、临时Edge、Deferred fetch和原生Response，执行真实resolveUrl及恢复代码；仅控制watchdog的15秒timer。媒体数据保持pending。

基线8/16通过、8失败：watchdog及media fresh各4失败，包括close后fetch reject重开下一条、同id关闭重开后旧success/unavailable/reject破坏新会话或标软坏。

修复：showVideo媒体重试与armWatchdog捕获播放token，统一校验token、playId与画面当前video DOM身份；then/catch及失败副作用都受校验。最终16/16通过，活跃恢复正常对照保持，旧响应不再干扰同id新会话。更详细复现和定位见2026-11-12-quality-round-4-recovery.md。

## 验证

```powershell
.\venv\Scripts\python.exe test_media_release.py
.\venv\Scripts\python.exe test_recovery_races.py
.\venv\Scripts\python.exe douyin_lib.py --no-covers
.\venv\Scripts\python.exe run_tests.py
```

完整矩阵：2026-11-12 10:55:11（Asia/Shanghai）16/16脚本通过、退出0，见test_report.json及_runs各脚本.out。页面重建成功。旧桌面脚本继续按既有策略跳过。

## 下一轮

- 真实视频像素与全屏复用路径下的资源回收、恢复状态和事件处理器重复绑定。
- 预载中preSelf及播放池/模式切换后的计划有效性。
- 大库首屏、搜索渲染、连续使用的处理耗时与资源基线。
- 外部直链偶发失败仍未锁定上游根因，不以重跑通过宣称消除。
