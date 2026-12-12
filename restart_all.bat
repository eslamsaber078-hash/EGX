@echo off
title EGX Intelligence - Restarting All Services
cd /d "%~dp0"
echo.
echo ==========================================
echo EGX Intelligence - Restarting All Services
echo ==========================================
echo.
powershell -ExecutionPolicy Bypass -File "start_project.ps1" -Action Restart
echo.
echo Press any key to close...
pause >nul