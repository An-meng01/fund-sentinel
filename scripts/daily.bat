@echo off
rem 基金哨兵 · 每日执行脚本（由 Windows 任务计划调用）
cd /d "%~dp0.."
if not exist logs mkdir logs
python -m fundmon daily >> logs\daily.log 2>&1