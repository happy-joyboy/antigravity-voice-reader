@echo off
setlocal
set "DIR=%~dp0"
set "PYTHONPATH=%DIR%"
"%DIR%.venv\Scripts\python.exe" -m voice_reader.cli %*
