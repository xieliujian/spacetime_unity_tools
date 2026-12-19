@echo off
setlocal

rem Prefer the Windows Python launcher and fall back to python.exe from PATH.
where py >nul 2>nul
if errorlevel 1 goto use_python

py -3 "%~dp0build_assetfile.py" %*
exit /b %errorlevel%

:use_python
python "%~dp0build_assetfile.py" %*
exit /b %errorlevel%
