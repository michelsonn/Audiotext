@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

echo =============================================================
echo Audiotext 1.3.0 - Windows portable EXE build
echo =============================================================

call PREPARE_PROJECT.bat
if errorlevel 1 goto :error
set "BOOTSTRAP_PY=%AUDIOTEXT_LOCAL_PY%"

rem Prefer the already working Audiotext development environment.
if exist ".venv\Scripts\python.exe" set "BOOTSTRAP_PY=.venv\Scripts\python.exe"

rem Otherwise try the Windows Python Launcher.
if not defined BOOTSTRAP_PY (
  where py >nul 2>nul && set "BOOTSTRAP_PY=py"
)

rem Finally try python.exe from PATH.
if not defined BOOTSTRAP_PY (
  where python >nul 2>nul && set "BOOTSTRAP_PY=python"
)

if not defined BOOTSTRAP_PY (
  echo ERROR: Python was not found.
  echo Start RUN_DEV.bat once or install Python 3.11/3.12 x64.
  goto :error
)

if not exist ".buildenv\Scripts\python.exe" (
  echo Creating isolated build environment...
  if /I "%BOOTSTRAP_PY%"=="py" (
    py -3.11 -m venv .buildenv 2>nul || py -3.12 -m venv .buildenv 2>nul || py -m venv .buildenv
  ) else (
    "%BOOTSTRAP_PY%" -m venv .buildenv
  )
  if errorlevel 1 goto :error
)

echo Installing build dependencies...
".buildenv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :error
".buildenv\Scripts\python.exe" -m pip install -r requirements-build.txt
if errorlevel 1 goto :error

echo Cleaning previous application build...
rem Keep unrelated QA reports under build.
rmdir /s /q "build\Audiotext" 2>nul
rmdir /s /q dist 2>nul

echo Building Audiotext...
".buildenv\Scripts\python.exe" -m PyInstaller Audiotext.spec --clean --noconfirm
if errorlevel 1 goto :error

rem Create the portable writable layout and include an optional pre-fetched
rem managed runtime if the developer prepared one locally.
if not exist "dist\Audiotext\models" mkdir "dist\Audiotext\models"
if not exist "dist\Audiotext\data" mkdir "dist\Audiotext\data"
if not exist "dist\Audiotext\runtime\cuda" mkdir "dist\Audiotext\runtime\cuda"
if not exist "dist\Audiotext\runtime\licenses" mkdir "dist\Audiotext\runtime\licenses"
if exist "runtime\cuda\*" xcopy /E /I /Y "runtime\cuda\*" "dist\Audiotext\runtime\cuda\" >nul
if exist "runtime\licenses\*" xcopy /E /I /Y "runtime\licenses\*" "dist\Audiotext\runtime\licenses\" >nul
copy /Y "LICENSE" "dist\Audiotext\LICENSE.txt" >nul
copy /Y "THIRD_PARTY_NOTICES.md" "dist\Audiotext\THIRD_PARTY_NOTICES.md" >nul

echo.
echo =============================================================
echo READY: dist\Audiotext\Audiotext.exe
echo Copy the whole dist\Audiotext folder, not only Audiotext.exe.
echo =============================================================
if "%NO_PAUSE%"=="0" pause
exit /b 0

:error
echo.
echo ERROR: Audiotext EXE build failed.
echo Copy the complete error text from this window for diagnosis.
if "%NO_PAUSE%"=="0" pause
exit /b 1
