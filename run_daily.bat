@echo off
REM Daily paper-trading run for Windows Task Scheduler (set up with schedule_daily.bat).
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python src\live\trader.py --config live\config.yaml --submit >> live\run_log.txt 2>&1
