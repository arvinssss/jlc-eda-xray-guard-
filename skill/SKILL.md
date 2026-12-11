---
name: jlc-eda-xray-guard
description: Deterministic EasyEDA Pro (.eprj3 / .epcb2 / .epro2) PCB verification guardrail, 6-hop multi-channel isomorphism checker, isolated native headless DRC runner, and interactive X-Ray review exporter.
---

# JLC EDA X-Ray Guard — Agent Workflow Skill

Use this skill whenever reviewing, validating, or iteratively fixing an EasyEDA Pro (`JLCEDA Pro`) PCB project.

## Core Principle
Never declare a PCB layout or revision complete without machine-verifiable evidence. Pair EasyEDA Pro's official editing CLI/MCP (`lceda-pro --mcp stdio`) with `jlc-eda-xray-guard` as an independent read-only verification guardrail.

## Standard Closed-Loop Procedure

1. **Baseline Offline Audit (Fast, Read-Only, < 2s)**
   - Call MCP tool `audit_board(project_path, allow_diffs=[...])` or run:
     ```bash
     jlc-xray-guard audit <project_path> --json
     ```
   - Inspect `diagnostics[]`: each entry supplies exact `rule_id`, `layer`, `net`, `xy_mm`, `reason`, and `suggested_fix`.

2. **Multi-Channel Isomorphism Verification**
   - For replicated designs (multi-channel ESC, multi-phase VRM, multi-channel sensor arrays), verify `summary.iso_fatal_errors == 0`.
   - Only add a pin to `allow_diffs` (e.g., `U_M*.9`) after confirming with the user that the asymmetry is an intentional shared peripheral.

3. **Iterative Repair (via Official `lceda-pro` CLI / MCP)**
   - Fix reported `ERROR` items in priority order: `ISO-6HOP` wiring/value mismatches -> `GEOM-ORTHO-90` orthogonal bends -> warnings.
   - Re-run `audit_board` until `pass == true` (`exit code 0`).

4. **Isolated Official Native DRC Sign-Off**
   - Call MCP tool `run_native_drc(project_path)` or run:
     ```bash
     jlc-xray-guard drc <project_path> --json
     ```
   - Interpret exit codes strictly: `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN` (never treat `UNKNOWN` as pass).

5. **Human Visual Handoff**
   - Export an interactive zero-dependency offline review artifact via `export_audit_html` (or `jlc-xray-guard bundle <project_path> -o review.audit.html`) for final engineer sign-off.
