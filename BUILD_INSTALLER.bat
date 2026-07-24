@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

echo =============================================================
echo Audiotext - Windows installer build
echo =============================================================

if not exist "dist\Audiotext\Audiotext.exe" (
  echo ERROR: dist\Audiotext\Audiotext.exe was not found.
  echo Run BUILD_EXE.bat first, or run BUILD_RELEASE.bat.
  goto :error
)

set "ISCC="

rem 1. Search PATH
for /f "delims=" %%I in ('where.exe ISCC.exe 2^>nul') do (
  if not defined ISCC set "ISCC=%%I"
)

rem 2. Standard machine-wide installation folders
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"

rem 3. Current-user installation folder used by recent Inno Setup installers
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"

rem 4. Fallback search in likely user and WinGet locations
if not defined ISCC if exist "%LOCALAPPDATA%\Programs" (
  for /f "delims=" %%I in ('where.exe /R "%LOCALAPPDATA%\Programs" ISCC.exe 2^>nul') do (
    if not defined ISCC set "ISCC=%%I"
  )
)

if not defined ISCC if exist "%LOCALAPPDATA%\Microsoft\WinGet\Packages" (
  for /f "delims=" %%I in ('where.exe /R "%LOCALAPPDATA%\Microsoft\WinGet\Packages" ISCC.exe 2^>nul') do (
    if not defined ISCC set "ISCC=%%I"
  )
)

if not defined ISCC if exist "%ProgramFiles%\WinGet\Packages" (
  for /f "delims=" %%I in ('where.exe /R "%ProgramFiles%\WinGet\Packages" ISCC.exe 2^>nul') do (
    if not defined ISCC set "ISCC=%%I"
  )
)

if not defined ISCC (
  echo ERROR: Inno Setup 6 was not found.
  echo.
  echo Check whether it is installed:
  echo   winget list --id JRSoftware.InnoSetup
  echo.
  echo Locate ISCC.exe manually:
  echo   where.exe /R "%%LOCALAPPDATA%%" ISCC.exe
  echo   where.exe /R "C:\Program Files" ISCC.exe
  echo   where.exe /R "C:\Program Files (x86)" ISCC.exe
  goto :error
)

echo Inno Setup compiler:
echo   "%ISCC%"
echo.

if not exist "release" mkdir "release"

echo Building installer...
"%ISCC%" "installer\Audiotext.iss"
if errorlevel 1 goto :error

echo.
echo =============================================================
echo READY: release\Audiotext_Setup_1.1.0.exe
echo =============================================================
if "%NO_PAUSE%"=="0" pause
exit /b 0

:error
echo.
echo ERROR: Audiotext installer build failed.
if "%NO_PAUSE%"=="0" pause
exit /b 1
