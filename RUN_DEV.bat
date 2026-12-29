@echo off
setlocal EnableExtensions
cd /d "%~dp0"

call PREPARE_PROJECT.bat
if errorlevel 1 exit /b 1
if not exist ".venv\Scripts\python.exe" if defined AUDIOTEXT_LOCAL_PY (
  "%AUDIOTEXT_LOCAL_PY%" -m venv .venv
  if errorlevel 1 exit /b 1
)
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY (
  where py >nul 2>nul && (
    py -3.11 -m venv .venv 2>nul || py -3.12 -m venv .venv 2>nul || py -m venv .venv
  )
)
if not exist ".venv\Scripts\python.exe" (
  where python >nul 2>nul && python -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  echo ERROR: Python 3.11/3.12 x64 was not found.
  pause
  exit /b 1
)

set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 (
  echo ERROR: dependency installation/update failed.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" main.pyw
endlocal
