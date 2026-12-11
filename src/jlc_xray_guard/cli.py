"""Unified Command-Line Interface for `jlc-xray-guard`.

Exit codes:
  0 — PASS / operation succeeded
  2 — FAIL (one or more engineering rule / isomorphism / DRC violations detected)
  4 — UNKNOWN (official EasyEDA Pro CLI unavailable or headless bridge check inconclusive)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .bundler import build_offline_html
from .epcb_parser import extract_from_path
from .isomorphism import verify_isomorphism
from .lceda_bridge import doctor as bridge_doctor, run_headless_drc
from .mcp_server import serve_mcp_stdio
from .rules_gate import run_board_audit
from .studio_server import serve_studio


def _cmd_audit(args: argparse.Namespace) -> int:
    res = run_board_audit(args.project, allow_diffs=set(args.allow_diff), max_depth=args.depth)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        b = res["board"]
        s = res["summary"]
        print(f"JLC X-Ray Guard Audit | Board: {b['title']} ({b['width_mm']}x{b['height_mm']} mm, {b['layers']} layers)")
        print(
            f"  Components: {b['stats']['components']} | Pads: {b['stats']['pads']} | "
            f"Nets: {b['stats']['nets']} | Lines: {b['stats']['lines']} | Vias: {b['stats']['vias']}"
        )
        print(
            f"  Errors: {s['errors']} (90-deg={s['ortho_90_errors']}, iso-fatal={s['iso_fatal_errors']}) | "
            f"Warnings: {s['warnings']} | Iso groups: {s['iso_groups']} ({s['iso_pins_identical']}/{s['iso_pins_audited']} pins identical, {s['iso_pins_waived']} waived)"
        )
        for d in res["diagnostics"][:25]:
            print(f"  [{d['severity']}] {d['rule_id']} @ {d['xy_mm']} | {d['reason']}")
        if len(res["diagnostics"]) > 25:
            print(f"  ... ({len(res['diagnostics']) - 25} more diagnostics omitted; pass --json for full list)")
        print(f"AUDIT_PASS = {res['pass']}")
    return 0 if res["pass"] else 2


def _cmd_iso(args: argparse.Namespace) -> int:
    res = verify_isomorphism(args.project, allow_diffs=set(args.allow_diff), max_depth=args.depth)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"G45 6-Hop Isomorphism Gate | Board: {res['board']}")
        print(
            f"  Groups: {res['groups']} | Pins audited: {res['totalPins']} | "
            f"Strictly identical: {res['identicalPins']} | Waived: {len(res['waived'])} | FATAL GED: {len(res['fatal'])}"
        )
        for w in res["waived"]:
            print(f"  [WAIVED] {w['ref']}.{w['pin']}({w['pinName']}) net={w['net']} GED={w['ged']}")
        for f in res["fatal"]:
            print(
                f"  [FAIL]   {f['ref']}.{f['pin']}({f['pinName']}) net={f['net']} GED={f['ged']} "
                f"| missing={f['missing'][:2]} | extra={f['extra'][:2]}"
            )
        print(f"ISO_PASS = {res['pass']}")
    return 0 if res["pass"] else 2


def _cmd_drc(args: argparse.Namespace) -> int:
    res = run_headless_drc(args.project, lceda_bin=args.lceda_bin, timeout=args.timeout)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"EasyEDA Pro Native Headless DRC | Status: {res['status']}")
        for k, v in res.items():
            if k != "status":
                print(f"  {k}: {v}")
    return int(res.get("exit_code", 4))


def _cmd_extract(args: argparse.Namespace) -> int:
    board = extract_from_path(args.project)
    if args.output:
        out_p = Path(args.output).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(board, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"Extracted {board['meta']['title']} -> {out_p} ({out_p.stat().st_size:,} bytes)")
    else:
        print(json.dumps(board["meta"], ensure_ascii=False, indent=2))
    return 0


def _cmd_bundle(args: argparse.Namespace) -> int:
    src = None if args.blank else Path(args.project)
    out = Path(args.output)
    built = build_offline_html(src, out)
    print(f"Bundled standalone X-Ray Audit Studio -> {built} ({built.stat().st_size:,} bytes)")
    return 0


def _cmd_studio(args: argparse.Namespace) -> int:
    roots = [Path(r) for r in args.root] if args.root else None
    serve_studio(host=args.host, port=args.port, extra_roots=roots)
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    info = bridge_doctor(args.lceda_bin)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info["binary"] else 4


def _cmd_mcp(_args: argparse.Namespace) -> int:
    serve_mcp_stdio()
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="jlc-xray-guard",
        description="Deterministic PCB audit guardrail, 6-hop isomorphism verifier, virtual DMM & X-Ray studio for EasyEDA Pro.",
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p_aud = sub.add_parser("audit", help="Run offline deterministic geometry + 6-hop isomorphism audit")
    p_aud.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_aud.add_argument("--allow-diff", action="append", default=[], help="Intentional shared-pin allowlist (e.g. U_M*.9)")
    p_aud.add_argument("--depth", type=int, default=6, help="Max passive traversal depth (default 6)")
    p_aud.add_argument("--json", action="store_true", help="Output machine-readable Diagnostic JSON")
    p_aud.set_defaults(func=_cmd_audit)

    p_iso = sub.add_parser("iso", help="Run 6-hop full-chain multi-channel isomorphism verifier (G45)")
    p_iso.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_iso.add_argument("--allow-diff", action="append", default=[], help="Intentional shared-pin allowlist (e.g. U_M*.9)")
    p_iso.add_argument("--depth", type=int, default=6, help="Max passive traversal depth (default 6)")
    p_iso.add_argument("--json", action="store_true", help="Output JSON")
    p_iso.set_defaults(func=_cmd_iso)

    p_drc = sub.add_parser("drc", help="Run isolated headless EasyEDA Pro native DRC (v4.1.70+)")
    p_drc.add_argument("project", help="Path to .eprj3 project folder or .eprj3 file")
    p_drc.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro / easyeda-pro binary")
    p_drc.add_argument("--timeout", type=int, default=90, help="Headless execution timeout in seconds")
    p_drc.add_argument("--json", action="store_true", help="Output JSON")
    p_drc.set_defaults(func=_cmd_drc)

    p_ext = sub.add_parser("extract", help="Extract EasyEDA Pro board topology and geometry to JSON")
    p_ext.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_ext.add_argument("-o", "--output", default=None, help="Output JSON file path (omit to print metadata)")
    p_ext.set_defaults(func=_cmd_extract)

    p_bun = sub.add_parser("bundle", help="Build standalone single-file offline X-Ray Audit Studio HTML")
    p_bun.add_argument("project", nargs="?", default=None, help="Board path (omit when using --blank)")
    p_bun.add_argument("--blank", action="store_true", help="Build universal drag-and-drop studio without embedded board")
    p_bun.add_argument("-o", "--output", required=True, help="Output .html file path")
    p_bun.set_defaults(func=_cmd_bundle)

    p_stu = sub.add_parser("studio", help="Start interactive PCB X-Ray Audit Studio Web Server")
    p_stu.add_argument("--host", default="127.0.0.1", help="Bind host (use 0.0.0.0 for LAN / iPad access)")
    p_stu.add_argument("--port", type=int, default=8765, help="Port (default 8765)")
    p_stu.add_argument("--root", action="append", default=[], help="Project root directory to scan (repeatable)")
    p_stu.set_defaults(func=_cmd_studio)

    p_doc = sub.add_parser("doctor", help="Check official EasyEDA Pro CLI binary and bridge status")
    p_doc.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro / easyeda-pro binary")
    p_doc.set_defaults(func=_cmd_doctor)

    p_mcp = sub.add_parser("mcp", help="Start JSON-RPC 2.0 stdio MCP server for AI coding agents")
    p_mcp.set_defaults(func=_cmd_mcp)

    return ap


def main(argv: list[str] | None = None) -> None:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.command == "bundle" and not args.blank and not args.project:
        ap.error("bundle requires either a project path or --blank")
    sys.exit(args.func(args))
