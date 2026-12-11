@echo off
REM Creates a Windows scheduled task that runs the robot Monday-Friday at 22:30 (paper account).
cd /d "%~dp0"
schtasks /create /tn "Trading robot (paper)" /tr "\"%~dp0run_daily.bat\"" /sc weekly /d MON,TUE,WED,THU,FRI /st 22:30 /f
echo.
echo Scheduled. To stop it: open Task Scheduler and delete "Trading robot (paper)",
echo or create an empty file live\KILL_SWITCH to block orders.
pause
