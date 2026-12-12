@echo off
setlocal
cd /d "%~dp0frontend"

rem Read the API key from backend\.env (never stored in this script).
set "API_TOKEN="
for /f "usebackq tokens=1,* delims==" %%A in ("..\backend\.env") do (
  if /i "%%A"=="API_AUTH_TOKEN" set "API_TOKEN=%%B"
)
if defined API_TOKEN set "API_TOKEN=%API_TOKEN:"=%"

if "%API_TOKEN%"=="" (
  echo WARNING: API_AUTH_TOKEN is missing from backend\.env
  echo Writes, settings and portfolio calls will be rejected by the API.
  flutter run -d web-server --web-port 8080 --web-hostname 127.0.0.1 --dart-define=API_BASE=http://127.0.0.1:8000/api
) else (
  flutter run -d web-server --web-port 8080 --web-hostname 127.0.0.1 ^
    "--dart-define=API_BASE=http://127.0.0.1:8000/api" ^
    "--dart-define=API_TOKEN=%API_TOKEN%"
)
endlocal
