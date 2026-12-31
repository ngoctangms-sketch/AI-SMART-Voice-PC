@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-AI-PC.ps1" -Desktop
if errorlevel 1 pause
