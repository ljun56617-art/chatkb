@echo off
chcp 65001 >nul
echo ================================
echo   ChatKB — Desktop App
echo ================================
echo.

cd /d "%~dp0"

echo [1/2] Checking dependencies...
pip install -r requirements.txt --quiet 2>nul

echo [2/2] Launching desktop window...
echo.

pythonw desktop.py
