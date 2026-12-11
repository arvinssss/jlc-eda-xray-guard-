"""Isolated Headless Bridge to the Official EasyEDA Pro (`lceda-pro`) CLI.

Targets official EasyEDA Pro desktop client v4.1.70+ (verified on v4.1.128).
Safety guarantees:
  - Read-only against user projects: clones the `.eprj3` project into a temporary
    directory before opening any headless session, then removes the temp clone.
  - Strict exit-code semantics: `0 = PASS`, `2 = FAIL`, `4 = UNKNOWN` (missing
    client, bridge timeout, or non-JSON error never masquerades as PASS).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


def find_lceda_binary(override: str | Path | None = None) -> Path | None:
    """Locate the installed official `lceda-pro` or `easyeda-pro` executable."""
    if override is not None:
        p = Path(override)
        return p.resolve() if p.is_file() else None
    candidates: list[Path] = []
    env_bin = os.environ.get("LCEDA_PRO_BIN") or os.environ.get("EASYEDA_PRO_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    for name in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    # Standard cross-platform install locations
    candidates.extend(
        [
            Path(r"C:\Program Files\lceda-pro\lceda-pro.exe"),
            Path(r"C:\Program Files\easyeda-pro\easyeda-pro.exe"),
            Path("/Applications/EasyEDA Pro.app/Contents/MacOS/EasyEDA Pro"),
            Path("/opt/lceda-pro/lceda-pro"),
        ]
    )
    for c in candidates:
        if c.is_file():
            return c.resolve()
    return None


def _run_cli(exe: Path, args: list[str], timeout: int = 30) -> tuple[int, dict[str, Any] | None, str]:
    """Execute `lceda-pro <args>` via pipe capture (required for Windows GUI subsystem binaries)."""
    try:
        proc = subprocess.run(
            [str(exe)] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, None, f"CLI command timed out after {timeout}s: {' '.join(args)}"
    except OSError as exc:
        return 127, None, str(exc)

    raw = (proc.stdout or "").strip()
    parsed = None
    if raw:
        for line in reversed(raw.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    parsed = json.loads(line)
                    break
                except json.JSONDecodeError:
                    pass
    return proc.returncode, parsed, raw or (proc.stderr or "").strip()


def doctor(lceda_bin: str | Path | None = None) -> dict[str, Any]:
    """Check official EasyEDA Pro CLI binary availability, version, and local bridge status."""
    exe = find_lceda_binary(lceda_bin)
    if not exe:
        return {
            "ok": False,
            "status": "NOT_FOUND",
            "binary": None,
            "version": None,
            "bridge": None,
            "hint": "Install EasyEDA Pro desktop client v4.1.70+ or set LCEDA_PRO_BIN.",
        }

    _, _, help_text = _run_cli(exe, ["--help"], timeout=10)
    version_line = help_text.splitlines()[0].strip() if help_text else "unknown"
    rc, doc_json, raw = _run_cli(exe, ["doctor"], timeout=10)
    return {
        "ok": rc == 0 and isinstance(doc_json, dict) and bool(doc_json.get("ok")),
        "status": "READY" if (isinstance(doc_json, dict) and (doc_json.get("value") or {}).get("connected")) else "INSTALLED_IDLE",
        "binary": str(exe),
        "version": version_line,
        "bridge": doc_json.get("value") if isinstance(doc_json, dict) else raw,
    }


def _resolve_eprj3(project_path: Path) -> Path:
    p = project_path.resolve()
    if p.is_file() and p.suffix.lower() == ".eprj3":
        return p
    if p.is_dir():
        found = sorted(p.glob("*.eprj3"))
        if found:
            return found[0]
    raise FileNotFoundError(f"Expected an .eprj3 file or project folder containing *.eprj3: {project_path}")


def run_headless_drc(
    project_path: str | Path,
    lceda_bin: str | Path | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """Run EasyEDA Pro native DRC in an isolated temporary clone via official `--headless` CLI.

    Returns dict with `exit_code`: `0` (PASS), `2` (FAIL), or `4` (UNKNOWN).
    """
    exe = find_lceda_binary(lceda_bin)
    if not exe:
        return {
            "exit_code": 4,
            "status": "UNKNOWN",
            "reason": "Official EasyEDA Pro desktop client (v4.1.70+) not found.",
        }

    src_eprj = _resolve_eprj3(Path(project_path))
    src_dir = src_eprj.parent

    with tempfile.TemporaryDirectory(prefix="jlc_guard_drc_") as tmp_root:
        clone_dir = Path(tmp_root) / src_dir.name
        shutil.copytree(src_dir, clone_dir)
        clone_eprj = clone_dir / src_eprj.name

        # Open isolated headless session
        rc, open_res, open_raw = _run_cli(
            exe, ["open", "--path", clone_eprj.as_posix(), "--headless", "true"], timeout=timeout
        )
        if rc != 0 or not isinstance(open_res, dict) or not open_res.get("ok"):
            return {
                "exit_code": 4,
                "status": "UNKNOWN",
                "reason": f"Failed to open headless session: {open_res or open_raw}",
            }

        session_id = (open_res.get("value") or {}).get("sessionId")
        if not session_id:
            return {
                "exit_code": 4,
                "status": "UNKNOWN",
                "reason": f"Headless open did not return sessionId: {open_res}",
            }

        try:
            # Wait briefly for board hydration, then open PCB and invoke native DRC
            js_code = (
                "async function run() {\n"
                "  let boards = [];\n"
                "  for (let i = 0; i < 15; i++) {\n"
                "    boards = await eda.dmt_Board.getAllBoardsInfo();\n"
                "    if (boards && boards.length) break;\n"
                "    await new Promise(r => setTimeout(r, 400));\n"
                "  }\n"
                "  if (!boards || !boards.length) return { ok: false, error: 'NO_BOARD_HYDRATED' };\n"
                "  const pcbUuid = boards[0].pcb && boards[0].pcb.uuid;\n"
                "  if (!pcbUuid) return { ok: false, error: 'NO_PCB_UUID' };\n"
                "  await eda.dmt_EditorControl.openDocument(pcbUuid);\n"
                "  await new Promise(r => setTimeout(r, 600));\n"
                "  const drcOk = await eda.pcb_Drc.check(false, false, true);\n"
                "  let ratlines = null;\n"
                "  try { const r = await eda.pcb_Drc.getRatlines(); ratlines = Array.isArray(r) ? r.length : null; } catch (_) {}\n"
                "  return { ok: true, drcPassed: Boolean(drcOk), ratlines };\n"
                "}\n"
                "return await run();\n"
            )
            js_file = Path(tmp_root) / "run_drc.js"
            js_file.write_text(js_code, encoding="utf-8")

            time.sleep(0.5)
            rc2, inv_res, inv_raw = _run_cli(
                exe, ["invoke", "--session", str(session_id), "--code-file", js_file.as_posix()], timeout=timeout
            )
            if rc2 != 0 or not isinstance(inv_res, dict) or not inv_res.get("ok"):
                return {
                    "exit_code": 4,
                    "status": "UNKNOWN",
                    "reason": f"DRC invoke failed: {inv_res or inv_raw}",
                }

            val = inv_res.get("value") or {}
            if not isinstance(val, dict) or not val.get("ok"):
                return {
                    "exit_code": 4,
                    "status": "UNKNOWN",
                    "reason": f"Editor script error: {val}",
                }

            passed = bool(val.get("drcPassed")) and (val.get("ratlines") in (None, 0))
            return {
                "exit_code": 0 if passed else 2,
                "status": "PASS" if passed else "FAIL",
                "project": src_eprj.stem,
                "drc_passed": bool(val.get("drcPassed")),
                "ratlines": val.get("ratlines"),
            }
        finally:
            _run_cli(exe, ["session", "close", "--session", str(session_id), "--destroy"], timeout=15)
