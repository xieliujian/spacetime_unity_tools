@echo off
setlocal
cd /d "%~dp0"

set "SERVER_BINARY=patchserver-windows-amd64.exe"
if not exist "%SERVER_BINARY%" (
    echo Missing %SERVER_BINARY%. Build the runtime package first.
    pause
    exit /b 1
)

echo Starting local patch server on http://192.168.5.62:8090
echo Close this window or press Ctrl+C to stop the service.
"%SERVER_BINARY%" -config "%~dp0config.yaml"
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo Patch server exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
