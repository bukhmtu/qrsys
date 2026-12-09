@echo off
rem Automatic tests of QRSYS. They run on a throw-away database; backend\data\qrsys.db is not touched.
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
)
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto :err
.venv\Scripts\python.exe -W ignore -m unittest discover -s tests -t . %*
exit /b %errorlevel%
:err
echo Failed. Is Python 3.11+ installed and on PATH?
exit /b 1
