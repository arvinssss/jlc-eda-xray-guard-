# AGENTS.md — Universal Agent Guide for `jlc-eda-xray-guard`

This repository is **100% model-agnostic and tool-agnostic**. Any AI coding agent (Claude Code, Codex, Cursor, DeepSeek, Qwen, Trae, OpenCode, Windsurf, Antigravity, or custom scripts) can run every capability directly through standard local CLI commands or pure Python imports — **zero MCP servers, zero IDE plugins, zero external pip packages**.

## 1. Zero-Install Invocation (Pick Your OS)

- **Installed editable (`pip install -e .`)**: `jlc-xray-guard <command> ...`
- **No-install Linux / macOS**: `PYTHONPATH=src python3 -m jlc_xray_guard <command> ...`
- **No-install Windows PowerShell**: `$env:PYTHONPATH="$PWD\src"; py -X utf8 -m jlc_xray_guard <command> ...` (prefer `py -X utf8` over `python` on Windows to avoid Microsoft Store stubs).

## 2. Exit Code Contract (Strict — Never Guess)

| Exit Code | Meaning | Agent Action |
| :---: | :--- | :--- |
| `0` | `PASS` / artifact generated | Safe to proceed. |
| `2` | `FAIL` (real geometry / DFM / 6-hop / SCH-vs-PCB / DRC violations) | Report exact `rule_id`, `layer`, `net`, `xy_mm`, `reason`, `suggested_fix`. |
| `4` | `UNKNOWN` / `NOT_BUILT` (`lceda-pro` or optional C++20 native lib missing) | Report honestly as unverified/not built; **NEVER treat `4` as `PASS`**. |

## 3. Complete CLI Command Map (18 Decoupled Commands · Any EasyEDA Pro Board)

Accepts `.eprj3` project folders, `.eprj3` files, standalone `.epcb2`, or `.epro2` archives. Core audit/reconciliation/courtyard/lint/view commands need **zero third-party pip packages**:

| Command | Pillar (Decoupled) | Purpose |
| :--- | :---: | :--- |
| `audit <path> --json` | Core Rules | 10-gate geometry + DFM + 6-hop multi-channel isomorphism (`--allow-diff`, 7 CLI DFM overrides). |
| `schdiff <eprj3> --json` | Core SCH | Read-only `.esch2` parser + DSU netlist reconciliation vs PCB (missing refs/pins, net mismatches, unsynced nets). |
| `iso <path> --json` | Core G45 | Standalone G45 6-hop multi-channel isomorphism verifier (catches 0-DRC single-channel wiring bugs). |
| `layout-check <path> --json` | `courtyard` | Offline 50 ms L1 body (`layer48`) + L2 pure silk-box (`layer3 >= 0.10 mm`) placement gate returning orthogonal `push` escape vectors. |
| `sim <path> -o lab.html --json` | `physics` *(opt numpy/scipy)* | 4-solver numerical multi-physics lab (2D Laplace copper IR-drop, 2.5D DELPHI thermal, 3D PEEC/2D FDTD EMI, optional LTspice) + zero-CDN HTML lab. |
| `report <path> -o out.html` | Visual | Generate standalone zero-CDN interactive HTML report (10 gates + live board-house threshold sliders + SCH diff + diagnostics). |
| `view3d <path> -o out.html` | Visual | Generate standalone zero-CDN 3D floating exploded-stackup & net-highlight HTML viewer for any board size/layer count. |
| `bundle <path> -o out.html` | Visual | Export standalone 2D X-Ray Audit Studio HTML (peer-channel highlight, pin-by-pin review, 2×2 diff, virtual DMM; `--blank` for drag-and-drop). |
| `native-audit <path> --json` | `native/` *(opt C++20)* | Sub-5 ms continuous clearance + 4-plane morphological pour audit (auto-detects GND/power planes; exit `4` if not built). |
| `lint <js_file_or_dir> --json` | `eda_exec` | Offline ~5 ms static validation of `eda.*` JS API calls against real EasyEDA Pro API index (prevents hallucinated methods). |
| `invoke <script.js> --json` | `eda_exec` | Auto-lints JS first (exit `2` on invalid API), then runs via headless `lceda-pro` (isolated temp clone unless `--writable`; exit `4` if missing). |
| `lcsc <query> --json` | `eda_exec` | Online LCSC symbol/footprint/pins/3D lookup via official `lceda-pro` CLI (exit `4` if missing). |
| `pack <eprj3> -o <dir> --json` | `eda_exec` | Export Gerber/BOM/CPL manufacturing pack from isolated clone with ZIP magic-byte & SHA-256 verification. |
| `drc <eprj3> --json` | `lceda_bridge` | Run official `lceda-pro --headless` native DRC on an isolated temp clone (never mutates user files). |
| `extract <path> -o out.json` | Core Parser | Dump parsed true geometry, nets, pads (with bottom-layer mirror/rotation calibration), lines, vias, fills. |
| `plan [--catalog] [--json]` | Plugin Demo | Extensible vertical part-tier advisor + zero-conflict MCU pin planner example. |
| `studio --root <dir>` | Local Web | Launch live local X-Ray Audit Studio HTTP server. |
| `doctor` | Diagnostic | Report official `lceda-pro` CLI availability AND optional C++20 native engine build status. |

## 4. Non-Negotiable Engineering Discipline

1. **Read-Only First**: Never modify a user's `.eprj3` / `.epcb2` / `.esch2` without explicit user approval or working on a copy.
2. **Never Suppress `ISO-6HOP` Silently**: Do NOT add `--allow-diff` on your own to force exit `0`. Report every `fatal` pin difference first and ask the user whether it is an intentional shared peripheral (e.g., board-level NTC `U_M*.9`) or a real defect.
3. **No Hallucinated Verification**: Never claim "passed" or "fixed" without running the command and citing real counts/coordinates.
4. **No Traditional Auto-Placers / Auto-Routers & No One-Click Black-Box Generation**:
   - Strictly forbid Freerouting, EDA built-in auto-placers/auto-routers, or any electrically blind black-box routing pipeline.
   - Strictly forbid any form of **"one-click end-to-end schematic-to-Gerber generation"**. Every board must advance strictly stage-by-stage with auditable, frozen artifacts between stages.
5. **Post-Schematic Electrical Triage & Heavyweight Layout Sign-off (Before Routing)**:
   - After schematic sign-off and before touching PCB coordinates, classify all sub-circuits into **P0 Critical** (switching power hot loops, high-current paths/Kelvin sense, crystals/clocks, high-speed/differential pairs, magnetic/thermal-sensitive analog & sensors), **P1 Structural** (MCU fanout corridors, regular buses, board-edge connectors, star power distribution from filter-cap outputs), and **P2 Flexible** (LEDs, buttons, pull-ups/low-speed GPIOs that must yield corridors to P0/P1).
   - Ground every critical sub-circuit layout in **official datasheet Layout Guidelines** (turned into measurable scripted checks) and **specialize proven, mass-produced reference topologies** (official EVM layouts / battle-tested modular cores) rather than guessing placements from scratch.
   - **Partitioned 4-Step Verification & Zoomed Close-Up Human Sign-Off (Soul of the Design)**: Keep design and verification strictly partitioned by functional zones (e.g., **USB Type-C + ESD + differential pairs**, switching power hot loops, crystals, sensitive sensors, MCU fanout). Every critical zone's placement and critical/differential routing must pass: **(1) multi-script checks** (`layout-check`, `schdiff`, datasheet span/clearance/diff-pair rules, DRC) → **(2) senior LLM architectural & visual review** → **(3) high-resolution zoomed close-up screenshots** of the exact zone (unpoured view for traces) → **(4) human visual sign-off** before freezing and moving to the next stage. Never rely solely on zoomed-out full-board thumbnails.
6. **Zero External Runtime Dependencies**: Core `src/jlc_xray_guard/` must remain 100% Python 3.10+ stdlib. Optional C++20 acceleration (`native/`) compiles cleanly on Windows (`.dll`), Linux (`.so`), and macOS (`.dylib`) via `python native/build.py`.

## 5. Self-Test Command (Run After Any Code Change)

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
# Windows PowerShell:
# $env:PYTHONPATH="$PWD\src"; py -X utf8 -m unittest discover -s tests -v
```
