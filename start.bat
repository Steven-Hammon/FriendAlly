@echo off
rem FriendAlly launcher: starts the local server and opens the friend's window.
cd /d "%~dp0"
if not exist "runtime\setup_done.txt" (
  echo First run: setting up. This downloads about 12 GB once.
  call setup.bat || exit /b 1
)
".venv\Scripts\python.exe" app.py
rem Pause only when something went wrong, so the message stays readable.
if errorlevel 1 pause
