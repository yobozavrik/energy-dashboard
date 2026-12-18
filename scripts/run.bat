@echo off
cd /d "%~dp0.."
set PYTHONPATH=%CD%\src
echo Starting Home Energy Dashboard on http://127.0.0.1:8090 ...
start "" http://127.0.0.1:8090
".venv\Scripts\python.exe" -m uvicorn energy_dashboard.main:app --host 0.0.0.0 --port 8090
pause
