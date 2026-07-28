@echo off
cd /d "%~dp0"
echo === EhViewer Windows Port - Install ===
echo.

if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
)

echo Activating venv and installing dependencies...
call .venv\Scripts\activate.bat
pip install -r requirements.txt
echo.
echo === Installation complete ===
echo Run "run.cmd" to start the application.
pause
