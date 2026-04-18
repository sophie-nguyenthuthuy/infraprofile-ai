@echo off
echo === InfraProfile AI – Browser Mode ===
echo.

python --version >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo ERROR: Python not found.
    pause & exit /b 1
)

pip install -r requirements.txt -q 2>nul

echo Starting backend on port 8700...
start /b python -m uvicorn backend.main:app --host 127.0.0.1 --port 8700 --app-dir backend

timeout /t 4 /nobreak >nul

echo Opening browser...
start http://127.0.0.1:8700/docs

echo.
echo InfraProfile AI running at http://127.0.0.1:8700
echo Open frontend\index.html in your browser
echo Press any key to stop...
pause
taskkill /f /im python.exe /t >nul 2>&1
