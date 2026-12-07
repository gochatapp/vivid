@echo off
:: Vivid Chat Launcher - Auto-setup venv and dependencies

:: Always resolve project and environment paths relative to this launcher.
pushd "%~dp0"

set "VENV_DIR=.venv"
set "PY=%VENV_DIR%\Scripts\python.exe"
set "REQUIREMENTS=requirements.txt"

:: Create venv if it does not exist
if not exist "%PY%" (
    echo Creating virtual environment at %VENV_DIR%...
    python -m venv "%VENV_DIR%"
)

:: Upgrade pip (use python -m pip to avoid launcher path issues)
"%PY%" -m pip install --upgrade pip >nul 2>&1

:: Reconcile dependencies on every start. Pip exits quickly when packages are
:: already satisfied and reliably picks up newly-added requirements.
echo Installing/updating dependencies...
"%PY%" -m pip install -q -r "%REQUIREMENTS%"
if errorlevel 1 (
    echo.
    echo Dependency installation failed. Fix the error above and try again.
    popd
    pause
    exit /b 1
)

:: Run the application
"%PY%" -m system %*
set "APP_EXIT=%ERRORLEVEL%"

popd

pause
exit /b %APP_EXIT%
