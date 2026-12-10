@echo off
title Wrapline MCP for Maya - remove
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\Setup.ps1" -Remove
echo.
pause
