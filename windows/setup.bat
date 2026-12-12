@echo off
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 1)"
  if errorlevel 1 (
    echo The Python in .venv is older than 3.11. Delete the .venv folder, then run this file again.
    pause
    exit /b 1
  )
) else (
  where py >nul 2>nul
  if errorlevel 1 (
    echo Python 3.11 or newer is required. Install Python, then run this file again.
    pause
    exit /b 1
  )
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 1)"
  if errorlevel 1 (
    echo Python 3.11 or newer is required. Install Python 3.11+, then run this file again.
    pause
    exit /b 1
  )
  py -3 -m venv .venv
  if errorlevel 1 (
    echo Could not create the Python environment.
    pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo Could not install dependencies. Check your internet connection and try again.
  pause
  exit /b 1
)

call run.bat
exit /b 0
