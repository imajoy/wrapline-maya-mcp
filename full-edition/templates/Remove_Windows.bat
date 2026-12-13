@echo off
title Wrapline MCP for Maya - remove
set "WLPS=powershell"
where powershell >nul 2>&1 || set "WLPS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%~dp0app\Setup.ps1" (
  echo.
  echo The "app" folder next to this file is missing.
  echo Close this window, right-click the downloaded zip, choose Extract All, and run this file from the new folder.
  echo.
  pause
  exit /b 1
)
"%WLPS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\Setup.ps1" -Remove
echo.
pause
