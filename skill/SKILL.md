---
name: jlc-eda-xray-guard
description: Deterministic EasyEDA Pro (.eprj3 / .epcb2 / .epro2) PCB verification guardrail, 6-hop multi-channel isomorphism checker, isolated native headless DRC runner, and interactive X-Ray review exporter.
---

# JLC EDA X-Ray Guard — Agent Workflow Skill

Use this skill whenever reviewing, validating, or iteratively fixing an EasyEDA Pro (`JLCEDA Pro`) PCB project.

## Core Principle (CLI-First)
Prefer direct local CLI invocation (`jlc-xray-guard audit <path> --json`, ~230 ms on a 255-part 6-layer board) over heavy MCP/plugin wrappers—zero IPC overhead, zero schema token bloat, 100% deterministic raw geometry accuracy. Treat MCP (`jlc-xray-guard mcp`) strictly as an optional adapter for shell-restricted hosts, and invoke official `lceda-pro --headless` only when native DRC sign-off or editor-side writes are required.

Never declare a PCB layout or revision complete without machine-verifiable evidence.

## Standard Closed-Loop Procedure

1. **Millisecond Offline Audit (Direct CLI, Read-Only, ~15–250 ms)**
   - Run:
     ```bash
     jlc-xray-guard audit <project_path> --json
     ```
   - Inspect `diagnostics[]`: each entry supplies exact `rule_id`, `layer`, `net`, `xy_mm`, `reason`, and `suggested_fix`.

2. **Multi-Channel Isomorphism Verification**
   - For replicated designs (multi-channel ESC, multi-phase VRM, multi-channel sensor arrays), verify `summary.iso_fatal_errors == 0`.
   - Only pass `--allow-diff` (e.g., `U_M*.9`) after confirming with the user that the asymmetry is an intentional shared peripheral.

3. **Fast Iterative Repair**
   - Fix reported `ERROR` items in priority order: `ISO-6HOP` wiring/value mismatches -> `GEOM-ORTHO-90` orthogonal bends -> warnings.
   - Re-run `jlc-xray-guard audit` after each edit (~0.2 s feedback loop) until `pass == true` (`exit code 0`).

4. **Isolated Official Native DRC Sign-Off**
   - Run once after offline audit passes:
     ```bash
     jlc-xray-guard drc <project_path> --json
     ```
   - Interpret exit codes strictly: `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN` (never treat `UNKNOWN` as pass).

5. **Human Visual Handoff**
   - Export an interactive zero-dependency offline review artifact (`jlc-xray-guard bundle <project_path> -o review.audit.html`) for final engineer sign-off.
