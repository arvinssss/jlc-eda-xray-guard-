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
from .native import native_status, run_native_board_audit
from .quality import run_quality_audit
from .report_builder import build_audit_report_html
from .rules_gate import run_board_audit
from .sch_diff import diff_sch_vs_pcb
from .studio_server import serve_studio
from .view3d_builder import build_view3d_html


def _cmd_audit(args: argparse.Namespace) -> int:
    # CLI flag name -> rules_gate threshold key
    threshold_map = {
        "min_trace_warn": "min_trace_warn",
        "min_trace_error": "min_trace_error",
        "via_annular": "via_annular_min",
        "via_wall": "via_wall_min",
        "edge_clearance": "board_edge_min",
        "same_net_overlap": "same_net_overlap_min",
        "min_clearance": "min_clearance",
        "power_clearance": "power_clearance",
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
        print(
            f"  Electrical: unconnected-nets={s.get('unconnected_nets', 0)} shorts={s.get('clearance_shorts', 0)} "
            f"clearance={s.get('clearance_errors', 0)} drill-collision={s.get('drill_collisions', 0)} "
            f"unpoured={s.get('unpoured_outlines', 0)}"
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


def _cmd_report(args: argparse.Namespace) -> int:
    res = build_audit_report_html(
        args.project,
        allow_diffs=set(args.allow_diff),
        max_depth=args.depth,
        include_schdiff=not args.no_schdiff,
        include_native=not args.no_native,
        output_path=args.output,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"Generated interactive Audit Report -> {res['output']} ({res['bytes']:,} bytes) | "
            f"Board: {res['board']} | AUDIT_PASS={res['pass']} ({res['errors']}E/{res['warnings']}W) | "
            f"SCH={res['schdiff_pass']} | NativeC++={res['native_used']}"
        )
    return 0


def _cmd_view3d(args: argparse.Namespace) -> int:
    res = build_view3d_html(args.project, output_path=args.output, title=args.title)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"Generated 3D Floating PCB Viewer -> {res['output']} ({res['bytes']:,} bytes) | "
            f"Board: {res['board']} ({res['board_mm'][0]}x{res['board_mm'][1]} mm, {res['layers']}L, "
            f"{res['components']} comps, {res['traces']} traces, {res['vias']} vias)"
        )
    return 0


def _cmd_native_audit(args: argparse.Namespace) -> int:
    st = native_status()
    if not st["pcb_turbo_available"]:
        msg = {
            "status": "NOT_BUILT",
            "exit_code": 4,
            "native_status": st,
            "hint": "Optional C++20 native engine is not built. Run `python native/build.py` (or `py -X utf8 native/build.py` on Windows).",
        }
        if args.json:
            print(json.dumps(msg, ensure_ascii=False, indent=2))
        else:
            print("Native C++20 Engine: NOT_BUILT (exit 4)")
            print(f"  Hint: {msg['hint']}")
        return 4

    board = extract_from_path(args.project)
    res = run_native_board_audit(
        board,
        clr_min=args.clr_min,
        wall_min=args.wall_min,
        include_pours=not args.no_pours,
        gnd_net=args.gnd_net,
        pwr_net=args.pwr_net,
    )
    passed = (res["clearance_violations"] == 0) and (len(res.get("unconnected_nets") or []) == 0)
    res["pass"] = passed
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"Native C++20 Audit ({res['engine']}) | Board: {res['board_mm'][0]}x{res['board_mm'][1]} mm | "
            f"Pads: {res['primitives']['pads']} | Lines: {res['primitives']['lines']} | Vias: {res['primitives']['vias']}"
        )
        print(
            f"  Clearance violations: {res['clearance_violations']} | Unconnected nets: {len(res.get('unconnected_nets') or [])} | "
            f"Min via wall: {res['min_wall_mm']} mm | "
            f"Board audit: {res['audit_board_ms']} ms | Pours ({len(res['pour_planes'])} planes): {res['audit_pours_ms']} ms"
        )
        print(f"NATIVE_AUDIT_PASS = {passed}")
    return 0 if passed else 2


def _cmd_sim(args: argparse.Namespace) -> int:
    from .physics import run_multiphysics_sim

    res = run_multiphysics_sim(
        args.project,
        before_path=args.before,
        solvers=args.solvers,
        i_out_a=args.iout,
        output_html=args.output,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        sa = res["solvers_available"]
        print(
            f"Multi-Physics Lab | Board: {res['project']} ({res['board_mm'][0]}x{res['board_mm'][1]} mm) | "
            f"Thermal/Laplace={sa['thermal_laplace']} | EMI/FDTD={sa['emi_fdtd']} | SPICE={sa['spice']}"
        )
        if res.get("thermal_summary"):
            print(f"  Thermal: {res['thermal_summary']}")
        if res.get("emi_summary"):
            print(f"  EMI    : {res['emi_summary']}")
        for w in res.get("warnings") or []:
            print(f"  [WARN] {w}")
        if res.get("html"):
            print(f"  HTML   : {res['html']}")
    return int(res.get("exit_code", 4))


def _cmd_layout_check(args: argparse.Namespace) -> int:
    from .courtyard import run_layout_check

    res = run_layout_check(
        args.project,
        silk_box=not args.no_silk_box,
        body=not args.no_body,
        min_gap_mm=args.min_gap,
        min_silk_box_mm=args.min_silk_box,
        min_edge_mm=args.min_edge,
        min_copper_mm=args.min_copper,
        strict=args.strict,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        d = res.get("data") or {}
        print(
            f"Layout Courtyard Gate | Status: {res['status']} | Components: {d.get('componentCount', 0)} | "
            f"Body collisions: {len(d.get('collisions', []))} | Silk-box violations: {len(d.get('silkBoxViolations', []))} | "
            f"Min silk-box gap: {d.get('minSilkBoxGapMm')} mm"
        )
        for msg in (res.get("fatal") or [])[:15]:
            print(f"  [FATAL] {msg}")
        for msg in (res.get("warn") or [])[:10]:
            print(f"  [WARN] {msg}")
        print(f"LAYOUT_PASS = {res['pass']}")
    return int(res.get("exit_code", 2))


def _cmd_lint(args: argparse.Namespace) -> int:
    from .eda_exec import lint_js

    res = lint_js(args.target)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"Static EasyEDA JS API Lint | Files: {res['files_checked']} | "
            f"Indexed classes: {res.get('indexed_classes', 0)} | Issues: {res.get('issue_count', 0)}"
        )
        for iss in (res.get("issues") or [])[:25]:
            print(f"  [{iss['level'].upper()}] {iss['file']}:{iss['line']} {iss['snippet']} — {iss['message']}")
        print(f"LINT_PASS = {res['pass']}")
    return int(res.get("exit_code", 2))


def _cmd_invoke(args: argparse.Namespace) -> int:
    from .eda_exec import invoke_js_script

    parsed_args = json.loads(args.args) if args.args else None
    res = invoke_js_script(
        args.script,
        project_path=args.project,
        args=parsed_args,
        read_only=not args.writable,
        skip_lint=args.skip_lint,
        lceda_bin=args.lceda_bin,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"EasyEDA Invoke | Status: {res['status']} (exit {res['exit_code']})")
        if res.get("error"):
            print(f"  Error: {res['error']}")
    return int(res.get("exit_code", 4))


def _cmd_lcsc(args: argparse.Namespace) -> int:
    from .eda_exec import query_lcsc

    res = query_lcsc(args.query, limit=args.limit, lceda_bin=args.lceda_bin, timeout=args.timeout)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"LCSC Query ({args.query}) | Status: {res['status']} (exit {res['exit_code']})")
        if res.get("error"):
            print(f"  Error: {res['error']}")
    return int(res.get("exit_code", 4))


def _cmd_pack(args: argparse.Namespace) -> int:
    from .eda_exec import export_fab_pack

    res = export_fab_pack(
        args.project,
        args.output,
        prefix=args.prefix,
        lceda_bin=args.lceda_bin,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"Fab Pack Export | Status: {res['status']} (exit {res['exit_code']})")
        for f in res.get("files") or []:
            print(f"  [{f['kind']}] {f['name']} ({f['bytes']:,} B, sha256={f['sha256'][:12]}...)")
        if res.get("error"):
            print(f"  Error: {res['error']}")
    return int(res.get("exit_code", 4))


def _cmd_studio(args: argparse.Namespace) -> int:
    roots = [Path(r) for r in args.root] if args.root else None
    serve_studio(host=args.host, port=args.port, extra_roots=roots)
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    info = bridge_doctor(args.lceda_bin)
    info["native_cpp20"] = native_status()
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if info["binary"] else 4


def _cmd_do(args: argparse.Namespace) -> int:
    from .live_commander import execute_command

    text = " ".join(args.instruction).strip()
    if not text:
        print("[ERROR] 请提供一句自然语言或语音指令，例如：jlc-xray-guard do \"看看电调的 3D 视图\"", file=sys.stderr)
        return 2
    res = execute_command(
        text,
        project=args.project,
        dry_run=args.dry_run,
        lceda_bin=args.lceda_bin,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res.get("blocked"):
            print(f"[BLOCKED] {res.get('reason')}")
            return 2
        if not res.get("ok") and res.get("error"):
            print(f"[ERROR] {res.get('error')}", file=sys.stderr)
            return 2
        proj = res.get("project", {})
        print(f"Project : {proj.get('name')} ({proj.get('eprj3')})")
        print(f"Actions : {', '.join(res.get('intent', {}).get('actions', []))}")
        for st in res.get("steps", []):
            act = st.get("action")
            status = st.get("status") or ("OK" if isinstance(st.get("result"), dict) and st["result"].get("ok") is not False else "DONE")
            print(f"  -> [{act}] {status}")
    if res.get("blocked"):
        return 2
    if any(st.get("status") == "UNKNOWN" for st in res.get("steps", [])):
        return 4
    return 0 if res.get("ok") else 2


def _cmd_quality(args: argparse.Namespace) -> int:
    res = run_quality_audit(
        args.project,
        allow_diffs=args.allow_diff,
        skip_layout=args.no_layout,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        pol = res["policy"]
        ps = res["summary"]["pillar_scores"]
        print(
            f"Quality Gate | {Path(args.project).name} | Stage: {res['stage']} | "
            f"Score: {res['score']:.1f}/100 ({res['grade']}) | Verdict: {res['verdict']}"
        )
        print(
            "  Pillars : "
            + " | ".join(f"{k}={v:.1f}" for k, v in ps.items())
        )
        for f in res["findings"]:
            tag = "STRUCTURAL_FAIL" if f["structural_fail"] else f["severity"]
            print(f"  [{tag:15s}] {f['rule_id']:24s} | {f['reason']}")
            print(f"                    -> {f['rebuild_guidance']}")
        print(f"  POLICY  : {pol['action']} (allow_local_patch={pol['allow_local_patch']})")
        print(f"            {pol['message']}")
    return 0 if res["pass"] else 2


def _cmd_finish(args: argparse.Namespace) -> int:
    from .finishing import (
        plan_anime_art_stamp,
        plan_connector_pin_labels,
        plan_gnd_stitching_vias,
        plan_tidy_silkscreen_v2,
    )
    from .live_commander import (
        label_connector_pins_live,
        stamp_anime_art_live,
        stitch_gnd_vias_live,
        tidy_silkscreen_live,
    )

    proj = Path(args.project).resolve()
    eprj3 = proj if proj.is_file() and proj.suffix.lower() == ".eprj3" else next(iter(sorted(proj.glob("*.eprj3"))), None) if proj.is_dir() else None
    tool = args.tool

    if args.apply_live:
        if eprj3 is None:
            print(f"[ERROR] --apply-live requires an .eprj3 project folder/file: {proj}", file=sys.stderr)
            return 2
        if tool == "silk":
            res = tidy_silkscreen_live(eprj3, mode=args.mode, save=args.save, lceda_bin=args.lceda_bin)
        elif tool == "pin-labels":
            res = label_connector_pins_live(eprj3, save=args.save, lceda_bin=args.lceda_bin)
        elif tool == "stitch-vias":
            res = stitch_gnd_vias_live(eprj3, gnd_net=args.gnd_net, pitch_mm=args.pitch, save=args.save, lceda_bin=args.lceda_bin)
        else:
            res = stamp_anime_art_live(
                eprj3,
                image_path=args.image,
                side=args.side,
                include_gold_highlights=not args.no_gold,
                preview_png=args.preview,
                save=args.save,
                lceda_bin=args.lceda_bin,
            )
    else:
        if tool == "silk":
            res = plan_tidy_silkscreen_v2(proj, mode=args.mode)
        elif tool == "pin-labels":
            res = plan_connector_pin_labels(proj)
        elif tool == "stitch-vias":
            res = plan_gnd_stitching_vias(proj, gnd_net=args.gnd_net, pitch_mm=args.pitch)
        else:
            res = plan_anime_art_stamp(
                proj,
                image_path=args.image,
                side=args.side,
                include_gold_highlights=not args.no_gold,
                preview_png=args.preview,
            )

    if args.json:
        # Omit huge polygon arrays in CLI JSON unless planning explicitly needs summary; keep compact summary + counts
        out_obj = {k: v for k, v in res.items() if k not in ("silk_polygons", "gold_mask_polygons")}
        if "silk_polygons" in res:
            out_obj["silk_polygon_count"] = len(res["silk_polygons"])
            out_obj["gold_mask_polygon_count"] = len(res.get("gold_mask_polygons") or [])
        print(json.dumps(out_obj, ensure_ascii=False, indent=2))
    else:
        print(f"Finish Tool [{tool}] | Project: {proj.name} | Live: {args.apply_live} | OK: {res.get('ok')}")
        print(f"  Summary: {res.get('summary') or res.get('planSummary')}")
        if res.get("undoableWithCtrlZ"):
            print("  Undo   : Single-tap Ctrl+Z reverts the entire batch atomically.")
        if res.get("preview_png") or res.get("previewPng"):
            print(f"  Preview: {res.get('preview_png') or res.get('previewPng')}")
    if not res.get("ok"):
        return 4 if "lceda-pro" in str(res.get("error", "")) else 2
    return 0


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
    p_aud.add_argument("--min-clearance", type=float, default=None, help="Override different-net copper clearance floor in mm (default 0.125)")
    p_aud.add_argument("--power-clearance", type=float, default=None, help="Override power/HV different-net clearance floor in mm (default 0.195)")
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

    p_rep = sub.add_parser("report", help="Generate standalone interactive 10-gate + threshold-slider HTML audit report")
    p_rep.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_rep.add_argument("-o", "--output", required=True, help="Output .html file path")
    p_rep.add_argument("--allow-diff", action="append", default=[], help="Intentional shared-pin allowlist (e.g. U_M*.9)")
    p_rep.add_argument("--depth", type=int, default=6, help="Max passive traversal depth (default 6)")
    p_rep.add_argument("--no-schdiff", action="store_true", help="Skip schematic-vs-PCB reconciliation even if sch/ exists")
    p_rep.add_argument("--no-native", action="store_true", help="Skip optional C++20 native benchmark even if compiled")
    p_rep.add_argument("--json", action="store_true", help="Output summary JSON")
    p_rep.set_defaults(func=_cmd_report)

    p_3d = sub.add_parser("view3d", help="Generate standalone 3D floating exploded-stackup & net-highlight HTML viewer")
    p_3d.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_3d.add_argument("-o", "--output", required=True, help="Output .html file path")
    p_3d.add_argument("--title", default=None, help="Override display board title")
    p_3d.add_argument("--json", action="store_true", help="Output summary JSON")
    p_3d.set_defaults(func=_cmd_view3d)

    p_nat = sub.add_parser("native-audit", help="Run optional C++20 continuous clearance & morphological pour audit")
    p_nat.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_nat.add_argument("--clr-min", type=float, default=0.200, help="Minimum copper clearance in mm (default 0.200)")
    p_nat.add_argument("--wall-min", type=float, default=0.300, help="Minimum via hole-wall clearance in mm (default 0.300)")
    p_nat.add_argument("--gnd-net", default=None, help="Override ground plane net name (default: auto-detected)")
    p_nat.add_argument("--pwr-net", default=None, help="Override primary power plane net name (default: auto-detected)")
    p_nat.add_argument("--no-pours", action="store_true", help="Skip 4-plane morphological pour neck-down audit")
    p_nat.add_argument("--json", action="store_true", help="Output JSON")
    p_nat.set_defaults(func=_cmd_native_audit)

    p_sim = sub.add_parser("sim", help="Run decoupled multi-physics numerical simulation (Thermal/Laplace/EMI/SPICE)")
    p_sim.add_argument("project", help="Path to .eprj3 project folder, .eprj3 file, or .epcb2")
    p_sim.add_argument("-o", "--output", default=None, help="Output zero-CDN Multi-Physics Lab HTML path")
    p_sim.add_argument("--before", default=None, help="Optional baseline board path for before/after comparison")
    p_sim.add_argument("--solvers", default="thermal,emi,laplace,spice", help="Comma-separated solvers (default: thermal,emi,laplace,spice)")
    p_sim.add_argument("--iout", type=float, default=3.0, help="Load current in Amps for thermal/Laplace PDE (default: 3.0)")
    p_sim.add_argument("--json", action="store_true", help="Output JSON")
    p_sim.set_defaults(func=_cmd_sim)

    p_lay = sub.add_parser("layout-check", help="Run offline L1 body + L2 pure silk-box placement courtyard gate with push vectors")
    p_lay.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, or .epcb2")
    p_lay.add_argument("--no-silk-box", action="store_true", help="Disable L2 pure silk-box (Layer 3) clearance check")
    p_lay.add_argument("--no-body", action="store_true", help="Disable L1 body (Layer 48) mode")
    p_lay.add_argument("--min-gap", type=float, default=0.35, help="Minimum courtyard gap warning in mm (default 0.35)")
    p_lay.add_argument("--min-silk-box", type=float, default=0.10, help="Minimum pure silk-box gap in mm (default 0.10)")
    p_lay.add_argument("--min-edge", type=float, default=0.50, help="Minimum component-to-edge margin in mm (default 0.50)")
    p_lay.add_argument("--min-copper", type=float, default=0.20, help="Minimum inter-component copper gap in mm (default 0.20)")
    p_lay.add_argument("--strict", action="store_true", help="Escalate tight-gap warnings to fatal")
    p_lay.add_argument("--json", action="store_true", help="Output JSON")
    p_lay.set_defaults(func=_cmd_layout_check)

    p_lnt = sub.add_parser("lint", help="Offline static validation of EasyEDA Pro JS `eda.*` API calls (~5 ms)")
    p_lnt.add_argument("target", help="Path to a .js file or directory of .js scripts")
    p_lnt.add_argument("--json", action="store_true", help="Output JSON")
    p_lnt.set_defaults(func=_cmd_lint)

    p_inv = sub.add_parser("invoke", help="Lint and execute a JS script via official headless `lceda-pro` CLI")
    p_inv.add_argument("script", help="Path to .js script to execute")
    p_inv.add_argument("--project", default=None, help="Optional .eprj3 project path")
    p_inv.add_argument("--args", default=None, help="Optional JSON object string passed to script via --args")
    p_inv.add_argument("--writable", action="store_true", help="Operate directly on target project instead of isolated temp clone")
    p_inv.add_argument("--skip-lint", action="store_true", help="Skip offline static API lint before execution")
    p_inv.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro binary")
    p_inv.add_argument("--timeout", type=int, default=90, help="Execution timeout in seconds")
    p_inv.add_argument("--json", action="store_true", help="Output JSON")
    p_inv.set_defaults(func=_cmd_invoke)

    p_lc = sub.add_parser("lcsc", help="Query LCSC part symbol/footprint/pins/3D via official `lceda-pro` CLI")
    p_lc.add_argument("query", help="LCSC part code (e.g. C82351) or keyword")
    p_lc.add_argument("--limit", type=int, default=8, help="Max results (default 8)")
    p_lc.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro binary")
    p_lc.add_argument("--timeout", type=int, default=60, help="Timeout in seconds")
    p_lc.add_argument("--json", action="store_true", help="Output JSON")
    p_lc.set_defaults(func=_cmd_lcsc)

    p_pk = sub.add_parser("pack", help="Export Gerber/BOM/CPL manufacturing pack from isolated clone with SHA-256 verification")
    p_pk.add_argument("project", help="Path to .eprj3 folder or .eprj3 file")
    p_pk.add_argument("-o", "--output", required=True, help="Output directory for exported manufacturing files")
    p_pk.add_argument("--prefix", default="fab", help="Output file prefix (default: fab)")
    p_pk.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro binary")
    p_pk.add_argument("--timeout", type=int, default=120, help="Timeout in seconds")
    p_pk.add_argument("--json", action="store_true", help="Output JSON")
    p_pk.set_defaults(func=_cmd_pack)

    p_stu = sub.add_parser("studio", help="Start interactive PCB X-Ray Audit Studio Web Server")
    p_stu.add_argument("--host", default="127.0.0.1", help="Bind host (use 0.0.0.0 for LAN / iPad access)")
    p_stu.add_argument("--port", type=int, default=8765, help="Port (default 8765)")
    p_stu.add_argument("--root", action="append", default=[], help="Project root directory to scan (repeatable)")
    p_stu.set_defaults(func=_cmd_studio)

    p_doc = sub.add_parser("doctor", help="Check official EasyEDA Pro CLI binary and bridge status")
    p_doc.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro / easyeda-pro binary")
    p_doc.set_defaults(func=_cmd_doctor)

    p_do = sub.add_parser("do", help="Natural-language / voice intent router driving live EasyEDA Pro + offline audit tools")
    p_do.add_argument("instruction", nargs="+", help="Natural Chinese/English instruction, e.g. '看看电调的 3D 视图'")
    p_do.add_argument("--project", default=None, help="Optional explicit .eprj3 project path (auto-detected if omitted)")
    p_do.add_argument("--dry-run", action="store_true", help="Parse intent & match project without opening EasyEDA Pro")
    p_do.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro binary")
    p_do.add_argument("--json", action="store_true", help="Output JSON")
    p_do.set_defaults(func=_cmd_do)

    p_qual = sub.add_parser(
        "quality",
        help="Layout & routing excellence gate (6 pillars; enforces REBUILD_FROM_ZERO with no local patching on structural failure)",
    )
    p_qual.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_qual.add_argument("--allow-diff", action="append", default=[], help="Intentional shared-pin allowlist (e.g. U_M*.9)")
    p_qual.add_argument("--no-layout", action="store_true", help="Skip courtyard layout-check pillar")
    p_qual.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    p_qual.set_defaults(func=_cmd_quality)

    p_fin = sub.add_parser(
        "finish",
        help="Pre-tapeout Swiss-Army micro-tools: silk (V2 tidy), pin-labels (connector pinout), stitch-vias (GND shield), art (DRC-safe ENIG anime art)",
    )
    p_fin.add_argument("tool", choices=["silk", "pin-labels", "stitch-vias", "art"], help="Finishing micro-tool to run")
    p_fin.add_argument("project", help="Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2")
    p_fin.add_argument("--apply-live", action="store_true", help="Apply directly inside live EasyEDA Pro (1-tap Ctrl+Z undoable)")
    p_fin.add_argument("--mode", choices=["all", "dense_minimal"], default="all", help="Silkscreen V2 mode (default: all)")
    p_fin.add_argument("--gnd-net", default="GND", help="Ground net name for stitch-vias (default: GND)")
    p_fin.add_argument("--pitch", type=float, default=3.5, help="Perimeter via pitch in mm for stitch-vias (default: 3.5)")
    p_fin.add_argument("--image", default=None, help="Optional PNG/JPG image path for `art` (defaults to built-in cyber mascot)")
    p_fin.add_argument("--side", choices=["bottom", "top"], default="bottom", help="Target PCB side for `art` (default: bottom)")
    p_fin.add_argument("--no-gold", action="store_true", help="Silkscreen-only mode for `art` (skip 24K gold mask highlights)")
    p_fin.add_argument("--preview", default=None, help="Optional output PNG path for matte-black gold preview (`art`)")
    p_fin.add_argument("--save", action="store_true", help="Save PCB after --apply-live (default: unsaved so Ctrl+Z is trivial)")
    p_fin.add_argument("--lceda-bin", default=None, help="Override path to lceda-pro binary")
    p_fin.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    p_fin.set_defaults(func=_cmd_finish)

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
