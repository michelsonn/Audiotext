@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"

echo =============================================================
echo Audiotext 1.1.0 - complete release build
echo =============================================================

call BUILD_EXE.bat --no-pause
if errorlevel 1 goto :error

echo.
echo =============================================================
echo Audiotext - Windows installer build
echo =============================================================

if not exist "dist\Audiotext\Audiotext.exe" (
  echo ERROR: dist\Audiotext\Audiotext.exe was not found.
  goto :error
)

set "ISCC="

rem 1. PATH
for /f "delims=" %%I in ('where.exe ISCC.exe 2^>nul') do (
  if not defined ISCC set "ISCC=%%I"
)

rem 2. Standard installation folders
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"

rem 3. Registry installation locations
if not defined ISCC (
  for /f "tokens=2,*" %%A in ('reg query "HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul ^| find /I "InstallLocation"') do (
    if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
  )
)

if not defined ISCC (
  for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul ^| find /I "InstallLocation"') do (
    if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
  )
)

if not defined ISCC (
  for /f "tokens=2,*" %%A in ('reg query "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul ^| find /I "InstallLocation"') do (
    if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
  )
)

rem 4. WinGet and per-user fallback search
if not defined ISCC if exist "%LOCALAPPDATA%\Microsoft\WinGet\Packages" (
  for /f "delims=" %%I in ('where.exe /R "%LOCALAPPDATA%\Microsoft\WinGet\Packages" ISCC.exe 2^>nul') do (
    if not defined ISCC set "ISCC=%%I"
  )
)

if not defined ISCC if exist "%LOCALAPPDATA%\Programs" (
  for /f "delims=" %%I in ('where.exe /R "%LOCALAPPDATA%\Programs" ISCC.exe 2^>nul') do (
    if not defined ISCC set "ISCC=%%I"
  )
)

if not defined ISCC (
  echo ERROR: Inno Setup 6 was installed, but ISCC.exe could not be found.
  echo.
  echo Check the installation with:
  echo   winget list --id JRSoftware.InnoSetup
  echo.
  echo Then locate the compiler with:
  echo   where.exe /R "%%LOCALAPPDATA%%" ISCC.exe
  echo   where.exe /R "C:\Program Files" ISCC.exe
  echo   where.exe /R "C:\Program Files (x86)" ISCC.exe
  goto :error
)

echo Inno Setup compiler found:
echo   "%ISCC%"
echo.

if not exist "release" mkdir "release"

"%ISCC%" "installer\Audiotext.iss"
if errorlevel 1 goto :error

if not exist "release\Audiotext_Setup_1.1.0.exe" (
  echo ERROR: installer compiler finished, but the setup file was not created.
  goto :error
)

echo.
echo =============================================================
echo RELEASE READY
echo Portable folder: dist\Audiotext\
echo Installer:       release\Audiotext_Setup_1.1.0.exe
echo =============================================================
pause
exit /b 0

:error
echo.
echo ERROR: release build failed.
pause
exit /b 1
