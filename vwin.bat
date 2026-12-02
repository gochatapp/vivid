@echo off
:: Vivid Chat Launcher - Auto-setup venv and dependencies

set "VENV_DIR=.venv"
set "PY=%VENV_DIR%\Scripts\python.exe"
set "REQUIREMENTS=requirements.txt"
set "LAST_INSTALL=%VENV_DIR%\.last_install"

:: Create venv if it does not exist
if not exist "%PY%" (
    echo Creating virtual environment at %VENV_DIR%...
    python -m venv "%VENV_DIR%"
)

:: Upgrade pip (use python -m pip to avoid launcher path issues)
"%PY%" -m pip install --upgrade pip >nul 2>&1

:: Check if requirements need install/update
set "NEED_INSTALL=0"
if not exist "%LAST_INSTALL%" set "NEED_INSTALL=1"

:: Check if requirements.txt is newer than last install
if %NEED_INSTALL%==0 (
    xcopy /L /D "%REQUIREMENTS%" "%LAST_INSTALL%" >nul 2>&1 && set "NEED_INSTALL=1"
)

if %NEED_INSTALL%==1 (
    echo Installing/updating dependencies...
    "%PY%" -m pip install -r "%REQUIREMENTS%"
    type nul > "%LAST_INSTALL%"
    echo Dependencies installed successfully.
) else (
    echo Dependencies up to date.
)

:: Run the application
"%PY%" -m system %*

pause
