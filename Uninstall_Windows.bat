@echo off
title Smart Beam BOM - Uninstaller

set "DEST_DIR=%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\SmartWoodBOM"

if exist "%DEST_DIR%" (
    echo Removing SmartWoodBOM from Fusion 360 AddIns...
    rmdir /S /Q "%DEST_DIR%"
    echo Done! SmartWoodBOM has been uninstalled.
) else (
    echo SmartWoodBOM is not currently installed at:
    echo   %DEST_DIR%
)
echo.
pause
