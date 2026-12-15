# AGENTS.md — Universal Agent Guide for `jlc-eda-xray-guard`

This repository is **100% model-agnostic and tool-agnostic**. Any AI coding agent (Claude Code, Codex, Cursor, DeepSeek `dsh`, Qwen, Trae, OpenCode, Windsurf, Antigravity, or custom scripts) can run every capability directly through standard local CLI commands or pure Python imports — **zero MCP servers, zero IDE plugins, zero external pip packages**.

## 1. Zero-Install Invocation (Pick Your OS)

- **Installed editable (`pip install -e .`)**: `jlc-xray-guard <command> ...`
- **No-install Linux / macOS**: `PYTHONPATH=src python3 -m jlc_xray_guard <command> ...`
- **No-install Windows PowerShell**: `$env:PYTHONPATH="$PWD\src"; py -X utf8 -m jlc_xray_guard <command> ...` (prefer `py -X utf8` over `python` on Windows to avoid Microsoft Store stubs).

## 2. Exit Code Contract (Strict — Never Guess)

| Exit Code | Meaning | Agent Action |
| :---: | :--- | :--- |
| `0` | `PASS` / artifact generated | Safe to proceed. |
| `2` | `FAIL` (real electrical / geometry / DFM / 6-hop / SCH-vs-PCB / DRC violations or red-line block) | Report exact `rule_id`, `layer`, `net`, `xy_mm`, `reason`, `suggested_fix`. |
| `4` | `UNKNOWN` / `NOT_BUILT` (`lceda-pro` or optional C++20 native lib missing) | Report honestly as unverified/not built; **NEVER treat `4` as `PASS`**. |

## 3. Complete CLI Command Map (21 Decoupled Commands · Any EasyEDA Pro Board)

Accepts `.eprj3` project folders, `.eprj3` files, standalone `.epcb2`, or `.epro2` archives. Core audit/reconciliation/courtyard/lint/live/view commands need **zero third-party pip packages**:

| Command | Pillar (Decoupled) | Purpose |
| :--- | :---: | :--- |
| `audit <path> --json` | Core Rules | 15-gate electrical/geometry/DFM + 6-hop isomorphism (`TOPO-UNCONNECTED-NET`, `TOPO-UNPOURED-OUTLINE`, `GEOM-CLEARANCE-SHORT`, `GEOM-CLEARANCE`, `GEOM-DRILL-COLLISION`, `--allow-diff`, 9 CLI threshold overrides). |
| `schdiff <eprj3> --json` | Core SCH | Read-only `.esch2` parser + DSU netlist reconciliation vs PCB (missing refs/pins, net mismatches, unsynced nets, `SCH-PCB-DUPLICATE-PIN-CONFLICT`). |
| `iso <path> --json` | Core G45 | Standalone G45 6-hop multi-channel isomorphism verifier (catches 0-DRC single-channel wiring bugs). |
| `layout-check <path> --json` | `courtyard` | Offline L1 body (`layer48`) + L2 pure silk-box (`layer3 >= 0.10 mm`) placement gate returning orthogonal `push` escape vectors. |
| `quality <path> --json` | `quality` | 6-pillar layout & routing excellence gate (detour ratio, via spam, inner-plane integrity, diff-pair/crystal/buck spans, routing hygiene, placement) — enforces `REBUILD_FROM_ZERO` (`allow_local_patch=False`) on structural failure. |
| `finish <silk\|pin-labels\|stitch-vias\|art> <path> [--live] --json` | `finishing` | 4 pre-tapeout Swiss-army finishing planners (factory-grade Silkscreen V2 `all`/`dense_minimal`, connector pin-function labels, collision-free GND Faraday stitching vias, and zero-DRC 4-tone ENIG anime/emblem art stamp with exposed-pad knockout & 24K gold mask highlights); `--live` applies inside a single `Ctrl+Z` undoable EasyEDA Pro command group. |
| `do "<instruction>" --json` | `live_commander` | Natural-language / voice intent router driving live EasyEDA Pro v4.1 (`ANNOTATE_ERRORS`, `SPLIT_SCH_PCB`, `XRAY_LAYER`, `TIDY_SILKSCREEN`, `LABEL_CONNECTOR_PINS`, `STITCH_GND_VIAS`, `ANIME_ART_STAMP`, `PRE_TAPEOUT_GATE`, non-destructive pour toggle, 3D/2D view). |
| `studio --root <dir>` | `studio_server` | Launch live local 2D X-Ray Audit Studio with bidirectional EasyEDA Pro sync (cross-probe, pour visibility sync, ETag hot-reload). |
| `sim <path> -o lab.html --json` | `physics` *(opt numpy/scipy)* | 4-solver numerical multi-physics lab (2D Laplace copper IR-drop, 2.5D DELPHI thermal, 3D PEEC/2D FDTD EMI, optional LTspice) + zero-CDN HTML lab. |
| `report <path> -o out.html` | Visual | Generate standalone zero-CDN interactive HTML report (audit gates + live board-house threshold sliders + SCH diff + diagnostics). |
| `view3d <path> -o out.html` | Visual | Generate standalone zero-CDN 3D floating exploded-stackup & net-highlight HTML viewer for any board size/layer count. |
| `bundle <path> -o out.html` | Visual | Export standalone 2D X-Ray Audit Studio HTML (peer-channel highlight, pin-by-pin review, 2×2 diff, virtual DMM; `--blank` for drag-and-drop). |
| `native-audit <path> --json` | `native/` *(opt C++20)* | Sub-5 ms continuous clearance + 4-plane morphological pour audit (auto-detects GND/power planes; exit `4` if not built). |
| `lint <js_file_or_dir> --json` | `eda_exec` | Offline ~5 ms static validation of `eda.*` JS API calls against real EasyEDA Pro API index (prevents hallucinated methods). |
| `invoke <script.js> --json` | `eda_exec` | Auto-lints JS first (exit `2` on invalid API), then runs via headless `lceda-pro` (isolated temp clone unless `--writable`; exit `4` if missing). |
| `lcsc <query> --json` | `eda_exec` | Online LCSC symbol/footprint/pins/3D lookup via official `lceda-pro` CLI (exit `4` if missing). |
| `pack <eprj3> -o <dir> --json` | `eda_exec` | Export Gerber/BOM/CPL manufacturing pack from isolated clone with ZIP magic-byte & SHA-256 verification. |
| `drc <eprj3> --json` | `lceda_bridge` | Run official `lceda-pro --headless` native DRC on an isolated temp clone (never mutates user files). |
| `extract <path> -o out.json` | Core Parser | Dump parsed true geometry, nets, pads (with bottom-layer mirror/rotation calibration), thermal-relief spokes, lines, vias, fills. |
| `plan [--catalog] [--json]` | Plugin Demo | Extensible vertical part-tier advisor + zero-conflict MCU pin planner example. |
| `doctor` | Diagnostic | Report official `lceda-pro` CLI availability AND optional C++20 native engine build status. |

## 4. Non-Negotiable Engineering Discipline

1. **Read-Only First**: Never modify a user's `.eprj3` / `.epcb2` / `.esch2` without explicit user approval or working on an isolated copy.
2. **Never Suppress `ISO-6HOP` Silently**: Do NOT add `--allow-diff` on your own to force exit `0`. Report every `fatal` pin difference first and confirm whether it is an intentional shared peripheral (e.g., board-level NTC `U_M*.9`) or a real defect.
3. **No Hallucinated Verification**: Never claim "passed" or "fixed" without running the command and citing real counts/coordinates.
4. **No Traditional Auto-Placers / Auto-Routers & No One-Click Black-Box Generation**:
   - Strictly forbid Freerouting, EDA built-in auto-placers/auto-routers, or any electrically blind black-box routing pipeline.
   - Strictly forbid any form of **"one-click end-to-end schematic-to-Gerber generation"**. Every board must advance strictly stage-by-stage with auditable, frozen artifacts between stages.
5. **Post-Schematic Electrical Triage & Heavyweight Layout Sign-Off (Before Routing)**:
   - Classify all sub-circuits into **P0 Critical** (switching power hot loops, high-current paths/Kelvin sense, crystals/clocks, high-speed/differential pairs, sensitive analog & sensors), **P1 Structural** (MCU fanout corridors, regular buses, board-edge connectors, star power distribution), and **P2 Flexible** (LEDs, buttons, pull-ups/low-speed GPIOs).
   - Ground critical sub-circuits in **official datasheet Layout Guidelines** and proven reference topologies.
   - Verify critical functional zones via **multi-script checks → senior LLM architectural & visual review → high-resolution zoomed close-up screenshots → human sign-off** before freezing.
6. **Zero External Runtime Dependencies**: Core `src/jlc_xray_guard/` must remain 100% Python 3.10+ stdlib. Optional C++20 acceleration (`native/`) compiles cleanly on Windows (`.dll`), Linux (`.so`), and macOS (`.dylib`) via `python native/build.py`.
7. **Live EasyEDA Pro Automation & Desktop Computer Use Hybrid Protocol**:
   - Follow [docs/DSH_COMPUTER_USE_PLAYBOOK.md](./docs/DSH_COMPUTER_USE_PLAYBOOK.md) and [docs/MULTI_ENGINE_CASE_STUDY.md](./docs/MULTI_ENGINE_CASE_STUDY.md): prefer deterministic `jlc-xray-guard` CLI & official `live_commander` APIs (Channel A) for `0.001 mm` measurements, canvas error markers, split-screen cross-probe, single-layer X-Ray, atomic silkscreen tidy, and pre-tapeout gates, paired with deterministic EasyEDA Pro shortcuts (`Ctrl+F`, exact Property Inspector numeric `X/Y/Rotation`, `Shift+B`, native DRC, `3D Preview`) when operating desktop GUI via `dsh` Computer Use (Channel B).
8. **No Local Patching on Structural Layout/Routing Failure (`REBUILD_FROM_ZERO` Rule)**:
   - Never locally patch or incrementally nudge traces/components on top of a structurally flawed placement or messy routing. Whenever `jlc-xray-guard quality <path> --json` returns `verdict = "REBUILD_FROM_ZERO"` (`allow_local_patch = False`, exit `2` — e.g., excessive detour/via spam, shattered inner reference planes, off-axis diff-pair/ESD/crystal floorplan, or systemic routing chaos), **preserve the frozen schematic and rebuild PCB placement and routing from scratch** starting from P0/P1/P2 triage and MCU/connector orientation planning. Only boards passing `EXCELLENT_PASS` (S/A grade, 0 structural fails) may receive minor non-structural polish (e.g., silkscreen tidy).

## 5. Self-Test Command (Run After Any Code Change)

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
# Windows PowerShell:
# $env:PYTHONPATH="$PWD\src"; py -X utf8 -m unittest discover -s tests -v
```
