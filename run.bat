@echo off
setlocal
cd /d "%~dp0"

rem Starts the app and opens it in the browser. The name and port come from .env (APP_NAME, PORT).
set "APP_NAME=Jobsmith"
set "PORT=8765"
if not exist ".env" if exist ".env.example" copy /y ".env.example" ".env" >nul
if exist ".env" (
  for /f "usebackq tokens=1,* delims==" %%a in (".env") do (
    if /i "%%a"=="APP_NAME" set "APP_NAME=%%~b"
    if /i "%%a"=="PORT" set "PORT=%%~b"
  )
)
title %APP_NAME%

if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up %APP_NAME% ...
  python -m venv .venv || goto :nopython
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :fail
)

echo Starting %APP_NAME% on http://127.0.0.1:%PORT%  (close this window or press Ctrl+C to stop)
start "" /min cmd /c "ping -n 4 127.0.0.1 >nul & start http://127.0.0.1:%PORT%"
".venv\Scripts\python.exe" scripts\server.py --port %PORT%
goto :eof

:nopython
echo Python 3.12 or newer is needed. Install it from python.org, then run this file again.
pause
goto :eof

:fail
echo Setup failed. Check the messages above.
pause
