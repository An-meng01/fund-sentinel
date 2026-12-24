@echo off
rem Fund Sentinel daily runner (invoked by Windows Task Scheduler)
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
python -m fundmon daily >> logs\daily.log 2>&1