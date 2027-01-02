@echo off
title Wrapline MCP for Maya - setup
set "WLPS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%WLPS%" set "WLPS=powershell"
if not exist "%~dp0app\Setup.ps1" (
  echo.
  echo The "app" folder next to this file is missing.
  echo Close this window, right-click the downloaded zip, choose Extract All, and run this file from the new folder.
  echo.
  pause
  exit /b 1
)
rem All that follows is one block: Windows reads it at once, so it still works when this file has been tidied away.
(
  "%WLPS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\Setup.ps1"
  if errorlevel 1 (
    echo.
    pause
  ) else (
    echo.
    echo This window closes by itself in 5 seconds.
    ping -n 6 127.0.0.1 >nul
  )
  cd /d "%TEMP%"
  (goto) 2>nul & if exist "%TEMP%\Wrapline_cleanup.cmd" call "%TEMP%\Wrapline_cleanup.cmd"
)
