@echo off
setlocal
set "DIR=%~dp0"
set "PYTHONPATH=%DIR%"
"%DIR%.venv\Scripts\python.exe" -m kokoro_tts.cli %*
