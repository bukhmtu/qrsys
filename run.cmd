@echo off
rem Start QRSYS locally. Usage: run.cmd [port]   (default 8000)
setlocal
cd /d "%~dp0"
set PORT=%1
if "%PORT%"=="" set PORT=8000
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto :err
echo.
echo   QRSYS:  http://127.0.0.1:%PORT%
echo.
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port %PORT%
goto :eof
:err
echo Failed. Is Python 3.11+ installed and on PATH?
exit /b 1
