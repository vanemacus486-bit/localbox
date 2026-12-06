# 2026-11-12 第六轮：预载计划与渲染基线

总体目标继续active。本轮生产变更仅在douyin_lib.py预载资源生命周期，test_preload_plan.py登记runner。另新增独立渲染诊断，不以不稳定时间门槛强判失败。

## 反馈回路

命令：`venv\Scripts\python.exe test_preload_plan.py`。当前HTML AST模板、合成3条likes、临时真实Edge、全部网络fulfilled/abort，只在playMedia/resolveUrl边界控制延迟。测试真实ensurePreload、setMode、showImages、showVideo及closePlay，不验证网络视频解码。

初始5项2绿3红；把手动primeSlot改成真实ensurePreload生成双向槽后，仍相同3红。扩展图集自身资源边界后7项2绿5红：

- 到首条后旧preBwd仍留着。
- 到末条后旧preFwd仍留着。
- 图集切视频后preSelf仍挂着旧图。
- 无相邻目标时clearPreload误清当前图集preSelf。
- 模式改变时clearPreload误清当前图集preSelf。

3个排名假设为：无目标方向未清理；self只在进入下一图集清理；异步顺序。真实生成槽及同步self最小回路排除必须异步乱序的解释，定位到ensurePreload与setMode清理边界。

## 局部修复

- clearPreload默认仍完整清理，增加keepSelf参数仅供重算相邻计划使用。
- setMode和ensurePreload无邻居分支保留当前self。
- ensurePreload明确清掉已不存在目标方向的槽。
- showVideo释放旧preSelf，保留可复用的前后视频槽。

最终扩展9/9通过，含模式切换旧响应失效、双向计划正常完成、close完整回收、图集A→B替换self；第三轮预载生命周期6/6仍通过。无临时debug/probe写入生产。

## 渲染诊断

diagnostics_render_performance.py使用27k合成库、600卡每批、真实Edge，分别记录JS、CDP布局、样式与2rAF总时间，不把整页加载称为render耗时。初步基线显示buildNav/buildStrip/paintCatTabs只占render约0.77%，临时导航缓存没有稳定P95收益；因此不修改生产导航缓存。最终测量与范围以本轮专属渲染报告为准。

## 验收

```powershell
.\venv\Scripts\python.exe test_preload_plan.py
.\venv\Scripts\python.exe douyin_lib.py --no-covers
.\venv\Scripts\python.exe run_tests.py
```

全矩阵：2026-11-12 11:31:25（Asia/Shanghai）19/19脚本通过，退出0，页面重建成功。test_report.json和_runs输出留证；旧桌面脚本按既有策略跳过。整体质量尚未满足全部完成的证据要求。

## 后续

- 依据渲染基线分析大grid创建/布局开销，保留焦点、滚动、作者和批次行为。
- 继续长会话资源测量与用户可见交互验收。
- 外部直链偶发错误仍需可复现上游证据，不能以绿矩阵替代根因证实。
