#!/usr/bin/env python3
"""Sanitize an EasyEDA Pro (.eprj3) folder project for safe public open-source release.

Strips personal account identifiers (`owner_uuid`, `creator_uuid`, `modifier_uuid`)
from `.eprj3` metadata and scrubs non-empty `user` objects inside `.epcb2` / `.esch2`
document headers without modifying the source project.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

DOC_USER_RE = re.compile(r'"user"\s*:\s*\{[^}]*\}')
ALLOWED_SUBDIRS = {"pcb", "sch"}
ALLOWED_EXTS = {".eprj3", ".epcb2", ".esch2", ".efoo2", ".esym2", ".ecfg"}


def sanitize_edoc_text(text: str) -> tuple[str, int]:
    """Ensure every DOCHEAD `user` object is emptied to `{}`."""
    count = 0

    def _repl(match: re.Match[str]) -> str:
        nonlocal count
        if match.group(0) != '"user":{}':
            count += 1
        return '"user":{}'

    cleaned = DOC_USER_RE.sub(_repl, text)
    return cleaned, count


def sanitize_project(src: Path, dst: Path, clean_name: str, description: str = "") -> dict[str, int | str]:
    """Copy and sanitize an `.eprj3` project folder into `dst`."""
    src = src.resolve()
    dst = dst.resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"Source project directory not found: {src}")

    eprj_files = list(src.glob("*.eprj3"))
    if not eprj_files:
        raise FileNotFoundError(f"No .eprj3 file found in: {src}")

    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)

    # 1. Sanitize root .eprj3 metadata (including nested profile.owner.uuid)
    meta = json.loads(eprj_files[0].read_text(encoding="utf-8"))
    pii_uuids: set[str] = set()
    for k in ("owner_uuid", "creator_uuid", "modifier_uuid"):
        v = meta.get(k)
        if isinstance(v, str) and v.strip():
            pii_uuids.add(v.strip())
        meta[k] = ""
    prof = meta.get("profile")
    if isinstance(prof, dict) and isinstance(prof.get("owner"), dict):
        ov = prof["owner"].get("uuid")
        if isinstance(ov, str) and ov.strip():
            pii_uuids.add(ov.strip())
        prof["owner"] = {"uuid": ""}

    def _scrub_obj(obj: object) -> object:
        if isinstance(obj, dict):
            return {k: ("" if (isinstance(v, str) and v in pii_uuids) else _scrub_obj(v)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [("" if (isinstance(x, str) and x in pii_uuids) else _scrub_obj(x)) for x in obj]
        return obj

    if pii_uuids:
        meta = _scrub_obj(meta)  # type: ignore[assignment]

    meta["name"] = clean_name
    if description:
        meta["content"] = description
    elif "content" in meta:
        meta["content"] = clean_name
    meta["thumb"] = ""

    out_eprj = dst / f"{clean_name}.eprj3"
    out_eprj.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 2. Copy and sanitize pcb/ and sch/ edoc files only (exclude backups/temp files)
    copied_files = 1
    scrubbed_users = 0
    for sub in sorted(ALLOWED_SUBDIRS):
        sub_src = src / sub
        if not sub_src.is_dir():
            continue
        for fp in sorted(sub_src.rglob("*")):
            if not fp.is_file():
                continue
            if fp.suffix.lower() not in ALLOWED_EXTS:
                continue
            if "_backup" in fp.name.lower() or fp.name.lower().endswith(".bak"):
                continue
            rel = fp.relative_to(src)
            out_fp = dst / rel
            out_fp.parent.mkdir(parents=True, exist_ok=True)
            raw = fp.read_text(encoding="utf-8", errors="replace")
            cleaned, n_usr = sanitize_edoc_text(raw)
            scrubbed_users += n_usr
            out_fp.write_text(cleaned, encoding="utf-8")
            copied_files += 1

    return {
        "project": clean_name,
        "output": str(dst),
        "files": copied_files,
        "scrubbed_user_headers": scrubbed_users,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Sanitize an EasyEDA Pro .eprj3 project for public sharing.")
    ap.add_argument("--src", required=True, help="Source .eprj3 project directory (read-only)")
    ap.add_argument("--dst", required=True, help="Target sanitized directory")
    ap.add_argument("--name", required=True, help="Public project name (ASCII kebab/snake case recommended)")
    ap.add_argument("--desc", default="", help="Clean public project description")
    args = ap.parse_args()
    summary = sanitize_project(Path(args.src), Path(args.dst), args.name, args.desc)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
