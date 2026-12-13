@echo off
setlocal
"%~dp0.runtime\venv\Scripts\python.exe" "%~dp0service.py" play
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
