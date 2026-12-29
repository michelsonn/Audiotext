@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo =============================================================
echo Audiotext 1.3.0 - complete release build
echo =============================================================

call BUILD_EXE.bat --no-pause
if errorlevel 1 goto :error

call SIGN_FILE.bat "dist\Audiotext\Audiotext.exe"
if errorlevel 1 goto :error

call BUILD_INSTALLER.bat --no-pause
if errorlevel 1 goto :error

call SIGN_FILE.bat "release\Audiotext_Setup_1.3.0.exe"
if errorlevel 1 goto :error

echo.
echo =============================================================
echo RELEASE READY
echo Portable folder: dist\Audiotext\
echo Installer:       release\Audiotext_Setup_1.3.0.exe
echo.
echo NOTE: On first GPU transcription Audiotext can download the pinned
echo official NVIDIA CUDA/cuDNN runtime if it is not already available.
echo Unsigned builds may still trigger Windows SmartScreen.
echo =============================================================
pause
exit /b 0

:error
echo.
echo ERROR: release build failed.
pause
exit /b 1
