@echo off
REM One-click setup for Windows. Double-click this file. It sends NO orders.
cd /d "%~dp0"
if not exist live mkdir live
echo ============================================================
echo  Trading platform setup (5-10 minutes the first time)
echo ============================================================
set "CONDA=%USERPROFILE%\anaconda3"
if not exist "%CONDA%\python.exe" (
  echo Could not find Anaconda in %CONDA%. Tell Claude.
  echo Anaconda not found > live\setup_log.txt
  pause
  exit /b 1
)
if not exist .venv (
  echo [1/4] Creating a separate Python environment for this project...
  "%CONDA%\python.exe" -m venv .venv
)
call .venv\Scripts\activate.bat
echo [2/4] Installing libraries (a few minutes)...
python -m pip install -q --upgrade pip > live\setup_log.txt 2>&1
python -m pip install -q -r requirements.txt >> live\setup_log.txt 2>&1
if errorlevel 1 echo Library install had a problem - see live\setup_log.txt
if not exist .env (
  > .env echo T212_API_KEY=paste-your-practice-key-here
  >> .env echo T212_API_SECRET=paste-your-practice-secret-here
)
findstr /c:"paste-your" .env >nul && (
  echo.
  echo [3/4] Notepad is opening. Replace the two "paste-your-..." parts with
  echo       your Practice API key and secret. No spaces. Save with Ctrl+S, then close Notepad.
  start /wait notepad .env
)
echo [4/4] Testing the connection (reads your Practice account, sends no orders)...
echo ===== CONNECTION TEST ===== >> live\setup_log.txt
python src\live\check_connection.py >> live\setup_log.txt 2>&1
echo ===== DRY RUN (no orders sent) ===== >> live\setup_log.txt
python src\live\trader.py >> live\setup_log.txt 2>&1
echo ===== FINISHED ===== >> live\setup_log.txt
echo.
echo Done. Results are in live\setup_log.txt - tell Claude "setup finished".
pause
