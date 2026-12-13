@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LexiLens - Build Standalone Windows EXE

echo ========================================================
echo   Building Standalone LexiLens.exe for Windows
echo ========================================================
echo.

set "TOOLS_DIR=%~dp0.tools"
set "UV_EXE=%TOOLS_DIR%\uv.exe"
set "UV_PYTHON_INSTALL_DIR=%TOOLS_DIR%\python"
set "UV_CACHE_DIR=%TOOLS_DIR%\uv_cache"

if not exist ".venv\Scripts\python.exe" (
    echo Please run Start-LexiLens.bat once first to create the portable environment!
    pause
    exit /b 1
)

echo [1/2] Installing PyInstaller and PyWebView...
if exist "%UV_EXE%" (
    "%UV_EXE%" pip install --python ".venv\Scripts\python.exe" pyinstaller pywebview
) else (
    ".venv\Scripts\python.exe" -m pip install pyinstaller pywebview
)
if errorlevel 1 (
    echo [ERROR] Failed to install PyInstaller.
    pause
    exit /b 1
)

echo [2/2] Bundling LexiLens.exe...
".venv\Scripts\pyinstaller.exe" --noconfirm --onedir --windowed --name LexiLens ^
  --add-data "ui;ui" ^
  --add-data "glossaries;glossaries" ^
  --add-data "data/sample_fullscreen_game.png;data" ^
  --hidden-import uvicorn.logging ^
  --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan.on ^
  --collect-all unidic_lite ^
  --collect-all jamdict ^
  --collect-all jamdict_data ^
  --collect-all rapidocr_onnxruntime ^
  --collect-all pykakasi ^
  desktop_app.py

if errorlevel 1 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Built standalone app at: dist\LexiLens\LexiLens.exe
echo You can create a desktop shortcut to dist\LexiLens\LexiLens.exe!
pause
