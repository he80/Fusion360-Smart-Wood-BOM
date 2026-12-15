@echo off
setlocal enabledelayedexpansion
title Smart Beam BOM v2 - Fusion 360 1-Click Installer

echo ============================================================
echo   Smart Beam BOM v2 - Autodesk Fusion 360 Installer
echo ============================================================
echo.

set "SRC_DIR=%~dp0"
if "%SRC_DIR:~-1%"=="\" set "SRC_DIR=%SRC_DIR:~0,-1%"

set "ADDINS_DIR=%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns"
set "DEST_DIR=%ADDINS_DIR%\SmartWoodBOM"

if not exist "%ADDINS_DIR%" (
    echo Creating Fusion 360 AddIns folder...
    mkdir "%ADDINS_DIR%"
)

:: Preserve existing user settings if upgrading
set "SAVED_CFG="
if exist "%DEST_DIR%\smart_wood_bom_settings.json" (
    set "SAVED_CFG=%TEMP%\smart_wood_bom_settings_backup.json"
    copy /Y "%DEST_DIR%\smart_wood_bom_settings.json" "!SAVED_CFG!" >nul
    echo Preserving your existing settings...
)

:: Clean previous installation
if exist "%DEST_DIR%" (
    echo Updating existing SmartWoodBOM add-in...
    rmdir /S /Q "%DEST_DIR%"
)
mkdir "%DEST_DIR%"

echo Copying add-in files to:
echo   %DEST_DIR%
echo.

copy /Y "%SRC_DIR%\SmartWoodBOM.py" "%DEST_DIR%\" >nul
copy /Y "%SRC_DIR%\SmartWoodBOM.manifest" "%DEST_DIR%\" >nul
copy /Y "%SRC_DIR%\cli.py" "%DEST_DIR%\" >nul
if exist "%SRC_DIR%\README.md" copy /Y "%SRC_DIR%\README.md" "%DEST_DIR%\" >nul
if exist "%SRC_DIR%\LICENSE" copy /Y "%SRC_DIR%\LICENSE" "%DEST_DIR%\" >nul

xcopy /E /I /Y /Q "%SRC_DIR%\beam_bom" "%DEST_DIR%\beam_bom" >nul
if exist "%SRC_DIR%\resources" xcopy /E /I /Y /Q "%SRC_DIR%\resources" "%DEST_DIR%\resources" >nul

:: Remove any __pycache__ folders copied over
for /d /r "%DEST_DIR%" %%d in (__pycache__) do (
    if exist "%%d" rmdir /S /Q "%%d"
)

:: Restore saved settings if present
if defined SAVED_CFG (
    if exist "!SAVED_CFG!" (
        copy /Y "!SAVED_CFG!" "%DEST_DIR%\smart_wood_bom_settings.json" >nul
        del /Q "!SAVED_CFG!" >nul
    )
)

echo ============================================================
echo   INSTALLED SUCCESSFULLY!
echo ============================================================
echo.
echo Next steps in Autodesk Fusion 360:
echo   1. Open (or restart) Fusion 360.
echo   2. Go to Utilities ^> Scripts and Add-Ins ^> Add-Ins tab.
echo   3. Select "SmartWoodBOM", check "Run on Startup", and click "Run".
echo   4. Click "Smart Beam BOM & Drawings" on the Utilities toolbar!
echo.
pause
