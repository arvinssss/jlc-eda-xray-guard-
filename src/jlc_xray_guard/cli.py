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
import time
from pathlib import Path

from . import __version__
from .bundler import build_offline_html
from .epcb_parser import extract_from_path
from .esch_parser import extract_project_sch
from .fc_catalog import PART_CATALOG
from .fc_planner import plan_flight_controller
from .isomorphism import verify_isomorphism
from .lceda_bridge import doctor as bridge_doctor, run_headless_drc
from .rules_gate import run_board_audit
from .sch_diff import diff_sch_vs_pcb
from .studio_server import serve_studio


def _cmd_audit(args: argparse.Namespace) -> int:
    # CLI flag name -> rules_gate threshold key
    threshold_map = {
        "min_trace_warn": "min_trace_warn",
        "min_trace_error": "min_trace_error",
        "via_annular": "via_annular_min",
        "via_wall": "via_wall_min",
        "edge_clearance": "board_edge_min",
        "same_net_overlap": "same_net_overlap_min",
        "snap_eps": "snap_eps",
    }
    thresholds = {
        key: getattr(args, flag)
        for flag, key in threshold_map.items()
        if getattr(args, flag) is not None
    }
    res = run_board_audit(
        args.project,
        allow_diffs=set(args.allow_diff),
        max_depth=args.depth,
        thresholds=thresholds or None,
    )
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
        print(
            f"  DFM: non-octilinear={s['non_octilinear']} narrow-trace={s['narrow_trace']} "
            f"same-net-overlap={s['same_net_overlaps']} dangling={s['dangling_stubs']} "
            f"via-annular-wall={s['via_annular_wall']} edge={s['edge_clearance']} via-in-pad={s['via_in_pad']}"
        )
        print(f"  Elapsed: {s['elapsed_ms']:.0f} ms (parse + geometry + DFM + 6-hop, in-process)")
        for d in res["diagnostics"][:25]:
            print(f"  [{d['severity']}] {d['rule_id']} @ {d['xy_mm']} | {d['reason']}")
        if len(res["diagnostics"]) > 25:
            print(f"  ... ({len(res['diagnostics']) - 25} more diagnostics omitted; pass --json for full list)")
        print(f"AUDIT_PASS = {res['pass']}")
    return 0 if res["pass"] else 2


def _cmd_schdiff(args: argparse.Namespace) -> int:
    t_start = time.perf_counter()
    sch = extract_project_sch(args.project)
    pcb = extract_from_path(args.project)
    res = diff_sch_vs_pcb(sch, pcb)
    diff_ms = res["summary"].get("elapsed_ms", 0.0)
    res["summary"]["diff_ms"] = diff_ms
    res["summary"]["elapsed_ms"] = round((time.perf_counter() - t_start) * 1000.0, 1)
    res["summary"]["pages"] = len(sch["meta"]["pages"])

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        s = res["summary"]
        print(
            f"SCH vs PCB Cross-Check | Pages: {s['pages']} | "
            f"Refs: {s['refs_sch']} (SCH) / {s['refs_pcb']} (PCB) | Pins compared: {s['pins_compared']}"
        )
        print(
            f"  Errors: {s['errors']} (net-mismatch={s['pin_net_mismatches']}, "
            f"missing-in-PCB={s['missing_in_pcb']}, missing-in-SCH={s['missing_in_sch']}) | "
            f"Warnings: {s['warnings']} (unresolved={s['pins_unresolved']})"
        )
        print(f"  Nets: {s['nets_sch']} (SCH) / {s['nets_pcb']} (PCB)")
        for d in res["diagnostics"][:25]:
            print(f"  [{d['severity']}] {d['rule_id']} {'/'.join(d['refs'])} | {d['reason']}")
        if len(res["diagnostics"]) > 25:
            print(f"  ... ({len(res['diagnostics']) - 25} more diagnostics omitted; pass --json for full list)")
        print(f"  Elapsed: {s['elapsed_ms']:.0f} ms (parse + reconcile, in-process)")
        print(f"SCHDIFF_PASS = {res['pass']}")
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


def _cmd_plan(args: argparse.Namespace) -> int:
    if args.catalog:
        if args.json:
            print(json.dumps(PART_CATALOG, ensure_ascii=False, indent=2))
        else:
            print("Curated Flight Controller Part Catalog (Red/Black Tier Advisory):")
            for cat, items in PART_CATALOG.items():
                print(f"\n[{cat.upper()}]")
                for part, meta in items.items():
                    print(f"  {part:<18s} [{meta['tier']:<6s}] {meta['lcsc']:<16s} | {meta['reason']}")
        return 0

    overrides: dict[str, object] = {}
    for k in ("mcu", "imu1", "imu2", "baro", "osd", "storage", "vtx_power"):
        val = getattr(args, k, None)
        if val is not None:
            overrides[k] = val
    if args.size:
        w_s, h_s = args.size.lower().split("x")
        overrides["size_mm"] = [float(w_s), float(h_s)]

    res = plan_flight_controller(overrides)
    if args.output:
        out_p = Path(args.output).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        sp = res["spec"]
        print(
            f"FC Spec Plan | {sp['board_name']} | {sp['size_mm'][0]}x{sp['size_mm'][1]} mm "
            f"(Mount {sp['mount_pitch_mm'][0]}x{sp['mount_pitch_mm'][1]} M3) | {sp['layers']}L"
        )
        for role, sel in res["selections"].items():
            print(f"  {role:<22s}: [{sel['tier']:<6s}] {sel['part']:<16s} ({sel['lcsc'] or 'N/A'})")
        print(f"  STM32F405 Pins Assigned: {res['pin_count_assigned']} | Pin Conflicts: {len(res['pin_conflicts'])}")
        for a in res["advisories"]:
            print(f"  [{a['severity']}/{a['tier']}] {a['role']} ({a['part']}): {a['reason']} -> GOLD: {a['recommended_gold']}")
        for c in res["pin_conflicts"]:
            print(f"  [ERROR] {c}")
        print(f"PLAN_PASS = {res['pass']}")
    return 0 if res["pass"] else 2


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
    p_aud.add_argument("--min-trace-warn", type=float, default=None, help="Override narrow-trace WARN threshold in mm (default 0.127)")
    p_aud.add_argument("--min-trace-error", type=float, default=None, help="Override narrow-trace ERROR threshold in mm (default 0.090)")
    p_aud.add_argument("--via-annular", type=float, default=None, help="Override minimum via annular ring in mm (default 0.075)")
    p_aud.add_argument("--via-wall", type=float, default=None, help="Override minimum via hole-wall gap in mm (default 0.300)")
    p_aud.add_argument("--edge-clearance", type=float, default=None, help="Override minimum copper-to-board-edge clearance in mm (default 0.300)")
    p_aud.add_argument("--same-net-overlap", type=float, default=None, help="Override same-net collinear overlap threshold in mm (default 0.020)")
    p_aud.add_argument("--snap-eps", type=float, default=None, help="Override geometry snapping tolerance in mm (default 0.005)")
    p_aud.add_argument("--json", action="store_true", help="Output machine-readable Diagnostic JSON")
    p_aud.set_defaults(func=_cmd_audit)

    p_sch = sub.add_parser("schdiff", help="Cross-check schematic netlist against PCB netlist (offline)")
    p_sch.add_argument("project", help="Path to .eprj3 project folder or .eprj3 file")
    p_sch.add_argument("--json", action="store_true", help="Output machine-readable reconciliation JSON")
    p_sch.set_defaults(func=_cmd_schdiff)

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

    p_pln = sub.add_parser("plan", help="Generate/validate curated FC spec with red/black part tiers & F405 pin map")
    p_pln.add_argument("--catalog", action="store_true", help="Print the curated part tier catalog and exit")
    p_pln.add_argument("--mcu", default=None, help="Override MCU (default: STM32F405RGT6)")
    p_pln.add_argument("--imu1", default=None, help="Override primary SPI1 IMU (default: ICM-42688-P)")
    p_pln.add_argument("--imu2", default=None, help="Override secondary SPI2 IMU or NONE (default: LSM6DSV16XTR)")
    p_pln.add_argument("--baro", default=None, help="Override barometer (default: BMP581)")
    p_pln.add_argument("--osd", default=None, help="Override analog OSD (default: AT7456E, or NONE)")
    p_pln.add_argument("--storage", default=None, help="Override storage (default: SD_PLUS_FLASH)")
    p_pln.add_argument("--vtx-power", dest="vtx_power", default=None, help="Override VTX power rail")
    p_pln.add_argument("--size", default=None, help="Override board outline WxH in mm (e.g. 37x37 or 36x36)")
    p_pln.add_argument("-o", "--output", default=None, help="Write validated fc_spec JSON to file")
    p_pln.add_argument("--json", action="store_true", help="Output JSON")
    p_pln.set_defaults(func=_cmd_plan)

    return ap


def main(argv: list[str] | None = None) -> None:
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.command == "bundle" and not args.blank and not args.project:
        ap.error("bundle requires either a project path or --blank")
    sys.exit(args.func(args))
