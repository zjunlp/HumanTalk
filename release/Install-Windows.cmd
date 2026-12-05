@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0bootstrap-windows.ps1" %*
set "HUMANTALK_EXIT=%ERRORLEVEL%"
pause
exit /b %HUMANTALK_EXIT%
