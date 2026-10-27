@echo off
rem Downloads the idle-video studio's models (LTX-Video 2B 0.9.8 distilled + T5 text encoder, ~16 GB) into the
rem normal Hugging Face cache. Safe to close and re-run: it resumes where it stopped.
cd /d "%~dp0"
echo These are third-party models with their own licences (Hugging Face: Lightricks/LTX-Video and
echo mcmonkey/google_t5-v1_1-xxl_encoderonly): read them on their Hugging Face pages before using them.
echo.
".venv\Scripts\python.exe" -u tools\download_idle_models.py || goto :fail
echo.
echo All done: you can make idle videos now (Settings ^> Character, under the idle video).
pause
exit /b 0
:fail
echo.
echo The download stopped with an error. Just run this file again to resume.
pause
exit /b 1
