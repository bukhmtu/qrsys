@echo off
rem Backup of the QRSYS database, photos and secret key into backups\qrsys_YYYY-MM-DD_HHMM.zip (safe while running).
setlocal
cd /d "%~dp0"
.venv\Scripts\python.exe deploy\backup.py
exit /b %errorlevel%
