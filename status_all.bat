@echo off
title EGX Intelligence - Service Status
cd /d "%~dp0"
echo.
echo ==========================================
echo EGX Intelligence - Service Status
echo ==========================================
echo.
powershell -ExecutionPolicy Bypass -File "start_project.ps1" -Action Status
echo.
echo Press any key to close...
pause >nul