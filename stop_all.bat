@echo off
title EGX Intelligence - Stopping All Services
cd /d "%~dp0"
echo.
echo ==========================================
echo EGX Intelligence - Stopping All Services
echo ==========================================
echo.
powershell -ExecutionPolicy Bypass -File "start_project.ps1" -Action Stop
echo.
echo Press any key to close...
pause >nul