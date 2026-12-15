#!/bin/bash
set -e

echo "============================================================"
echo "  Smart Beam BOM v2 - Autodesk Fusion 360 macOS Installer"
echo "============================================================"

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
ADDINS_DIR="$HOME/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns"
DEST_DIR="$ADDINS_DIR/SmartWoodBOM"

mkdir -p "$ADDINS_DIR"

# Preserve existing user settings if upgrading
SAVED_CFG=""
if [ -f "$DEST_DIR/smart_wood_bom_settings.json" ]; then
    SAVED_CFG="/tmp/smart_wood_bom_settings_backup.json"
    cp "$DEST_DIR/smart_wood_bom_settings.json" "$SAVED_CFG"
    echo "Preserving your existing settings..."
fi

rm -rf "$DEST_DIR"
mkdir -p "$DEST_DIR"

cp "$SRC_DIR/SmartWoodBOM.py" "$DEST_DIR/"
cp "$SRC_DIR/SmartWoodBOM.manifest" "$DEST_DIR/"
cp "$SRC_DIR/cli.py" "$DEST_DIR/"
[ -f "$SRC_DIR/README.md" ] && cp "$SRC_DIR/README.md" "$DEST_DIR/"
[ -f "$SRC_DIR/LICENSE" ] && cp "$SRC_DIR/LICENSE" "$DEST_DIR/"
cp -R "$SRC_DIR/beam_bom" "$DEST_DIR/beam_bom"
[ -d "$SRC_DIR/resources" ] && cp -R "$SRC_DIR/resources" "$DEST_DIR/resources"

find "$DEST_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true

if [ -n "$SAVED_CFG" ] && [ -f "$SAVED_CFG" ]; then
    cp "$SAVED_CFG" "$DEST_DIR/smart_wood_bom_settings.json"
    rm -f "$SAVED_CFG"
fi

echo ""
echo "INSTALLED SUCCESSFULLY to:"
echo "  $DEST_DIR"
echo ""
echo "Next steps in Autodesk Fusion 360:"
echo "  1. Open (or restart) Fusion 360."
echo "  2. Go to Utilities > Scripts and Add-Ins > Add-Ins tab."
echo "  3. Select 'SmartWoodBOM', check 'Run on Startup', and click 'Run'."
echo ""
read -p "Press Enter to close..."
