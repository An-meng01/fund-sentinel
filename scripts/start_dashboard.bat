@echo off
rem Start Fund Sentinel local web dashboard (keep this window open; close it to stop)
chcp 65001 >nul
cd /d "%~dp0.."
python -m fundmon serve
if errorlevel 1 pause