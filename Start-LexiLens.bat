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
set "LOGS_DIR=%~dp0logs"
set "INSTALL_LOG=%LOGS_DIR%\install.log"
set "WRAPT_DISABLE_EXTENSIONS=1"

if not exist "%LOGS_DIR%" mkdir "%LOGS_DIR%"
echo [%DATE% %TIME%] === LexiLens Launch / Install Started ===>> "%INSTALL_LOG%"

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
echo [1/3] Checking/Downloading PSF Python 3.12.8...>> "%INSTALL_LOG%"
if not exist "%PY_DIR%" mkdir "%PY_DIR%"

set "PY_ZIP=%TOOLS_DIR%\python-3.12.8-embed-amd64.zip"
if not exist "%PY_EXE%" (
    curl.exe -fsSL -L "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip" -o "%PY_ZIP%" >> "%INSTALL_LOG%" 2>&1
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip' -OutFile '%PY_ZIP%'" >> "%INSTALL_LOG%" 2>&1
    )
    if not exist "%PY_ZIP%" (
        echo [ERROR] Could not download official Python 3.12.8. Check logs\install.log.
        echo [ERROR] Failed to download Python 3.12.8.>> "%INSTALL_LOG%"
        pause
        exit /b 1
    )
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Unblock-File -Path '%PY_ZIP%' -ErrorAction SilentlyContinue" >nul 2>nul
    tar.exe -xf "%PY_ZIP%" -C "%PY_DIR%" >> "%INSTALL_LOG%" 2>&1
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '%PY_ZIP%' -DestinationPath '%PY_DIR%' -Force" >> "%INSTALL_LOG%" 2>&1
    )
    del /f /q "%PY_ZIP%" >nul 2>nul
)

if not exist "%PY_EXE%" (
    echo [ERROR] Failed to extract official PSF Python. Check logs\install.log.
    echo [ERROR] Failed to extract PSF Python.>> "%INSTALL_LOG%"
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
    echo [2/3] Installing pip...>> "%INSTALL_LOG%"
    curl.exe -fsSL -L "https://bootstrap.pypa.io/get-pip.py" -o "%TOOLS_DIR%\get-pip.py" >> "%INSTALL_LOG%" 2>&1
    if errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile '%TOOLS_DIR%\get-pip.py'" >> "%INSTALL_LOG%" 2>&1
    )
    "%PY_EXE%" "%TOOLS_DIR%\get-pip.py" --no-warn-script-location >> "%INSTALL_LOG%" 2>&1
    del /f /q "%TOOLS_DIR%\get-pip.py" >nul 2>nul
)

echo [3/3] Installing pure-Python LexiLens dependencies ^& offline Japanese dictionary...
echo       ^(Writing detailed installer log to logs\install.log^)
"%PY_EXE%" -m pip install --no-warn-script-location --upgrade setuptools wheel >> "%INSTALL_LOG%" 2>&1
"%PY_EXE%" -m pip install --no-build-isolation --no-warn-script-location --upgrade starlette uvicorn wsproto h11 anyio sniffio idna click python-multipart mss pynput six pykakasi jaconv deprecated wrapt puchikarui chirptext "jamdict>=0.1a11.post2" >> "%INSTALL_LOG%" 2>&1
if errorlevel 1 (
    echo [WARNING] Full dictionary install failed ^(see logs\install.log^). Installing core packages...
    echo [WARNING] Retrying without jamdict...>> "%INSTALL_LOG%"
    "%PY_EXE%" -m pip install --no-build-isolation --no-warn-script-location starlette uvicorn wsproto h11 anyio sniffio idna click python-multipart mss pynput six pykakasi jaconv deprecated wrapt >> "%INSTALL_LOG%" 2>&1
) else (
    echo       Unpacking offline Japanese dictionary ^(data\jamdict.db^)...
    "%PY_EXE%" -c "from nlp_analyzer import ensure_local_jamdict_db; ensure_local_jamdict_db()" >> "%INSTALL_LOG%" 2>&1
)

:: Remove any unsigned third-party .pyd/.dll from site-packages (keep PSF-signed stdlib DLLs in %PY_DIR%)
if exist "%PY_DIR%\Lib\site-packages" (
    for /r "%PY_DIR%\Lib\site-packages" %%F in (*.pyd *.dll) do del /f /q "%%~fF" >nul 2>nul
)

echo [%DATE% %TIME%] Installation check complete.>> "%INSTALL_LOG%"

:launch
set "LEXILENS_SUPERVISED=1"
set "LAUNCH_ARGS="
:launch_loop
echo.
echo Launching LexiLens desktop window...
echo Runtime ^& OCR logs are saved to: logs\runtime.log
echo Installation logs are saved to:  logs\install.log
echo.
"%PY_EXE%" desktop_app.py %LAUNCH_ARGS%
set "EXIT_CODE=%errorlevel%"
if "%EXIT_CODE%"=="42" (
    echo.
    echo Restarting LexiLens with the newly installed update...
    set "LAUNCH_ARGS=--no-browser"
    timeout /t 1 /nobreak >nul
    goto :launch_loop
)
if not "%EXIT_CODE%"=="0" (
    echo.
    echo LexiLens exited with an error. Check logs\runtime.log and logs\install.log.
    pause
)
