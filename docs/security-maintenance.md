# 本地安全边界与维护

## 本次续接范围（2026-11-16）

沿用已经落盘的安全模块，不重置工作区、不清理既有文件。采集数据、分类账本和检查点不参与页面更新。`fav_http_template.json` 保留本机文件并维持暂存区取消跟踪的状态。

## 页面代码更新，不重新采集

在项目根目录使用项目虚拟环境，避免系统 Python 缺少 `curl_cffi`：

```powershell
.\venv\Scripts\python.exe refresh_bridge_page.py
.\venv\Scripts\python.exe refresh_bridge_page.py --write
.\venv\Scripts\python.exe check_bridge_js.py
```

首条命令只检查。`--write` 从现有 `douyin_data/Bridge.html` 解码 DATA、BATCH_META、CAT_META、PROTOCOL 和 BUILD，将当前 `assets/frontend/bridge.js` 以单次占位符替换重新注入。保留页面壳、CSS、快照、构建标记及所有运行数据，不调用 `douyin_lib.main()`，不抓取或重算分类。更新前校验边界、更新时检查并发变更并原子替换、更新后读回比对。缺少/重复常量、时间戳不一致或缺少相邻认证脚本时明确失败。

所有 JSON 注入经 `bridge_security.html_json()` 转义 HTML 结束标签、特殊字符和 Unicode 行分隔符，并拒绝 NaN/Infinity。新增页面运行占位符时需同步更新刷新工具，不能把用户数据拼成可执行脚本。

## 私密文件与 HTTP 调用

`bridge_private.py` 是显式准备入口；导入模块不读写凭证。旧模板只复制到 `douyin_data/.private/` 一次，不覆盖私密副本，也不删除原文件。token 损坏时明确报错，不自动轮换。认证脚本 `douyin_data/bridge-auth.js` 仅由本地 file 页面相邻加载；不可公开托管这些文件、整个数据目录或浏览器登录资料。

播放服务仅绑定 IPv4 loopback。公共 `GET /ping` 提供健康信息及 PID，不返回 capability；原生桌面仍用它确认进程归属。其他敏感读取和所有写入要求 `X-Bridge-Token`，同时验证 Host/Origin。`Origin: null` 不等于认证。退出必须使用带认证的 `POST /quit`；GET 不退出。

页面各服务请求统一走 `bridgeFetch`，包括日志 keepalive 请求。Python 调用者用 `bridge_test_util.resolve()` 或显式携带认证头；诊断工具同样需要认证。桌面关闭靠自己启动的 Job 进程归属清理，不关闭复用的服务。

## 验证与桌面构建

```powershell
.\venv\Scripts\python.exe -m unittest test_security_offline -v
.\venv\Scripts\python.exe run_tests.py --offline
powershell -NoProfile -ExecutionPolicy Bypass -File .\desktop\build.ps1 -Offline
.\venv\Scripts\python.exe desktop\test_desktop.py
.\venv\Scripts\python.exe desktop\test_lifecycle.py
```

`-Offline` 在缺少任一 WebView2 runtime DLL 时立即报错，禁止进入下载分支。构建前及编译前检查 Bridge 进程，发现运行中实例即停止构建，不结束用户程序。桌面测试需串行运行，且需要当前交互桌面允许前台激活与真实 OS 按键；编译成功不等于完整桌面交互已验。

首次安全验证：系统 Python 因缺 `curl_cffi` 报 1 个导入错误；项目 venv 下 38/38 通过。页面更新时全部运行数据 SHA-256 前后同为 `4771326cc7ef2121eba99d65da6b32ff12ad903400d9a90195fa0f35cde43a74`，保留 BUILD=130、快照 `2026-11-14 19:46`。用户数据 1,944 个 JSON/JSONL 文件的字节哈希基线保存在 `_runs/security-continuation-data-baseline.json`；续接期间检查无变化。

详细验证结果及当前未完成项见 `docs/security-validation.md`。在线账号抓取、真实 CDN 播放和安装器下载不在离线验证范围。
