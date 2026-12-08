@echo off
REM One-time setup for AutoApply on Windows. Needs Python 3.11 or 3.12 installed (python.org, tick "Add to PATH").
cd /d "%~dp0"
python -m venv .venv || goto :err
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt || goto :err
python -m playwright install chromium || goto :err
if not exist .env copy .env.example .env
python -m autoapply init
echo.
echo Setup done. Double-click start.bat to open AutoApply.
pause
exit /b 0
:err
echo Something failed above. Copy the error and send it to Claude.
pause
exit /b 1
