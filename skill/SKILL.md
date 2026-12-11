---
name: jlc-eda-xray-guard
description: Ultra-fast, zero-dependency Python CLI & SDK for EasyEDA Pro (.eprj3 / .epcb2 / .epro2) PCB verification, 6-hop multi-channel isomorphism checking, isolated native headless DRC, and interactive X-Ray review export.
---

# JLC EDA X-Ray Guard — Agent Workflow Skill

## Core Principle (Pure Python CLI/SDK · Zero Boilerplate)
Run direct local CLI commands (`jlc-xray-guard audit <path> --json`, ~230 ms on a 255-part 6-layer board) or import `jlc_xray_guard` directly in Python. Zero plugin setup, zero schema token bloat, 100% deterministic raw-geometry accuracy, and trivial to extend or customize on the fly.

Never declare a PCB layout or revision complete without machine-verifiable evidence.

## Standard Closed-Loop Procedure

1. **Millisecond Offline Audit (Direct CLI, Read-Only, ~15–250 ms)**
   ```bash
   jlc-xray-guard audit <project_path> --json
   ```
   Inspect `diagnostics[]`: each entry supplies exact `rule_id`, `layer`, `net`, `xy_mm`, `reason`, and `suggested_fix`.

2. **Multi-Channel Isomorphism Verification**
   - Verify `summary.iso_fatal_errors == 0` across replicated channels.
   - Only pass `--allow-diff` (e.g., `U_M*.9`) after confirming with the user that the asymmetry is an intentional shared peripheral.

3. **Fast Iterative Repair**
   - Fix reported `ERROR` items in priority order: `ISO-6HOP` wiring/value mismatches -> `GEOM-ORTHO-90` orthogonal bends -> warnings.
   - Re-run `jlc-xray-guard audit` after each edit (~0.2 s feedback loop) until `pass == true` (`exit code 0`).

4. **Isolated Official Native DRC Sign-Off**
   ```bash
   jlc-xray-guard drc <project_path> --json
   ```
   Interpret exit codes strictly: `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN` (never treat `UNKNOWN` as pass).

5. **Human Visual Handoff**
   ```bash
   jlc-xray-guard bundle <project_path> -o review.audit.html
   ```
