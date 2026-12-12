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

## 3. Complete CLI Command Map (All Work on Arbitrary EasyEDA Pro Boards)

Accepts `.eprj3` project folders, `.eprj3` files, standalone `.epcb2`, or `.epro2` archives:

| Command | Mode | Purpose |
| :--- | :---: | :--- |
| `audit <path> --json` | Offline Python | 10-gate geometry + DFM + 6-hop multi-channel isomorphism (`--allow-diff`, `--via-annular`, `--via-wall`, `--edge-clearance`, `--min-trace-warn`, `--min-trace-error`, `--same-net-overlap`, `--snap-eps`). |
| `schdiff <eprj3> --json` | Offline Python | Read-only `.esch2` parser + DSU netlist reconciliation vs PCB (missing refs/pins, pin net mismatches, unsynced nets). |
| `iso <path> --json` | Offline Python | Standalone G45 6-hop multi-channel isomorphism verifier (catches 0-DRC single-channel wiring bugs). |
| `report <path> -o out.html` | Offline Python | Generate standalone zero-CDN interactive HTML report (10 gates + live board-house threshold sliders + SCH diff + diagnostics). |
| `view3d <path> -o out.html` | Offline Python | Generate standalone zero-CDN 3D floating exploded-stackup & net-highlight HTML viewer for any board size/layer count. |
| `bundle <path> -o out.html` | Offline Python | Export standalone 2D X-Ray Audit Studio HTML (peer-channel highlight, pin-by-pin review, 2×2 diff, virtual DMM; `--blank` for drag-and-drop). |
| `native-audit <path> --json` | Optional C++20 | Sub-5 ms continuous clearance + 4-plane morphological pour audit (returns exit `4` if `python native/build.py` has not been run). |
| `drc <eprj3> --json` | Official CLI | Runs official `lceda-pro --headless` DRC on an isolated temp clone (never mutates user files). |
| `extract <path> -o out.json` | Offline Python | Dump parsed true geometry, nets, pads (with bottom-layer mirror/rotation calibration), lines, vias, fills. |
| `plan [--catalog] [--json]` | Offline Python | Curated FC part tier advisor (GOLD / OK / LEGACY / AVOID) + STM32F405 zero-conflict pin planner. |
| `studio --root <dir>` | Local Web | Launch live local X-Ray Audit Studio HTTP server. |
| `doctor` | Diagnostic | Report official `lceda-pro` CLI availability AND optional C++20 native engine build status. |

## 4. Non-Negotiable Engineering Discipline

1. **Read-Only First**: Never modify a user's `.eprj3` / `.epcb2` / `.esch2` without explicit user approval or working on a copy.
2. **Never Suppress `ISO-6HOP` Silently**: Do NOT add `--allow-diff` on your own to force exit `0`. Report every `fatal` pin difference first and ask the user whether it is an intentional shared peripheral (e.g., board-level NTC `U_M*.9`) or a real defect.
3. **No Hallucinated Verification**: Never claim "passed" or "fixed" without running the command and citing real counts/coordinates.
4. **No Black-Box Autorouters**: Keep routing/verification deterministic and transparent (no Freerouting or opaque external autorouter pipelines).
5. **Zero External Runtime Dependencies**: Core `src/jlc_xray_guard/` must remain 100% Python 3.10+ stdlib. Optional C++20 acceleration (`native/`) compiles cleanly on Windows (`.dll`), Linux (`.so`), and macOS (`.dylib`) via `python native/build.py`.

## 5. Self-Test Command (Run After Any Code Change)

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
# Windows PowerShell:
# $env:PYTHONPATH="$PWD\src"; py -X utf8 -m unittest discover -s tests -v
```
