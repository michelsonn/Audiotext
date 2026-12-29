@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

echo =============================================================
echo Audiotext 1.3.0 - Windows installer build
echo =============================================================

if not exist "dist\Audiotext\Audiotext.exe" (
  echo ERROR: dist\Audiotext\Audiotext.exe was not found.
  echo Run BUILD_EXE.bat first, or run BUILD_RELEASE.bat.
  goto :error
)

set "ISCC="
for /f "delims=" %%I in ('where.exe ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"

rem Registry locations (per-user and machine-wide installs).
if not defined ISCC for /f "tokens=2,*" %%A in ('reg query "HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul ^| find /I "InstallLocation"') do if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
if not defined ISCC for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul ^| find /I "InstallLocation"') do if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
if not defined ISCC for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul ^| find /I "InstallLocation"') do if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"

rem WinGet/per-user fallback.
if not defined ISCC if exist "%LOCALAPPDATA%\Microsoft\WinGet\Packages" for /f "delims=" %%I in ('where.exe /R "%LOCALAPPDATA%\Microsoft\WinGet\Packages" ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs" for /f "delims=" %%I in ('where.exe /R "%LOCALAPPDATA%\Programs" ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"

if not defined ISCC (
  echo ERROR: Inno Setup 6 was not found.
  echo Install it with:
  echo   winget install --id JRSoftware.InnoSetup -e
  goto :error
)

echo Inno Setup compiler:
echo   "%ISCC%"
if not exist "release" mkdir "release"

"%ISCC%" "installer\Audiotext.iss"
if errorlevel 1 goto :error

if not exist "release\Audiotext_Setup_1.3.0.exe" (
  echo ERROR: Inno Setup finished but release\Audiotext_Setup_1.3.0.exe was not created.
  goto :error
)

echo.
echo READY: release\Audiotext_Setup_1.3.0.exe
if "%NO_PAUSE%"=="0" pause
exit /b 0

:error
echo.
echo ERROR: Audiotext installer build failed.
if "%NO_PAUSE%"=="0" pause
exit /b 1
