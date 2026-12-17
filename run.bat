@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "PYTHONPATH=%SCRIPT_DIR%;%PYTHONPATH%"
if exist "%SCRIPT_DIR%.venv-win\Scripts\pythonw.exe" (
    start "" "%SCRIPT_DIR%.venv-win\Scripts\pythonw.exe" -m pdf_signer %*
) else if exist "%SCRIPT_DIR%.venv-win\Scripts\python.exe" (
    "%SCRIPT_DIR%.venv-win\Scripts\python.exe" -m pdf_signer %*
) else (
    python -m pdf_signer %*
)
