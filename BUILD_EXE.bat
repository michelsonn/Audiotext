@echo off
setlocal EnableExtensions
cd /d "%~dp0" || exit /b 1

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

echo =============================================================
echo Audiotext 1.3.1 - Windows portable EXE build
echo =============================================================

rem PyInstaller replaces its onedir target. Never overwrite a used portable copy.
for %%D in (data models) do (
  for /f "delims=" %%F in ('dir /a /b "dist\Audiotext\%%D" 2^>nul') do (
    echo ERROR: Move your portable copy out of dist\Audiotext before rebuilding.
    goto :error
  )
)
for /f "delims=" %%F in ('dir /a /b "dist\Audiotext" 2^>nul') do (
  if /i not "%%F"=="_internal" if /i not "%%F"=="runtime" if /i not "%%F"=="data" if /i not "%%F"=="models" if /i not "%%F"=="Audiotext.exe" if /i not "%%F"=="LICENSE.txt" if /i not "%%F"=="THIRD_PARTY_NOTICES.md" (
    echo ERROR: Unexpected files in dist\Audiotext. Move the previous copy before rebuilding.
    goto :error
  )
)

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

echo Building Audiotext...
".buildenv\Scripts\python.exe" -m PyInstaller Audiotext.spec --clean --noconfirm
if errorlevel 1 goto :error

rem Create the portable writable layout and include an optional pre-fetched
rem managed runtime if the developer prepared one locally.
for %%D in (models data runtime\cuda runtime\licenses) do (
  if not exist "dist\Audiotext\%%D" mkdir "dist\Audiotext\%%D" || goto :error
)
for %%D in (cuda licenses) do (
  if exist "runtime\%%D\*" (
    xcopy /E /I /Y "runtime\%%D\*" "dist\Audiotext\runtime\%%D\" >nul
    if errorlevel 1 goto :error
  )
)
copy /Y "LICENSE" "dist\Audiotext\LICENSE.txt" >nul || goto :error
copy /Y "THIRD_PARTY_NOTICES.md" "dist\Audiotext\THIRD_PARTY_NOTICES.md" >nul || goto :error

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
