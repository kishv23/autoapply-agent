@echo off
REM Starts AutoApply (engine + portal) and opens http://localhost:8600 in your browser.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First run: setting things up...
  call setup.bat
)
.venv\Scripts\python.exe -m autoapply web
pause
