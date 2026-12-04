![GitHub all releases](https://img.shields.io/github/downloads/he80/Fusion360-Smart-Wood-BOM/total?style=for-the-badge&label=Downloads&color=success)
![GitHub repo size](https://img.shields.io/github/repo-size/he80/Fusion360-Smart-Wood-BOM?style=for-the-badge&color=blue)
![GitHub views](https://komarev.com/ghpvc/?username=he80-Fusion360-Smart-Wood-BOM&label=Views&color=orange&style=for-the-badge)

# Smart Beam BOM, Weight/CoG Estimator & Shop-Drawing Generator (v2.2)

A unified, CAD-agnostic **Beam Cut-List, Weight/CoG & Cost Estimator, 3D Flat Horizontal Layout Generator, 1D Stock Nesting Optimizer, and Shop-Drawing Packet Suite** for outdoor furniture and structural fabrication (**wood, steel, and aluminum**).

Supports **Autodesk Fusion 360** (Python Add-In) and **SolidCraft** (native WebAssembly Plugin + CLI / STEP B-Rep bridge) with full feature parity across both CAD platforms.

<p align="center">
  <img src="assets/demo.gif" alt="Smart Beam BOM v2.0 Animated Demo" width="100%" />
</p>

---

## Architecture: Decoupled Core + Dual CAD Adapters

```
Fusion360-Smart-Wood-BOM-main/
├── SmartWoodBOM.manifest          # Autodesk Fusion 360 Add-In manifest (v2.0)
├── SmartWoodBOM.py                # Fusion 360 Add-In entry point & tabbed Command Dialog UI
├── cli.py                         # Standalone CLI for SolidCraft (.sc / script.json / .step)
├── beam_bom/                      # Shared CAD-Agnostic Core Engine (pure Python stdlib)
│   ├── config.py                  # Material catalog (densities, pricing modes, stock lengths), persistence
│   ├── schema.py                  # Unified dataclasses & deterministic JSON snapshot schema
│   ├── geometry.py                # 3D OBB alignment (L horizontal, flat wide face b on XY, thickness a on Z),
│   │                              # beam aspect-ratio classification, Net vs. Rough length, 2D silhouettes
│   ├── features.py                # Left/Right end angles & radii with FULL vs. PARTIAL width detection,
│   │                              # Chirality (LH/RH) mirror detection, cutouts/notches/mortises, holes & fasteners
│   ├── bom.py                     # Grouping (LH/RH split), true B-Rep weight & CoG, coating area, pricing, Saw Stop-Block sort
│   ├── nesting.py                 # 1D Best-Fit Decreasing stock optimizer, auto-downsizing, offcuts & waste %
│   ├── diff.py                    # Revision Delta Check against prior project_snapshot.json
│   ├── pipeline.py                # End-to-end orchestrator writing timestamped deliverable folder
│   ├── adapters/
│   │   ├── fusion_adapter.py      # Thin Fusion B-Rep extractor (components + standalone bodies, world transforms)
│   │   ├── fusion_layout.py       # New Fusion Design flat-layout generator (flat on wide side, L horizontal + callouts)
│   │   └── solidcraft_adapter.py  # SolidCraft CLI eval + pure-Python ISO 10303-21 STEP B-Rep parser
│   └── exporters/
│       ├── csv_exporter.py        # Flat Cut List CSV + Supplier Purchase Order CSV
│       ├── xlsx_exporter.py       # Multi-tab styled Excel (.xlsx) with live INDEX/MATCH & SUM formulas
│       ├── svg_exporter.py        # Stacked 2D Workshop Cut-Sheet, 1D Cutting Map & Printable QR Cut Tags (SVG)
│       ├── pdf_exporter.py        # Multi-page vector Workshop Shop Packet PDF + Clean Supplier PO PDF
│       ├── dxf_exporter.py        # 1:1 mm CNC Profiles DXF (CUT, HOLES, SIDE_PROFILE, CENTERLINES, DIMENSIONS, ANNOTATION)
│       └── qr_mini.py             # Pure-Python ISO/IEC 18004 QR Code encoder for cut tags
└── tests/
    └── test_suite.py              # Comprehensive end-to-end verification suite
```

---

## Key Capabilities

1. **Flat-Side Horizontal Orientation & New Fusion Drawing Layout**
   - Every beam (whether a Component occurrence or standalone Body, at any 3D tilt or sub-assembly depth) is aligned to its local OBB frame: **longest edge ($L$) horizontal along $+X$**, **widest planar face ($b$) flat on XY**, **thickness ($a$) up along $+Z$**.
   - Creates a **new Fusion 360 Design** stacking unique beams (with Qty labels, or all instances if toggled) flat on the XY plane, with sketch callouts right beside each beam.
2. **End Angles & End Radii — Indicated on the Side Where They Appear + `"partial"` Detection**
   - Detects square cuts ($90^\circ$), miters, bevels, compound angles, corner fillets, and bullnose radii separately on the **Left End** and **Right End** of each horizontal beam.
   - Measures the feature's span across beam width $b$: any angle or radius that does **not** span the entire width of the beam is automatically flagged **`partial`** (e.g., `45° (partial)` or `R20 (partial)`) in Excel, CSV, SVG, PDF, DXF, and Fusion sketch callouts — anchored to the exact end and corner (`top` / `bottom` / `center`) where it appears.
3. **Chirality (LH / RH) Mirror Detection**
   - Uses rigid $SO(3)$ box-symmetry canonicalization vs. mirror reflection so asymmetric miters, partial corner radii, or offset notches are never mis-grouped or cut backward (paired automatically as `B03-LH` / `B03-RH`).
4. **True B-Rep Weight, CoG, Coating Area & Fastener Schedule**
   - Computes exact weight (`actual B-Rep volume × material density`) so hollow steel/aluminum tubes (RHS/SHS) and deeply notched timbers are weighed accurately.
   - Marks longitudinal **Center of Gravity (CoG)** balance crosshairs on heavy beams ($> 25\text{ kg}$).
   - Aggregates **Surface Finish / Coating Area ($\text{m}^2$)** per material (stain/sealer liters for wood; galvanizing/powder-coat $\text{m}^2$ for steel & aluminum).
   - Detects through-holes, blind holes, countersinks, and counterbores to generate an estimated **Fastener/Bolt Schedule**.
5. **1D Linear Stock Nesting, Saw Stop-Block Sort & Revision Diffing**
   - Best-Fit Decreasing packing into material-specific standard stock lengths (e.g., 2.4 m–6.0 m lumber or 6.0 m steel/aluminum bars) with saw kerf, auto-downsizing, reusable offcuts, and waste %.
   - **Revision Delta Check** compares against any prior `project_snapshot.json` to flag **ADDED**, **MODIFIED**, and **REMOVED** beams before cutting.
6. **Multi-Format Export Suite** (all written into a timestamped folder)
   - `*_Cut_List.csv` — Flat workshop BOM CSV
   - `*_BOM_Workbook.xlsx` — 6-tab styled Excel workbook with live formulas (editable `Price & Density` tab updates all weights & costs dynamically!)
   - `*_Workshop_Shop_Packet.pdf` — Multi-page vector PDF (Executive BOM & Coating Summary, 1D Stock Cutting Map, Stacked 2D Dimensioned Beam Drawings with side-thickness profiles, Printable Part ID / QR Cut Tags)
   - `*_Workshop_CutSheet.svg`, `*_1D_Cutting_Map.svg`, `*_QR_Cut_Tags.svg` — Scalable vector shop sheets
   - `*_Supplier_PO.csv` & `*_Supplier_PO.pdf` — Clean raw-stock vendor order sheets (no internal workshop drawings)
   - `*_CNC_Profiles_1to1.dxf` — 1:1 mm layered DXF (`CUT`, `HOLES`, `SIDE_PROFILE`, `CENTERLINES`, `DIMENSIONS`, `ANNOTATION`)
   - `*_snapshot.json` — Revision baseline snapshot

---

## Installation & Usage

### Option A: 1-Line Automatic Install (Windows — Fastest!)
Open **PowerShell** and run:
```powershell
irm https://raw.githubusercontent.com/he80/Fusion360-Smart-Wood-BOM/main/install.ps1 | iex
```
It downloads the latest release, preserves any saved settings, and installs directly into Fusion 360's Add-Ins folder.

### Option B: 1-Click Installer from Source ZIP (Windows & Mac)
1. Download **Source code (zip)** from the [Releases page](https://github.com/he80/Fusion360-Smart-Wood-BOM/releases).
2. Unzip it and double-click:
   - **Windows:** `Install_Windows.bat` *(to remove later, run `Uninstall_Windows.bat`)*
   - **Mac:** `Install_Mac.command`
3. Open (or restart) **Autodesk Fusion 360** -> **Utilities -> Scripts and Add-Ins -> Add-Ins -> SmartWoodBOM -> Run** (check **Run on Startup**).
4. Click **Smart Beam BOM & Drawings** on the **Utilities** toolbar.
   - **Tip:** Select any **assembly** or **sub-assembly** and all nested child components & bodies are included automatically — or leave the selection empty to process the entire visible design!

### Option C: Manual Fusion 360 Install
Copy the unzipped folder (renamed to `SmartWoodBOM`) to:
- **Windows:** `%appdata%\Autodesk\Autodesk Fusion 360\API\AddIns\SmartWoodBOM`
- **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/SmartWoodBOM`

---

### SolidCraft Desktop — Native 1-Click Install from GitHub URL! (v2.2 Full Fusion Parity)
This repository ships a native, sandboxed **WebAssembly (`craft:plugin@0.2.0`) SolidCraft plugin** with full Autodesk Fusion option parity, **3D Flat Horizontal Beam Layout + XY Sketch Callouts**, a live docked **Smart Beam BOM** panel with one-click toolbar actions, and automatic update checks:

1. Open **SolidCraft** -> **Preferences > Plugins** (or **File > Plugins…**).
2. Click **Install from URL…** and paste:
   ```text
   https://github.com/he80/Fusion360-Smart-Wood-BOM
   ```
   *(Already installed v2.1.0? Click **Check for updates** -> **Update to 2.2.0** in **Preferences > Plugins**!)*
3. Click **Review package**, choose your preferred **`exports`** folder for Excel/PDF/SVG/DXF/CSV outputs, and click **Install** (no restart needed!).
4. Run from **either** the **Smart Beam BOM** docked panel toolbar **or** **Model tab -> Plugins -> Smart Beam BOM**:
   - **Flatten & Export All (`run-bom`)** — Full Fusion-parity dialog (Project Name, 3D Flat Horizontal Layout + Sketch Callouts, Unique vs. All instances, Aspect-Ratio filter, Rough vs. Net length + allowance, Smart Snap increment, Saw Stop-Block Sort, Material/Currency/Kerf/Price overrides, and individual toggles for `.xlsx`, `.csv`, multi-page Workshop Shop Packet `.pdf`, `.svg` Cut-Sheet & 1D Map, Supplier PO `.csv` & `.pdf`, 1:1 CNC `.dxf`, and Revision `.json` snapshot).
   - **Flatten Beams (3D) (`flatten-beams`)** — Copies every beam flat onto the XY plane (`Z = 0`) with its widest face `b` flat and longest side `L` horizontal along `+X`, stacked neatly below your assembly with XY sketch labels and side-specific Left/Right end angle & radius callouts (`partial` flagged).
   - **Analyze (`analyze` / `Refresh BOM`)** — Populates the live docked **Smart Beam BOM** table (Part ID, Qty, LH/RH, Material, Length, `b x a`, Left/Right Ends, Partial?, Unit kg).

*(You can also drag-and-drop any `.sc` or `.step` file onto `Run_SolidCraft_BOM.bat`, or run `python cli.py path/to/assembly.sc` for the Python CLI pipeline.)*

---

## Screenshots

<img width="1912" height="922" alt="image" src="https://github.com/user-attachments/assets/8bbb5ffe-5345-4014-bd47-95a6f4ded31f" />
<img width="302" height="207" alt="image" src="https://github.com/user-attachments/assets/ba929285-256f-4682-bd66-1cdd53dce0d4" />
<img width="1902" height="911" alt="image" src="https://github.com/user-attachments/assets/401fc3ae-a781-4873-bac9-5801410236ec" />
<img width="1165" height="332" alt="image" src="https://github.com/user-attachments/assets/8047bc17-1077-4f86-86cc-6e6e934db5d0" />
<img width="1326" height="296" alt="image" src="https://github.com/user-attachments/assets/8e3c7da9-e7b8-492e-ba64-be986516bf6e" />
<img width="902" height="378" alt="image" src="https://github.com/user-attachments/assets/bc14b5f1-2fb8-41ad-b077-e737c7029800" />
<img width="1384" height="171" alt="image" src="https://github.com/user-attachments/assets/da7180cc-77ce-4be7-899f-21b045ffc5e0" />

---

## License
MIT License — free to use and modify.
