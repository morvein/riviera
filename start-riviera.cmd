@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\python.exe" goto local_python
where python >nul 2>nul
if not errorlevel 1 (
  python -B -X utf8 "%~dp0riviera.py" %*
  exit /b
)
where py >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.9 or newer and add it to PATH.
  pause
  exit /b 1
)
py -3 -B -X utf8 "%~dp0riviera.py" %*
exit /b %errorlevel%

:local_python
"%~dp0.venv\Scripts\python.exe" -B -X utf8 "%~dp0riviera.py" %*
exit /b %errorlevel%
