@echo off
setlocal enabledelayedexpansion
title Smart Beam BOM v2 - SolidCraft Runner

echo ============================================================
echo   Smart Beam BOM v2 - SolidCraft (.sc / .step) Runner
echo ============================================================
echo.

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"

:: 1. Locate Python (system python, py launcher, or Fusion 360's bundled Python)
set "PY_EXE="
where python >nul 2>&1 && (
    python --version >nul 2>&1 && set "PY_EXE=python"
)
if not defined PY_EXE (
    for /f "delims=" %%p in ('dir /b /ad /o-d "%LOCALAPPDATA%\Autodesk\webdeploy\production" 2^>nul') do (
        if not defined PY_EXE (
            if exist "%LOCALAPPDATA%\Autodesk\webdeploy\production\%%p\Python\python.exe" (
                set "PY_EXE=%LOCALAPPDATA%\Autodesk\webdeploy\production\%%p\Python\python.exe"
            )
        )
    )
)

if not defined PY_EXE (
    echo ERROR: No Python installation found.
    echo Please install Python 3 from https://www.python.org/downloads/ (or Autodesk Fusion 360).
    pause
    exit /b 1
)

:: 2. Get input .sc / .step / .json file (drag-and-drop onto this .bat, or prompt)
set "INPUT_FILE=%~1"
if "%INPUT_FILE%"=="" (
    echo Tip: You can drag and drop any .sc or .step file directly onto this script!
    echo.
    set /p "INPUT_FILE=Enter path to SolidCraft (.sc / .step / .json) file: "
)
:: Strip surrounding quotes
set "INPUT_FILE=%INPUT_FILE:"=%"

if not exist "%INPUT_FILE%" (
    echo ERROR: File not found: "%INPUT_FILE%"
    pause
    exit /b 1
)

echo Using Python: %PY_EXE%
echo Processing:   %INPUT_FILE%
echo.

"%PY_EXE%" "%SCRIPT_DIR%\cli.py" "%INPUT_FILE%"

echo.
if %ERRORLEVEL% equ 0 (
    echo ============================================================
    echo   DONE! Reports and Shop Drawings saved to your Desktop.
    echo ============================================================
) else (
    echo Finished with error code %ERRORLEVEL%.
)
echo.
pause
