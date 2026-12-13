@echo off
setlocal
cd /d "%~dp0"
title LexiLens - Starting Companion

echo ========================================================
echo   LexiLens - Universal Game ^& Media Learning Companion
echo ========================================================
echo.

set "PY_CMD="
where python >nul 2>nul
if %errorlevel%==0 set "PY_CMD=python"
if not defined PY_CMD (
    where py >nul 2>nul
    if %errorlevel%==0 set "PY_CMD=py -3"
)

if not defined PY_CMD (
    echo [ERROR] Python 3.10+ was not found on PATH.
    echo Please install Python from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creating local Python environment...
    %PY_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
    echo [2/3] Installing LexiLens packages ^(first run only, may take a few minutes^)...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\pip.exe" install -r requirements.txt pywebview
    if errorlevel 1 (
        echo [WARNING] Some optional packages had issues; trying core install...
        ".venv\Scripts\pip.exe" install fastapi uvicorn python-multipart pillow opencv-python-headless rapidocr-onnxruntime mss pynput fugashi unidic-lite pykakasi jamdict jamdict-data edge-tts pyttsx3
    )
)

echo [3/3] Launching LexiLens Desktop Window...
echo Drag the window onto Monitor 2 while playing your game on Monitor 1!
echo.
".venv\Scripts\python.exe" desktop_app.py
if errorlevel 1 (
    echo.
    echo LexiLens exited with an error.
    pause
)
