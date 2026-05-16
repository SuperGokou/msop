@echo off
setlocal EnableDelayedExpansion

:: Save original codepage, then switch to UTF-8
for /f "tokens=2 delims=:" %%c in ('chcp 2^>nul') do set "ORIG_CP=%%c"
set "ORIG_CP=%ORIG_CP: =%"
chcp 65001 >nul 2>&1

:: ========================================================================
:: Blueprint Vision - Portable Environment Setup
:: Creates a local .venv with all dependencies. No system-wide changes.
:: ========================================================================

set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "VENV=%ROOT%\.venv"
set "MINICONDA_DIR=%ROOT%\.miniconda"
set "MINICONDA_EXE=%ROOT%\_cache\Miniconda3-latest-Windows-x86_64.exe"
set "CACHE_DIR=%ROOT%\_cache"

title Blueprint Vision - Environment Setup

echo.
echo  ================================================================
echo     Blueprint Vision FAI Parser - Environment Setup
echo     LY iTECH
echo  ================================================================
echo.

:: -------------------------------------------------------------------
:: Step 0: Check NVIDIA GPU and driver
:: -------------------------------------------------------------------
echo  [1/6] Checking NVIDIA GPU ...
nvidia-smi >nul 2>&1
if errorlevel 1 (
    :: Driver not working. Check if NVIDIA hardware exists.
    set "HAS_NVIDIA_HW=0"
    for /f "tokens=*" %%g in ('wmic path win32_videocontroller get name 2^>nul ^| findstr /i "NVIDIA"') do (
        set "HAS_NVIDIA_HW=1"
        set "GPU_NAME=%%g"
    )
    if "!HAS_NVIDIA_HW!"=="1" (
        echo         NVIDIA GPU found: !GPU_NAME!
        echo         [WARNING] Driver NOT installed.
        echo.
        echo         Downloading NVIDIA driver installer ...
        if not exist "%CACHE_DIR%" mkdir "%CACHE_DIR%"
        powershell -NoProfile -Command ^
            "$ProgressPreference = 'SilentlyContinue'; " ^
            "Invoke-WebRequest -Uri 'https://us.download.nvidia.com/Windows/572.83/572.83-desktop-win10-win11-64bit-international-dch-whql.exe' " ^
            "-OutFile '%CACHE_DIR%\nvidia_driver.exe'" >nul 2>&1
        if exist "%CACHE_DIR%\nvidia_driver.exe" (
            echo         Driver downloaded. Launching installer ...
            echo         Please follow the installer, then REBOOT and re-run this script.
            echo.
            start "" "%CACHE_DIR%\nvidia_driver.exe"
            pause
            exit /b 0
        ) else (
            echo         Auto-download failed. Please install manually:
            echo         https://www.nvidia.com/Download/index.aspx
            echo.
        )
    ) else (
        echo         No NVIDIA GPU hardware detected.
        echo         Running in CPU-only mode.
        echo         Vector PDF + DeepSeek will work normally.
        echo         Vision mode (raster/image) requires NVIDIA GPU.
        echo.
    )
) else (
    for /f "tokens=*" %%i in ('nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits 2^>nul') do (
        echo            GPU: %%i MB
    )
    echo            [OK]
)
echo.

:: -------------------------------------------------------------------
:: Step 1: Acquire Python via Miniconda (portable, no system changes)
:: -------------------------------------------------------------------
if exist "%VENV%\Scripts\python.exe" (
    echo  [2/6] Virtual environment already exists. Skipping Python setup.
    goto :install_deps
)

echo  [2/6] Setting up portable Python environment ...

if not exist "%CACHE_DIR%" mkdir "%CACHE_DIR%"

:: Download Miniconda if not cached
if not exist "%MINICONDA_EXE%" (
    echo         Downloading Miniconda (portable Python) ...
    echo         This is a one-time download (~80 MB) ...
    powershell -NoProfile -Command ^
        "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; " ^
        "$ProgressPreference = 'SilentlyContinue'; " ^
        "Invoke-WebRequest -Uri 'https://repo.anaconda.com/miniconda/Miniconda3-py310_24.11.1-0-Windows-x86_64.exe' " ^
        "-OutFile '%MINICONDA_EXE%'"

    if not exist "%MINICONDA_EXE%" (
        echo  [ERROR] Failed to download Miniconda. Check your network.
        pause
        exit /b 1
    )
    echo         [OK] Download complete.
)

:: Install Miniconda locally (silent, no PATH changes)
if not exist "%MINICONDA_DIR%\python.exe" (
    echo         Installing portable Python 3.10 ...
    :: Restore original codepage for Miniconda installer (chcp 65001 corrupts paths)
    chcp !ORIG_CP! >nul 2>&1
    start /wait "" "%MINICONDA_EXE%" /InstallationType=JustMe /RegisterPython=0 /AddToPath=0 /S /D=%MINICONDA_DIR%
    chcp 65001 >nul 2>&1

    if not exist "%MINICONDA_DIR%\python.exe" (
        echo  [ERROR] Miniconda installation failed.
        pause
        exit /b 1
    )
    echo         [OK] Python 3.10 installed locally.
)

:: Create virtual environment
echo         Creating virtual environment (.venv) ...
"%MINICONDA_DIR%\python.exe" -m venv "%VENV%"
if not exist "%VENV%\Scripts\python.exe" (
    echo  [ERROR] Failed to create virtual environment.
    pause
    exit /b 1
)
echo         [OK] Virtual environment created.
echo.

:: -------------------------------------------------------------------
:: Step 2: Install dependencies
:: -------------------------------------------------------------------
:install_deps
echo  [3/6] Installing Python dependencies ...
echo         This may take 5-15 minutes on first run ...
echo.

set "PIP=%VENV%\Scripts\pip.exe"
set "PYTHON=%VENV%\Scripts\python.exe"

:: Upgrade pip
"%PYTHON%" -m pip install --upgrade pip --quiet >nul 2>&1

:: Install locked requirements
"%PIP%" install -r "%ROOT%\requirements_locked.txt" --quiet
if errorlevel 1 (
    echo.
    echo  [WARNING] Some packages failed. Retrying with verbose output ...
    "%PIP%" install -r "%ROOT%\requirements_locked.txt"
    if errorlevel 1 (
        echo  [ERROR] Dependency installation failed.
        echo          Check your network connection and try again.
        pause
        exit /b 1
    )
)
echo         [OK] All dependencies installed.
echo.

:: -------------------------------------------------------------------
:: Step 3: Check VC++ Redistributable
:: -------------------------------------------------------------------
echo  [4/6] Checking Visual C++ Runtime ...
reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" >nul 2>&1
if errorlevel 1 (
    echo         VC++ Runtime not found. Attempting install ...
    if exist "%CACHE_DIR%\vc_redist.x64.exe" (
        start /wait "" "%CACHE_DIR%\vc_redist.x64.exe" /install /quiet /norestart
    ) else (
        echo         Downloading VC++ Redistributable ...
        powershell -NoProfile -Command ^
            "$ProgressPreference = 'SilentlyContinue'; " ^
            "Invoke-WebRequest -Uri 'https://aka.ms/vs/17/release/vc_redist.x64.exe' " ^
            "-OutFile '%CACHE_DIR%\vc_redist.x64.exe'"
        if exist "%CACHE_DIR%\vc_redist.x64.exe" (
            start /wait "" "%CACHE_DIR%\vc_redist.x64.exe" /install /quiet /norestart
        ) else (
            echo  [WARNING] Could not download VC++ Runtime.
            echo            You may need to install it manually.
        )
    )
) else (
    echo         [OK] VC++ Runtime found.
)
echo.

:: -------------------------------------------------------------------
:: Step 4: Check Ollama installation
:: -------------------------------------------------------------------
echo  [5/6] Checking Ollama (local VLM server) ...
where ollama >nul 2>&1
if errorlevel 1 (
    echo.
    echo  [INFO] Ollama is not installed.
    echo         Ollama is required for vision-based callout detection.
    echo         Download from: https://ollama.com/download/windows
    echo.
    echo         After installing Ollama, run:
    echo           ollama pull openbmb/minicpm-v4.5
    echo.
) else (
    echo         [OK] Ollama found.
    :: Check if model is pulled
    ollama list 2>nul | findstr /i "minicpm" >nul 2>&1
    if errorlevel 1 (
        echo         [INFO] MiniCPM-V model not found. Pulling now ...
        echo         This download is ~4 GB and may take a while ...
        ollama pull openbmb/minicpm-v4.5
    ) else (
        echo         [OK] MiniCPM-V model ready.
    )
)
echo.

:: -------------------------------------------------------------------
:: Step 5: Create .env if missing
:: -------------------------------------------------------------------
echo  [6/6] Checking configuration ...
if not exist "%ROOT%\.env" (
    echo         Creating default .env file ...
    echo DEEPSEEK_API_KEY=your_api_key_here> "%ROOT%\.env"
    echo.
    echo  [ACTION REQUIRED] Please edit .env and set your DeepSeek API key.
    echo                    File location: %ROOT%\.env
    echo.
) else (
    echo         [OK] Configuration file exists.
)

:: -------------------------------------------------------------------
:: Done
:: -------------------------------------------------------------------
echo.
echo  ================================================================
echo     Setup Complete!
echo.
echo     To start the application, double-click START_APP.bat
echo  ================================================================
echo.
pause
