@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
set "MESHCORE_IP_CONFIG=%~dp0meshcore_ip.ini"

if not exist "%MESHCORE_IP_CONFIG%" (
  echo Copy meshcore_ip.ini.example to meshcore_ip.ini and set port and ip.
  pause
  exit /b 1
)

where py >nul 2>&1
if errorlevel 1 (
  set "PY=python"
) else (
  set "PY=py -3"
)

echo Using %MESHCORE_IP_CONFIG%
%PY% -u -m meshcore_ip --config "%MESHCORE_IP_CONFIG%" show-config
%PY% -u -m meshcore_ip --config "%MESHCORE_IP_CONFIG%" check
if errorlevel 1 pause
