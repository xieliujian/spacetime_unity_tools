@echo off
setlocal
cd /d "%~dp0"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build-runtime.ps1"
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo Runtime build failed.
) else (
    echo Runtime packages are ready under dist\windows-amd64 and dist\macos-universal.
)
pause
exit /b %EXIT_CODE%
