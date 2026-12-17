@echo off
cd /d "%~dp0"
python start.py
if errorlevel 1 (
  echo.
  echo If it says Python was not found, install Python from python.org
  echo and tick "Add python.exe to PATH" during install.
)
pause
