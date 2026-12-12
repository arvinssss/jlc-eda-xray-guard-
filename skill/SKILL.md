---
name: jlc-eda-xray-guard
description: Model-agnostic, zero-dependency Python CLI & optional C++20 SIMD SDK for EasyEDA Pro (.eprj3 / .epcb2 / .esch2 / .epro2) 10-gate PCB verification, 6-hop isomorphism, SCH-vs-PCB netlist reconciliation, isolated native DRC, interactive reports, and 3D stackup views.
---

# JLC EDA X-Ray Guard — Universal Agent Skill

## Core Principle (CLI + Python SDK First · Model-Agnostic · Zero Boilerplate)
Drive `jlc-xray-guard` directly via local shell commands or `import jlc_xray_guard` in Python. Zero MCP servers, zero IDE plugin lock-in, zero third-party pip dependencies, strict machine-readable JSON output, and deterministic exit codes (`0 = PASS`, `2 = FAIL`, `4 = UNKNOWN / NOT_BUILT`).

If `jlc-xray-guard` is not on `PATH`, run `PYTHONPATH=src python3 -m jlc_xray_guard ...` (or `$env:PYTHONPATH="$PWD\src"; py -X utf8 -m jlc_xray_guard ...` on Windows PowerShell).

Never declare a PCB layout or revision clean without verifiable command output.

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

3. **Optional Sub-5 ms C++20 Continuous Clearance & Pour Audit**
   ```bash
   jlc-xray-guard native-audit <project_path> --json
   ```
   - Returns exit `4` if not yet compiled; compile cross-platform (Windows/Linux/macOS) with `python native/build.py` (never required for pure-Python steps).

4. **Isolated Official EasyEDA Pro Native DRC Sign-Off**
   ```bash
   jlc-xray-guard drc <project_path> --json
   ```
   - Clones project into temp storage before launching headless `lceda-pro`. Strictly interpret `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN`.

5. **Human Visual Handoff (Zero-CDN Single-File HTML Exports)**
   ```bash
   jlc-xray-guard report <project_path> -o out/report.html   # 10-gate + live threshold sliders + SCH diff
   jlc-xray-guard view3d <project_path> -o out/board3d.html  # Universal 3D exploded stackup + net pulse
   jlc-xray-guard bundle <project_path> -o out/review.html   # 2D X-Ray studio + 2x2 diff + virtual DMM
   ```
