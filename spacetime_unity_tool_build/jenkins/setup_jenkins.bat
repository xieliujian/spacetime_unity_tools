@echo off
chcp 65001 >nul
set "PYTHON_EXE=C:/Users/xieliujian/AppData/Local/Programs/Python/Python310/python.exe"
"%PYTHON_EXE%" "%~dp0job_setup.py" --preset all
pause

