@echo off
setlocal

cd /d "%~dp0"

where conda >nul 2>&1
if errorlevel 1 (
    echo [ERROR] conda was not found on PATH.
    echo Open an Anaconda/Miniconda prompt, or add conda to PATH, then retry.
    pause
    exit /b 1
)

echo Starting Blueprint Vision with Conda env: tf
echo.

call conda activate tf
if errorlevel 1 (
    echo [ERROR] Failed to activate Conda env tf.
    pause
    exit /b 1
)

set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"

python run_web.py

pause
