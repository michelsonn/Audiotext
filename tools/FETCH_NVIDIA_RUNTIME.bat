@echo off
setlocal EnableExtensions
cd /d "%~dp0\.."
call PREPARE_PROJECT.bat
if errorlevel 1 exit /b 1
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist ".buildenv\Scripts\python.exe" set "PY=.buildenv\Scripts\python.exe"
if not defined PY where py >nul 2>nul && set "PY=py"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo ERROR: Python not found.
  pause
  exit /b 1
)
"%PY%" tools\fetch_nvidia_runtime.py
if errorlevel 1 (
  echo.
  echo ERROR: NVIDIA runtime preparation failed.
  pause
  exit /b 1
)
echo.
echo Runtime is ready in runtime\cuda and will be copied into the next EXE build.
pause
