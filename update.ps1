param([switch]$Dry, [switch]$Open, [switch]$Full)
# Bridge 更新：重爬抖音收藏 + 喜欢（默认增量）-> 整理快照 -> 补封面 + 重建网页。
#
# -Full（页面上的「全量重扫」按钮走这条）：收藏侧改成 `--full --prune`
#   —— 翻到 has_more=0，并按账号当前状态重建本地库，**已取消收藏的会移出**（写库前自动备份
#   favorites.json；没翻完或条数异常少时自动改回“只增不减”，不删任何东西）。
#   喜欢侧仍然增量（万级全量要几小时且必然撞限流，没接到按钮里）。
#
# 三条硬约定（都是用户要求）：
#   1) **不留控制台窗口** —— 从网页点「更新库」或双击 更新收藏.cmd 时，都由
#      update-launcher.vbs 用 WScript.Shell.Run(..., 0) 起这个脚本（隐藏窗口）。
#   2) **不再弹浏览器** —— 页面自己会刷新：重建时 douyin_lib.py 会更新 douyin_data\stamp.png
#      （尺寸里藏着重建时刻），开着的 Bridge.html 每 20 秒对一次暗号，变了就 location.reload()。
#      所以你在哪个浏览器看都行，Zen / Edge / 手机上都一样；要主动打开就加 -Open。
#   3) **失败不能静默** —— 隐藏运行看不 Console，出错就弹消息框 + 全量日志写 douyin_data\update.log。
#
# 为什么逻辑在 .ps1 而不是 .cmd：.cmd 在 zh-CN 控制台是 GBK 代码页，而 python 子进程默认输出
# UTF-8，两边一撞中文全成乱码（实测的 "鍒濆..."）。所以 .cmd 只是纯 ASCII 的一行启动器。
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
Set-Location -LiteralPath $PSScriptRoot

$py   = Join-Path $PSScriptRoot 'venv\Scripts\python.exe'
$log  = Join-Path $PSScriptRoot 'douyin_data\update.log'
$html = Join-Path $PSScriptRoot 'douyin_data\Bridge.html'

function Log([string]$m) {
  $line = '[{0}] {1}' -f (Get-Date -Format 'MM-dd HH:mm:ss'), $m
  try { Add-Content -LiteralPath $log -Value $line -Encoding utf8 } catch {}
  Write-Host $line
}

function Failbox([string]$msg) {
  # 隐藏运行下唯一的"出声"方式
  try {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($msg, 'Bridge 更新') | Out-Null
  } catch {}
}

function Set-Prog([int]$Stage, [int]$Value = 0) {
  # 页面顶栏那根进度条读的就是这张图（脚本写、页面只读 —— 页面自己仍然一个文件都不写）。
  # 只在阶段切换时调用；抓取中的连续进度由 python 侧写，别在这里做高频调用。
  try { & $py (Join-Path $PSScriptRoot 'bridge_progress.py') 'set' $Stage $Value | Out-Null } catch {}
}

if (-not (Test-Path -LiteralPath $py)) {
  Failbox "找不到 $py"
  exit 1
}

# All real updates use the account-scoped worker and the same OS task lock as QR login.
if (-not $Dry) {
  $workerArgs = @((Join-Path $PSScriptRoot 'bridge_accounts.py'), 'update')
  if ($Full) { $workerArgs += '--full' }
  $previousPreference = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  & $py @workerArgs
  $workerCode = $LASTEXITCODE
  $ErrorActionPreference = $previousPreference
  if ($workerCode -ne 0) { Failbox '同步未完成。请打开 Bridge 设置中的账号与登录，查看进度并重新验证或重试。' }
  exit $workerCode
}

# 防连点：已经有一次在跑就直接退出（不动手、也不报错）。
# 只认「不是本进程祖先」的进程 —— 从 bash / 终端 / 计划任务里跑时，父进程的命令行
# 里也带着 update.ps1，按旧写法会把自己当成"另一次更新"直接退出（2026-10-09 踩到）。
$mine = New-Object System.Collections.Generic.HashSet[int]
[void]$mine.Add($PID)
$walk = $PID
for ($i = 0; $i -lt 8; $i++) {
  $info = Get-CimInstance Win32_Process -Filter "ProcessId = $walk" -ErrorAction SilentlyContinue
  if (-not $info -or -not $info.ParentProcessId) { break }
  $walk = [int]$info.ParentProcessId
  [void]$mine.Add($walk)
}
$others = @(Get-CimInstance Win32_Process | Where-Object {
  $_.CommandLine -match 'update\.ps1' -and -not $mine.Contains([int]$_.ProcessId)
})
if ($others.Count -gt 0) {
  Log '已有一次更新在跑，这次直接退出（没有第二次抓取）'
  exit 0
}

# 日志别无限长：超 300KB 就只留最后 400 行
try {
  if ((Get-Item -LiteralPath $log -ErrorAction SilentlyContinue).Length -gt 300KB) {
    $keep = Get-Content -LiteralPath $log -Tail 400
    Set-Content -LiteralPath $log -Value $keep -Encoding utf8
  }
} catch {}

# 老版本的日志是“两套编码拼起来的”：Tee-Object 默认写 UTF-16，Add-Content 写 UTF-8，
# 混在一个文件里读出来全是 NUL 和乱码（2026-10-25 那个消息框就是这副样子）。
# 有 NUL 就说明是旧的混编码日志：只保 UTF-8 能读的行，重写成纯 UTF-8。
try {
  if (Test-Path -LiteralPath $log) {
    $bytes = [System.IO.File]::ReadAllBytes($log)
    if ([Array]::IndexOf($bytes, [byte]0) -ge 0) {
      $txt = [System.Text.Encoding]::UTF8.GetString($bytes)
      $keep = @($txt -split "`r?`n" | Where-Object { $_ -notmatch "`0" -and $_.Trim() })
      Set-Content -LiteralPath $log -Value $keep -Encoding utf8
    }
  }
} catch {}

# 本阶段 python 的输出尾巴（成功/失败都要能用；失败时进消息框）
$script:pyTail = New-Object System.Collections.Generic.List[string]

function Invoke-Py([string]$title, [string[]]$argv) {
  Log $title
  $script:pyTail.Clear()
  # $ErrorActionPreference='Stop' + `2>&1` 会在 python 写 stderr 的**第一行**就把管道打断：
  # 2026-10-25 那天日志里只剩 "Traceback (most recent call last):" 一行，后面全丢
  # （隐藏窗口下 stderr 直接蒸发了）。所以这里临时用 Continue，让 stderr 当普通文本流过。
  $old = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $code = 0
  try {
    # 不用 Tee-Object：它写 UTF-16，跟 Add-Content 的 UTF-8 混在一个文件里就是乱码。
    # 统一走 Add-Content -Encoding utf8，日志从此只有一个编码。
    & $py @argv *>&1 | ForEach-Object {
      $line = [string]$_
      Add-Content -LiteralPath $log -Value $line -Encoding utf8
      $script:pyTail.Add($line)
      if ($script:pyTail.Count -gt 60) { $script:pyTail.RemoveAt(0) }
      Write-Host $line
    }
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $old
  }
  if ($code -ne 0) {
    # 真正的 Python 输出（含 Traceback）已经在上面逐行进日志了；这里只报退出码，
    # 消息框由 catch 统一末尾贴 pyTail，避免同一段贴两遍。
    throw ("python {0} 失败（退出码 {1}）" -f $argv[0], $code)
  }
}

try {
  Log '=== Bridge 更新开始 ==='
  Set-Prog 1 0

  # 先看一眼本机代理：Clash 重启的空档里 7890 是死端口，浏览器和 curl 会一起报
  # ERR_PROXY_CONNECTION_FAILED / curl (7)。net_gate 会在这种时候让抖音直连，
  # 这行只是把判断结果写进日志，出事时一眼能看出来。
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $netinfo = ((& $py 'net_gate.py' 2>&1 | Out-String).Trim())
  $ErrorActionPreference = $old
  if ($netinfo) { Log "[net] $netinfo" }

  Log '[0] 检查抖音登录会话 ...'
  $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $probe = ((& $py 'douyin_session.py' 'verify' 2>&1 | Out-String).Trim())
  $ErrorActionPreference = $old
  Log $probe
  if ($probe -match 'NOT_LOGGED_IN') {
    throw "抖音会话已失效。先扫码登录一次：`n    $py douyin_session.py login"
  }

  if ($Dry) {
    Set-Prog 0 0
    Log '[-Dry] 只验证到这里，没有碰抖音，也没有重建网页。'
    exit 0
  }

  if ($Full) {
    Invoke-Py '[1/3] 收藏（全量重扫 --full --prune：翻到 has_more=0，按账号当前状态重建，取消收藏的移出本地库；写库前自动备份 favorites.json）' `
              @('douyin_fav_http.py', '--full', '--prune')
  } else {
    Invoke-Py '[1/3] 收藏（纯 HTTP 增量：不弹浏览器；cookie 失效时才会开一次浏览器刷 cookie，约 30 秒）' `
              @('douyin_fav_http.py')
  }
  Invoke-Py '[2/3] 喜欢（纯 HTTP 增量：签名器在 douyin_signer/，不滚浏览器；追上本地库就停）' `
            @('douyin_like_http.py')
  # 备份路径：签名器失效（上游改了算法 / cookie 拿不到）时改回滚动版 ——
  # 慢很多（首次十几分钟起）且会触发风控，只在 douyin_like_http.py 明确报签名错误时用：
  #   Invoke-Py '[2/3] 爬取喜欢（滚动备份路径）' @('douyin_like.py')
  Set-Prog 4 0
  Invoke-Py '[3/3] 补封面 + 重建网页' @('douyin_lib.py')

  Log '=== 完成。开着的 Bridge 页面最多 20 秒后自己刷新（不用手点） ==='
  Set-Prog 0 0
  if ($Open -and (Test-Path -LiteralPath $html)) {
    Start-Process -FilePath $html          # 走系统默认浏览器（Zen），不是写死的 Edge
  }
  exit 0
}
catch {
  $msg = $_.Exception.Message
  Log "[X] 出错了：$msg"
  Set-Prog 5 0        # 顶栏变成"更新出错（看 update.log）"
  # 失败要能自己说明原因：优先用本阶段 python 的真实输出（含完整 Traceback），
  # 拿不到才回退到日志尾巴。
  if ($script:pyTail -and $script:pyTail.Count -gt 0) {
    $tail = ($script:pyTail | Select-Object -Last 18) -join "`r`n"
  } else {
    $tail = ''
    try { $tail = (Get-Content -LiteralPath $log -Tail 12) -join "`r`n" } catch {}
  }
  Failbox ("Bridge 更新失败：`n" + $msg + "`n`n最近几行日志（完整见 douyin_data\update.log）：`n" + $tail)
  Set-Prog 0 0        # 消息框关掉之后进度条收工
  exit 1
}
