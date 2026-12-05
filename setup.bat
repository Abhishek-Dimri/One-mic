@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   OneMic Studio - Automated Setup
echo ============================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.10+ from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)

echo [1/3] Installing Python dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

echo.
echo [2/3] Checking VB-Audio Virtual Cable...
python -c "import sounddevice as sd; devs = sd.query_devices(); found = any('CABLE Input' in d['name'] for d in devs); print('      VB-Audio Virtual Cable: FOUND' if found else '      [WARNING] VB-Audio Virtual Cable NOT found! Download from https://vb-audio.com/Cable/')"

echo.
echo [3/3] Creating Desktop shortcut...
powershell -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1"

echo.
echo ============================================
echo   Setup Complete!
echo   Launch from your Desktop shortcut "OneMic"
echo   or double-click OneMic.bat
echo ============================================
pause
