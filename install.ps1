# Bridge 一键安装 / 修复（换电脑后跑这个）
#
# 解决的是「文件都在，但跑不起来」的那几件事 —— 这些状态都存在文件之外：
#   1. Python 环境与依赖   （venv/ 被 .gitignore 排除，不在备份里）
#   2. tiktokbridge: 协议  （只存在注册表里，不在备份里）
#   3. 抖音登录态          （.browser-profile/ 被排除，需要重新扫码）
#
# 用法（PowerShell，不需要管理员）：
#   .\install.ps1              # 完整安装/修复
#   .\install.ps1 -Check       # 只检查现状，不改任何东西
#   .\install.ps1 -SkipVenv    # 跳过 venv 重建（依赖已就绪时）
#
# 幂等：重复跑不会破坏已有数据。venv 只在缺失时才创建。
# 不会碰 douyin_data/（你的收藏/喜欢库）和 .browser-profile/（登录态）。

[CmdletBinding()]
param(
    [switch]$Check,
    [switch]$SkipVenv
)

$ErrorActionPreference = 'Stop'
$B = $PSScriptRoot
$ok = 0; $warn = 0; $fail = 0

function Head($t) { Write-Host ""; Write-Host "== $t ==" -ForegroundColor Cyan }
function Good($t) { Write-Host "  [OK]   $t" -ForegroundColor Green;  $script:ok++ }
function Warn($t) { Write-Host "  [警告] $t" -ForegroundColor Yellow; $script:warn++ }
function Bad($t)  { Write-Host "  [失败] $t" -ForegroundColor Red;    $script:fail++ }
function Info($t) { Write-Host "         $t" -ForegroundColor DarkGray }

# 安全地跑外部命令并拿到「合并后的文本输出」。
# 为什么需要：`cmd 2>&1` 会把 stderr 变成 ErrorRecord，在 $ErrorActionPreference='Stop' 下
# 直接抛异常把整个脚本打断 —— 而 pip 的 warning、python 的 traceback 全走 stderr。
# 这里临时放宽策略，并且明确只取文本，不产生可抛出的错误对象。
function Run-Text {
    param([string]$Exe, [string[]]$ArgList, [string]$WorkDir)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $pushed = $false
    try {
        if ($WorkDir) { Push-Location -LiteralPath $WorkDir; $pushed = $true }
        $out = & $Exe @ArgList 2>&1 | ForEach-Object { "$_" }
        return @{ Code = $LASTEXITCODE; Out = ($out -join "`n") }
    } catch {
        return @{ Code = 1; Out = "$_" }
    } finally {
        if ($pushed) { Pop-Location }
        $ErrorActionPreference = $prev
    }
}

Write-Host "Bridge 安装检查 —— $B"
if ($Check) { Write-Host "(检查模式：不会做任何修改)" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 1. Python
Head "1/6 Python 解释器"

$pyExe = Join-Path $B 'venv\Scripts\python.exe'
$pyForVenv = $null

if (Test-Path $pyExe) {
    $v = & $pyExe --version 2>&1
    Good "已有 venv：$v"
    Info $pyExe
} else {
    Warn "venv 不存在（换电脑后正常，它不在 git 备份里）"
    # 找系统 Python。注意：WindowsApps\python.exe 是 0 字节的商店占位符，必须排除
    $cands = @(
        "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
        "$env:ProgramFiles\Python314\python.exe",
        "$env:ProgramFiles\Python312\python.exe"
    )
    foreach ($c in $cands) {
        if ((Test-Path $c) -and ((Get-Item $c).Length -gt 100000)) { $pyForVenv = $c; break }
    }
    if (-not $pyForVenv) {
        # 再扫一遍 per-user 安装目录
        $found = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Directory -ErrorAction SilentlyContinue |
                 Where-Object { $_.Name -match '^Python3\d\d$' } |
                 Sort-Object Name -Descending |
                 ForEach-Object { Join-Path $_.FullName 'python.exe' } |
                 Where-Object { (Test-Path $_) -and ((Get-Item $_).Length -gt 100000) } |
                 Select-Object -First 1
        if ($found) { $pyForVenv = $found }
    }
    if ($pyForVenv) {
        Good "找到系统 Python：$(& $pyForVenv --version 2>&1)"
        Info $pyForVenv
    } else {
        Bad "没找到可用的 Python 3"
        Info "装一个 3.12+（pytyhon.org），安装时勾选 Add to PATH，然后重跑本脚本"
        Info "注意：WindowsApps\python.exe 是商店占位符，那个不算"
    }
}

# ---------------------------------------------------------------- 2. venv
Head "2/6 虚拟环境"

if (Test-Path $pyExe) {
    Info "已存在，跳过创建"
} elseif ($pyForVenv -and -not $SkipVenv) {
    if ($Check) {
        Warn "（检查模式）将用 $pyForVenv 创建 venv"
    } else {
        Write-Host "  创建 venv ..." -NoNewline
        & $pyForVenv -m venv (Join-Path $B 'venv') 2>&1 | Out-Null
        if (Test-Path $pyExe) { Good "venv 创建完成（$(& $pyExe --version 2>&1)）" }
        else { Bad "venv 创建失败" }
    }
} else {
    Bad "没有解释器，无法创建 venv"
}

# ---------------------------------------------------------------- 3. 依赖
Head "3/6 Python 依赖"

if (-not (Test-Path $pyExe)) {
    Bad "venv 不可用，跳过依赖检查"
} else {
    $probeScript = @'
import importlib.util
for m in ("curl_cffi", "playwright", "ecdsa", "cryptography"):
    try:
        found = importlib.util.find_spec(m) is not None
    except Exception:
        found = False
    print(m, "1" if found else "0")
'@
    $pr = Run-Text $pyExe @('-B', '-c', $probeScript)
    $probe = $pr.Out -split "`n"
    $missing = @()
    foreach ($line in $probe) {
        $p = "$line".Trim() -split '\s+'
        if ($p.Count -ge 2 -and $p[1] -eq '0') { $missing += $p[0] }
    }
    if ($missing.Count -eq 0) {
        Good "四个直接依赖都在"
    } elseif ($Check) {
        Warn "（检查模式）缺少：$($missing -join ', ')"
    } else {
        Warn "缺少：$($missing -join ', ')，正在安装 ..."
        $req = Join-Path $B 'requirements.txt'
        if (Test-Path $req) {
            & $pyExe -m pip install -r $req 2>&1 | Select-Object -Last 3 | ForEach-Object { Info $_ }
        } else {
            & $pyExe -m pip install playwright curl_cffi ecdsa cryptography 2>&1 | Select-Object -Last 3 | ForEach-Object { Info $_ }
        }
        $rc2 = Run-Text $pyExe @('-B', '-c', $probeScript)
        $still = @(($rc2.Out -split "`n") | Where-Object { "$_".Trim() -match '\s0$' })
        if ($still.Count -eq 0) { Good "依赖安装完成" } else { Bad "仍有缺失：$($still -join '; ')" }
    }
    Info "playwright 用系统 Edge（channel=msedge），不需要 playwright install"
}

# ---------------------------------------------------------------- 3b. 本地模块
Head "4/6 本地模块（不在 pip 里，随仓库走）"

# 这几个是项目自己的模块，换机器时靠 git 带过来；缺了就说明 clone 不完整，
# 或者用的是旧备份（douyin_session.py 曾经整份漏掉过，26 个脚本全靠它）。
$mods = @(
    @{ Name = 'douyin_session.py'; Desc = '抖音浏览器会话（26 个脚本依赖）'; Critical = $true },
    @{ Name = 'play_log.py';       Desc = '播放质量打点 + 汇总';           Critical = $false },
    @{ Name = 'play_resolve.py';   Desc = '直链解析服务（127.0.0.1:9021）'; Critical = $true },
    @{ Name = 'bridge_play.py';    Desc = '单条直链解析';                   Critical = $true },
    @{ Name = 'bridge_exclude.py'; Desc = '分类「移出」账本';               Critical = $false },
    @{ Name = 'bridge_categories.py'; Desc = '分类规则 categories.json 读写 + 重建'; Critical = $false },
    @{ Name = 'douyin_lib.py';     Desc = '生成 Bridge.html';               Critical = $true }
)
foreach ($m in $mods) {
    $p = Join-Path $B $m.Name
    if (-not (Test-Path $p)) {
        if ($m.Critical) { Bad "$($m.Name) 缺失 —— $($m.Desc)" }
        else { Warn "$($m.Name) 缺失 —— $($m.Desc)（只影响日志，不影响播放）" }
        continue
    }
    if (-not (Test-Path $pyExe)) {
        Good "$($m.Name) 在（未验证能否 import）"
        continue
    }
    # 真的 import 一次：光看文件在没用，缺依赖/语法错要在这里暴露。
    # 必须把工作目录切到 Bridge —— `import xxx` 只找 sys.path，不找「脚本所在目录」；
    # 从别处（比如 Documents）调用本脚本时，不切目录会全部误报 import 失败。
    $mod = [IO.Path]::GetFileNameWithoutExtension($m.Name)
    $pv2 = Run-Text $pyExe @("-c", "import $mod") -WorkDir $B
    $rc = $pv2.Code
    if ($rc -eq 0) {
        Good "$($m.Name)  $($m.Desc)"
    } else {
        $lastLine = ($pv2.Out -split "`n" | Where-Object { $_.Trim() } | Select-Object -Last 1)
        if ($m.Critical) { Bad "$($m.Name) import 失败（退出码 $rc）：$lastLine" }
        else { Warn "$($m.Name) import 失败（日志功能不可用，不影响播放）：$lastLine" }
    }
}

# ---------------------------------------------------------------- 4. 协议
Head "5/6 tiktokbridge: 协议"

# 这个协议是页面点播放时拉起 play_resolve.py 的唯一入口。
# 换电脑后必然丢失 —— 它只存在注册表里，而注册表不在备份范围内。
# 不注册的后果：点播放 → 静默失败 → 等 10 秒 ping 超时 → 退回官方 iframe
#              （表现：卡很久、要再点一下画面、播放器带抖音 UI）
$vbs = Join-Path $B 'update-launcher.vbs'
$reg = 'HKCU:\Software\Classes\tiktokbridge'
$want = "wscript.exe `"$vbs`" `"%1`""
$cur  = (Get-ItemProperty "$reg\shell\open\command" -ErrorAction SilentlyContinue).'(default)'

if (-not (Test-Path $vbs)) {
    Bad "找不到 update-launcher.vbs，协议无从指向"
} elseif ($cur -eq $want) {
    Good "已注册，指向正确"
    Info $want
} elseif ($Check) {
    Warn "（检查模式）未注册或指向不对，应为：$want"
} else {
    if ($cur) { Warn "指向已过时，将更新"; Info "旧：$cur" } else { Warn "未注册（换电脑后正常）" }
    New-Item -Path $reg -Force | Out-Null
    Set-ItemProperty -Path $reg -Name '(default)' -Value 'URL:TikTok Bridge' -Force
    New-ItemProperty -Path $reg -Name 'URL Protocol' -Value '' -PropertyType String -Force | Out-Null
    New-Item -Path "$reg\shell\open\command" -Force | Out-Null
    Set-ItemProperty -Path "$reg\shell\open\command" -Name '(default)' -Value $want -Force
    if ((Get-ItemProperty "$reg\shell\open\command").'(default)' -eq $want) {
        Good "已注册（仅当前用户，不需要管理员）"
    } else { Bad "写入注册表失败" }
}

# ---------------------------------------------------------------- 5. 登录态
Head "6/6 抖音登录态"

$profile = Join-Path $B '.browser-profile'
if (Test-Path $profile) {
    $mb = [math]::Round(((Get-ChildItem $profile -Recurse -File -ErrorAction SilentlyContinue |
           Measure-Object Length -Sum).Sum / 1MB), 1)
    Good "profile 存在（$mb MB）"
    if ((Test-Path $pyExe) -and -not $Check) {
        Write-Host "  验证会话 ..." -NoNewline
        $pv = Run-Text $pyExe @("$B\douyin_session.py", "verify")
        $probe = $pv.Out
        if ($probe -match 'LOGGED_IN' -and $probe -notmatch 'NOT_LOGGED_IN') {
            Write-Host ""; Good "会话有效"
        } else {
            Write-Host ""; Warn "会话已失效，需要重新扫码："
            Info "venv\Scripts\python.exe douyin_session.py login"
        }
    }
} else {
    Warn "profile 不存在（换电脑后正常，登录态不在备份里）"
    Info "首次使用请打开 Bridge.exe，按引导扫码；无需终端或手改配置。"
}

# ---------------------------------------------------------------- 数据现状
Head "数据现状"

$data = Join-Path $B 'douyin_data'

# 播放日志：有就报一行汇总，没有就说明「还没积累」
$plog = Join-Path $data 'play_log.jsonl'
if (Test-Path $plog) {
    $sz = (Get-Item $plog).Length
    $lines = @(Get-Content $plog -ErrorAction SilentlyContinue).Count
    Good ("播放日志 play_log.jsonl  {0:N0} 条, {1:N0} KB" -f $lines, ($sz / 1KB))
    if ($lines -gt 0 -and (Test-Path $pyExe) -and (Test-Path (Join-Path $B 'play_log.py'))) {
        & $pyExe (Join-Path $B 'play_log.py') 2>&1 |
            Select-Object -Skip 2 |
            Where-Object { $_ -match 'resolve_ms|ready_ms|play_ms|stall_ms|播放方式|档位' } |
            ForEach-Object { Info $_.TrimEnd() }
    }
} else {
    Info "播放日志还没生成（看几条视频后出现，用来分析起播/卡顿）"
}

$html = Join-Path $data 'Bridge.html'
if (Test-Path $html) {
    $f = Get-Item $html
    Good ("Bridge.html  {0:N2} MB  {1}" -f ($f.Length / 1MB), $f.LastWriteTime)
    Info $html
} else {
    Warn "Bridge.html 还没生成，先跑一次更新（更新收藏.cmd），或："
    Info "venv\Scripts\python.exe douyin_lib.py"
}
$cov = Join-Path $data 'covers'
if (Test-Path $cov) {
    Info ("本地封面 {0:N0} 张" -f (Get-ChildItem $cov -File -ErrorAction SilentlyContinue).Count)
}
if (Test-Path $pyExe) {
    & $pyExe -c @"
import json, pathlib
d = pathlib.Path(r'$data')
for name in ('favorites.json','likes.json'):
    p = d / name
    if p.exists():
        n = len(json.loads(p.read_text('utf-8')))
        print('          %-16s %d 条' % (name, n))
    else:
        print('          %-16s (未生成)' % name)
"@ 2>&1 | ForEach-Object { Write-Host $_ -ForegroundColor DarkGray }
}

# ---------------------------------------------------------------- 汇总
Write-Host ""
Write-Host ("=" * 56)
Write-Host ("  通过 $ok    警告 $warn    失败 $fail") -ForegroundColor $(if ($fail) { 'Red' } elseif ($warn) { 'Yellow' } else { 'Green' })
Write-Host ("=" * 56)

if ($fail -eq 0 -and $warn -eq 0) {
    Write-Host ""
    Write-Host "可以用了：" -ForegroundColor Green
    Write-Host "  $html"
} else {
    Write-Host ""
    Write-Host "处理上面标红的项后重跑本脚本。" -ForegroundColor Yellow
    Write-Host "日常更新：双击 更新收藏.cmd（或页面右上角「更新库」）"
}

if ($Check) { Write-Host ""; Write-Host "（这是检查模式，未做修改；去掉 -Check 才会真正修复）" -ForegroundColor Yellow }
