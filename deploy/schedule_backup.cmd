@echo off
rem Registers a daily Windows Task Scheduler job "QRSYS backup" that runs backup.cmd at the given time.
rem Usage (in a terminal run as administrator):  deploy\schedule_backup.cmd [HH:MM]   (default 23:30)
rem Remove it later with:  schtasks /delete /tn "QRSYS backup" /f
setlocal
set AT=%1
if "%AT%"=="" set AT=23:30
set CMD=%~dp0..\backup.cmd
schtasks /create /tn "QRSYS backup" /sc daily /st %AT% /ru SYSTEM /rl HIGHEST /f /tr "\"%CMD%\""
if errorlevel 1 (
  echo Failed - run this from a terminal opened "as administrator".
  exit /b 1
)
echo Daily backup scheduled at %AT%. Check backups\ the next day.
