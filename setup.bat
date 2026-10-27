@echo off
rem FriendAlly setup: everything FriendAlly needs, in this folder (Python, packages, voice, lip-sync).
rem Safe to run again: finished parts are skipped and interrupted downloads resume.
rem Optional: setup.bat best / high / standard / basic  chooses the quality instead of detecting the card;
rem after it, setup_models.py options pass through (e.g. --accept-licences --mouth-model no --idle-models no).
setlocal
cd /d "%~dp0"
title FriendAlly setup
echo.
echo  ==== FriendAlly setup ====
echo  This downloads about 14 GB the first time (19 GB with a 16 GB+ graphics card). It can take a while.
echo  At the end it offers two optional downloads, only for making your own mouth packs and idle videos.
echo  Before downloading the AI models it lists them with their licences and asks you to agree (1) or stop (2).
echo.

rem ---- tools: uv (Python manager) and Ollama (runs the language models) ----
where uv >nul 2>nul && goto :have_uv
echo [setup] Installing uv (the Python package manager)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>nul || (echo Could not install uv. Install it from https://docs.astral.sh/uv/ and run setup again. & goto :fail)
:have_uv

set "PATH=%PATH%;%LOCALAPPDATA%\Programs\Ollama"
where ollama >nul 2>nul && goto :have_ollama
echo [setup] Installing Ollama (runs the language models)...
where winget >nul 2>nul || (echo Please install Ollama from https://ollama.com/download and run setup again. & goto :fail)
winget install --id Ollama.Ollama -e --source winget
where ollama >nul 2>nul || (echo Please install Ollama from https://ollama.com/download and run setup again. & goto :fail)
:have_ollama

rem ---- the app's Python environment (.venv) ----
set "UV_PYTHON_INSTALL_DIR=%~dp0.python"
set "UV_PYTHON_INSTALL_REGISTRY=0"
if exist ".venv\Scripts\python.exe" goto :have_venv
echo [setup] Making the Python environment...
uv venv --managed-python --python 3.12 .venv || goto :fail
:have_venv
echo [setup] Installing the app's packages (PyTorch with CUDA is about 3 GB)...
uv pip install --python .venv torch==2.11.0 torchaudio==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128 || goto :fail
uv pip install --python .venv -r requirements.txt || goto :fail
if not exist runtime mkdir runtime

rem ---- quality for this graphics card ----
set "TIER=%~1"
set "MORE=%2 %3 %4 %5 %6 %7 %8"
if not "%TIER%"=="" goto :have_tier
".venv\Scripts\python.exe" tools\gpu_tier.py --write-tier runtime\tier.txt
set "TIER=standard"
if exist runtime\tier.txt set /p TIER=<runtime\tier.txt
:have_tier
echo [setup] Quality: %TIER%

rem ---- lip-sync and idle-video environment (.venv-video): not needed on basic ----
if /i "%TIER%"=="basic" goto :models
if exist ".venv-video\Scripts\python.exe" goto :have_video
echo [setup] Making the lip-sync environment...
uv venv --managed-python --python 3.12 .venv-video || goto :fail
:have_video
echo [setup] Installing the lip-sync packages...
uv pip install --python .venv-video torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128 || goto :fail
uv pip install --python .venv-video -r requirements-video.txt || goto :fail

:models
echo [setup] Downloading the models...
".venv\Scripts\python.exe" tools\setup_models.py --tier %TIER% %MORE% || goto :fail
echo done> runtime\setup_done.txt
echo.
echo  ==== Setup complete. Start FriendAlly with start.bat ====
echo.
endlocal
exit /b 0

:fail
echo.
echo  Setup stopped with an error (see above). Run setup.bat again to continue where it stopped.
echo.
pause
endlocal
exit /b 1
