@echo off
REM Daily paper-trading run for Windows Task Scheduler. Edit the two paths below once.
call "%USERPROFILE%\anaconda3\Scripts\activate.bat"
cd /d "%USERPROFILE%\Documents\trading-strategy-platform"
python src\live\trader.py --config live\config.yaml --submit >> live\run_log.txt 2>&1
