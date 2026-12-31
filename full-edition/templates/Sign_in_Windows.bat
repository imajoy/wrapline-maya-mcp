@echo off
title Wrapline MCP - sign in
rem Optional, for invited people who work without Maya. In Maya: Wrapline MCP ^> About ^> Sign in.
set "NODE=%LOCALAPPDATA%\Wrapline\MayaMCP\node\node.exe"
if not exist "%NODE%" (
  echo Please run 1_START_HERE_Windows.bat first.
  pause
  exit /b 1
)
echo A small Wrapline window opens. Type your mail ID there.
"%NODE%" "%~dp0app\sign_in.js"
