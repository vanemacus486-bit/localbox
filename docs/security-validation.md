# 安全续接验证记录（2026-11-16）

## 已执行

- `python -m unittest test_security_offline -v`：系统 Python 缺少 curl_cffi，38 项中 1 项导入失败。
- `venv/Scripts/python.exe -m unittest test_security_offline -v`：38/38 通过，无需安装依赖。
- `venv/Scripts/python.exe refresh_bridge_page.py --write`：成功。读取现有页面数据，只重新注入当前 JavaScript，未运行采集或分类构建。全部运行常量 JSON 的 SHA-256 前后相同：`4771326cc7ef2121eba99d65da6b32ff12ad903400d9a90195fa0f35cde43a74`。
- `venv/Scripts/python.exe run_tests.py --offline`：首次前台调用被 60 秒工具超时中断，未作为成功记录。随后后台完整执行 25 个脚本，24 通过、1 失败：前端优化测试仍要求空态回显查询词，而当前界面使用统一空态文案。
- `venv/Scripts/python.exe -m unittest test_frontend_optimizations.FrontendOptimizationTests.test_composition_same_as_cancelled_pending_query_still_renders_final_results -v`：对齐当前空态后 1/1 通过；保持查询值、只搜索/渲染一次、零卡片、清空按钮和 IME 事件断言。
- `powershell.exe -NoProfile -ExecutionPolicy Bypass -File desktop/build.ps1 -Offline`：已有三个本地 WebView2 DLL，构建前未发现 Bridge 进程，成功编译。未下载依赖、未结束正在运行的用户程序。
- `venv/Scripts/python.exe -u desktop/test_desktop.py`：早期两次在首次 OS 按键焦点检查失败；增加焦点状态与按键事件证据后一次 29/29 通过。随后改为显式等待 `document.hasFocus()`，仍发送真实 OS 按键，最终串行完整复验 29/29 通过。
- 用户数据基线：1,944 个 JSON/JSONL（含 categories.json），已比较无字节变化。证据：`_runs/security-continuation-data-baseline.json`。

## 最终复验

- `venv/Scripts/python.exe -m unittest test_security_offline -v`：最终完整复跑 38/38，通过，退出码 0。日志 `_runs/security-continuation-security-final.log`。
- `venv/Scripts/python.exe -u run_tests.py --offline --desktop`：最终确认 27/27 个脚本通过，退出码 0；桌面交互 29/29、生命周期 6/6、前端优化 18/18。总报告 `test_report.json`，完整日志 `_runs/security-continuation-confirmation.log`，桌面证据 `_runs/desktop/report.json` 与 `_runs/desktop/lifecycle-report.json`。
- `venv/Scripts/python.exe refresh_bridge_page.py`：读回确认 `would_change=false`，刷新幂等；运行数据哈希未变。
- 已在临时目录执行恶意 JSON 往返验证：`</script>`、占位符字面量、Unicode 行分隔符均安全；页面壳保持，dry-run 不写、再次刷新幂等、重复常量/缺时间戳/缺认证脚本均拒绝写入。
- 已在隔离 loopback 服务实测诊断工具 `/excluded` 认证成功；已实算六个历史测试的 PAGE 表达式均指向当前项目页面，并验证 `--only` 接受 Windows 反斜杠。运行器同时补齐嵌套测试输出目录创建。
- 最终用户数据校验证据 `_runs/security-continuation-data-verification.json`：1,944 文件，changed=[]、added=[]。

保留异常记录：前一次全套执行中，安全测试在未认证 POST 拒绝响应时出现一次 Windows 10053 连接中止（该轮总退出码 1，日志 `_runs/security-continuation-final.log`）。随后同一断言重复 12 轮及额外 1,200 次 POST 全部返回 401、未派发写入，完整安全和最终全套也通过。该单次传输异常根因尚未确定，没有把异常算成通过，也未添加自动重试掩盖。早期桌面焦点失败日志仍保留，测试现已显式等待页面取得焦点。

## 范围限制

不运行真实账号采集、真实 CDN 播放或安装器下载；这些没有离线验证结论。六个历史播放脚本只修正路径并执行 AST/路径求值检查，未运行依赖真实服务或旧行为的 `--with-legacy` 套件。保留工作区原有改动及已有文件，没有提交或推送。私密模板在暂存区取消跟踪的状态需继续保留。
