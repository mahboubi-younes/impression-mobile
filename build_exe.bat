@echo off
chcp 65001 >nul
REM ============================================================================
REM  Impression Mobile - Construction de l'executable Windows (.exe)
REM  Cree par Younes Mahboubi
REM ============================================================================
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creation de l'environnement virtuel...
    python -m venv .venv
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

echo Installation de PyInstaller...
".venv\Scripts\python.exe" -m pip install pyinstaller

echo Generation de ImpressionMobile.exe...
".venv\Scripts\pyinstaller.exe" --noconfirm --clean print_kiosk.spec
if errorlevel 1 (
    echo [ERREUR] La generation de l'executable a echoue.
    pause
    exit /b 1
)

echo.
echo [SUCCES] Executable genere dans : dist\ImpressionMobile.exe
pause
