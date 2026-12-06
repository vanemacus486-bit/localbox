# 第五轮：原生全屏 video 复用事件绑定

已加载 diagnosing-bugs；读 GLOSSARY、ADR 0001/0002、第四轮总报告与恢复报告。仅新增 test_video_reuse.py 和本报告；本子代理未修改生产 douyin_lib.py、runner、既有测试。大库搜索由父代理负责，此处不重叠。

## 反馈回路与边界

命令：`.\venv\Scripts\python.exe test_video_reuse.py`。

当前 douyin_lib.py 的 HTML 字面量经 AST 提取，合成 A/B 两条视频数据。独立临时 Edge context，不读取账户、用户 profile、真实数据；所有网络请求由 route fulfill/abort，解析 fetch 返回原生 Response，媒体用浏览器 canvas.captureStream + MediaRecorder 生成 VP8 WebM blob。真实解码得到 videoWidth=64、readyState=4；没有使用 WAV 冒充视频像素。openPlay → playMedia → resolveUrl → showVideo 全部原样运行。

通过真实键盘 z 用户手势调用 video.requestFullscreen，实测 document.fullscreenElement===原video，A→B→A 全程同一video、原生全屏保留。诊断初稿曾保留明确标记的 fullscreenElement seam fallback，但本次各轮均输出 `FULLSCREEN native requestFullscreen`，没有进入模拟分支。最终锁定脚本已移除此fallback，原生全屏失败直接退出1。

监听器数量用 Edge CDP `getEventListeners(__video).playing.length` 直接读真实节点；未重写 showVideo。恢复行为使用两种事件：显式 dispatch playing 便于确定性探针，以及真实 pause→click/startPlay→浏览器 playing（isTrusted=true）。仅 stallAt 时间人为置于1秒前，验证真实恢复回调；不声称复现真实网络缓冲停顿。_plog 透明包装先记录再调用原函数。正常 setStat 透明计数后立即恢复。

## 红与最小化

首次完整测试为8/11，随后补充正常状态执行次数与可信原生 playing，最终完整基线 **11/15，4红，JS errors=[]**。证据 `_runs/video_reuse_round5_red.out`。

- 首次A：playing监听器2（onplaying属性1+匿名恢复1）。
- 复用B：3；复用A：4；每次showVideo加1。
- B的synthetic playing和原生trusted playing均仅一条recover，但id错误为A。
- 回到A恰好与首闭包id相同，recover归属断言变绿，监听器增长断言仍红。
- 正常setStat一次playing只调用1次；状态64p、visibility、点击继续/暂停全绿。

最小化命令：`.\venv\Scripts\python.exe test_video_reuse.py --minimal --no-preload`。仅A→B，ensurePreload仅在调度边界禁用，其余生产路径保留。结果 **6/9，3红**，监听器2→3、synthetic与trusted recover均错误A。证据 `_runs/video_reuse_round5_minimized.out`。

两条不同id、一次复用已足够；第三次切回、预载、外部数据、外部媒体与真实网络停顿均非故障必要条件。一个id时归属错误不可观察。依据当前新建元素路径推断，不复用会隔离旧节点上的闭包；此处未另作非全屏新节点对照，不将该推断写作实测结论。

## 事先排名的可证伪假设

1. **匿名恢复闭包未解绑**：复用前只移除旧恢复监听器，计数和归属应同时转绿。支持，见下。
2. **resolver缓存/id更新出错**：若playId和dataset.aid均为B仍报告A，则反证。实测状态均B，反证。
3. **预载搬入累积**：停用预载后应消失。最小回路仍红，反证。
4. **正常onplaying/点击也累积**：每playing状态更新次数>1或一次点击不能准确切换paused。计数始终1且点击正常，反证。

## 单变量探针

诊断阶段命令（已从最终脚本删除此探针选项）：`.\venv\Scripts\python.exe test_video_reuse.py --minimal --no-preload --probe-drop-stale`。

仅在复用前，CDP找出当前video的playing监听器中函数源码含stall_ms的旧匿名恢复回调，用原生removeEventListener移除；不修改showVideo、不注入替代生产函数。读到只移除1个。结果 **9/9绿**，计数2→2，synthetic和trusted恢复均id=B，正常控制仍绿。证据 `_runs/video_reuse_round5_probe.out`。此绿仅为根因干预证据，不能当作生产修复验收；默认测试仍红。

## 定位与精准建议

当前showVideo约2333行v.onplaying以赋值覆盖，onended同样特意用赋值避免复用累积；但约2352–2359行每次addEventListener('playing',()=>...)创建新的闭包，捕获当次id，未保存引用/解绑。复用时最早A闭包先运行，读取并删除共享v.dataset.stallAt，后续B等回调仍执行但看不到stallAt，因此表现为**监听器线性增长+恢复记录错归最早id**，并非每次重复输出多条recover。

最小建议：将2352–2359的恢复代码合并入已有v.onplaying（cancelWatchdog后、noPic分支前或按业务选择有效画面后），移除匿名addEventListener；每次showVideo覆盖唯一当前handler，恢复中的id来自当前闭包。保留正常状态、背景、旋转、first_play逻辑。

不要用once:true：一个视频会多次停顿恢复，第二次仍要工作。若坚持addEventListener，需保存专用handler引用并在重新绑定前remove，额外复杂度较高。另建议在dataset.aid更换时delete dataset.stallAt，避免上一条waiting时间残留跨条归属；这是建议项，本轮尚未独立量测跨条残留。

本轮不声称测得堆内存泄漏或播放控制重复，也不以当前计数推断长会话性能严重程度。确认的是旧闭包在活跃复用video中线性保留及可观察日志归属错误。

## 交付验证

- 默认完整回路重复得到原生全屏、确定性红；最小回路重复同样红。
- 独立去旧监听器探针全绿，未改变断言。
- `python -m py_compile test_video_reuse.py`通过。
- 最终脚本已移除诊断监听器删除代码及CLI选项；默认完整回路保留预载、A→B→A；无生产DEBUG instrumentation。
- 生产补丁与runner登记归父代理；修复验收使用默认完整回路和最小回路，不以probe选项作修复验收。

## 父代理补丁后的最终独立验收

父代理将recover块合并至现有onplaying的cancelWatchdog之后，并移除匿名addEventListener；换aid时删除stallAt。本子代理读取当前生产片段确认合并，未追加生产改动。保持已锁定测试断言与默认路径不变，独立执行：

- `test_video_reuse.py`：**15/15通过**，`_runs/video_reuse_round5_green.out`。
- `test_video_reuse.py --minimal --no-preload`：**9/9通过**，`_runs/video_reuse_round5_minimized_green.out`。
- 两轮均`FULLSCREEN native requestFullscreen`，未进入fullscreenElement模拟分支。
- A→B→A监听器恒为1；B与A的合成/原生trusted playing均仅一条recover且归属正确；正常setStat仍每事件1次，click暂停/继续、状态64p、视频解码和visibility全绿。
- JS errors=[]；py_compile通过；没有用probe-drop-stale选项作验收。

最终收紧后再次运行默认完整脚本：15/15通过、errors=[]、原生全屏成功，证据覆盖为_runs/video_reuse_round5_green.out。已删除probe-drop-stale选项及所有removeEventListener探针代码，删除fullscreenElement模拟fallback；原生全屏失败直接红。minimal/no-preload只保留为显式诊断选项，默认完整测试路径保持。py_compile再次通过。

本轮结论为先真实红、根因干预绿、父代理生产补丁后原锁定回路全绿；不是初始全绿，也不是只模拟fullscreenElement。
