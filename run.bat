@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo Install Python 3.12 or newer, then run this file again.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Creating the virtual environment...
  python -m venv .venv
  if errorlevel 1 goto fail
)

".venv\Scripts\python.exe" -c "import uvicorn, fastapi, app.asgi" >nul 2>&1
if errorlevel 1 (
  echo Installing dependencies. This can take a minute the first time...
  ".venv\Scripts\python.exe" -m pip install -e .
  if errorlevel 1 goto fail
)

if not exist ".env" (
  echo Creating .env with a local operator key...
  copy /Y ".env.example" ".env" >nul
  ".venv\Scripts\python.exe" -c "import secrets, pathlib; p=pathlib.Path('.env'); t=p.read_text(encoding='utf-8'); p.write_text(t.replace('replace-with-a-long-random-string', secrets.token_urlsafe(24), 1), encoding='utf-8')"
  if errorlevel 1 goto fail
)

echo.
echo Demonstration: http://127.0.0.1:8000
echo No phone call is placed. DEMO_MODE stays on.
echo.
".venv\Scripts\python.exe" -c "import pathlib; key=next((line.split('=',1)[1].strip() for line in pathlib.Path('.env').read_text(encoding='utf-8').splitlines() if line.startswith('API_KEY=')), ''); print('Operator key:', key or '(missing - set API_KEY in .env)')"
echo.
echo Paste that key into Operator key, then choose Run demonstration outreach.
echo Close this window to stop the server.
echo.

start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8000'"
".venv\Scripts\python.exe" -m uvicorn app.asgi:app --host 127.0.0.1 --port 8000
echo.
echo Server stopped.
pause
exit /b 0

:fail
echo.
echo Setup failed. See the message above.
pause
exit /b 1
