@echo off
setlocal
cd /d "%~dp0"

set "CGO_ENABLED=0"
go build -o "%~dp0patchserver.exe" ./cmd/server
if %errorlevel% == 0 (
    echo Build successful: patchserver.exe
) else (
    echo Build failed
    pause
    exit /b 1
)
