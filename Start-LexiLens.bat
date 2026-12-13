@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title LexiLens - Universal Game Companion

echo ========================================================
echo   LexiLens - Universal Game ^& Media Learning Companion
echo ========================================================
echo.

set "TOOLS_DIR=%~dp0.tools"
set "PY_DIR=%TOOLS_DIR%\psf-python"
set "PY_EXE=%PY_DIR%\python.exe"
set "WRAPT_DISABLE_EXTENSIONS=1"

:: Clean up any unsigned v1.0.1 uv / venv binaries blocked by Smart App Control
if exist "%TOOLS_DIR%\python" rmdir /s /q "%TOOLS_DIR%\python" >nul 2>nul
if exist "%TOOLS_DIR%\uv.exe" del /f /q "%TOOLS_DIR%\uv.exe" >nul 2>nul
if exist "%TOOLS_DIR%\uv_cache" rmdir /s /q "%TOOLS_DIR%\uv_cache" >nul 2>nul
if exist ".venv" rmdir /s /q ".venv" >nul 2>nul

:: Strip Mark-of-the-Web (Zone.Identifier) from extracted folder
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-ChildItem -Path '%~dp0' -Recurse -ErrorAction SilentlyContinue | Unblock-File -ErrorAction SilentlyContinue" >nul 2>nul

if exist "%PY_EXE%" (
    "%PY_EXE%" -c "import starlette, uvicorn, pykakasi, mss, jamdict" >nul 2>nul
    if %errorlevel%==0 goto :launch
)

echo [1/3] Downloading official PSF-signed Python 3.12.8 ^(Smart App Control safe^)...
if not exist "%PY_DIR%" mkdir "%PY_DIR%"

set "PY_ZIP=%TOOLS_DIR%\python-3.12.8-embed-amd64.zip"
if not exist "%PY_EXE%" (
    curl.exe -fsSL -L "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip" -o "%PY_ZIP%"
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip' -OutFile '%PY_ZIP%'"
    )
    if not exist "%PY_ZIP%" (
        echo [ERROR] Could not download official Python 3.12.8. Check internet connection.
        pause
        exit /b 1
    )
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Unblock-File -Path '%PY_ZIP%' -ErrorAction SilentlyContinue" >nul 2>nul
    tar.exe -xf "%PY_ZIP%" -C "%PY_DIR%" >nul 2>nul
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '%PY_ZIP%' -DestinationPath '%PY_DIR%' -Force"
    )
    del /f /q "%PY_ZIP%" >nul 2>nul
)

if not exist "%PY_EXE%" (
    echo [ERROR] Failed to extract official PSF Python.
    pause
    exit /b 1
)

:: Configure embeddable python312._pth to allow site-packages and app imports
(
echo python312.zip
echo .
echo ..\..
echo Lib\site-packages
echo import site
) > "%PY_DIR%\python312._pth"

echo [2/3] Bootstrapping pip inside PSF-signed Python...
if not exist "%PY_DIR%\Lib\site-packages\pip" (
    set "GET_PIP=%TOOLS_DIR%\get-pip.py"
    curl.exe -fsSL -L "https://bootstrap.pypa.io/get-pip.py" -o "%TOOLS_DIR%\get-pip.py"
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile '%TOOLS_DIR%\get-pip.py'"
    )
    "%PY_EXE%" "%TOOLS_DIR%\get-pip.py" --no-warn-script-location
    del /f /q "%TOOLS_DIR%\get-pip.py" >nul 2>nul
)

echo [3/3] Installing pure-Python LexiLens dependencies ^& offline Japanese dictionary...
"%PY_EXE%" -m pip install --no-warn-script-location --upgrade starlette uvicorn wsproto h11 anyio sniffio idna click python-multipart mss pynput six pykakasi jaconv deprecated wrapt "jamdict>=0.1a11.post2" jamdict-data chirptext puchikarui
if errorlevel 1 (
    echo [WARNING] Retrying without optional jamdict-data...
    "%PY_EXE%" -m pip install --no-warn-script-location starlette uvicorn wsproto h11 anyio sniffio idna click python-multipart mss pynput six pykakasi jaconv deprecated wrapt
)

:: Remove any unsigned third-party .pyd/.dll from site-packages (keep PSF-signed stdlib DLLs in %PY_DIR%)
if exist "%PY_DIR%\Lib\site-packages" (
    for /r "%PY_DIR%\Lib\site-packages" %%F in (*.pyd *.dll) do del /f /q "%%~fF" >nul 2>nul
)

:launch
echo.
echo Launching LexiLens desktop window...
echo Move this window to Monitor 2 while playing your game on Monitor 1.
echo.
"%PY_EXE%" desktop_app.py
if errorlevel 1 (
    echo.
    echo LexiLens exited with an error.
    pause
)
