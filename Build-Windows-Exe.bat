@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LexiLens - Build Standalone Windows EXE

echo ========================================================
echo   Building Standalone LexiLens.exe for Windows
echo ========================================================
echo.

set "PY_EXE=%~dp0.tools\psf-python\python.exe"
if not exist "%PY_EXE%" (
    echo Please run Start-LexiLens.bat once first to set up .tools\psf-python!
    pause
    exit /b 1
)

echo [1/2] Installing PyInstaller...
"%PY_EXE%" -m pip install --no-warn-script-location pyinstaller fastapi
if errorlevel 1 (
    echo [ERROR] Failed to install PyInstaller.
    pause
    exit /b 1
)

echo [2/2] Bundling LexiLens.exe...
"%PY_EXE%" -m PyInstaller --noconfirm --onedir --windowed --name LexiLens ^
  --add-data "ui;ui" ^
  --add-data "glossaries;glossaries" ^
  --add-data "data/sample_fullscreen_game.png;data" ^
  --hidden-import uvicorn.logging ^
  --hidden-import uvicorn.loops.auto ^
  --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets.auto ^
  --hidden-import uvicorn.lifespan.on ^
  --collect-all jamdict ^
  --collect-all jamdict_data ^
  --collect-all pykakasi ^
  desktop_app.py

if errorlevel 1 (
    echo [ERROR] Build failed.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Built standalone app at: dist\LexiLens\LexiLens.exe
echo Note: Unsigned PyInstaller bundles may trigger Windows Smart App Control unless locally signed.
pause
