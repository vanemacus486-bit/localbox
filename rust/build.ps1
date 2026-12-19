# Build the side-by-side host and the shared local engine. Leave LocalBox.exe intact.
[CmdletBinding()]
param([switch]$Offline)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$env:CARGO_TARGET_DIR = $null
$mingw = Join-Path $env:USERPROFILE 'winlibs\mingw64\bin'
if (Test-Path "$mingw\gcc.exe") {
    $env:Path = "$mingw;$env:Path"
    $env:CC_x86_64_pc_windows_gnu = "$mingw\gcc.exe"
    $env:AR_x86_64_pc_windows_gnu = "$mingw\ar.exe"
}
$flags = @('--locked','--release')
if ($Offline) { $flags += '--offline' }
Push-Location $PSScriptRoot
try {
    foreach ($manifest in @('Cargo.toml','desktop\Cargo.toml')) {
        & cargo build @flags --workspace --manifest-path $manifest
        if ($LASTEXITCODE -ne 0) { throw "Build failed for $manifest" }
    }
    $bin = Join-Path $PSScriptRoot 'bin'
    New-Item -ItemType Directory -Path $bin -Force | Out-Null
    $files = @('target\release\lb-build.exe','target\release\lb_data.dll',
               'desktop\target\release\LocalBoxRust.exe',"$root\desktop\runtime\WebView2Loader.dll")
    foreach ($source in $files) {
        if (!(Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing $source" }
    }
    foreach ($source in $files) {
        $dest = Join-Path $bin (Split-Path -Leaf $source)
        $expected = (Get-FileHash -LiteralPath $source).Hash
        if ((Test-Path -LiteralPath $dest) -and (Get-FileHash -LiteralPath $dest).Hash -eq $expected) {continue}
        $tmp = $dest + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
        try {
            Copy-Item -LiteralPath $source -Destination $tmp
            if ((Get-FileHash -LiteralPath $tmp).Hash -ne $expected) {throw "Copy failed for $source"}
            [System.IO.File]::Move($tmp,$dest,$true)
        } finally {
            if (Test-Path -LiteralPath $tmp) {Remove-Item -LiteralPath $tmp}
        }
    }
    Get-ChildItem -LiteralPath $bin | Select-Object Name, Length
} finally { Pop-Location }
