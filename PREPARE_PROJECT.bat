@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "LOCAL_PY="
for /d %%D in ("data\asr-probe-work\python\cpython-3.12.*-windows-x86_64-none") do if exist "%%D\python.exe" set "LOCAL_PY=%%~fD\python.exe"
if defined LOCAL_PY (
  "%LOCAL_PY%" -I -B tools\portable_project.py
) else (
  where py >nul 2>nul
  if errorlevel 1 (
    python -I -B tools\portable_project.py
  ) else (
    py -3 -I -B tools\portable_project.py
  )
)
if errorlevel 1 (
  popd
  echo ERROR: Unable to prepare project paths. Check the base Python installation.
  exit /b 1
)
popd
endlocal & set "AUDIOTEXT_LOCAL_PY=%LOCAL_PY%"
exit /b 0
