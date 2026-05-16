@echo off
setlocal EnableDelayedExpansion

:: Save original codepage, then switch to UTF-8 for Chinese display
for /f "tokens=2 delims=:" %%c in ('chcp 2^>nul') do set "ORIG_CP=%%c"
set "ORIG_CP=%ORIG_CP: =%"
chcp 65001 >nul 2>&1

cd /d "%~dp0"

:: -------------------------------------------------------------------
:: Variables
:: -------------------------------------------------------------------
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "VENV=%ROOT%\.venv"
set "MINICONDA_DIR=%ROOT%\.miniconda"
set "CACHE_DIR=%ROOT%\_cache"
set "SETUP_DIR=%ROOT%\_setup"
set "PYTHON=%VENV%\Scripts\python.exe"
set "PIP=%VENV%\Scripts\pip.exe"
set "MINICONDA_EXE=%CACHE_DIR%\Miniconda3-py310-Windows-x86_64.exe"
set "MINICONDA_URL=https://repo.anaconda.com/miniconda/Miniconda3-py310_24.11.1-0-Windows-x86_64.exe"
set "OLLAMA_URL=https://ollama.com/download/OllamaSetup.exe"
set "LOCAL_OLLAMA_MODEL=openbmb/minicpm-v4.5"

title Blueprint Vision - FAI Parser

cls
echo.
echo   ================================================================
echo.
echo     Blueprint Vision  -  FAI Parser v1.0
echo     LY iTECH 工程图纸 OCR 检验工具
echo.
echo   ================================================================
echo.

:: -------------------------------------------------------------------
:: Fast path: setup_complete + python exists -> launch
:: -------------------------------------------------------------------
if not exist "%SETUP_DIR%\setup_complete" goto :setup_path
if exist "%PYTHON%" (
    echo   [OK] 环境就绪，正在启动...
    goto :launch
)
:: setup_complete exists but Python missing — reset Python markers
echo   [INFO] Python 环境需要修复，正在重新配置...
del "%SETUP_DIR%\setup_complete" >nul 2>&1
del "%SETUP_DIR%\python_ready" >nul 2>&1
del "%SETUP_DIR%\deps_ready" >nul 2>&1

:: -------------------------------------------------------------------
:: Setup path
:: -------------------------------------------------------------------
:setup_path
echo   正在配置运行环境（首次运行约需 20-30 分钟）...
echo.

if not exist "%SETUP_DIR%" mkdir "%SETUP_DIR%"
if not exist "%CACHE_DIR%" mkdir "%CACHE_DIR%"

:: ===================================================================
:: Stage 1: GPU Detection (info only, no driver install)
:: ===================================================================
echo   [1/6] 检测显卡...
set "HAS_GPU=0"
nvidia-smi >nul 2>&1
if not errorlevel 1 (
    set "HAS_GPU=1"
    set "GPU_INFO="
    for /f "tokens=1,2 delims=," %%a in ('nvidia-smi --query-gpu=name^,memory.total --format=csv^,noheader^,nounits 2^>nul') do (
        set "GPU_INFO=%%a | %%b MB"
    )
    if defined GPU_INFO echo         GPU: !GPU_INFO! [OK]
    goto :gpu_done
)
echo         未检测到 NVIDIA 显卡，将使用远程 AI 服务。
echo         矢量 PDF 解析和 OCR 正常工作。
:gpu_done
echo.

:: ===================================================================
:: Stage 2: Python Environment (Miniconda + venv)
:: ===================================================================
if not exist "%SETUP_DIR%\python_ready" goto :do_python
if exist "%PYTHON%" goto :stage3
:: Marker exists but venv missing — redo
:do_python
echo   [2/6] 安装 Python 环境...

if not exist "%MINICONDA_EXE%" (
    echo         正在下载 Miniconda（约 80 MB）...
    powershell -NoProfile -Command ^
        "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; " ^
        "$ProgressPreference = 'SilentlyContinue'; " ^
        "Invoke-WebRequest -Uri '%MINICONDA_URL%' -OutFile '%MINICONDA_EXE%'"
    if not exist "%MINICONDA_EXE%" (
        echo   [ERROR] 下载失败，请检查网络连接。
        pause
        exit /b 1
    )
    echo         [OK] 下载完成。
)

if not exist "%MINICONDA_DIR%\python.exe" (
    echo         正在安装 Python 3.10...
    :: Restore original codepage for Miniconda installer (chcp 65001 corrupts paths)
    chcp !ORIG_CP! >nul 2>&1
    start /wait "" "%MINICONDA_EXE%" /InstallationType=JustMe /RegisterPython=0 /AddToPath=0 /S /D=%MINICONDA_DIR%
    chcp 65001 >nul 2>&1
    if not exist "%MINICONDA_DIR%\python.exe" (
        echo   [ERROR] Python 安装失败。
        pause
        exit /b 1
    )
    echo         [OK] Python 3.10 安装完成。
)

if not exist "%PYTHON%" (
    echo         正在创建虚拟环境...
    "%MINICONDA_DIR%\python.exe" -m venv "%VENV%"
    if not exist "%PYTHON%" (
        echo   [ERROR] 虚拟环境创建失败。
        pause
        exit /b 1
    )
    echo         [OK] 虚拟环境创建完成。
)

>"%SETUP_DIR%\python_ready" echo ok
echo.

:: ===================================================================
:: Stage 3: Python Dependencies
:: ===================================================================
:stage3
if exist "%SETUP_DIR%\deps_ready" goto :stage4

echo   [3/6] 安装 Python 依赖包...
echo         这可能需要 10-15 分钟...

"%PYTHON%" -m pip install --upgrade pip --quiet >nul 2>&1

:: Step 1: Install non-PyTorch dependencies
"%PIP%" install -r "%ROOT%\requirements_locked.txt" --quiet
if errorlevel 1 (
    echo         部分安装失败，正在重试...
    "%PIP%" install -r "%ROOT%\requirements_locked.txt"
    if errorlevel 1 (
        echo   [ERROR] 依赖包安装失败，请检查网络连接后重试。
        pause
        exit /b 1
    )
)

:: Step 2: Install CPU PyTorch (only needed as albumentations dependency,
::         GPU inference is handled by Ollama and PaddlePaddle separately)
echo         安装 PyTorch（CPU）...
"%PIP%" install torch==2.6.0+cpu torchvision==0.21.0+cpu torchaudio==2.6.0+cpu --extra-index-url https://download.pytorch.org/whl/cpu --quiet
if errorlevel 1 (
    echo   [ERROR] PyTorch 安装失败。
    pause
    exit /b 1
)

>"%SETUP_DIR%\deps_ready" echo ok
echo.

:: ===================================================================
:: Stage 4: VC++ Runtime
:: ===================================================================
:stage4
if exist "%SETUP_DIR%\vcpp_ready" goto :stage5

echo   [4/6] 检查 Visual C++ 运行时...

reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" >nul 2>&1
if not errorlevel 1 (
    echo         [OK] VC++ 运行时已安装。
    goto :vcpp_done
)

echo         正在安装 VC++ 运行时...
if not exist "%CACHE_DIR%\vc_redist.x64.exe" (
    powershell -NoProfile -Command ^
        "$ProgressPreference = 'SilentlyContinue'; " ^
        "Invoke-WebRequest -Uri 'https://aka.ms/vs/17/release/vc_redist.x64.exe' " ^
        "-OutFile '%CACHE_DIR%\vc_redist.x64.exe'"
)
if exist "%CACHE_DIR%\vc_redist.x64.exe" (
    start /wait "" "%CACHE_DIR%\vc_redist.x64.exe" /install /quiet /norestart
    echo         [OK] VC++ 运行时安装完成。
) else (
    echo         [WARNING] 下载失败，可能需要手动安装。
    goto :vcpp_skip
)

:vcpp_done
>"%SETUP_DIR%\vcpp_ready" echo ok
:vcpp_skip
echo.

:: ===================================================================
:: Stage 5: Ollama Installation
:: ===================================================================
:stage5
if exist "%SETUP_DIR%\ollama_ready" goto :stage6

:: No GPU -> skip local Ollama, customers use remote API from .env
if "!HAS_GPU!"=="0" (
    echo   [5/6] 无本地 GPU，跳过 Ollama 安装（将使用远程 API）...
    >"%SETUP_DIR%\ollama_ready" echo remote
    goto :stage6
)

echo   [5/6] 安装 Ollama（本地 AI 推理引擎）...

:: Already in PATH?
where ollama >nul 2>&1
if not errorlevel 1 (
    echo         [OK] Ollama 已安装。
    goto :ollama_installed
)

:: Installed but not in PATH?
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    echo         Ollama 已安装，添加到环境变量...
    set "PATH=%LOCALAPPDATA%\Programs\Ollama;!PATH!"
    goto :ollama_installed
)

:: Download and install
echo         正在下载 Ollama...
powershell -NoProfile -Command ^
    "$ProgressPreference = 'SilentlyContinue'; " ^
    "Invoke-WebRequest -Uri '%OLLAMA_URL%' -OutFile '%CACHE_DIR%\OllamaSetup.exe'"

if not exist "%CACHE_DIR%\OllamaSetup.exe" (
    echo         [WARNING] Ollama 下载失败，跳过安装。
    echo         矢量 PDF 解析正常工作，视觉识别暂不可用。
    goto :ollama_skip
)

echo         正在静默安装 Ollama...
start /wait "" "%CACHE_DIR%\OllamaSetup.exe" /SILENT /NORESTART

if not exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    echo         [WARNING] Ollama 安装可能失败。
    echo         矢量 PDF 解析正常工作，视觉识别暂不可用。
    goto :ollama_skip
)

set "PATH=%LOCALAPPDATA%\Programs\Ollama;!PATH!"
echo         [OK] Ollama 安装完成。

:: Wait for service to auto-start (installer may start it)
timeout /t 3 /nobreak >nul
curl -s -o nul http://localhost:11434/ >nul 2>&1
if not errorlevel 1 goto :ollama_service_ok

:: Service didn't auto-start, start manually
start "" ollama serve
echo         正在等待 Ollama 服务启动...
set "OLLAMA_WAIT=0"
:ollama_wait_loop
curl -s -o nul http://localhost:11434/ >nul 2>&1
if not errorlevel 1 goto :ollama_service_ok
timeout /t 2 /nobreak >nul
set /a OLLAMA_WAIT+=2
if !OLLAMA_WAIT! GEQ 60 (
    echo         [WARNING] Ollama 服务未在 60 秒内启动。
    goto :ollama_installed
)
goto :ollama_wait_loop

:ollama_service_ok
echo         [OK] Ollama 服务已启动。

:ollama_installed
>"%SETUP_DIR%\ollama_ready" echo ok

:ollama_skip
echo.

:: ===================================================================
:: Stage 6: Model Download
:: ===================================================================
:stage6
if exist "%SETUP_DIR%\model_ready" goto :setup_done

:: No GPU -> skip model download, remote API has the model
if "!HAS_GPU!"=="0" (
    echo   [6/6] 无本地 GPU，跳过模型下载（远程 API 已就绪）...
    >"%SETUP_DIR%\model_ready" echo remote
    goto :setup_done
)

echo   [6/6] 下载 AI 视觉模型...

:: Ensure Ollama is available
where ollama >nul 2>&1
if not errorlevel 1 goto :ollama_available
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\Ollama;!PATH!"
    goto :ollama_available
)
echo         Ollama 不可用，跳过模型下载。
goto :model_skip

:ollama_available
:: Ensure service is running
curl -s -o nul http://localhost:11434/ >nul 2>&1
if not errorlevel 1 goto :ollama_running
echo         正在启动 Ollama 服务...
start "" ollama serve
timeout /t 5 /nobreak >nul

:ollama_running
:: Check if model already exists
ollama list 2>nul | findstr /i "minicpm-v4.5" >nul 2>&1
if not errorlevel 1 (
    echo         [OK] MiniCPM-V 模型已就绪。
    goto :model_done
)

echo         正在下载 MiniCPM-V 模型（约 4 GB）...
echo         这可能需要 10-20 分钟，请耐心等待...
ollama pull %LOCAL_OLLAMA_MODEL%
if errorlevel 1 (
    echo         [WARNING] 模型下载失败，下次启动时将自动重试。
    goto :model_skip
)
echo         [OK] 模型下载完成。

:model_done
>"%SETUP_DIR%\model_ready" echo ok

:model_skip
echo.

:: ===================================================================
:: Setup Complete
:: ===================================================================
:setup_done
:: Only write setup_complete if hard requirements are met
if not exist "%SETUP_DIR%\python_ready" goto :launch
if not exist "%SETUP_DIR%\deps_ready" goto :launch
>"%SETUP_DIR%\setup_complete" echo ok
echo.
echo   ================================================================
echo     环境配置完成！正在启动应用...
echo   ================================================================
echo.

:: ===================================================================
:: Launch
:: ===================================================================
:launch

:: Environment variables
set "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True,max_split_size_mb:512"
set "CUDA_VISIBLE_DEVICES=0"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONWARNINGS=ignore::UserWarning"

:: Ensure .env exists
if not exist "%ROOT%\.env" (
    >"%ROOT%\.env" (
        echo DEEPSEEK_API_KEY=your_api_key_here
        echo.
        echo # Remote Ollama API ^(used when no local GPU^)
        echo OLLAMA_BASE_URL=https://ollama.com
        echo OLLAMA_API_KEY=your_ollama_api_key_here
    )
    echo   [INFO] 已创建默认 .env 配置文件。
)

:: PaddleOCR models
echo   [CHECK] PaddleOCR 模型...
if exist "%USERPROFILE%\.paddleocr\whl\det\ch" (
    echo         [OK] 中文 OCR 模型已缓存。
) else (
    echo         正在下载中文 OCR 模型...
    "%PYTHON%" download_models.py --paddle
)

:: Ensure Ollama is in PATH
where ollama >nul 2>&1
if not errorlevel 1 goto :ollama_in_path
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\Ollama;!PATH!"
)
:ollama_in_path

:: Start Ollama service if available but not running
where ollama >nul 2>&1
if errorlevel 1 goto :no_local_ollama

:: Local Ollama found — override .env to use local inference
set "OLLAMA_BASE_URL=http://localhost:11434"
set "OLLAMA_MODEL=%LOCAL_OLLAMA_MODEL%"
echo   [OK] 本地推理模式: %LOCAL_OLLAMA_MODEL%

curl -s -o nul http://localhost:11434/ >nul 2>&1
if not errorlevel 1 (
    echo   [OK] Ollama 本地服务运行中。
    goto :check_model
)

echo   [START] 正在启动 Ollama 服务...
start "" ollama serve
timeout /t 3 /nobreak >nul

:: Check model availability (retry if missing from failed setup)
:check_model
ollama list 2>nul | findstr /i "minicpm-v4.5" >nul 2>&1
if not errorlevel 1 goto :ollama_ready_launch
echo   [INFO] MiniCPM-V 模型未找到，正在后台下载...
start "" cmd /c "ollama pull %LOCAL_OLLAMA_MODEL% && echo [OK] 模型下载完成。&& pause"
goto :ollama_ready_launch

:no_local_ollama
:: No local Ollama — Python reads OLLAMA_BASE_URL from .env (remote API)
set "OLLAMA_TIMEOUT=300"
echo   [INFO] 使用远程 AI 服务（超时 300 秒）。

:ollama_ready_launch

:: Launch server
echo.
echo   ================================================================
echo     http://localhost:8000
echo     按 Ctrl+C 停止服务。
echo   ================================================================
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://localhost:8000"

"%PYTHON%" run_web.py --no-browser

echo.
echo   服务已停止。
pause
