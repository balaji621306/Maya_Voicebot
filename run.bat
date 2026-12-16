@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python not found in PATH. Install Python or add it to PATH.
  pause
  exit /b 1
)

if exist "%~dp0cloudflared.exe" (
  tasklist /FI "IMAGENAME eq cloudflared.exe" 2>nul | find /I "cloudflared.exe" >nul
  if errorlevel 1 (
    echo Starting Cloudflare Tunnel...
    del /q "%~dp0tunnel.log" >nul 2>nul
    start "Kapture Cloudflare Tunnel" /min "%~dp0cloudflared.exe" tunnel --url http://127.0.0.1:5000 --logfile "%~dp0tunnel.log"
    timeout /t 4 /nobreak >nul
  )
)

echo Starting Kapture Voicebot...
echo Local dashboard: http://127.0.0.1:5000/demo/maya
echo Press Ctrl+C to stop.
echo.

python app.py

if errorlevel 1 (
  echo.
  echo Server exited with an error. Check the message above.
  pause
)
