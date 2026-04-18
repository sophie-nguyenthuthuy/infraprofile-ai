@echo off
echo === InfraProfile AI – Windows Setup ===
echo.

REM Check Python
python --version >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo ERROR: Python not found. Install from https://python.org
    pause & exit /b 1
)
echo Python found.

REM Install Python deps
echo Installing Python dependencies...
pip install -r requirements.txt -q
if %ERRORLEVEL% NEQ 0 (
    echo Trying alternative pip install...
    python -m pip install -r requirements.txt -q
)
echo Python deps installed.

REM Check Node.js
node --version >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Node.js not found.
    echo Option 1: Install Node.js from https://nodejs.org then re-run this script
    echo Option 2: Run run_browser.bat for browser-only mode
    pause & exit /b 1
)
echo Node.js found.

REM Install Electron
echo Installing Electron...
npm install
echo.

REM Launch
echo Starting InfraProfile AI...
npm start
