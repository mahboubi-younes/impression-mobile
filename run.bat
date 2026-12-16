@echo off
chcp 65001 >nul
REM ============================================================================
REM  Impression Mobile - Lanceur Windows en un clic
REM  Cree par Younes Mahboubi
REM  Copyright (c) 2026 Younes Mahboubi. All rights reserved.
REM ============================================================================
cd /d "%~dp0"

echo ============================================================
echo   IMPRESSION MOBILE - Imprimez et numerisez simplement
echo   Cree par Younes Mahboubi
echo ============================================================
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo [ERREUR] Python n'est pas installe ou n'est pas dans le PATH.
    echo Telechargez Python 3.10+ depuis https://www.python.org/downloads/
    echo et cochez "Add Python to PATH" lors de l'installation.
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Creation de l'environnement virtuel Python...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERREUR] Impossible de creer l'environnement virtuel.
        pause
        exit /b 1
    )

    echo [2/3] Installation des dependances requises...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERREUR] Echec de l'installation des dependances.
        pause
        exit /b 1
    )
) else (
    ".venv\Scripts\python.exe" -c "import customtkinter, flask, waitress, qrcode, fitz, win32print" >nul 2>&1
    if errorlevel 1 (
        echo [MAJ] Mise a jour des dependances...
        ".venv\Scripts\python.exe" -m pip install -r requirements.txt
        if errorlevel 1 (
            echo [ERREUR] Echec de la mise a jour des dependances.
            pause
            exit /b 1
        )
    )
)

echo [3/3] Demarrage d'Impression Mobile...
echo.
".venv\Scripts\python.exe" -m kiosk.app
if errorlevel 1 (
    echo.
    echo [ERREUR] L'application s'est fermee avec une erreur.
    pause
    exit /b 1
)
