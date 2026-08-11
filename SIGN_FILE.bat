@echo off
setlocal EnableExtensions DisableDelayedExpansion
if "%~1"=="" exit /b 0
set "TARGET=%~1"
if not exist "%TARGET%" (
  echo ERROR: file for signing not found: %TARGET%
  exit /b 1
)

if not defined AUDIOTEXT_SIGN_CERT_SHA1 (
  echo NOTE: AUDIOTEXT_SIGN_CERT_SHA1 is not configured. File remains unsigned:
  echo   %TARGET%
  exit /b 0
)

set "SIGNTOOL="
for /f "delims=" %%I in ('where.exe signtool.exe 2^>nul') do if not defined SIGNTOOL set "SIGNTOOL=%%I"
if not defined SIGNTOOL if exist "%ProgramFiles(x86)%\Windows Kits\10\bin" for /f "delims=" %%I in ('where.exe /R "%ProgramFiles(x86)%\Windows Kits\10\bin" signtool.exe 2^>nul') do if /I "%%~dpI" NEQ "" if not defined SIGNTOOL set "SIGNTOOL=%%I"
if not defined SIGNTOOL (
  echo ERROR: signtool.exe was not found. Install Windows SDK or sign the release in CI/SignPath.
  exit /b 1
)

if not defined AUDIOTEXT_TIMESTAMP_URL set "AUDIOTEXT_TIMESTAMP_URL=http://timestamp.digicert.com"
echo Signing %TARGET% ...
"%SIGNTOOL%" sign /sha1 "%AUDIOTEXT_SIGN_CERT_SHA1%" /fd SHA256 /tr "%AUDIOTEXT_TIMESTAMP_URL%" /td SHA256 "%TARGET%"
if errorlevel 1 exit /b 1
"%SIGNTOOL%" verify /pa /v "%TARGET%"
exit /b %errorlevel%
