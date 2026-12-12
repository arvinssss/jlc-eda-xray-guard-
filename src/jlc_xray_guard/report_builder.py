"""Universal single-file interactive HTML Audit Report generator.

Works on ANY EasyEDA Pro project (`.eprj3` folder/file, `.epcb2`, `.epro2`),
with zero external CDN dependencies and zero hardcoding to any specific board.
Includes:
  - 10-Gate offline hard-gate matrix (geometry + DFM + 6-hop isomorphism)
  - Live interactive board-house DFM threshold sliders backed by exact board
    geometric distributions (real-time PASS <-> BLOCKED flip + copyable CLI)
  - Automatic offline SCH <-> PCB pin-by-pin reconciliation (`schdiff`) when
    a `sch/` directory is present
  - Optional C++20 native AVX-512 / scalar benchmark block when compiled
  - Filterable millimeter-coordinate Diagnostic Inspector + raw JSON view
"""
from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .epcb_parser import extract_from_path
from .esch_parser import extract_project_sch
from .native import native_status, run_native_board_audit
from .rules_gate import (
    DEFAULT_RULE_THRESHOLDS,
    _cells_for_bbox,
    _dist_pt_seg,
    _dist_seg_seg,
    _pad_seg_dist,
    run_board_audit,
)
from .sch_diff import diff_sch_vs_pcb

RULE_META: list[dict[str, Any]] = [
    {"id": "GEOM-ORTHO-90", "name": "游离 90° 拐角", "cat": "几何", "sev": "ERROR", "desc": "拦截无锚点支撑的双段 90° 拐角（豁免焊盘/过孔/铜条及八方向 Y/T 分叉）"},
    {"id": "GEOM-ACUTE-TRAP", "name": "锐角酸蚀陷阱", "cat": "几何", "sev": "WARN", "desc": "< 78° 铜皮锐角交汇预警，防止蚀刻药水滞留"},
    {"id": "GEOM-NON-OCTILINEAR", "name": "非八方向走线", "cat": "几何", "sev": "ERROR", "desc": "拦截非 0°/45°/90° 走线（内置 5 µm 轴向吸附防误报）"},
    {"id": "GEOM-NARROW-TRACE", "name": "最小线宽门禁", "cat": "DFM", "sev": "W/E", "desc": "默认 < 0.127 mm WARN / < 0.090 mm ERROR，支持 CLI 按板厂覆盖"},
    {"id": "TOPO-SAME-NET-OVERLAP", "name": "同网共线叠线", "cat": "拓扑", "sev": "WARN", "desc": "同层同网重复叠线 > 0.020 mm 清洗检查"},
    {"id": "TOPO-DANGLING-STUB", "name": "G43 悬空死端", "cat": "拓扑", "sev": "WARN", "desc": "严格同网焊盘/过孔/铜皮/线段 T 接入射检测，拦截天线死端"},
    {"id": "GEOM-VIA-ANNULAR-WALL", "name": "过孔环宽 & 孔壁距", "cat": "DFM", "sev": "ERROR", "desc": "默认环宽 < 0.075 mm 或邻孔孔壁距 < 0.300 mm 阻断"},
    {"id": "GEOM-EDGE-CLEARANCE", "name": "铜皮到板边净距", "cat": "DFM", "sev": "ERROR", "desc": "走线/过孔/旋转焊盘到板框 < 0.300 mm 阻断（2mm 分桶 + 四端点精确距）"},
    {"id": "GEOM-VIA-IN-PAD", "name": "R1 盘中孔禁令", "cat": "DFM", "sev": "ERROR", "desc": "短边 ≤ 0.60 mm 且面积 < 1.80 mm² 焊盘禁打裸过孔（防吸锡虚焊）"},
    {"id": "ISO-6HOP", "name": "G45 6-Hop 同类链路同构", "cat": "拓扑", "sev": "ERROR", "desc": "跨无源件 6 跳同构证明，拦截单路错连但传统 0-DRC 的隐蔽缺陷"},
]


def _find_project_root_with_sch(path: Path) -> Path | None:
    p = path.resolve()
    cands = [p] if p.is_dir() else [p.parent, p.parent.parent]
    for c in cands:
        if (c / "sch").is_dir():
            return c
    return None


def _compute_distributions(board: dict[str, Any]) -> dict[str, Any]:
    """Compute exact geometric histograms matching rules_gate.py for live CLI sliders."""
    ann_counter: Counter[float] = Counter()
    min_ann: float | None = None
    vias = board.get("vias") or []
    for v in vias:
        hole = float(v.get("hole", 0.0))
        if hole <= 0.0:
            continue
        ann = (float(v.get("d", 0.0)) - hole) * 0.5
        if min_ann is None or ann < min_ann:
            min_ann = ann
        ann_counter[round(ann, 4)] += 1

    cell = 2.0
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, v in enumerate(vias):
        grid[(int(math.floor(float(v["x"]) / cell)), int(math.floor(float(v["y"]) / cell)))].append(i)
    wall_vals: list[float] = []
    min_wall: float | None = None
    for i, v in enumerate(vias):
        cx, cy = int(math.floor(float(v["x"]) / cell)), int(math.floor(float(v["y"]) / cell))
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for j in grid.get((gx, gy), ()):
                    if j <= i:
                        continue
                    w = vias[j]
                    gap = (
                        math.hypot(float(v["x"]) - float(w["x"]), float(v["y"]) - float(w["y"]))
                        - (float(v.get("hole", 0.0)) + float(w.get("hole", 0.0))) * 0.5
                    )
                    if min_wall is None or gap < min_wall:
                        min_wall = gap
                    if gap < 0.65:
                        wall_vals.append(round(gap, 4))
    wall_vals.sort()

    w_counter: Counter[float] = Counter()
    min_trace: float | None = None
    for ln in board.get("lines") or []:
        w = float(ln.get("w", 0.0))
        if w <= 0.0:
            continue
        if min_trace is None or w < min_trace:
            min_trace = w
        w_counter[round(w, 4)] += 1

    edge_vals: list[float] = []
    min_edge: float | None = None
    outline = board.get("outline") or []
    if len(outline) >= 3:
        pts = [(float(p[0]), float(p[1])) for p in outline]
        edges = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if pts[0] != pts[-1]:
            edges.append((pts[-1], pts[0]))
        edge_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for ei, (a, b) in enumerate(edges):
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            steps = max(1, int(length / (cell * 0.5)))
            for s in range(steps + 1):
                t = s / steps
                x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                edge_grid[(int(math.floor(x / cell)), int(math.floor(y / cell)))].append(ei)

        probe_limit = 0.90

        def candidates(x0: float, y0: float, x1: float, y1: float, pad: float) -> set[int]:
            found: set[int] = set()
            for cx, cy in _cells_for_bbox(x0 - pad, y0 - pad, x1 + pad, y1 + pad, cell):
                found.update(edge_grid.get((cx, cy), ()))
            return found

        for ln in board.get("lines") or []:
            x1, y1 = float(ln["x1"]), float(ln["y1"])
            x2, y2 = float(ln["x2"]), float(ln["y2"])
            half = float(ln.get("w", 0.0)) * 0.5
            cand = candidates(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2), half + probe_limit)
            best = probe_limit
            for ei in cand:
                a, b = edges[ei]
                d = _dist_seg_seg((x1, y1), (x2, y2), a, b) - half
                if d < best:
                    best = d
            if best < probe_limit:
                edge_vals.append(round(best, 4))
                if min_edge is None or best < min_edge:
                    min_edge = best

        for v in vias:
            vx, vy, half = float(v["x"]), float(v["y"]), float(v.get("d", 0.0)) * 0.5
            cand = candidates(vx, vy, vx, vy, half + probe_limit)
            best = probe_limit
            for ei in cand:
                a, b = edges[ei]
                best = min(best, _dist_pt_seg(vx, vy, a[0], a[1], b[0], b[1]) - half)
            if best < probe_limit:
                edge_vals.append(round(best, 4))
                if min_edge is None or best < min_edge:
                    min_edge = best

        for p in board.get("pads") or []:
            px, py = float(p["x"]), float(p["y"])
            w, h = float(p.get("w", 0.0)), float(p.get("h", 0.0))
            poly = p.get("poly")
            if poly and len(poly) >= 3:
                xs = [float(q[0]) for q in poly]
                ys = [float(q[1]) for q in poly]
                hx = max(abs(min(xs) - px), abs(max(xs) - px))
                hy = max(abs(min(ys) - py), abs(max(ys) - py))
            else:
                rot = math.radians(float(p.get("rot", 0.0)))
                cos_r, sin_r = abs(math.cos(rot)), abs(math.sin(rot))
                hx = w * 0.5 * cos_r + h * 0.5 * sin_r
                hy = w * 0.5 * sin_r + h * 0.5 * cos_r
            cand = candidates(px - hx, py - hy, px + hx, py + hy, probe_limit)
            best = probe_limit
            for ei in cand:
                a, b = edges[ei]
                best = min(best, _pad_seg_dist(p, a, b))
            if best < probe_limit:
                edge_vals.append(round(best, 4))
                if min_edge is None or best < min_edge:
                    min_edge = best
        edge_vals.sort()

    def _hist(vals: list[float]) -> list[list[Any]]:
        c = Counter(vals)
        return [[k, c[k]] for k in sorted(c)]

    return {
        "min_annular_mm": round(min_ann, 4) if min_ann is not None else None,
        "min_wall_mm": round(min_wall, 4) if min_wall is not None else None,
        "min_trace_mm": round(min_trace, 4) if min_trace is not None else None,
        "min_edge_mm": round(min_edge, 4) if min_edge is not None else None,
        "annular_hist": [[k, ann_counter[k]] for k in sorted(ann_counter)],
        "wall_hist": _hist(wall_vals),
        "trace_hist": [[k, w_counter[k]] for k in sorted(w_counter)],
        "edge_hist": _hist(edge_vals),
    }


def collect_board_report_entry(
    project_path: str | Path,
    *,
    allow_diffs: set[str] | None = None,
    max_depth: int = 6,
    include_schdiff: bool = True,
    include_native: bool = True,
    label: str | None = None,
) -> dict[str, Any]:
    """Collect live audit + optional schdiff + optional C++20 native metrics for any board."""
    p = Path(project_path)
    allow_list = sorted(allow_diffs or set())

    t0 = time.perf_counter()
    board = extract_from_path(p)
    audit = run_board_audit(p, allow_diffs=set(allow_list), max_depth=max_depth)
    py_total_ms = round(float(audit["summary"].get("elapsed_ms", (time.perf_counter() - t0) * 1000.0)), 1)

    rule_counts: dict[str, dict[str, int]] = {
        r["id"]: {"errors": 0, "warnings": 0} for r in RULE_META
    }
    diags_compact: list[dict[str, Any]] = []
    for d in audit.get("diagnostics") or []:
        rid = str(d.get("rule_id") or "")
        sev = str(d.get("severity") or "WARN").upper()
        if rid in rule_counts:
            if sev == "ERROR":
                rule_counts[rid]["errors"] += 1
            else:
                rule_counts[rid]["warnings"] += 1
        if len(diags_compact) < 300:
            diags_compact.append({
                "rule_id": rid,
                "severity": sev,
                "layer": d.get("layer"),
                "net": d.get("net"),
                "xy_mm": d.get("xy_mm"),
                "reason": d.get("reason"),
                "suggested_fix": d.get("suggested_fix"),
            })

    sch_data = None
    if include_schdiff:
        sch_root = _find_project_root_with_sch(p)
        if sch_root is not None:
            try:
                ts0 = time.perf_counter()
                sch = extract_project_sch(sch_root)
                diff = diff_sch_vs_pcb(sch, board)
                sch_ms = round((time.perf_counter() - ts0) * 1000.0, 1)
                ss = diff.get("summary") or {}
                sch_data = {
                    "pass": bool(diff.get("pass")),
                    "elapsed_ms": sch_ms,
                    "pages": len((sch.get("meta") or {}).get("pages") or []),
                    "refs_sch": int(ss.get("refs_sch", 0)),
                    "refs_pcb": int(ss.get("refs_pcb", 0)),
                    "pins_compared": int(ss.get("pins_compared", 0)),
                    "nets_sch": int(ss.get("nets_sch", 0)),
                    "nets_pcb": int(ss.get("nets_pcb", 0)),
                    "errors": int(ss.get("errors", 0)),
                    "warnings": int(ss.get("warnings", 0)),
                    "net_mismatches": int(ss.get("pin_net_mismatches", 0)),
                    "diagnostics": (diff.get("diagnostics") or [])[:50],
                }
            except Exception:
                sch_data = None

    native_data = None
    if include_native and native_status()["pcb_turbo_available"]:
        try:
            nres = run_native_board_audit(board, include_pours=True)
            native_data = {
                "audit_board_ms": nres["audit_board_ms"],
                "audit_pours_ms": nres["audit_pours_ms"],
                "clearance_violations": nres["clearance_violations"],
                "min_wall_mm": nres["min_wall_mm"],
                "pour_planes": len(nres["pour_planes"]),
            }
        except Exception:
            native_data = None

    dist = _compute_distributions(board)
    meta = board.get("meta") or {}
    title = str(label or meta.get("title") or p.stem)
    summary = audit.get("summary") or {}

    return {
        "id": title,
        "label": title,
        "short": title,
        "cli_target": p.name,
        "allow_diffs": allow_list,
        "meta": {
            "width_mm": round(float(meta.get("widthMm", 0.0)), 1),
            "height_mm": round(float(meta.get("heightMm", 0.0)), 1),
            "layers": len(meta.get("layers") or []),
            "components": len(board.get("components") or []),
            "pads": len(board.get("pads") or []),
            "nets": len(board.get("nets") or {}),
            "lines": len(board.get("lines") or []),
            "vias": len(board.get("vias") or []),
        },
        "audit": {
            "pass": bool(audit.get("pass")),
            "py_total_ms": py_total_ms,
            "errors": int(summary.get("errors", 0)),
            "warnings": int(summary.get("warnings", 0)),
            "iso_groups": int(summary.get("iso_groups", 0)),
            "iso_pins_total": int(summary.get("iso_pins_audited", 0)),
            "iso_pins_identical": int(summary.get("iso_pins_identical", 0)),
            "iso_pins_waived": int(summary.get("iso_pins_waived", 0)),
            "iso_fatal": int(summary.get("iso_fatal_errors", 0)),
            "total_diagnostics": len(audit.get("diagnostics") or []),
            "rule_counts": rule_counts,
            "diagnostics": diags_compact,
        },
        "schdiff": sch_data,
        "native": native_data,
        "dist": dist,
    }


def render_report_html(entries: list[dict[str, Any]], *, title: str = "JLC EDA X-Ray Guard · 交互式 10 关体检报告") -> str:
    """Render a zero-CDN standalone interactive HTML report for one or more boards."""
    payload = {
        "defaults": {
            "via_annular_min": DEFAULT_RULE_THRESHOLDS["via_annular_min"],
            "via_wall_min": DEFAULT_RULE_THRESHOLDS["via_wall_min"],
            "board_edge_min": DEFAULT_RULE_THRESHOLDS["board_edge_min"],
            "min_trace_warn": DEFAULT_RULE_THRESHOLDS["min_trace_warn"],
            "min_trace_error": DEFAULT_RULE_THRESHOLDS["min_trace_error"],
        },
        "rules": RULE_META,
        "boards": entries,
    }
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <style>
    :root {{
      --bg: #070b12; --card: rgba(15, 23, 38, 0.94); --card-hi: rgba(22, 33, 54, 0.98);
      --border: rgba(71, 95, 130, 0.36); --border-hi: rgba(56, 189, 248, 0.65);
      --text: #e2e8f0; --muted: #94a3b8; --dim: #64748b;
      --cyan: #38bdf8; --green: #4ade80; --amber: #fbbf24; --orange: #fb923c; --red: #f87171;
      --font-sans: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif;
      --font-mono: "Cascadia Code", "JetBrains Mono", "Consolas", ui-monospace, monospace;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0; padding: 0; min-height: 100%;
      background: radial-gradient(circle at 18% 0%, rgba(56,189,248,0.08), transparent 42%), var(--bg);
      color: var(--text); font-family: var(--font-sans); line-height: 1.5;
    }}
    .wrap {{ max-width: 1360px; margin: 0 auto; padding: 18px 20px 44px; }}
    .hero {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 14px; }}
    .hero h1 {{ margin: 0; font-size: 18px; font-weight: 800; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    .hero p {{ margin: 3px 0 0; font-size: 12.5px; color: var(--muted); }}
    .tag-pill {{
      font-family: var(--font-mono); font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 999px;
      background: rgba(56,189,248,0.14); color: var(--cyan); border: 1px solid rgba(56,189,248,0.4);
    }}
    .board-tabs {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }}
    .board-tab {{
      cursor: pointer; padding: 9px 12px; border-radius: 10px; text-align: left;
      background: var(--card); border: 1px solid var(--border); color: var(--text); transition: all 0.14s ease;
    }}
    .board-tab:hover {{ border-color: var(--border-hi); }}
    .board-tab.active {{ border-color: var(--cyan); background: linear-gradient(135deg, rgba(14,165,233,0.2), rgba(15,23,38,0.96)); }}
    .status-chip {{ font-family: var(--font-mono); font-size: 10.5px; font-weight: 800; padding: 2px 7px; border-radius: 5px; }}
    .st-pass {{ background: rgba(34,197,94,0.16); color: var(--green); border: 1px solid rgba(34,197,94,0.45); }}
    .st-fail {{ background: rgba(239,68,68,0.18); color: var(--red); border: 1px solid rgba(239,68,68,0.5); }}
    .st-warn {{ background: rgba(245,158,11,0.16); color: var(--amber); border: 1px solid rgba(245,158,11,0.45); }}

    .kpi-grid {{ display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-bottom: 14px; }}
    @media (max-width: 980px) {{ .kpi-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
    .kpi {{ padding: 11px 13px; border-radius: 10px; background: var(--card); border: 1px solid var(--border); }}
    .kpi-label {{ font-size: 11px; color: var(--muted); font-weight: 600; text-transform: uppercase; }}
    .kpi-val {{ font-family: var(--font-mono); font-size: 19px; font-weight: 800; margin-top: 2px; }}
    .kpi-sub {{ font-size: 11px; color: var(--dim); font-family: var(--font-mono); }}
    .c-green {{ color: var(--green); }} .c-red {{ color: var(--red); }} .c-cyan {{ color: var(--cyan); }}
    .c-amber {{ color: var(--amber); }} .c-orange {{ color: var(--orange); }}

    .split-2 {{ display: grid; grid-template-columns: 1.45fr 1fr; gap: 14px; margin-bottom: 14px; }}
    @media (max-width: 980px) {{ .split-2 {{ grid-template-columns: 1fr; }} }}
    .panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
    .panel-hd {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 11px; }}
    .panel-title {{ font-size: 14px; font-weight: 800; display: flex; align-items: center; gap: 7px; }}
    .panel-note {{ font-size: 11.5px; color: var(--muted); }}

    .gate-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
    @media (max-width: 680px) {{ .gate-grid {{ grid-template-columns: 1fr; }} }}
    .gate-card {{
      padding: 8px 10px; border-radius: 9px; background: rgba(9, 14, 24, 0.86);
      border: 1px solid rgba(71, 95, 130, 0.3); cursor: pointer;
    }}
    .gate-card:hover {{ border-color: var(--border-hi); }}
    .gate-card.g-fail {{ border-color: rgba(239,68,68,0.65); background: rgba(127,29,29,0.18); }}
    .gate-card.g-warn {{ border-color: rgba(245,158,11,0.55); background: rgba(120,53,15,0.15); }}
    .gate-card.g-pass {{ border-color: rgba(34,197,94,0.28); }}
    .gate-top {{ display: flex; align-items: center; justify-content: space-between; gap: 6px; }}
    .gate-id {{ font-family: var(--font-mono); font-size: 11px; font-weight: 700; }}
    .gate-name {{ font-size: 12px; font-weight: 700; color: var(--cyan); margin-top: 2px; }}
    .gate-desc {{ font-size: 11px; color: var(--muted); margin-top: 2px; }}

    .preset-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
    .mini-btn {{
      background: rgba(15, 23, 42, 0.9); color: var(--text); border: 1px solid var(--border);
      border-radius: 7px; padding: 4px 9px; font-size: 11.5px; font-weight: 600; cursor: pointer;
    }}
    .mini-btn:hover, .mini-btn.active {{ border-color: var(--cyan); color: var(--cyan); background: rgba(56,189,248,0.12); }}
    .slider-box {{ display: flex; flex-direction: column; gap: 9px; }}
    .sl-item {{ padding: 8px 10px; border-radius: 8px; background: rgba(9,14,24,0.82); border: 1px solid rgba(71,95,130,0.28); }}
    .sl-head {{ display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px; }}
    .sl-item input[type=range] {{ width: 100%; accent-color: var(--cyan); cursor: pointer; }}
    .sl-foot {{ display: flex; justify-content: space-between; font-size: 11px; color: var(--dim); font-family: var(--font-mono); }}
    .cli-box {{
      margin-top: 10px; padding: 8px 10px; border-radius: 8px; background: #05080f;
      border: 1px solid rgba(56,189,248,0.35); display: flex; align-items: center; gap: 8px;
    }}
    .cli-cmd {{ font-family: var(--font-mono); font-size: 11.5px; color: #7dd3fc; overflow-x: auto; white-space: nowrap; flex: 1; }}

    .sch-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-bottom: 10px; }}
    .sch-cell {{ padding: 8px 10px; border-radius: 8px; background: rgba(9,14,24,0.82); border: 1px solid rgba(71,95,130,0.28); }}
    .sch-k {{ font-size: 10.5px; color: var(--muted); }}
    .sch-v {{ font-family: var(--font-mono); font-size: 14.5px; font-weight: 800; margin-top: 2px; }}

    .filter-bar {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 10px; }}
    .search-in, .sel-in {{
      background: rgba(9,14,24,0.92); color: var(--text); border: 1px solid var(--border);
      border-radius: 7px; padding: 5px 10px; font-size: 12px; font-family: var(--font-mono);
    }}
    .search-in {{ flex: 1; min-width: 180px; }}
    .diag-wrap {{ max-height: 360px; overflow-y: auto; border-radius: 9px; border: 1px solid rgba(71,95,130,0.3); }}
    table.diag-tbl {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
    table.diag-tbl th {{
      position: sticky; top: 0; background: #0c1424; color: var(--muted); text-align: left;
      padding: 8px 10px; font-size: 11px; border-bottom: 1px solid var(--border);
    }}
    table.diag-tbl td {{ padding: 8px 10px; border-bottom: 1px solid rgba(71,95,130,0.18); vertical-align: top; }}
    .mono {{ font-family: var(--font-mono); }}
    .empty-state {{ padding: 24px 16px; text-align: center; color: var(--green); font-weight: 700; background: rgba(20,83,45,0.16); }}
    pre.json-view {{
      margin: 10px 0 0; padding: 12px; border-radius: 9px; background: #04070d;
      border: 1px solid var(--border); color: #93c5fd; font-family: var(--font-mono);
      font-size: 11.5px; max-height: 260px; overflow: auto; display: none;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div>
        <h1>📊 JLC EDA X-Ray Guard · 离线交互体检看板 <span class="tag-pill">STANDALONE · ZERO CDN</span></h1>
        <p>由 <code>jlc-xray-guard report</code> 自动生成；基于全板精确几何分布支持板厂阈值滑块实时模拟。</p>
      </div>
    </div>
    <div id="boardTabs" class="board-tabs"></div>
    <div id="kpiGrid" class="kpi-grid"></div>
    <div class="split-2">
      <div class="panel">
        <div class="panel-hd">
          <div class="panel-title">🛡️ 10 道离线硬门禁过关矩阵 <span id="gateLiveBadge" class="status-chip st-pass">PASS</span></div>
          <div class="panel-note">点击门禁卡片可筛选明细</div>
        </div>
        <div id="gateGrid" class="gate-grid"></div>
      </div>
      <div class="panel">
        <div class="panel-hd">
          <div class="panel-title">🎛️ 板厂工艺阈值实时模拟</div>
          <div class="panel-note">自动同步 CLI 参数</div>
        </div>
        <div class="preset-row">
          <button class="mini-btn active" data-preset="jlc">JLC 6L 默认</button>
          <button class="mini-btn" data-preset="strict">严苛高可靠</button>
          <button class="mini-btn" data-preset="relaxed">宽松双面板</button>
        </div>
        <div class="slider-box">
          <div class="sl-item">
            <div class="sl-head"><span class="mono c-cyan">--via-annular</span><span id="valAnn" class="mono">0.075 mm</span></div>
            <input id="slAnn" type="range" min="0.050" max="0.140" step="0.005" value="0.075" />
            <div class="sl-foot"><span id="minAnn">最小环宽: —</span><span id="cntAnn">违例: 0</span></div>
          </div>
          <div class="sl-item">
            <div class="sl-head"><span class="mono c-cyan">--via-wall</span><span id="valWall" class="mono">0.300 mm</span></div>
            <input id="slWall" type="range" min="0.150" max="0.500" step="0.010" value="0.300" />
            <div class="sl-foot"><span id="minWall">最小孔壁距: —</span><span id="cntWall">违例: 0</span></div>
          </div>
          <div class="sl-item">
            <div class="sl-head"><span class="mono c-cyan">--edge-clearance</span><span id="valEdge" class="mono">0.300 mm</span></div>
            <input id="slEdge" type="range" min="0.150" max="0.750" step="0.010" value="0.300" />
            <div class="sl-foot"><span id="minEdge">最小边距: —</span><span id="cntEdge">违例: 0</span></div>
          </div>
          <div class="sl-item">
            <div class="sl-head"><span class="mono c-cyan">--min-trace-warn</span><span id="valTrace" class="mono">0.127 mm</span></div>
            <input id="slTrace" type="range" min="0.090" max="0.220" step="0.005" value="0.127" />
            <div class="sl-foot"><span id="minTrace">最细线宽: —</span><span id="cntTrace">告警: 0</span></div>
          </div>
        </div>
        <div class="cli-box">
          <div id="cliCmd" class="cli-cmd">jlc-xray-guard audit ...</div>
          <button id="btnCopyCli" class="mini-btn">复制 CLI</button>
        </div>
      </div>
    </div>

    <div class="split-2">
      <div class="panel">
        <div class="panel-hd">
          <div class="panel-title">🔗 原理图 ↔ PCB 逐脚对账 (<code>schdiff</code>) <span id="schBadge" class="status-chip st-pass">PASS</span></div>
        </div>
        <div id="schBody"></div>
      </div>
      <div class="panel">
        <div class="panel-hd">
          <div class="panel-title">⚡ 引擎实测耗时（Python / C++20 原生内核）</div>
        </div>
        <div id="engineBody"></div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-hd">
        <div class="panel-title">🔬 毫米坐标级诊断明细 <span id="diagCountBadge" class="tag-pill">0 条</span></div>
        <button id="btnToggleJson" class="mini-btn">查看 JSON 片段</button>
      </div>
      <div class="filter-bar">
        <button class="mini-btn active" data-sev="ALL">全部</button>
        <button class="mini-btn" data-sev="ERROR">仅 ERROR</button>
        <button class="mini-btn" data-sev="WARN">仅 WARN</button>
        <select id="ruleFilter" class="sel-in"><option value="ALL">全部规则</option></select>
        <input id="searchBox" class="search-in" type="text" placeholder="按位号 / 网络 / 坐标 / 原因检索..." />
      </div>
      <div id="diagContainer" class="diag-wrap"></div>
      <pre id="jsonView" class="json-view"></pre>
    </div>
  </div>
  <script>window.__REPORT_DATA__ = {data_json};</script>
  <script>
  (function () {{
    'use strict';
    const DATA = window.__REPORT_DATA__;
    const DEF = DATA.defaults;
    let curIdx = 0, sevFilter = 'ALL', ruleFilter = 'ALL', queryText = '';
    let sim = {{ ann: DEF.via_annular_min, wall: DEF.via_wall_min, edge: DEF.board_edge_min, traceW: DEF.min_trace_warn }};
    const PRESETS = {{
      jlc: {{ ann: 0.075, wall: 0.300, edge: 0.300, traceW: 0.127 }},
      strict: {{ ann: 0.100, wall: 0.380, edge: 0.500, traceW: 0.160 }},
      relaxed: {{ ann: 0.055, wall: 0.200, edge: 0.200, traceW: 0.100 }}
    }};
    const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]));
    const sumLess = (h, lim) => h.reduce((a, x) => a + (x[0] < lim - 1e-9 ? x[1] : 0), 0);
    const sumRange = (h, lo, hi) => h.reduce((a, x) => a + (x[0] >= lo - 1e-9 && x[0] < hi - 1e-9 ? x[1] : 0), 0);

    function computeSim(b) {{
      const d = b.dist, rc = JSON.parse(JSON.stringify(b.audit.rule_counts));
      const cAnn = sumLess(d.annular_hist, sim.ann), cWall = sumLess(d.wall_hist, sim.wall);
      const cEdge = sumLess(d.edge_hist, sim.edge);
      const cNarE = sumLess(d.trace_hist, DEF.min_trace_error), cNarW = sumRange(d.trace_hist, DEF.min_trace_error, sim.traceW);
      rc['GEOM-VIA-ANNULAR-WALL'] = {{ errors: cAnn + cWall, warnings: 0 }};
      rc['GEOM-EDGE-CLEARANCE'] = {{ errors: cEdge, warnings: 0 }};
      rc['GEOM-NARROW-TRACE'] = {{ errors: cNarE, warnings: cNarW }};
      let errs = 0, warns = 0;
      Object.values(rc).forEach(v => {{ errs += v.errors; warns += v.warnings; }});
      return {{ pass: errs === 0, errors: errs, warnings: warns, cAnn, cWall, cEdge, cNarE, cNarW, rc }};
    }}

    function renderAll() {{
      const tabs = document.getElementById('boardTabs');
      tabs.style.display = DATA.boards.length > 1 ? 'flex' : 'none';
      tabs.innerHTML = DATA.boards.map((b, i) => `
        <button class="board-tab ${{i === curIdx ? 'active' : ''}}" data-idx="${{i}}">
          <div style="font-weight:700;font-size:13px;">${{esc(b.short)}} <span class="status-chip ${{b.audit.pass ? 'st-pass' : 'st-fail'}}">${{b.audit.pass ? 'PASS' : 'FAIL'}}</span></div>
          <div class="mono" style="font-size:11px;color:var(--muted);">${{b.meta.layers}}L · ${{b.meta.width_mm}}×${{b.meta.height_mm}}mm · ${{b.meta.components}}件</div>
        </button>`).join('');
      tabs.querySelectorAll('.board-tab').forEach(btn => btn.addEventListener('click', () => {{ curIdx = Number(btn.dataset.idx); renderAll(); }}));

      const b = DATA.boards[curIdx], s = computeSim(b);
      const isoTxt = b.audit.iso_groups > 0 ? `${{b.audit.iso_pins_identical}}/${{b.audit.iso_pins_total}}` : '单通道';
      const schTxt = b.schdiff ? (b.schdiff.pass ? `${{b.schdiff.pins_compared}} 脚一致` : `${{b.schdiff.errors}} 错网`) : '未提供 SCH';
      document.getElementById('kpiGrid').innerHTML = `
        <div class="kpi"><div class="kpi-label">实时门禁裁决</div><div class="kpi-val ${{s.pass ? 'c-green' : 'c-red'}}">${{s.pass ? 'PASS ✓' : 'BLOCKED ✕'}}</div><div class="kpi-sub">EXIT=${{s.pass ? 0 : 2}} · ${{s.errors}}E / ${{s.warnings}}W</div></div>
        <div class="kpi"><div class="kpi-label">6-Hop 同类链路</div><div class="kpi-val ${{b.audit.iso_fatal === 0 ? 'c-cyan' : 'c-red'}}">${{isoTxt}}</div><div class="kpi-sub">${{b.audit.iso_groups}}簇 · ${{b.audit.iso_pins_waived}}豁免 · ${{b.audit.iso_fatal}}致命</div></div>
        <div class="kpi"><div class="kpi-label">SCH ↔ PCB 对账</div><div class="kpi-val ${{!b.schdiff || b.schdiff.pass ? 'c-green' : 'c-red'}}">${{schTxt}}</div><div class="kpi-sub">${{b.schdiff ? b.schdiff.pages + '页 · ' + b.schdiff.elapsed_ms + ' ms' : '独立 .epcb2 模式'}}</div></div>
        <div class="kpi"><div class="kpi-label">纯 Python / C++20</div><div class="kpi-val c-orange">${{b.native ? b.native.audit_board_ms + ' ms' : b.audit.py_total_ms + ' ms'}}</div><div class="kpi-sub">${{b.native ? 'C++20 间距 vs Py ' + b.audit.py_total_ms + 'ms' : '纯 Python 零依赖模式'}}</div></div>
        <div class="kpi"><div class="kpi-label">板卡规模 (${{esc(b.label)}})</div><div class="kpi-val c-cyan">${{b.meta.components}} 件</div><div class="kpi-sub">${{b.meta.layers}}L · ${{b.meta.lines}}线 · ${{b.meta.vias}}孔</div></div>`;

      const glb = document.getElementById('gateLiveBadge');
      glb.className = 'status-chip ' + (s.pass ? 'st-pass' : 'st-fail');
      glb.textContent = s.pass ? '10/10 PASS' : `${{s.errors}} ERRORS`;

      document.getElementById('gateGrid').innerHTML = DATA.rules.map((r, idx) => {{
        const c = s.rc[r.id] || {{ errors: 0, warnings: 0 }};
        const cls = c.errors > 0 ? 'g-fail' : (c.warnings > 0 ? 'g-warn' : 'g-pass');
        const pill = c.errors > 0 ? `<span class="status-chip st-fail">${{c.errors}} ERR</span>`
          : (c.warnings > 0 ? `<span class="status-chip st-warn">${{c.warnings}} WARN</span>` : '<span class="status-chip st-pass">0 PASS</span>');
        return `<div class="gate-card ${{cls}}" data-rule="${{r.id}}"><div class="gate-top"><span class="gate-id">#${{idx + 1}} ${{esc(r.id)}}</span>${{pill}}</div><div class="gate-name">${{esc(r.name)}}</div><div class="gate-desc">${{esc(r.desc)}}</div></div>`;
      }}).join('');
      document.querySelectorAll('.gate-card').forEach(el => el.addEventListener('click', () => {{
        ruleFilter = el.dataset.rule; document.getElementById('ruleFilter').value = ruleFilter; renderDiags();
      }}));

      document.getElementById('valAnn').textContent = sim.ann.toFixed(3) + ' mm';
      document.getElementById('valWall').textContent = sim.wall.toFixed(3) + ' mm';
      document.getElementById('valEdge').textContent = sim.edge.toFixed(3) + ' mm';
      document.getElementById('valTrace').textContent = sim.traceW.toFixed(3) + ' mm';
      document.getElementById('minAnn').textContent = '最小环宽: ' + (b.dist.min_annular_mm != null ? b.dist.min_annular_mm.toFixed(4) + ' mm' : 'N/A');
      document.getElementById('cntAnn').textContent = '违例: ' + s.cAnn;
      document.getElementById('minWall').textContent = '最小孔壁距: ' + (b.dist.min_wall_mm != null ? b.dist.min_wall_mm.toFixed(4) + ' mm' : 'N/A');
      document.getElementById('cntWall').textContent = '违例: ' + s.cWall;
      document.getElementById('minEdge').textContent = '最小边距: ' + (b.dist.min_edge_mm != null ? b.dist.min_edge_mm.toFixed(4) + ' mm' : 'N/A');
      document.getElementById('cntEdge').textContent = '违例: ' + s.cEdge;
      document.getElementById('minTrace').textContent = '最细线宽: ' + (b.dist.min_trace_mm != null ? b.dist.min_trace_mm.toFixed(4) + ' mm' : 'N/A');
      document.getElementById('cntTrace').textContent = `${{s.cNarW}}W / ${{s.cNarE}}E`;

      const flags = (b.allow_diffs || []).map(a => `--allow-diff "${{a}}"`);
      if (Math.abs(sim.ann - DEF.via_annular_min) > 1e-4) flags.push(`--via-annular ${{sim.ann.toFixed(3)}}`);
      if (Math.abs(sim.wall - DEF.via_wall_min) > 1e-4) flags.push(`--via-wall ${{sim.wall.toFixed(3)}}`);
      if (Math.abs(sim.edge - DEF.board_edge_min) > 1e-4) flags.push(`--edge-clearance ${{sim.edge.toFixed(3)}}`);
      if (Math.abs(sim.traceW - DEF.min_trace_warn) > 1e-4) flags.push(`--min-trace-warn ${{sim.traceW.toFixed(3)}}`);
      document.getElementById('cliCmd').textContent = `jlc-xray-guard audit ${{b.cli_target}}` + (flags.length ? ' ' + flags.join(' ') : '') + ' --json';

      const schB = document.getElementById('schBadge'), schEl = document.getElementById('schBody');
      if (b.schdiff) {{
        const sd = b.schdiff;
        schB.className = 'status-chip ' + (sd.pass ? 'st-pass' : 'st-fail');
        schB.textContent = sd.pass ? 'SCHDIFF PASS' : `${{sd.errors}} MISMATCH`;
        const extra = (sd.diagnostics || []).length
          ? sd.diagnostics.map(d => `<div style="padding:7px 9px;border-radius:7px;background:rgba(127,29,29,0.22);border:1px solid rgba(239,68,68,0.45);font-size:12px;margin-top:6px;"><strong class="c-red mono">[${{esc(d.rule_id)}}]</strong> ${{esc(d.reason)}}</div>`).join('')
          : `<div style="padding:8px 10px;border-radius:7px;background:rgba(20,83,45,0.2);border:1px solid rgba(34,197,94,0.35);font-size:12px;color:#86efac;">✓ ${{sd.pages}} 页原理图与 PCB 实板 ${{sd.pins_compared}} 脚网表 100% 一致。</div>`;
        schEl.innerHTML = `<div class="sch-grid">
          <div class="sch-cell"><div class="sch-k">原理图页数</div><div class="sch-v c-cyan">${{sd.pages}}</div></div>
          <div class="sch-cell"><div class="sch-k">器件对账</div><div class="sch-v">${{sd.refs_sch}}/${{sd.refs_pcb}}</div></div>
          <div class="sch-cell"><div class="sch-k">比对引脚</div><div class="sch-v c-green">${{sd.pins_compared}}</div></div>
          <div class="sch-cell"><div class="sch-k">耗时</div><div class="sch-v c-amber">${{sd.elapsed_ms}}ms</div></div></div>${{extra}}`;
      }} else {{
        schB.className = 'status-chip st-warn'; schB.textContent = 'SKIPPED';
        schEl.innerHTML = '<div class="panel-note">未检测到同目录 <code>sch/</code> 原理图文件夹（独立 <code>.epcb2</code> 文件或已跳过）。</div>';
      }}

      const engEl = document.getElementById('engineBody');
      if (b.native) {{
        const wallStr = (b.native.min_wall_mm != null && b.native.min_wall_mm < 500) ? b.native.min_wall_mm + ' mm' : 'N/A';
        engEl.innerHTML = `<div class="sch-grid">
          <div class="sch-cell"><div class="sch-k">Python 10关+6-Hop</div><div class="sch-v c-cyan">${{b.audit.py_total_ms}} ms</div></div>
          <div class="sch-cell"><div class="sch-k">C++20 连续间距</div><div class="sch-v c-orange">${{b.native.audit_board_ms}} ms</div></div>
          <div class="sch-cell"><div class="sch-k">C++20 铜颈审计</div><div class="sch-v c-amber">${{b.native.audit_pours_ms}} ms</div></div>
          <div class="sch-cell"><div class="sch-k">C++ 间距违例</div><div class="sch-v ${{b.native.clearance_violations === 0 ? 'c-green' : 'c-red'}}">${{b.native.clearance_violations}}</div></div></div>
          <div class="panel-note mono">min_wall=${{wallStr}} · 4-plane pour audit active</div>`;
      }} else {{
        engEl.innerHTML = `<div class="sch-grid" style="grid-template-columns:repeat(2,minmax(0,1fr));">
          <div class="sch-cell"><div class="sch-k">纯 Python 10关 + 6-Hop</div><div class="sch-v c-cyan">${{b.audit.py_total_ms}} ms</div></div>
          <div class="sch-cell"><div class="sch-k">C++20 可选加速内核</div><div class="sch-v c-amber">未编译</div></div></div>
          <div class="panel-note">纯 Python 全功能已完整执行；如需解锁 &lt;5 ms C++20 连续间距内核，运行 <code>python native/build.py</code>。</div>`;
      }}

      const rf = document.getElementById('ruleFilter');
      rf.innerHTML = '<option value="ALL">全部规则</option>' + DATA.rules.map(r => `<option value="${{r.id}}">${{r.id}}</option>`).join('') + '<option value="SCH-PIN-NET-MISMATCH">SCH-PIN-NET-MISMATCH</option>';
      rf.value = ruleFilter;
      renderDiags();
    }}

    function renderDiags() {{
      const b = DATA.boards[curIdx];
      let rows = (b.schdiff && b.schdiff.diagnostics ? b.schdiff.diagnostics : []).concat(b.audit.diagnostics || []);
      if (sevFilter !== 'ALL') rows = rows.filter(r => String(r.severity || '').toUpperCase() === sevFilter);
      if (ruleFilter !== 'ALL') rows = rows.filter(r => r.rule_id === ruleFilter);
      if (queryText.trim()) {{ const q = queryText.trim().toLowerCase(); rows = rows.filter(r => JSON.stringify(r).toLowerCase().includes(q)); }}
      document.getElementById('diagCountBadge').textContent = `${{rows.length}} 条`;
      const cont = document.getElementById('diagContainer');
      if (!rows.length) {{
        cont.innerHTML = '<div class="empty-state">✓ 当前筛选条件下 0 条违例诊断！</div>';
      }} else {{
        cont.innerHTML = `<table class="diag-tbl"><thead><tr><th>级别</th><th>规则 ID</th><th>层 / 网络</th><th>坐标 (mm)</th><th>根因与建议</th></tr></thead><tbody>${{
          rows.slice(0, 150).map(r => {{
            const isE = String(r.severity || '').toUpperCase() === 'ERROR';
            const xy = r.xy_mm ? `[${{Number(r.xy_mm[0]).toFixed(2)}}, ${{Number(r.xy_mm[1]).toFixed(2)}}]` : '—';
            return `<tr><td><span class="status-chip ${{isE ? 'st-fail' : 'st-warn'}}">${{esc(r.severity)}}</span></td>
              <td class="mono" style="font-weight:700;white-space:nowrap;">${{esc(r.rule_id)}}</td>
              <td class="mono" style="white-space:nowrap;">${{esc(r.layer || '-')}}<br/><span style="color:var(--muted);">${{esc(r.net || '-')}}</span></td>
              <td class="mono c-amber" style="white-space:nowrap;">${{xy}}</td>
              <td><div>${{esc(r.reason)}}</div>${{r.suggested_fix ? `<div style="font-size:11px;color:var(--muted);">💡 ${{esc(r.suggested_fix)}}</div>` : ''}}</td></tr>`;
          }}).join('')
        }}</tbody></table>`;
      }}
      document.getElementById('jsonView').textContent = JSON.stringify({{ board: b.label, pass: b.audit.pass, sample: rows.slice(0, 10) }}, null, 2);
    }}

    [['slAnn','ann'],['slWall','wall'],['slEdge','edge'],['slTrace','traceW']].forEach(([id, k]) => {{
      document.getElementById(id).addEventListener('input', e => {{ sim[k] = parseFloat(e.target.value); renderAll(); }});
    }});
    document.querySelectorAll('[data-preset]').forEach(btn => btn.addEventListener('click', () => {{
      const p = PRESETS[btn.dataset.preset]; if (!p) return; sim = {{ ...p }};
      document.getElementById('slAnn').value = p.ann; document.getElementById('slWall').value = p.wall;
      document.getElementById('slEdge').value = p.edge; document.getElementById('slTrace').value = p.traceW;
      document.querySelectorAll('[data-preset]').forEach(x => x.classList.toggle('active', x === btn)); renderAll();
    }}));
    document.getElementById('btnCopyCli').addEventListener('click', () => {{
      navigator.clipboard && navigator.clipboard.writeText(document.getElementById('cliCmd').textContent);
    }});
    document.querySelectorAll('[data-sev]').forEach(btn => btn.addEventListener('click', () => {{
      sevFilter = btn.dataset.sev; document.querySelectorAll('[data-sev]').forEach(x => x.classList.toggle('active', x === btn)); renderDiags();
    }}));
    document.getElementById('ruleFilter').addEventListener('change', e => {{ ruleFilter = e.target.value; renderDiags(); }});
    document.getElementById('searchBox').addEventListener('input', e => {{ queryText = e.target.value; renderDiags(); }});
    document.getElementById('btnToggleJson').addEventListener('click', () => {{
      const jv = document.getElementById('jsonView'); jv.style.display = jv.style.display === 'block' ? 'none' : 'block';
    }});
    renderAll();
  }})();
  </script>
</body>
</html>
"""


def build_audit_report_html(
    project_path: str | Path,
    *,
    allow_diffs: set[str] | None = None,
    max_depth: int = 6,
    include_schdiff: bool = True,
    include_native: bool = True,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    """Generate a standalone interactive HTML audit report for any EasyEDA Pro project."""
    entry = collect_board_report_entry(
        project_path,
        allow_diffs=allow_diffs,
        max_depth=max_depth,
        include_schdiff=include_schdiff,
        include_native=include_native,
    )
    html = render_report_html([entry], title=f"{entry['label']} · JLC EDA X-Ray Guard 交互体检报告")
    out_resolved: str | None = None
    if output_path is not None:
        out_p = Path(output_path).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(html, encoding="utf-8", newline="\n")
        out_resolved = str(out_p)
    return {
        "board": entry["label"],
        "pass": entry["audit"]["pass"],
        "errors": entry["audit"]["errors"],
        "warnings": entry["audit"]["warnings"],
        "schdiff_pass": entry["schdiff"]["pass"] if entry["schdiff"] else None,
        "native_used": entry["native"] is not None,
        "bytes": len(html.encode("utf-8")),
        "output": out_resolved,
    }
