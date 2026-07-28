@echo off
cd /d "%~dp0"

if not exist ".venv" (
    echo Error: Virtual environment not found. Run install.cmd first.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
python app.py
