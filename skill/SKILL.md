---
name: jlc-eda-xray-guard
description: Model-agnostic, zero-dependency Python CLI & optional C++20 SIMD SDK for EasyEDA Pro (.eprj3 / .epcb2 / .esch2 / .epro2) 15-gate PCB verification, physical copper connectivity, 6-hop isomorphism, SCH-vs-PCB netlist reconciliation, live v4.1 EasyEDA Pro automation, isolated native DRC, interactive reports, and 3D stackup views.
---

# JLC EDA X-Ray Guard — Universal Agent Skill

## Core Principle (CLI + Python SDK First · Model-Agnostic · Zero Boilerplate)
Drive `jlc-xray-guard` directly via local shell commands or `import jlc_xray_guard` in Python. Zero MCP servers, zero IDE plugin lock-in, zero third-party pip dependencies, strict machine-readable JSON output, and deterministic exit codes (`0 = PASS`, `2 = FAIL`, `4 = UNKNOWN / NOT_BUILT`).

If `jlc-xray-guard` is not on `PATH`, run `PYTHONPATH=src python3 -m jlc_xray_guard ...` (or `$env:PYTHONPATH="$PWD\src"; py -X utf8 -m jlc_xray_guard ...` on Windows PowerShell).

Never declare a PCB layout or revision clean without verifiable command output.

## Hard Engineering Red Lines
- **No Traditional Auto-Placers / Auto-Routers & No One-Click Black-Box Generation**: Never use Freerouting, EDA built-in auto-placement/auto-routing, or any end-to-end one-click schematic-to-Gerber generator. Every stage must produce frozen, auditable artifacts.
- **Post-Schematic Electrical Triage & Partitioned 4-Step Layout Sign-Off**: Classify sub-circuits into **P0 Critical** (switching power loops, high-current/Kelvin sense, crystals, high-speed/differential pairs, sensitive sensors), **P1 Structural** (MCU fanout, buses, edge connectors), and **P2 Flexible** (LEDs, buttons) before placement. Verify every critical zone via **multi-script gates → senior LLM review → high-res zoomed close-up screenshots → human sign-off** before freezing.
- **No Local Patching on Structural Failure (`REBUILD_FROM_ZERO`)**: Never locally patch traces or nudge parts on a structurally bad layout/routing. If `jlc-xray-guard quality <project_path> --json` returns `REBUILD_FROM_ZERO` (`allow_local_patch = false`, exit `2`), keep the frozen schematic and rebuild PCB placement/routing cleanly from scratch.

## Standard Closed-Loop Verification Procedure

0. **Environment Self-Check (Official `lceda-pro` + Optional C++20 Engine)**
   ```bash
   jlc-xray-guard doctor
   ```

1. **15-Gate Offline Audit + Physical Connectivity + 6-Hop Isomorphism (`< 500 ms`, Read-Only)**
   ```bash
   jlc-xray-guard audit <project_path> --json
   ```
   - Checks 15 hard rules: `GEOM-ORTHO-90`, `GEOM-ACUTE-TRAP`, `GEOM-NON-OCTILINEAR`, `GEOM-NARROW-TRACE`, `TOPO-SAME-NET-OVERLAP`, `TOPO-DANGLING-STUB`, `GEOM-VIA-ANNULAR-WALL`, `GEOM-EDGE-CLEARANCE`, `GEOM-VIA-IN-PAD`, `TOPO-UNCONNECTED-NET` (including thermal-relief spokes & pours), `TOPO-UNPOURED-OUTLINE`, `GEOM-CLEARANCE-SHORT`, `GEOM-CLEARANCE` (signal & power/HV rail floors), `GEOM-DRILL-COLLISION`, and `ISO-6HOP`.
   - Override board-house DFM rules on demand (`--via-annular`, `--via-wall`, `--edge-clearance`, `--min-trace-warn`, `--min-trace-error`, `--same-net-overlap`, `--min-clearance`, `--power-clearance`, `--snap-eps`).
   - Only pass `--allow-diff` (e.g., `U_M*.9`) after explicit confirmation of an intentional single-channel shared peripheral.

2. **Offline Schematic ↔ PCB Pin-by-Pin Netlist Reconciliation (`~20–500 ms`)**
   ```bash
   jlc-xray-guard schdiff <project_dir> --json
   ```
   - Parses `.esch2` directly and checks every `(ref, pin)` net against PCB pads (including `SCH-PCB-DUPLICATE-PIN-CONFLICT`) without opening the GUI.

3. **Offline L1/L2 Forward Placement Courtyard Gate (`< 500 ms`, Returns Orthogonal `push` Vectors)**
   ```bash
   jlc-xray-guard layout-check <project_path> --json
   ```
   - Checks `layer48` body collisions + `layer3` pure silk-box clearance (`>= 0.10 mm`) + pad-under-body; use returned `push` vectors to resolve placement overlaps deterministically before routing.

4. **6-Pillar Layout & Routing Excellence Gate (`REBUILD_FROM_ZERO` Enforcer)**
   ```bash
   jlc-xray-guard quality <project_path> --json
   ```
   - Evaluates signal detour ratio (`Q1`), point-to-point via discipline (`Q2`), inner poured reference-plane integrity (`Q3`), diff-pair/crystal/buck span geometry (`Q4`), routing geometric hygiene (`Q5`), and placement congestion (`Q6`). Returns `EXCELLENT_PASS` (exit `0`) or `REBUILD_FROM_ZERO` (`allow_local_patch = false`, exit `2`) — never locally patch a board that fails structural excellence.

5. **Pre-Tapeout Swiss-Army Finishing Micro-Tools (`finishing` · Single `Ctrl+Z` Undoable, 0 Native DRC)**
   ```bash
   jlc-xray-guard finish silk <project_dir> --mode dense_minimal --live --json     # Factory-grade Silkscreen V2
   jlc-xray-guard finish pin-labels <project_dir> --live --json                    # Connector pin-function labels
   jlc-xray-guard finish stitch-vias <project_dir> --pitch 4.0 --live --json       # Collision-free GND Faraday vias
   jlc-xray-guard finish art <project_dir> --side bottom --preview out/art.png --live --json # 4-tone ENIG anime art
   ```

6. **Live EasyEDA Pro v4.1 Automation & Pre-Tapeout Master Gate (`live_commander`)**
   ```bash
   jlc-xray-guard do "画布标红所有错件" --project <project_dir> --json
   jlc-xray-guard do "分屏对照原理图和PCB，定位到 U1" --project <project_dir> --json
   jlc-xray-guard do "X光单层聚焦顶层" --project <project_dir> --json
   jlc-xray-guard do "极简丝印" --project <project_dir> --json
   jlc-xray-guard do "给接插件自动排针贴标" --project <project_dir> --json
   jlc-xray-guard do "一键打地孔阵" --project <project_dir> --json
   jlc-xray-guard do "背面加个二次元痛板" --project <project_dir> --json
   jlc-xray-guard do "跑一遍投板前总闸门检查" --project <project_dir> --json
   ```

5. **Optional Multi-Physics Numerical Simulation Lab (`Thermal / Laplace IR-Drop / EMI FDTD / SPICE`)**
   ```bash
   jlc-xray-guard sim <project_path> -o out/sim_lab.html --json
   ```

6. **Optional Sub-5 ms C++20 Continuous Clearance & Pour Audit**
   ```bash
   jlc-xray-guard native-audit <project_path> --json
   ```
   - Returns exit `4` if not yet compiled; compile cross-platform (Windows/Linux/macOS) with `python native/build.py`.

7. **Controlled EasyEDA Pro Execution, LCSC Lookup & Manufacturing Pack (`eda_exec`)**
   ```bash
   jlc-xray-guard lint <script.js> --json                    # ~5 ms offline eda.* API check (anti-hallucination)
   jlc-xray-guard invoke <script.js> --project <eprj3> --json # auto-lints first, isolated temp clone by default
   jlc-xray-guard lcsc C82351 --json                         # online LCSC part/footprint/pins query
   jlc-xray-guard pack <project_dir> -o out/fab --json       # Gerber/BOM/CPL export + SHA-256 check
   jlc-xray-guard drc <project_dir> --json                   # isolated official headless DRC
   ```
   - Strictly interpret `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN`.

8. **Human Visual Handoff (Zero-CDN Single-File HTML Exports & Live Bidirectional Studio)**
   ```bash
   jlc-xray-guard studio --root <projects_dir>               # Bidirectional live sync with EasyEDA Pro
   jlc-xray-guard report <project_path> -o out/report.html   # Audit gates + live threshold sliders + SCH diff
   jlc-xray-guard view3d <project_path> -o out/board3d.html  # Universal 3D exploded stackup + net pulse
   jlc-xray-guard bundle <project_path> -o out/review.html   # 2D X-Ray studio + 2x2 diff + virtual DMM
   ```
