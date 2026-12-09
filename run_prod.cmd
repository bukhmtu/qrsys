@echo off
rem QRSYS in production, behind an HTTPS reverse proxy (deploy\Caddyfile or deploy\nginx.conf) on the same server.
rem Listens on 127.0.0.1 only: users reach it through the proxy. Settings come from .env (see .env.example).
rem Run it as a Windows service with NSSM (see README, "Production"), so it starts with the server.
setlocal
cd /d "%~dp0"
if "%PORT%"=="" set PORT=8000
if "%HOST%"=="" set HOST=127.0.0.1
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto :err
if not exist .env echo WARNING: no .env file - copy .env.example to .env and set PUBLIC_URL and the other values.
rem one worker: SQLite allows a single writer; with PostgreSQL (DATABASE_URL) raise --workers to 2-4
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host %HOST% --port %PORT% --workers 1 ^
  --proxy-headers --forwarded-allow-ips 127.0.0.1 --no-server-header --log-level warning
goto :eof
:err
echo Failed. Is Python 3.11+ installed and on PATH?
exit /b 1
