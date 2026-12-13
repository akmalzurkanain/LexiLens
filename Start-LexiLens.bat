@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LexiLens - Universal Game Companion

echo ========================================================
echo   LexiLens - Universal Game ^& Media Learning Companion
echo ========================================================
echo.

set "TOOLS_DIR=%~dp0.tools"
set "UV_EXE=%TOOLS_DIR%\uv.exe"
set "UV_PYTHON_INSTALL_DIR=%TOOLS_DIR%\python"
set "UV_CACHE_DIR=%TOOLS_DIR%\uv_cache"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import fastapi, uvicorn, fugashi, pykakasi" >nul 2>nul
    if %errorlevel%==0 goto :launch
)

echo [1/3] Preparing self-contained portable Python environment...
echo       ^(No system Python installation required!^)
if not exist "%TOOLS_DIR%" mkdir "%TOOLS_DIR%"

if not exist "%UV_EXE%" (
    echo Downloading portable package manager...
    curl.exe -fsSL -L "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" -o "%TOOLS_DIR%\uv.zip"
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile '%TOOLS_DIR%\uv.zip'"
    )
    if not exist "%TOOLS_DIR%\uv.zip" (
        echo [ERROR] Could not download portable bootstrapper. Check your internet connection.
        pause
        exit /b 1
    )

    tar.exe -xf "%TOOLS_DIR%\uv.zip" -C "%TOOLS_DIR%" >nul 2>nul
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '%TOOLS_DIR%\uv.zip' -DestinationPath '%TOOLS_DIR%' -Force"
    )
    for /r "%TOOLS_DIR%" %%F in (uv.exe) do (
        if /i not "%%~fF"=="%UV_EXE%" copy /y "%%~fF" "%UV_EXE%" >nul
    )
    del /f /q "%TOOLS_DIR%\uv.zip" >nul 2>nul
)

if not exist "%UV_EXE%" (
    echo [ERROR] Failed to extract uv.exe bootstrapper.
    pause
    exit /b 1
)

echo [2/3] Downloading portable Python 3.12 ^& creating .venv...
"%UV_EXE%" venv .venv --python 3.12 --clear
if errorlevel 1 (
    echo [ERROR] Failed to create portable Python environment.
    pause
    exit /b 1
)

echo [3/3] Installing LexiLens OCR ^& Japanese dictionaries ^(first launch only^)...
"%UV_EXE%" pip install --python ".venv\Scripts\python.exe" -r requirements.txt
if errorlevel 1 (
    echo [WARNING] Full install hit an issue; installing core packages...
    "%UV_EXE%" pip install --python ".venv\Scripts\python.exe" fastapi uvicorn python-multipart pillow opencv-python-headless rapidocr-onnxruntime mss pynput fugashi unidic-lite pykakasi jamdict jamdict-data edge-tts pyttsx3 pywebview
)

:launch
echo.
echo Launching LexiLens desktop window...
echo Move this window to Monitor 2 while playing your game on Monitor 1.
echo.
".venv\Scripts\python.exe" desktop_app.py
if errorlevel 1 (
    echo.
    echo LexiLens exited with an error.
    pause
)
