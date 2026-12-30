@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
title LexiLens - Shrink Flight Recording

echo ========================================================
echo   LexiLens - Shrink Flight Recording (ZIP Optimizer)
echo ========================================================
echo.
echo Converts 24-bit PNG keyframes to compact 8-bit indexed PNG
echo (~12x smaller) and scrubs UUIDs / user paths from logs.
echo.

set "PY_EXE=%APP_DIR%\.tools\psf-python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%APP_DIR%\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

if not exist "%APP_DIR%\logger_utils.py" (
    echo [ERROR] logger_utils.py not found in "%APP_DIR%".
    pause
    exit /b 1
)

if "%~1"=="" (
    "%PY_EXE%" "%APP_DIR%\logger_utils.py" --shrink --open-explorer
) else (
    "%PY_EXE%" "%APP_DIR%\logger_utils.py" --shrink "%~1" --open-explorer
)

if errorlevel 1 (
    echo.
    echo [ERROR] Could not shrink recording. Make sure a lexilens-session-*.zip exists in logs\ or Downloads\.
    pause
    exit /b 1
)

echo.
echo Done! Attach the *-slim.zip file shown in File Explorer.
pause
exit /b 0
