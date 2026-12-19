@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "LOCALBOX_INSTALL_EXIT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %LOCALBOX_INSTALL_EXIT%
