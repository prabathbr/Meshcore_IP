@echo off
setlocal EnableExtensions
cd /d "%~dp0"

REM Two radios on one PC. Wintun needs Administrator.
net session >nul 2>&1
if errorlevel 1 (
  echo Requesting Administrator for Wintun...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
  exit /b
)

set "PYTHONPATH=%~dp0"
if exist "%~dp0vendor\wintun.dll" set "MESHCORE_WINTUN_DLL=%~dp0vendor\wintun.dll"

where py >nul 2>&1
if errorlevel 1 (
  set "PY=python"
) else (
  set "PY=py -3"
)

echo Two-radio same-host tunnel. Pass --a-port and --b-port (USB companion COM ports).
%PY% -u run_dual.py %*
if errorlevel 1 pause
