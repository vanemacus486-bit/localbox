# 换账号 / 重登：关掉独占 douyin_profile 的 Edge，并把旧 profile 归档到 .removed/
# 用法: powershell -NoProfile -ExecutionPolicy Bypass -File douyin_switch_account.ps1
# 归档而不是删除 —— 万一旧账号的会话还想留着，去 .removed\ 里捞。
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$root    = $PSScriptRoot
$profile = Join-Path $root 'douyin_profile'

# 只杀 user-data-dir 指向 douyin_profile 的那个 Edge，不动用户自己开的 Edge 窗口
$procs = Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" |
         Where-Object { $_.CommandLine -like '*douyin_profile*' }
if ($procs) {
    foreach ($p in $procs) {
        Write-Host "[kill] Edge PID $($p.ProcessId)"
        Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 3
} else {
    Write-Host "[ok] 没有 Edge 占用 douyin_profile"
}

if (Test-Path -LiteralPath $profile) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $dest  = Join-Path $root ".removed\douyin_profile_$stamp"
    New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
    Move-Item -LiteralPath $profile -Destination $dest
    Write-Host "[ok] 旧 profile 归档到 $dest"
} else {
    Write-Host "[ok] 没有旧 profile，可直接登录"
}
Write-Host "[next] venv\Scripts\python.exe douyin_session.py login"
