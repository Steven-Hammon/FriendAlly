@echo off
rem Downloads MeYouTalk's mouth-shape model, which makes mouth packs for new friends and idle videos.
rem Safe to close and re-run: it resumes where it stopped.
cd /d "%~dp0"
echo These are third-party models with their own licences: read them on their Hugging Face pages before using them
echo (Qwen/Qwen-Image-2.1; for Fast also Qwen/Qwen-Image-2.1-Turbo, unsloth/Qwen-Image-2.1-Turbo-GGUF and
echo unsloth/Qwen-Image-2.1-FP8).
echo.
echo   1 = Fast: about 17 GB (Qwen-Image-2.1-Turbo; a little less detail)
echo   2 = Best: about 33 GB (Qwen-Image-2.1; about twice as slow)
choice /c 12 /n /m "Your choice (1 or 2): "
set "MODE="
if errorlevel 2 set "MODE=--best"
echo.
echo The computer is kept awake while this window is open.
".venv\Scripts\python.exe" -u MeYouTalk\image_creator\download_models.py %MODE% || goto :fail
echo.
echo All done: make a mouth pack in Settings ^> Lip-sync (with MeYouTalk chosen).
pause
exit /b 0
:fail
echo.
echo The download stopped with an error. Just run this file again to resume.
pause
exit /b 1
