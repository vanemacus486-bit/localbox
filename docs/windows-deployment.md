# Local Box v1.0 Windows 安装、检查与迁移

## 首次安装

1. 把完整发布包解压到当前用户可写的文件夹，例如 `Documents\LocalBox`。保留 `LocalBox.exe`、`LocalBox.exe.config`、Python 脚本、`assets/` 和 `desktop/` 的相对位置。
2. 双击 `install.cmd`。窗口会保留结果。若提示缺少系统前置软件，按该项的官网下载链接安装，再双击一次。
3. 看到「部署检查通过」后双击 `LocalBox.exe`。有旧库时按应用引导确认账号。首次使用可在应用里扫码。

| 前置 | 用途 |
| --- | --- |
| x64 Windows 10 或 11，.NET Framework 4.7.2 或更新版 | 运行桌面宿主 |
| x64 Microsoft Edge WebView2 Evergreen Runtime | 显示桌面界面。与项目内 `desktop/runtime/` 的三份 SDK DLL 都需要 |
| Microsoft Edge Stable | Playwright 扫码及验证。沿用系统 Edge，无需运行 `playwright install` |
| 64 位 Python 3.12 或更新的 Python 3，推荐 3.14 | 创建项目 `venv`，按 `requirements.txt` 安装并检查依赖 |
| Node.js LTS，`node.exe` 位于 PATH | 同步所需。安装后重新打开终端以刷新 PATH |

安装使用随包附带的 `LocalBox.exe`。缺少项目 WebView2 DLL 时，安装器使用 SHA-256 校验过的 Microsoft WebView2 SDK `1.0.3912.50` 补齐文件。首次补齐 DLL 或 Python 依赖通常需要访问 NuGet 或 PyPI。已齐备的发布目录可重复检查和安装。安装器只管理项目目录内的 `venv/` 与 `desktop/runtime/`，下载的临时 SDK 包使用后会清理。系统前置软件由用户按提示安装，无需为安装脚本提权。

## 只读检查

在 PowerShell 中进入发布目录后执行：

```powershell
.\install.cmd -Check
```

也可以直接调用 PowerShell 脚本，执行策略参数只在这次进程中生效：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Check
```

`-Check` 检查系统前置、发布文件、项目 SDK DLL、虚拟环境及 Python 依赖。它只读检查常见桌面快捷方式和当前用户的旧浏览器协议。它不联网下载、不启动 Local Box、Edge、扫码或同步，也不读取库内容或登录资料。退出码 `0` 表示桌面部署通过，`1` 表示有失败项。黄色提示单独出现时不影响退出码。

## 换路径或换电脑

- 在旧位置关闭 Local Box 和所有后台同步，先留一份备份。将完整新版发布文件放到新位置，再复制需要保留的 `douyin_data/`、`accounts/`、`.bridge-accounts.json`、`.browser-profile/` 和 `desktop/profile/`。这些数据和资料应成套保留并仅在可信设备间复制。若正在恢复中断的账号事务，请在旧路径完成恢复后再迁移。
- 换电脑时从新位置创建 `venv`。同一台电脑改目录时，安装器检查 `venv\Scripts\python.exe` 与 `pythonw.exe`。若虚拟环境失效，关闭 Local Box，将 `venv` 改名为 `venv.old`，再跑安装。命令行日常操作用 `venv\Scripts\python.exe -m pip`，以免运行迁移前生成的旧 `pip.exe`。
- 从新目录的 `LocalBox.exe` 重新创建旧快捷方式。另行检查自己维护的 DeskBox、开始菜单、任务栏固定项和计划任务。桌面版直接启动和更新，浏览器版的 `tiktokbridge:` 才使用当前用户注册表。若仍使用浏览器版，已有协议的 `shell\open\command` 需指向新目录的 `update-launcher.vbs`，命令形如 `wscript.exe "C:\新路径\update-launcher.vbs" "%1"`。安装器保留注册表和快捷方式原状。
- 在新目录先跑 `install.cmd`，再跑 `install.cmd -Check`。应用首次启动可能更新本地派生页面。凭据失效时按应用提示重新验证或扫码。

## 安装失败

| 现象 | 处理 |
| --- | --- |
| 缺少 `LocalBox.exe`、`.config` 或项目文件 | 重新解压同一版本的完整发布包。单独复制 EXE 会缺少依赖 |
| `desktop/runtime` 缺 DLL，或 NuGet 连接失败 | 在可联网设备获取官方 SDK 包，复制到本机后运行 `install.cmd -WebView2Package 'C:\下载\microsoft.web.webview2.1.0.3912.50.nupkg'`。校验失败时重新下载该版本。 [官方 NuGet 包](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3912.50) |
| 找不到 Python 或现有 `venv` 已损坏 | 按提示安装 x64 Python，或将旧 `venv` 改名后重跑。可用 `-SkipVenv` 禁止安装器写入虚拟环境，缺环境或依赖时仍返回失败 |
| `pip` 安装失败 | 查看窗口中的原始错误，确认 PyPI 可访问、安装目录可写。若 pip 损坏，保留并改名旧 `venv`，然后重试 |
| Windows 脚本被组织策略拦截 | 联系设备管理员，使用组织批准的运行方式 |

## 独立回归测试

在已具备 Windows 系统前置的开发机运行 `venv\Scripts\python.exe -B -m unittest -v test_install_windows`。测试在临时发布目录中使用合成数据，检查退出码、只读行为、发布文件缺失、SDK 损坏和坏 `venv`。`LOCALBOX_TEST_WEBVIEW2_PACKAGE` 可指定已缓存的官方 SDK。若要额外验证从空目录在线安装并重复运行，先在当前 PowerShell 会话设置 `$env:LOCALBOX_TEST_ONLINE = '1'`，再跑同一测试。
