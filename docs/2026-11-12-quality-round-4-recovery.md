# 2026-11-12 第四轮：watchdog / media 恢复异步竞态

## 边界与方法

遵循 diagnosing-bugs；已读 GLOSSARY.md、ADR 0001/0002 及第三轮报告。播放上下文与作者模式约束沿用既有定义。

新增 `test_recovery_races.py`；本子代理没有修改 douyin_lib.py、runner 或既有测试。父代理独立负责生产补丁和可解码媒体资源释放。

测试直接 AST 提取当前 HTML 模板，使用合成喜欢列表 A/B 两条。真实 Edge 使用临时 browser context，所有请求本地 fulfill/abort/hold；没有读取账户、profile、真实数据或访问外网。真实 open/close/next UI、resolveUrl、showVideo、armWatchdog、onBadVideo 均原样执行。

仅控制三个接缝：

- `/resolve` 的 fetch Promise：可控成功、业务失败与 reject，成功用浏览器原生 Response 经过真实 `.json()`。
- 15000ms 的 watchdog timer：保留真实 callback，仅确定性触发，不改恢复函数。
- 媒体 error fixture：当前 video 自有 `error={code:2}` 并 dispatch error，触发真实 handler / 镜像耗尽 / fresh 链路。媒体字节保持 pending，不宣称解码验收。

## 先红与最小化

首个回路：打开 A → 初次 resolve 成功建 video → 触发 watchdog → fresh 请求 pending → 关闭 → reject。

```powershell
.\venv\Scripts\python.exe test_recovery_races.py
```

首次为 `RESULT 0/1 passed; errors=[]`，退出 1；已关闭层从 `playId=null, token=2, softA=false` 变成 `playId=B, token=3, softA=true`，且新增 B 解析任务。

扩展后原始三条数据回路为 8/16；减少到 A/B 两条仍为相同 8/16。进一步将 resolver 替换下移到 fetch，使真实 resolveUrl 和 Response.json 都执行，仍为相同 8/16，JS errors=[]。因此故障不依赖第三条数据、媒体解码、resolver 替身函数或外部服务。

完整红证据：`_runs/recovery_races_round4_red.out`；最小化：`_runs/recovery_races_round4_minimized.out`；fetch 接缝：`_runs/recovery_races_round4_fetch.out`。

## 事先展示的四个可证伪假设

1. **catch 缺会话守卫**：同一关闭时序，成功/业务失败应无影响，reject 会软坏并跳条。两分支均符合。
2. **then 仅按 id 判断，存在 ABA**：旧会话 fresh 成功晚于同 id 重开，应仍生效；换成不同 id 应无影响。两分支均符合。
3. **media 与 watchdog 同缺口**：无需 15 秒 timer，仅媒体 error → fresh 的关闭/reopen 时序也能复现。符合。
4. **DOM 元素身份也需要独立守卫**：若 token 未变而同 id 节点被替换，旧响应可能作用旧节点。当前已复现的 ABA 同时改变 token 与节点，证据尚未独立区分 token 和元素身份；建议同时验证二者，避免过度声称。

## 定位与精确建议

以下行号是第三轮模板/本轮资源释放补丁前的定位锚点，后续插入会漂移，以函数和语句为准。

### media 恢复

`showVideo` 的 error 分支（原约 2368–2394 行）：step、fresh.then 只检查 `playId !== id`；fresh.catch 无条件调用 failTransient，failTransient 直接 onBadVideo。

- **关闭后 reject**：playId 已为 null，catch 绕过 then 的 id 检查；onBadVideo 写 softBad 并 gotoPlay(B)，重新打开弹层。
- **同 id 重开后成功**：id 再次相等，旧闭包对已拆下的旧 video 设置 fresh src 并调用 load/play，重新激活旧资源。
- **同 id 重开后业务失败/reject**：误标当前 A 为软坏，隐藏新画面并跳 B。

最小建议：在 showVideo 绑定 handler 时捕获 playToken；创建当前性谓词，要求捕获 token===playToken、playId===id、screenBox 当前 `video.vp`===捕获 v。error 入口、镜像 step、fresh 请求前、fresh.then、failTransient 副作用前复用此谓词；catch 仅流入有守卫的 failTransient。

### watchdog 恢复

`armWatchdog`（原约 2433–2468 行）：timer 入口仅凭当前元素 dataset.wd 和 id；fresh.then 仅比较 id；catch 裸调用 onBadVideo。timer 已触发后，close 的 clearTimeout 对 pending Promise 不再有效。

- **关闭后 reject**：同样绕过 id 检查，重新打开 B。
- **同 id 重开后成功**：查到新会话 video，清空新 src，openPlay(A) 再递增 token 并新增解析，原新画面消失。
- **同 id 重开后业务失败/reject**：误软坏并跳 B。

最小建议：捕获会话 token 与源 video v；timer、fresh.then 和 fresh.catch 均要求 token/id/当前元素身份三重一致；只有一致才做清 src、openPlay 或 onBadVideo。token 改变或节点替换应直接返回，且不得写 softBad、状态或 resolve。

## 正常对照与验收矩阵

每条恢复路径均有 8 项，合计 16 项：

| 场景 | 补丁前 watchdog | 补丁前 media |
|---|---:|---:|
| 关闭后成功 | 绿 | 绿 |
| 关闭后业务失败 | 绿 | 绿 |
| 关闭后 reject | 红：重开 B/软坏 A | 红：重开 B/软坏 A |
| 同 id 重开后旧成功 | 红：移除新节点/额外 resolve | 红：旧节点重新设置 src |
| 同 id 重开后旧业务失败 | 红：软坏 A/跳 B | 红：软坏 A/跳 B |
| 同 id 重开后旧 reject | 红：软坏 A/跳 B | 红：软坏 A/跳 B |
| 切不同 id 后旧成功 | 绿 | 绿 |
| 活跃会话成功恢复 | 绿 | 绿 |

## 父代理补丁后的独立验收

父代理应用最小守卫后，本子代理再次运行同一个锁定脚本，得到 `RESULT 16/16 passed; errors=[]`，退出 0。最终证据：`_runs/recovery_races_round4_green.out`。先前 8 个失败全部转绿，原先 8 个正常对照继续绿。

读取当前生产核对：showVideo 约 2360–2406 行捕获 videoToken，isCurrentVideo 同时检查 token、id、当前 video 元素身份；error、step、reFresh、then、failTransient 均守卫。armWatchdog 约 2448–2482 行同样捕获 token+v，timer、then、catch 均守卫。没有更改本测试断言以迁就补丁。

本子代理的交付仅新增独立测试与本报告；runner 登记和全矩阵由父代理负责。独立测试 py_compile 通过；核对既有 test_playback_races.py 的 SHA256 保持 FDCAD0654276328CF0E6EA2AA0A646D8F366466A2CFE8D9B7BB9E23364D2767D。没有为造红修改被测生产函数，没有遗留 DEBUG instrumentation。
