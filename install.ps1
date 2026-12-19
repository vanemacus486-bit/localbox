# Local Box Windows setup. Run through install.cmd or Windows PowerShell 5.1+.
[CmdletBinding()]
param(
    [switch]$Check,
    [switch]$SkipVenv,
    [string]$WebView2Package
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 3
$root = $PSScriptRoot
$venv = Join-Path $root 'venv'
$python = Join-Path $venv 'Scripts\python.exe'
$requirements = Join-Path $root 'requirements.txt'
$runtime = Join-Path $root 'desktop\runtime'
$failed = $false

function Pass($message) { Write-Host "[通过] $message" -ForegroundColor Green }
function Note($message) { Write-Host "[提示] $message" -ForegroundColor Yellow }
function Fail($message) {
    $script:failed = $true
    Write-Host "[失败] $message" -ForegroundColor Red
}

function Invoke-Native([string]$path, [string[]]$arguments) {
    # Windows PowerShell wraps native stderr in ErrorRecord objects.
    $ErrorActionPreference = 'Continue'
    $output = & $path @arguments 2>&1 | ForEach-Object { $_.ToString() }
    [pscustomobject]@{ Code = $LASTEXITCODE; Output = ($output -join "`n") }
}

function Registry-Value($hive, $view, $path, $name) {
    $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey($hive, $view)
    try {
        $key = $base.OpenSubKey($path)
        if ($null -ne $key) {
            try { $key.GetValue($name) } finally { $key.Dispose() }
        }
    } finally { $base.Dispose() }
}

function Test-System {
    $architecture = $env:PROCESSOR_ARCHITEW6432
    if (-not $architecture) { $architecture = $env:PROCESSOR_ARCHITECTURE }
    if ($architecture -ne 'AMD64' -or [Environment]::OSVersion.Version.Major -lt 10) {
        Fail '此发布包要求 x64 Windows 10 或 11。'
        return
    }
    $net = Registry-Value LocalMachine Registry64 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full' 'Release'
    if ($net -ge 461808) { Pass '.NET Framework 4.7.2 或更高版本' }
    else { Fail '安装 .NET Framework 4.8 后重试。https://dotnet.microsoft.com/download/dotnet-framework/net48' }

    $webviewKey = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    $webview = foreach ($hive in 'LocalMachine', 'CurrentUser') {
        foreach ($view in 'Registry32', 'Registry64') {
            $version = Registry-Value $hive $view $webviewKey 'pv'
            if (($version -as [version]) -and [version]$version -gt [version]'0.0.0.0') { $version }
        }
    }
    if ($webview) { Pass "WebView2 Evergreen Runtime $(@($webview)[0])" }
    else { Fail '安装 x64 WebView2 Evergreen Runtime 后重试。https://developer.microsoft.com/microsoft-edge/webview2/' }

    $edge = @($env:LOCALAPPDATA, ${env:ProgramFiles(x86)}, $env:ProgramFiles, $env:ProgramW6432) |
        Where-Object { $_ } | ForEach-Object { Join-Path $_ 'Microsoft\Edge\Application\msedge.exe' } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    if ($edge) { Pass 'Microsoft Edge Stable（扫码及重新验证）' }
    else { Fail '安装 Microsoft Edge Stable 后重试。https://www.microsoft.com/edge/download' }

    $node = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($node) { $nodeVersion = Invoke-Native $node.Source @('--version') }
    if ($node -and $nodeVersion.Code -eq 0 -and $nodeVersion.Output -match '^v\d+\.\d+\.\d+') {
        Pass "Node.js $($nodeVersion.Output.Trim())（同步所需）"
    } else { Fail '安装 Node.js LTS 并加入 PATH，重新打开终端后重试。https://nodejs.org/' }
}

function Test-ReleaseFiles {
    $files = @(
        'LocalBox.exe', 'LocalBox.exe.config', 'requirements.txt', 'update.ps1', 'update-launcher.vbs',
        'bridge_private.py', 'bridge_accounts.py', 'bridge_account_server.py', 'bridge_frontend.py',
        'play_resolve.py', 'bridge_play.py', 'douyin_session.py', 'douyin_lib.py',
        'douyin_fav_http.py', 'douyin_like_http.py', 'cover_optimize.py', 'sync_history.py',
        'assets\frontend\bridge.html', 'assets\frontend\bridge.css', 'assets\frontend\bridge.js',
        'assets\frontend\accounts.js', 'assets\frontend\comments.css', 'assets\frontend\comments.js',
        'assets\frontend\playback-tools.js', 'assets\frontend\operations-tools.js',
        'douyin_signer\utils\acrawler_runtime\run_ac_node.js',
        'douyin_signer\utils\acrawler_runtime\ac_vm.js'
    )
    $missing = @($files | Where-Object {
        $file = Get-Item -LiteralPath (Join-Path $root $_) -ErrorAction SilentlyContinue
        -not $file -or $file.PSIsContainer -or $file.Length -eq 0
    })
    if ($missing.Count) {
        Fail "发布文件缺失或为空：$($missing -join ', ')。请重新解压完整的同版本发布包。"
    } else { Pass 'LocalBox.exe、配置和配套发布文件齐全' }
}

function Assert-LocalDirectory([string]$path) {
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if ($item -and (-not $item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
        throw "请先处理 $path。安装目录必须是普通文件夹，且不能是链接或联接。"
    }
}

function Set-WebView2Files {
    $entries = [ordered]@{
        'Microsoft.Web.WebView2.Core.dll' = 'lib/net462/Microsoft.Web.WebView2.Core.dll'
        'Microsoft.Web.WebView2.WinForms.dll' = 'lib/net462/Microsoft.Web.WebView2.WinForms.dll'
        'WebView2Loader.dll' = 'runtimes/win-x64/native/WebView2Loader.dll'
    }
    Assert-LocalDirectory (Join-Path $root 'desktop')
    Assert-LocalDirectory $runtime
    $missing = @($entries.Keys | Where-Object {
        $file = Get-Item -LiteralPath (Join-Path $runtime $_) -ErrorAction SilentlyContinue
        -not $file -or $file.PSIsContainer -or $file.Length -eq 0
    })
    if ($missing.Count -eq 0) { Pass '项目 WebView2 DLL 齐全'; return }
    if ($Check) {
        Fail "desktop\runtime 缺少有效文件：$($missing -join ', ')。运行 install.cmd 补齐。"
        return
    }
    # Match desktop/build.ps1. Use the shipped EXE without recompiling it.
    $version = '1.0.3912.50'
    $sha256 = '8DD696301D8E5AD8389F26B636329BBF35754B793974E82168B1F6DDA234EB07'
    $archive = $WebView2Package
    if (-not $archive) {
        $archive = Join-Path $root "desktop\packages\webview2.$version.zip"
        if (-not (Test-Path -LiteralPath $archive -PathType Leaf)) { $archive = $null }
    }
    $download = $null
    try {
        if (-not $archive) {
            Note "正在从 Microsoft NuGet 获取 WebView2 SDK $version。"
            $download = Join-Path ([IO.Path]::GetTempPath()) ("localbox-webview2-" + [guid]::NewGuid() + '.nupkg')
            $archive = $download
            $tls = [Net.ServicePointManager]::SecurityProtocol
            try {
                [Net.ServicePointManager]::SecurityProtocol = $tls -bor [Net.SecurityProtocolType]::Tls12
                Invoke-WebRequest -UseBasicParsing -TimeoutSec 60 -Uri "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg" -OutFile $archive
            } finally { [Net.ServicePointManager]::SecurityProtocol = $tls }
        }
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $sha256) {
            throw "WebView2 SDK 校验失败：$archive"
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $archive).ProviderPath)
        try {
            [IO.Directory]::CreateDirectory($runtime) | Out-Null
            foreach ($name in $missing) {
                $entry = $zip.GetEntry($entries[$name])
                $target = Join-Path $runtime $name
                $staging = Join-Path $runtime ([guid]::NewGuid().ToString() + '.tmp')
                try {
                    [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $staging)
                    if ([IO.File]::Exists($target)) {
                        [IO.File]::Replace($staging, $target, ($staging + '.bak'))
                    } else { [IO.File]::Move($staging, $target) }
                } finally {
                    [IO.File]::Delete($staging)
                    [IO.File]::Delete($staging + '.bak')
                }
            }
        } finally { $zip.Dispose() }
        Pass '项目 WebView2 DLL 已补齐'
    } catch {
        Fail "无法补齐 WebView2 DLL。请检查目录权限与 NuGet 网络，或用 -WebView2Package 指定官方 $version 包后重试。`n$_"
    } finally {
        if ($download) { [IO.File]::Delete($download) }
    }
}

$pythonProbe = "import sys, struct; print(sys.version.split()[0]); sys.exit(0 if sys.version_info[:2] >= (3, 12) and sys.version_info.major == 3 and struct.calcsize('P') == 8 else 1)"

function Find-Python {
    $candidates = foreach ($base in @($env:LOCALAPPDATA, $env:ProgramFiles, $env:ProgramW6432) | Where-Object { $_ } | Select-Object -Unique) {
        foreach ($folder in @((Join-Path $base 'Programs\Python'), $base)) {
            Get-ChildItem -LiteralPath $folder -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
                Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'python.exe' }
        }
    }
    $candidates = @($candidates) + @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        ForEach-Object Source)
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($launcher -and $launcher.Source -notmatch '[\\/]WindowsApps[\\/]') {
        $listed = Invoke-Native $launcher.Source @('-0p')
        if ($listed.Code -eq 0) {
            $candidates = @($listed.Output -split '\r?\n' | ForEach-Object {
                if ($_ -match '^\s*-\S+\s+(?:\*\s+)?([A-Za-z]:\\.*\\python\.exe)\s*$') { $Matches[1] }
            }) + $candidates
        }
    }
    foreach ($candidate in $candidates | Where-Object { $_ -and $_ -notmatch '[\\/]WindowsApps[\\/]' } | Select-Object -Unique) {
        if ($candidate -ieq $python -or -not (Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        $probe = Invoke-Native $candidate @('-I', '-S', '-B', '-c', $pythonProbe)
        if ($probe.Code -eq 0 -and $probe.Output -match '^3\.\d+\.\d+') { return $candidate }
    }
}

$dependencyProbe = @'
import importlib
import importlib.metadata as md
from pathlib import Path
import sys

venv = Path(sys.executable).parent.parent
sys.path.append(str(venv / "Lib" / "site-packages"))
from pip._vendor.packaging.requirements import Requirement

for line in Path(sys.argv[1]).read_text(encoding="utf-8-sig").splitlines():
    requirement = line.partition("#")[0].strip()
    if requirement:
        spec = Requirement(requirement)
        version = md.version(spec.name)
        if version not in spec.specifier:
            raise RuntimeError(f"{spec.name} {version} does not satisfy {spec.specifier}")
for module in ("curl_cffi", "playwright.sync_api", "ecdsa", "cryptography.hazmat.primitives.ciphers.aead", "sqlite3"):
    importlib.import_module(module)
print("LOCALBOX_DEPS_OK")
'@

function Test-Dependencies {
    # Windows PowerShell 5.1 can strip literal double quotes from native arguments.
    $encoded = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($dependencyProbe))
    Invoke-Native $python @('-I', '-S', '-B', '-c', "exec(__import__('base64').b64decode('$encoded'))", $requirements)
}

function Set-PythonEnvironment {
    Assert-LocalDirectory $venv
    Assert-LocalDirectory (Join-Path $venv 'Scripts')
    Assert-LocalDirectory (Join-Path $venv 'Lib')
    Assert-LocalDirectory (Join-Path $venv 'Lib\site-packages')
    $pythonw = Join-Path $venv 'Scripts\pythonw.exe'
    $config = Join-Path $venv 'pyvenv.cfg'
    if (-not (Test-Path -LiteralPath $venv)) {
        $basePython = Find-Python
        if (-not $basePython) {
            Fail '未找到 64 位 Python 3.12 或更高的 Python 3。请安装 Python 3.14 x64 并加入 PATH。https://www.python.org/downloads/windows/'
            return
        }
        if ($Check -or $SkipVenv) { Fail '项目 venv 尚未创建。请运行 install.cmd。'; return }
        Note "正在用 $basePython 创建项目 venv。"
        $created = Invoke-Native $basePython @('-I', '-B', '-m', 'venv', $venv)
        if ($created.Code -ne 0) {
            Fail "创建 venv 失败。请检查目录写权限，将本次留下的 venv 改名后重跑。`n$($created.Output)"
            return
        }
    }
    if ((Test-Path -LiteralPath $config -PathType Leaf) -and (Test-Path -LiteralPath $python -PathType Leaf)) {
        $version = Invoke-Native $python @('-I', '-S', '-B', '-c', $pythonProbe)
    } else { $version = $null }
    if (-not $version -or $version.Code -ne 0 -or $version.Output -notmatch '^3\.\d+\.\d+' -or
        -not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
        Fail '已有 venv 无法运行或缺少 pythonw.exe。请关闭 Local Box，将 venv 改名为 venv.old，再运行 install.cmd。'
        if ($version -and $version.Output) { Write-Host $version.Output }
        return
    }
    Pass "项目 Python $($version.Output.Trim())"
    $deps = Test-Dependencies
    if (($deps.Code -ne 0 -or $deps.Output -notmatch '(?m)^LOCALBOX_DEPS_OK\s*$') -and -not ($Check -or $SkipVenv)) {
        Note '正在按 requirements.txt 安装项目依赖。'
        $pipConfig = $env:PIP_CONFIG_FILE
        try {
            $env:PIP_CONFIG_FILE = 'NUL'
            $pip = Invoke-Native $python @('-I', '-B', '-m', 'pip', '--isolated', '--require-virtualenv',
                '--disable-pip-version-check', '--no-cache-dir', '--no-input', 'install',
                '--retries', '2', '--timeout', '15', '-r', $requirements)
        } finally { $env:PIP_CONFIG_FILE = $pipConfig }
        if ($pip.Code -ne 0) {
            Fail "pip 安装失败（退出码 $($pip.Code)）。请检查 PyPI 网络和目录写权限；若提示没有 pip，请保留并改名旧 venv 后重跑。`n$($pip.Output)"
            return
        }
        $deps = Test-Dependencies
    }
    if ($deps.Code -eq 0 -and $deps.Output -match '(?m)^LOCALBOX_DEPS_OK\s*$') {
        Pass 'requirements.txt 版本与关键依赖导入通过'
    } else { Fail "项目依赖检查失败。请运行 install.cmd；若安装后仍失败，请改名旧 venv 后重跑。`n$($deps.Output)" }
}

function Show-ExternalEntrypoints {
    $protocol = 'Software\Classes\tiktokbridge'
    $command = Registry-Value CurrentUser Default "$protocol\shell\open\command" ''
    $marker = Registry-Value CurrentUser Default $protocol 'URL Protocol'
    $launcher = Join-Path $root 'update-launcher.vbs'
    if ($command -ne ('wscript.exe "{0}" "%1"' -f $launcher) -or $null -eq $marker) {
        Note '当前用户的 tiktokbridge: 协议未注册或指向其他位置。桌面版可直接使用，浏览器版迁移见 docs\windows-deployment.md。'
    }
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $desktop) { return }
    $exe = Join-Path $root 'LocalBox.exe'
    foreach ($name in 'Local Box.lnk', 'LocalBox.lnk', 'Bridge.lnk') {
        $path = Join-Path $desktop $name
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        try {
            $shell = New-Object -ComObject WScript.Shell
            $link = $shell.CreateShortcut($path)
            if ($link.TargetPath -ine $exe -or $link.WorkingDirectory -ine $root) {
                Note "桌面快捷方式 $name 使用其他目标或工作目录。请从当前目录的 LocalBox.exe 重新创建。"
            }
        } catch { Note "无法读取桌面快捷方式 $name。可直接打开当前目录的 LocalBox.exe。" }
    }
}

Write-Host "Local Box Windows 安装目录：$root"
if ($Check) { Write-Host '只读检查模式' }
$mutex = $null
$locked = $false
try {
    if (-not $Check) {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $id = [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($root.ToUpperInvariant()))) }
        finally { $sha.Dispose() }
        $mutex = New-Object Threading.Mutex($false, "Local\LocalBoxInstall-$id")
        try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
        if (-not $locked) { throw '此目录已有安装在运行。请等它完成后再试。' }
    }
    Test-System
    Test-ReleaseFiles
    if ($Check -or -not $failed) { Set-WebView2Files }
    if ($Check -or -not $failed) { Set-PythonEnvironment }
    Show-ExternalEntrypoints
} catch {
    Fail "无法完成。请检查发布文件及目录权限，或参考 docs\windows-deployment.md。`n$_"
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
if ($failed) { exit 1 }
Pass "部署检查通过。可打开 $(Join-Path $root 'LocalBox.exe')。"
exit 0
