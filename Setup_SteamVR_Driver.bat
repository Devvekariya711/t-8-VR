@echo off
setlocal
set "ROOT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%steamvr-driver\build_driver.ps1"
if errorlevel 1 pause & exit /b %errorlevel%
"%ROOT%.venv\Scripts\python.exe" "%ROOT%pc-host\steamvr_bridge.py" --register --check
pause
