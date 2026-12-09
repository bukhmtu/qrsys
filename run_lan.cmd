@echo off
rem QRSYS for the whole office network: other computers, tablets and phones open the printed address.
rem Usage: run_lan.cmd [port]   (default 8000)
rem Phone / tablet cameras (QR scanning) work only over HTTPS: see deploy\Caddyfile and README, "HTTPS".
setlocal
cd /d "%~dp0"
set PORT=%1
if "%PORT%"=="" set PORT=8000
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto :err
for /f "delims=" %%i in ('.venv\Scripts\python.exe deploy\lan_url.py %PORT%') do set PUBLIC_URL=%%i
echo.
echo   QRSYS on the network:  %PUBLIC_URL%
echo   (QR labels point to this address; set PUBLIC_URL in .env to fix it for good)
echo.
echo   If other devices cannot connect, allow the port once, in a terminal run as administrator:
echo     netsh advfirewall firewall add rule name="QRSYS %PORT%" dir=in action=allow protocol=TCP localport=%PORT%
echo.
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port %PORT%
goto :eof
:err
echo Failed. Is Python 3.11+ installed and on PATH?
exit /b 1
