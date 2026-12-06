@echo off
rem Bridge updater -- thin ASCII launcher only (double-click path).
rem Real logic: update.ps1.  Hidden window: update-launcher.vbs.
rem Pass -Dry to only verify the session without crawling.
rem (Encoding trap already hit in this project: a .cmd under a zh-CN console is GBK while
rem  python prints UTF-8 -- mixing them garbles Chinese. So: ASCII only here.)
wscript.exe "%~dp0update-launcher.vbs" %*
