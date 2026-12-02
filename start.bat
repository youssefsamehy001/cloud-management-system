@echo off
rem Cloud Management System - double-click to start.
rem First run: creates the Python environment and installs the libraries.
title Cloud Management System
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo First run: setting up the Python environment. This takes about a minute...
    where python >nul 2>&1
    if errorlevel 1 (
        echo Python was not found. Install Python 3 and tick "Add python.exe to PATH".
        pause
        exit /b 1
    )
    python -m venv .venv
    if errorlevel 1 ( pause & exit /b 1 )
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 ( pause & exit /b 1 )
)

docker info >nul 2>&1
if errorlevel 1 (
    echo Docker is not running. Starting Docker Desktop...
    if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
    if exist "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe" start "" "%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
    echo The Docker pages will work as soon as Docker Desktop says "Engine running".
)

echo.
echo Starting Cloud Management System at http://127.0.0.1:5000
echo Keep this window open while you use the app. Close it to stop the app.
echo.
".venv\Scripts\python.exe" app.py
pause
