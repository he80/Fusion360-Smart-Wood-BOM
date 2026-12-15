<#
.SYNOPSIS
    One-line Windows installer for Smart Beam BOM (Autodesk Fusion 360 Add-In).
.EXAMPLE
    irm https://raw.githubusercontent.com/he80/Fusion360-Smart-Wood-BOM/main/install.ps1 | iex
#>
$ErrorActionPreference = "Stop"

$repoZip = "https://github.com/he80/Fusion360-Smart-Wood-BOM/archive/refs/heads/main.zip"
$addInsDir = Join-Path $env:APPDATA "Autodesk\Autodesk Fusion 360\API\AddIns"
$destDir = Join-Path $addInsDir "SmartWoodBOM"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Smart Beam BOM - Fusion 360 Automatic Installer" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

if (-not (Test-Path $addInsDir)) {
    New-Item -ItemType Directory -Path $addInsDir -Force | Out-Null
}

# Preserve existing user settings on upgrade
$savedCfg = $null
$existingCfg = Join-Path $destDir "smart_wood_bom_settings.json"
if (Test-Path $existingCfg) {
    $savedCfg = Join-Path $env:TEMP "smart_wood_bom_settings_backup.json"
    Copy-Item $existingCfg $savedCfg -Force
    Write-Host "Preserving existing settings..." -ForegroundColor Yellow
}

$tmpRoot = Join-Path $env:TEMP ("SmartWoodBOM_Install_" + [guid]::NewGuid().ToString("N"))
$zipPath = Join-Path $tmpRoot "repo.zip"
New-Item -ItemType Directory -Path $tmpRoot -Force | Out-Null

try {
    Write-Host "Downloading latest Smart Beam BOM from GitHub..."
    Invoke-WebRequest -Uri $repoZip -OutFile $zipPath -UseBasicParsing

    Write-Host "Extracting files..."
    Expand-Archive -Path $zipPath -DestinationPath $tmpRoot -Force
    $extracted = Get-ChildItem -Path $tmpRoot -Directory | Where-Object { $_.Name -like "Fusion360-Smart-Wood-BOM*" } | Select-Object -First 1
    if (-not $extracted) {
        throw "Could not locate extracted SmartWoodBOM folder."
    }

    if (Test-Path $destDir) {
        Remove-Item -Path $destDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $destDir -Force | Out-Null

    foreach ($f in @("SmartWoodBOM.py", "SmartWoodBOM.manifest", "cli.py", "README.md", "LICENSE")) {
        $src = Join-Path $extracted.FullName $f
        if (Test-Path $src) { Copy-Item $src $destDir -Force }
    }
    Copy-Item (Join-Path $extracted.FullName "beam_bom") (Join-Path $destDir "beam_bom") -Recurse -Force
    $resSrc = Join-Path $extracted.FullName "resources"
    if (Test-Path $resSrc) { Copy-Item $resSrc (Join-Path $destDir "resources") -Recurse -Force }

    if ($savedCfg -and (Test-Path $savedCfg)) {
        Copy-Item $savedCfg $existingCfg -Force
        Remove-Item $savedCfg -Force
    }

    Write-Host ""
    Write-Host "INSTALLED SUCCESSFULLY!" -ForegroundColor Green
    Write-Host "Location: $destDir" -ForegroundColor Gray
    Write-Host ""
    Write-Host "Next steps in Autodesk Fusion 360:"
    Write-Host "  1. Open (or restart) Fusion 360."
    Write-Host "  2. Go to Utilities > Scripts and Add-Ins > Add-Ins tab."
    Write-Host "  3. Select 'SmartWoodBOM', check 'Run on Startup', and click 'Run'."
}
finally {
    if (Test-Path $tmpRoot) {
        Remove-Item -Path $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
