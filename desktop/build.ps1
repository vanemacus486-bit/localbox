# Build the native Windows desktop host without a separate .NET SDK.
[CmdletBinding()]
param([switch]$Shortcut, [switch]$Offline,
    [ValidatePattern('^(Bridge|LocalBox)(?:\.[A-Za-z0-9_-]+)?\.exe$')][string]$OutputName = 'LocalBox.exe')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root $OutputName
$processName = [IO.Path]::GetFileNameWithoutExtension($exe)
$running = @(Get-Process -Name $processName -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) { throw "$processName is running; close it before building. No files were replaced." }
$runtime = Join-Path $PSScriptRoot 'runtime'
$version = '1.0.3912.50'
$sha256 = '8DD696301D8E5AD8389F26B636329BBF35754B793974E82168B1F6DDA234EB07'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) { throw '.NET Framework 4.x compiler is missing.' }
$required = @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','WebView2Loader.dll')
$missing = @($required | Where-Object { -not (Test-Path -LiteralPath (Join-Path $runtime $_)) })
if ($missing.Count -gt 0) {
    if ($Offline) { throw ('Offline build requires existing runtime DLLs: ' + ($missing -join ', ')) }
    $packages = Join-Path $PSScriptRoot 'packages'
    New-Item -ItemType Directory -Force $packages,$runtime | Out-Null
    $archive = Join-Path $packages "webview2.$version.zip"
    if (-not (Test-Path -LiteralPath $archive)) {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg" -OutFile $archive
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $sha256) { throw 'WebView2 package checksum mismatch.' }
    $sdk = Join-Path $packages "webview2.$version"
    Expand-Archive -LiteralPath $archive -DestinationPath $sdk -Force
    Copy-Item -LiteralPath (Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.Core.dll') -Destination $runtime
    Copy-Item -LiteralPath (Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.WinForms.dll') -Destination $runtime
    Copy-Item -LiteralPath (Join-Path $sdk 'runtimes\win-x64\native\WebView2Loader.dll') -Destination $runtime
    Copy-Item -LiteralPath (Join-Path $sdk 'LICENSE.txt') -Destination (Join-Path $PSScriptRoot 'WEBVIEW2-LICENSE.txt')
    Copy-Item -LiteralPath (Join-Path $sdk 'NOTICE.txt') -Destination (Join-Path $PSScriptRoot 'WEBVIEW2-NOTICE.txt')
}
# Recheck immediately before invoking the compiler; never stop an existing app.
if (@(Get-Process -Name $processName -ErrorAction SilentlyContinue).Count -gt 0) {
    throw "$processName started during build preparation; build cancelled."
}
$icon = Join-Path $root 'assets\LocalBox.ico'
$compile = @('/nologo','/target:winexe','/platform:x64','/optimize+',('/out:' + $exe),('/win32icon:' + $icon),
    '/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll',
    '/reference:System.Net.Http.dll','/reference:System.Web.Extensions.dll',
    ('/reference:' + (Join-Path $runtime 'Microsoft.Web.WebView2.Core.dll')),
    ('/reference:' + (Join-Path $runtime 'Microsoft.Web.WebView2.WinForms.dll')),
    ('/win32manifest:' + (Join-Path $PSScriptRoot 'app.manifest')),
    (Join-Path $PSScriptRoot 'BridgeApp.cs'))
& $csc @compile
if ($LASTEXITCODE -ne 0) { throw "Local Box desktop build failed ($LASTEXITCODE)." }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Bridge.exe.config') -Destination ($exe + '.config')
if ($Shortcut) {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Local Box.lnk'))
    $link.TargetPath = $exe
    $link.WorkingDirectory = $root
    $link.IconLocation = $icon
    $link.Description = 'Local Box local library'
    $link.Save()
}
Write-Host "Built: $exe"
