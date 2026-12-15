---
name: jlc-eda-xray-guard
description: Model-agnostic, zero-dependency Python CLI & optional C++20 SIMD SDK for EasyEDA Pro (.eprj3 / .epcb2 / .esch2 / .epro2) 10-gate PCB verification, 6-hop isomorphism, SCH-vs-PCB netlist reconciliation, isolated native DRC, interactive reports, and 3D stackup views.
---

# JLC EDA X-Ray Guard — Universal Agent Skill

## Core Principle (CLI + Python SDK First · Model-Agnostic · Zero Boilerplate)
Drive `jlc-xray-guard` directly via local shell commands or `import jlc_xray_guard` in Python. Zero MCP servers, zero IDE plugin lock-in, zero third-party pip dependencies, strict machine-readable JSON output, and deterministic exit codes (`0 = PASS`, `2 = FAIL`, `4 = UNKNOWN / NOT_BUILT`).

If `jlc-xray-guard` is not on `PATH`, run `PYTHONPATH=src python3 -m jlc_xray_guard ...` (or `$env:PYTHONPATH="$PWD\src"; py -X utf8 -m jlc_xray_guard ...` on Windows PowerShell).

Never declare a PCB layout or revision clean without verifiable command output.

## Hard Engineering Red Lines
- **No Traditional Auto-Placers / Auto-Routers & No One-Click Black-Box Generation**: Never use Freerouting, EDA built-in auto-placement/auto-routing, or any end-to-end one-click schematic-to-Gerber generator. Every stage must produce frozen, auditable artifacts.
- **Post-Schematic Electrical Triage & Partitioned 4-Step Layout Sign-Off**: Classify sub-circuits into **P0 Critical** (switching power loops, high-current/Kelvin sense, crystals, high-speed/differential pairs, sensitive sensors), **P1 Structural** (MCU fanout, buses, edge connectors), and **P2 Flexible** (LEDs, buttons) before placement. Verify every critical zone via **multi-script gates → senior LLM review → high-res zoomed close-up screenshots → human sign-off** before freezing.

## Standard Closed-Loop Verification Procedure

0. **Environment Self-Check (Official `lceda-pro` + Optional C++20 Engine)**
   ```bash
   jlc-xray-guard doctor
   ```

1. **10-Gate Offline Audit + 6-Hop Isomorphism (`~15–320 ms`, Read-Only)**
   ```bash
   jlc-xray-guard audit <project_path> --json
   ```
   - Checks 10 hard rules: `GEOM-ORTHO-90`, `GEOM-ACUTE-TRAP`, `GEOM-NON-OCTILINEAR`, `GEOM-NARROW-TRACE`, `TOPO-SAME-NET-OVERLAP`, `TOPO-DANGLING-STUB`, `GEOM-VIA-ANNULAR-WALL`, `GEOM-EDGE-CLEARANCE`, `GEOM-VIA-IN-PAD`, and `ISO-6HOP`.
   - Override board-house DFM rules on demand (`--via-annular`, `--via-wall`, `--edge-clearance`, `--min-trace-warn`, `--min-trace-error`, `--same-net-overlap`, `--snap-eps`).
   - Only pass `--allow-diff` (e.g., `U_M*.9`) after the user confirms an intentional single-channel shared peripheral.

2. **Offline Schematic ↔ PCB Pin-by-Pin Netlist Reconciliation (`~20–500 ms`)**
   ```bash
   jlc-xray-guard schdiff <project_dir> --json
   ```
   - Parses `.esch2` directly and checks every `(ref, pin)` net against PCB pads without opening the GUI.

3. **Offline L1/L2 Forward Placement Courtyard Gate (`~50 ms`, Returns Orthogonal `push` Vectors)**
   ```bash
   jlc-xray-guard layout-check <project_path> --json
   ```
   - Checks `layer48` body collisions + `layer3` pure silk-box clearance (`>= 0.10 mm`) + pad-under-body; use returned `push` vectors to resolve placement overlaps deterministically before routing.

4. **Optional Multi-Physics Numerical Simulation Lab (`Thermal / Laplace IR-Drop / EMI FDTD / SPICE`)**
   ```bash
   jlc-xray-guard sim <project_path> -o out/sim_lab.html --json
   ```

5. **Optional Sub-5 ms C++20 Continuous Clearance & Pour Audit**
   ```bash
   jlc-xray-guard native-audit <project_path> --json
   ```
   - Returns exit `4` if not yet compiled; compile cross-platform (Windows/Linux/macOS) with `python native/build.py` (never required for pure-Python steps).

6. **Controlled EasyEDA Pro Execution, LCSC Lookup & Manufacturing Pack (`eda_exec`)**
   ```bash
   jlc-xray-guard lint <script.js> --json                    # ~5 ms offline eda.* API check (anti-hallucination)
   jlc-xray-guard invoke <script.js> --project <eprj3> --json # auto-lints first, isolated temp clone by default
   jlc-xray-guard lcsc C82351 --json                         # online LCSC part/footprint/pins query
   jlc-xray-guard pack <project_dir> -o out/fab --json       # Gerber/BOM/CPL export + SHA-256 check
   jlc-xray-guard drc <project_dir> --json                   # isolated official headless DRC
   ```
   - Strictly interpret `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN`.

7. **Human Visual Handoff (Zero-CDN Single-File HTML Exports)**
   ```bash
   jlc-xray-guard report <project_path> -o out/report.html   # 10-gate + live threshold sliders + SCH diff
   jlc-xray-guard view3d <project_path> -o out/board3d.html  # Universal 3D exploded stackup + net pulse
   jlc-xray-guard bundle <project_path> -o out/review.html   # 2D X-Ray studio + 2x2 diff + virtual DMM
   ```
