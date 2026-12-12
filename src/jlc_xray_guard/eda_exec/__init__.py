"""Decoupled EasyEDA Pro JS API Linter & Controlled Execution Layer (`jlc_xray_guard.eda_exec`).

Strictly separated from offline read-only geometry/physics engines:
  - `lint_js()`          : Offline static check of `eda.*` API calls against `api_index.json` (~5 ms)
  - `invoke_js_script()` : Lints JS first, then runs via official `lceda-pro` CLI (read-only temp clone by default)
  - `query_lcsc()`       : Online LCSC part / footprint / pin / 3D lookup via `lceda-pro`
  - `export_fab_pack()`  : Isolated Gerber / BOM / CPL export with magic-byte & SHA-256 verification
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .api_index import Issue, load_index, validate, validate_dir, validate_file

_SCRIPTS_DIR = Path(__file__).resolve().parent / "scripts"


def _find_lceda_binary(override: str | Path | None = None) -> Path | None:
    from ..lceda_bridge import find_lceda_binary
    return find_lceda_binary(override)


def _extract_json(text: str) -> dict[str, Any] | None:
    s = (text or "").strip()
    if not s:
        return None
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    for idx in range(len(s) - 1, -1, -1):
        if s[idx] == "{":
            try:
                obj = json.loads(s[idx:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return None


def _run_lceda(exe: Path, args: list[str], timeout: float = 120.0) -> tuple[int, dict[str, Any] | None, str]:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        cp = subprocess.run([str(exe)] + args, **kwargs)
        return cp.returncode, _extract_json(cp.stdout), (cp.stderr or cp.stdout or "").strip()
    except subprocess.TimeoutExpired:
        return 124, None, f"lceda-pro timed out after {timeout:.0f}s"
    except OSError as exc:
        return 127, None, str(exc)


def _resolve_eprj3_for_open(project_path: Path) -> tuple[Path, Path]:
    """Return (project_root_dir, eprj3_file_path)."""
    p = project_path.resolve()
    if p.is_file() and p.suffix.lower() == ".eprj3":
        return p.parent, p
    if p.is_dir():
        cands = sorted(p.glob("*.eprj3"))
        if cands:
            return p, cands[0]
    raise FileNotFoundError(f"No .eprj3 project found at: {project_path}")


def lint_js(target: str | Path) -> dict[str, Any]:
    """Offline static validation of EasyEDA Pro `eda.*` JS calls (~5 ms)."""
    p = Path(target).resolve()
    idx = load_index()
    if not idx:
        return {
            "schema_version": "1.0",
            "pass": False,
            "exit_code": 4,
            "error": "api_index.json not found",
            "files_checked": 0,
            "issues": [],
        }

    issues_out: list[dict[str, Any]] = []
    files_checked = 0
    if p.is_file():
        files_checked = 1
        for iss in validate_file(str(p), idx):
            issues_out.append({"file": str(p), **iss.to_dict()})
    elif p.is_dir():
        for root, _dirs, files in os.walk(p):
            for fn in sorted(files):
                if not fn.endswith(".js"):
                    continue
                fp = os.path.join(root, fn)
                files_checked += 1
                for iss in validate_file(fp, idx):
                    issues_out.append({"file": fp, **iss.to_dict()})
    else:
        return {
            "schema_version": "1.0",
            "pass": False,
            "exit_code": 2,
            "error": f"Path not found: {target}",
            "files_checked": 0,
            "issues": [],
        }

    passed = len(issues_out) == 0
    return {
        "schema_version": "1.0",
        "pass": passed,
        "exit_code": 0 if passed else 2,
        "indexed_classes": len(idx),
        "files_checked": files_checked,
        "issue_count": len(issues_out),
        "issues": issues_out,
    }


def invoke_js_script(
    script_path: str | Path,
    *,
    project_path: str | Path | None = None,
    args: dict[str, Any] | None = None,
    read_only: bool = True,
    skip_lint: bool = False,
    lceda_bin: str | Path | None = None,
    timeout: int = 90,
) -> dict[str, Any]:
    """Safely invoke a JS script inside official headless `lceda-pro`.

    Guardrails:
      1. Runs offline static API lint first (blocks hallucinated `eda.*` methods in 5 ms, exit 2).
      2. Strictly returns exit 4 (UNKNOWN) when `lceda-pro` binary is missing.
      3. Clones `.eprj3` project to a temp directory when `read_only=True`.
    """
    sp = Path(script_path).resolve()
    if not sp.is_file():
        return {"pass": False, "status": "FAIL", "exit_code": 2, "error": f"Script not found: {sp}"}

    if not skip_lint:
        lres = lint_js(sp)
        if not lres["pass"]:
            return {
                "pass": False,
                "status": "LINT_FAILED",
                "exit_code": 2,
                "error": "Static API lint caught unknown eda.* method(s); aborted before launching EasyEDA Pro.",
                "lint": lres,
            }

    exe = _find_lceda_binary(lceda_bin)
    if exe is None:
        return {
            "pass": False,
            "status": "UNKNOWN",
            "exit_code": 4,
            "error": "Official EasyEDA Pro CLI (`lceda-pro`) not found on this machine.",
        }

    t0 = time.perf_counter()
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None
    session_id: str | None = None
    try:
        open_cmd = ["open", "--headless"]
        if project_path is not None:
            proj_dir, eprj_file = _resolve_eprj3_for_open(Path(project_path))
            if read_only:
                tmp_dir = tempfile.TemporaryDirectory(prefix="jlc_invoke_")
                clone_dir = Path(tmp_dir.name) / proj_dir.name
                shutil.copytree(proj_dir, clone_dir)
                target_eprj = clone_dir / eprj_file.name
            else:
                target_eprj = eprj_file
            open_cmd += ["--path", str(target_eprj)]

        rc, open_json, err = _run_lceda(exe, open_cmd, timeout=max(90, timeout))
        if not open_json or not open_json.get("ok"):
            return {
                "pass": False,
                "status": "UNKNOWN",
                "exit_code": 4,
                "error": f"Failed to open headless lceda-pro session (rc={rc}): {err[-400:]}",
            }
        session_id = str((open_json.get("value") or {}).get("sessionId") or "")
        if not session_id:
            return {"pass": False, "status": "UNKNOWN", "exit_code": 4, "error": "Missing sessionId from lceda-pro open."}

        inv_cmd = ["invoke", "--session", session_id, "--timeout", str(int(timeout * 1000)), "--code-file", str(sp)]
        if args:
            inv_cmd += ["--args", json.dumps(args, ensure_ascii=False)]

        rc2, inv_json, err2 = _run_lceda(exe, inv_cmd, timeout=timeout + 25)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if not inv_json:
            return {
                "pass": False,
                "status": "UNKNOWN",
                "exit_code": 4,
                "elapsed_ms": elapsed_ms,
                "error": f"No JSON response from lceda-pro invoke (rc={rc2}): {err2[-400:]}",
            }
        ok = bool(inv_json.get("ok"))
        return {
            "pass": ok,
            "status": "PASS" if ok else "FAIL",
            "exit_code": 0 if ok else 2,
            "elapsed_ms": elapsed_ms,
            "read_only": read_only,
            "value": inv_json.get("value"),
            "raw": inv_json,
        }
    finally:
        if session_id:
            _run_lceda(exe, ["session", "close", "--session", session_id], timeout=30)
        if tmp_dir is not None:
            tmp_dir.cleanup()


def query_lcsc(
    query: str,
    *,
    limit: int = 8,
    lceda_bin: str | Path | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Query LCSC component symbol/footprint/pins/3D via official `lceda-pro` CLI."""
    return invoke_js_script(
        _SCRIPTS_DIR / "lcsc-query.js",
        args={"query": query, "limit": int(limit)},
        read_only=True,
        lceda_bin=lceda_bin,
        timeout=timeout,
    )


def export_fab_pack(
    project_path: str | Path,
    output_dir: str | Path,
    *,
    prefix: str = "fab",
    lceda_bin: str | Path | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    """Export Gerber/BOM/CPL manufacturing pack from an isolated temp clone with SHA-256 verification."""
    res = invoke_js_script(
        _SCRIPTS_DIR / "pack.js",
        project_path=project_path,
        args={"prefix": prefix, "maxMB": 20},
        read_only=True,
        lceda_bin=lceda_bin,
        timeout=timeout,
    )
    if res["exit_code"] != 0:
        return res

    val = res.get("value") or {}
    files = val.get("files") or []
    out_p = Path(output_dir).resolve()
    out_p.mkdir(parents=True, exist_ok=True)

    written: list[dict[str, Any]] = []
    for f in files:
        b64 = f.get("b64") or ""
        if not b64:
            continue
        raw = base64.b64decode(b64)
        name = Path(str(f.get("name") or "artifact.bin")).name
        dst = out_p / name
        dst.write_bytes(raw)
        magic = raw[:4].hex()
        written.append({
            "kind": f.get("kind"),
            "name": name,
            "path": str(dst),
            "bytes": len(raw),
            "magic_hex": magic,
            "is_zip": raw[:4] == b"PK\x03\x04",
            "rows": f.get("rows"),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })

    fatal = val.get("fatal") or []
    ok = len(fatal) == 0 and len(written) > 0
    return {
        "pass": ok,
        "status": "PASS" if ok else "FAIL",
        "exit_code": 0 if ok else 2,
        "output_dir": str(out_p),
        "files": written,
        "fatal": fatal,
        "warn": val.get("warn") or [],
        "elapsed_ms": res.get("elapsed_ms"),
    }


__all__ = [
    "Issue",
    "export_fab_pack",
    "invoke_js_script",
    "lint_js",
    "load_index",
    "query_lcsc",
    "validate",
    "validate_dir",
    "validate_file",
]
