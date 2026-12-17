@echo off
setlocal
chcp 65001 >nul 2>&1
cd /d "%~dp0"

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
  echo Python 3.11 or newer is required.
  echo Install it from https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 2 | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
if errorlevel 1 (
  where ollama >nul 2>&1
  if errorlevel 1 (
    echo Ollama was not found. The app will still open, but model features may fail.
    timeout /t 2 >nul
  ) else (
    start "" /min cmd /c "ollama serve >nul 2>nul"
  )
)

python app.py --port 8766
set "APP_EXIT_CODE=%ERRORLEVEL%"
if not "%APP_EXIT_CODE%"=="0" (
  echo.
  echo The app stopped with exit code %APP_EXIT_CODE%.
  echo If port 8766 is already in use, close the existing app window and try again.
  echo.
  pause
)
exit /b %APP_EXIT_CODE%
