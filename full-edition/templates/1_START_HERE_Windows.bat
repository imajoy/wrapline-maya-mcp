@echo off
title Wrapline MCP for Maya - setup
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
"%WLPS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\Setup.ps1"
echo.
if errorlevel 1 goto wl_hold
echo This window closes by itself in 5 seconds.
ping -n 6 127.0.0.1 >nul
goto wl_end
:wl_hold
pause
:wl_end
if exist "%TEMP%\Wrapline_cleanup.cmd" goto wl_clean
exit /b 0
:wl_clean
cd /d "%TEMP%"
echo Removing the download folder and the zip...
(goto) 2>nul & call "%TEMP%\Wrapline_cleanup.cmd"
