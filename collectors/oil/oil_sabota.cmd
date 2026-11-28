@echo off
REM PROLETR8 (26.11.2026): the Saturday oil write, started by the task "oil-sabota"
REM (Task Scheduler, Saturday 07:00, before the illuminator clock at 08:00, which pulls data-core).
REM Dispatches oil.yml on GitHub, waits for it, checks the Friday point and its commit time.
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0..\.."
if not exist "collectors\oil\out" mkdir "collectors\oil\out"
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set "RUNDATE=%%d"
python -m collectors.oil.sabota %* >>"collectors\oil\out\console_%RUNDATE%.log" 2>&1
endlocal & exit /b %ERRORLEVEL%
