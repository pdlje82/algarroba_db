@echo off
setlocal
cd /d "%~dp0"
if exist "..\.venv\Scripts\python.exe" (
  "..\.venv\Scripts\python.exe" server.py --open
) else (
  py -3 server.py --open
)
if errorlevel 1 pause
