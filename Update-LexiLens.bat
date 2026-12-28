@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LexiLens - In-Place Updater

echo ========================================================
echo   LexiLens - In-Place Updater (Keeps Your Data Safe)
echo ========================================================
echo.
echo Your translation DB, vocab, overrides, learned memory,
echo glossaries, logs, and Python runtime will NOT be touched.
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-ChildItem -Path '%~dp0' -Include *.py,*.bat -File -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue" >nul 2>nul

set "PY_EXE=%~dp0.tools\psf-python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

if not exist "%~dp0app_updater.py" (
    echo [ERROR] app_updater.py not found in "%~dp0".
    pause
    exit /b 1
)

echo Checking GitHub for the latest LexiLens release...
echo.
"%PY_EXE%" "%~dp0app_updater.py" --apply --root "%~dp0"
if errorlevel 1 (
    echo.
    echo [ERROR] Update did not complete. Check your internet connection and try again.
    pause
    exit /b 1
)

echo.
echo Update complete! Please close any running LexiLens window,
echo then run Start-LexiLens.bat to launch the updated version.
echo.
pause
