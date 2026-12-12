@echo off
title EGX Intelligence - Starting All Services
cd /d "%~dp0"
echo.
echo ==========================================
echo EGX Intelligence - Starting All Services
echo ==========================================
echo.
powershell -ExecutionPolicy Bypass -File "start_project.ps1" -Action Start
echo.
echo Press any key to close...
pause >nul