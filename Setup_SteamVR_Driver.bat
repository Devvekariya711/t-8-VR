@echo off
setlocal
set "ROOT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%steamvr-driver\build_driver.ps1"
if errorlevel 1 pause & exit /b %errorlevel%
"%ROOT%.venv\Scripts\python.exe" -c "import sys; sys.path.insert(0, r'%ROOT%pc-host'); from steamvr_bridge import register_steamvr_driver; ok, msg = register_steamvr_driver(); print(msg)"
pause
