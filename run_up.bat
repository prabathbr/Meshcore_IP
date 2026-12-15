@echo off
setlocal EnableExtensions
cd /d "%~dp0"

REM WintunCreateAdapter needs Administrator. Re-launch via UAC if needed.
net session >nul 2>&1
if errorlevel 1 (
  echo Requesting Administrator for Wintun...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

set "PYTHONPATH=%~dp0"
set "MESHCORE_IP_CONFIG=%~dp0meshcore_ip.ini"
if exist "%~dp0vendor\wintun.dll" set "MESHCORE_WINTUN_DLL=%~dp0vendor\wintun.dll"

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
if errorlevel 1 (
  echo Python 3.11+ with meshcore is required: pip install -r requirements.txt
  pause
  exit /b 1
)
echo.
echo Starting meshcore_ip up ^(no NAT, channel from ini^). Ctrl+C to stop.
%PY% -u -m meshcore_ip --config "%MESHCORE_IP_CONFIG%" --no-nat up
if errorlevel 1 pause
