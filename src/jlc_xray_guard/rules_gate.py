"""Deterministic PCB Geometry, Topology & Isomorphism Audit Engine.

Produces machine-readable Diagnostic JSON (`schema_version: "1.0"`) designed for
both human CI/CD gates and LLM closed-loop self-repair workflows (zero external deps).
"""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .epcb_parser import extract_from_path
from .isomorphism import verify_board_isomorphism

LAYER_NAMES = {
    1: "L1_Top",
    2: "L6_Bottom",
    15: "L2_Inner1",
    16: "L3_Inner2",
    17: "L4_Inner3",
    18: "L5_Inner4",
    19: "L6i_Inner5",
    20: "L7i_Inner6",
}


def _pt_key(x: float, y: float, snap_mm: float = 0.01) -> tuple[int, int]:
    return (round(x / snap_mm), round(y / snap_mm))


def _pt_in_poly(x: float, y: float, poly: list[list[float]]) -> bool:
    if len(poly) < 3:
        return False
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i][0]), float(poly[i][1])
        xj, yj = float(poly[j][0]), float(poly[j][1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _pt_in_pad(x: float, y: float, ly: int, pad: dict[str, Any], tol: float = 0.08) -> bool:
    pl = int(pad.get("layer", 1))
    if pl != 12 and pl != ly:
        return False
    poly = pad.get("poly")
    if poly and len(poly) >= 3:
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        if min(xs) - tol <= x <= max(xs) + tol and min(ys) - tol <= y <= max(ys) + tol:
            if _pt_in_poly(x, y, poly):
                return True
    px, py = float(pad["x"]), float(pad["y"])
    w = float(pad.get("w", 0.4)) * 0.5 + tol
    h = float(pad.get("h", 0.4)) * 0.5 + tol
    ang = math.radians(-float(pad.get("rot", 0.0)))
    dx, dy = x - px, y - py
    lx = dx * math.cos(ang) - dy * math.sin(ang)
    ly_ = dx * math.sin(ang) + dy * math.cos(ang)
    return abs(lx) <= w and abs(ly_) <= h


def check_trace_geometry(board: dict[str, Any]) -> list[dict[str, Any]]:
    """Detect free-standing orthogonal 90-degree bends and acute (<78 deg) acid-trap junctions."""
    diagnostics: list[dict[str, Any]] = []
    # Index same-layer, same-net endpoints
    adj: dict[tuple[int, str, tuple[int, int]], list[tuple[float, float, float]]] = defaultdict(list)

    for ln in board.get("lines", []):
        ly = int(ln["layer"])
        net = ln.get("net") or ""
        x1, y1, x2, y2 = float(ln["x1"]), float(ln["y1"]), float(ln["x2"]), float(ln["y2"])
        seg_len = math.hypot(x2 - x1, y2 - y1)
        if seg_len < 0.05:
            continue
        k1 = _pt_key(x1, y1)
        k2 = _pt_key(x2, y2)
        if k1 == k2:
            continue
        adj[(ly, net, k1)].append((x2 - x1, y2 - y1, seg_len))
        adj[(ly, net, k2)].append((x1 - x2, y1 - y2, seg_len))

    # Spatial hash (2mm cells) + lazy anchor evaluation for O(1) vertex checks
    cell = 2.0
    via_grid: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for v in board.get("vias", []):
        cx, cy = int(math.floor(float(v["x"]) / cell)), int(math.floor(float(v["y"]) / cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                via_grid[(cx + dx, cy + dy)].append(v)

    pad_grid: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for p in board.get("pads", []):
        poly = p.get("poly")
        if poly and len(poly) >= 3:
            xs = [pt[0] for pt in poly]
            ys = [pt[1] for pt in poly]
            x0, x1, y0, y1 = min(xs) - 0.1, max(xs) + 0.1, min(ys) - 0.1, max(ys) + 0.1
        else:
            r = max(float(p.get("w", 0.4)), float(p.get("h", 0.4))) * 0.72 + 0.1
            x0, x1, y0, y1 = float(p["x"]) - r, float(p["x"]) + r, float(p["y"]) - r, float(p["y"]) + r
        for cx in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
            for cy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                pad_grid[(cx, cy)].append(p)

    fills_by_layer: dict[int, list[tuple[float, float, float, float, list[list[float]]]]] = defaultdict(list)
    for fl in board.get("fills", []):
        if fl.get("isMask"):
            continue
        poly = fl.get("poly") or []
        if len(poly) >= 3:
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            fills_by_layer[int(fl["layer"])].append((min(xs) - 0.05, min(ys) - 0.05, max(xs) + 0.05, max(ys) + 0.05, poly))

    def is_copper_anchor(x: float, y: float, ly: int) -> bool:
        gkey = (int(math.floor(x / cell)), int(math.floor(y / cell)))
        for v in via_grid.get(gkey, ()):
            r = float(v.get("d", 0.4)) * 0.5 + 0.08
            if math.hypot(x - float(v["x"]), y - float(v["y"])) <= r:
                return True
        for p in pad_grid.get(gkey, ()):
            if _pt_in_pad(x, y, ly, p):
                return True
        for x0, y0, x1, y1, poly in fills_by_layer.get(ly, ()):
            if x0 <= x <= x1 and y0 <= y <= y1 and _pt_in_poly(x, y, poly):
                return True
        return False

    for (ly, net, pkey), vecs in sorted(adj.items()):
        if len(vecs) < 2:
            continue
        vx_mm = round(pkey[0] * 0.01, 3)
        vy_mm = round(pkey[1] * 0.01, 3)
        on_anchor: bool | None = None
        layer_lbl = LAYER_NAMES.get(ly, f"Layer_{ly}")

        for i in range(len(vecs)):
            dx1, dy1, l1 = vecs[i]
            for j in range(i + 1, len(vecs)):
                dx2, dy2, l2 = vecs[j]
                if min(l1, l2) < 0.25:
                    continue
                dot = (dx1 * dx2 + dy1 * dy2) / (l1 * l2)
                dot = max(-1.0, min(1.0, dot))
                angle_deg = math.degrees(math.acos(dot))

                is_ortho_cand = len(vecs) == 2 and 85.0 <= angle_deg <= 95.0
                is_acute_cand = 10.0 <= angle_deg < 78.0
                if not is_ortho_cand and not is_acute_cand:
                    continue
                if on_anchor is None:
                    on_anchor = is_copper_anchor(vx_mm, vy_mm, ly)
                if on_anchor:
                    continue

                if is_ortho_cand:
                    diagnostics.append(
                        {
                            "rule_id": "GEOM-ORTHO-90",
                            "severity": "ERROR",
                            "layer": layer_lbl,
                            "net": net or "(unassigned)",
                            "refs": [],
                            "xy_mm": [vx_mm, vy_mm],
                            "angle_deg": round(angle_deg, 1),
                            "reason": f"Free-standing {angle_deg:.1f}° orthogonal trace bend on {layer_lbl} (net {net or 'unassigned'}).",
                            "suggested_fix": "Replace the 90° vertex with a 45° chamfer (miter >= 0.35 mm) to improve impedance continuity and etching yield.",
                        }
                    )
                elif is_acute_cand:
                    diagnostics.append(
                        {
                            "rule_id": "GEOM-ACUTE-TRAP",
                            "severity": "WARN",
                            "layer": layer_lbl,
                            "net": net or "(unassigned)",
                            "refs": [],
                            "xy_mm": [vx_mm, vy_mm],
                            "angle_deg": round(angle_deg, 1),
                            "reason": f"Acute {angle_deg:.1f}° copper junction on {layer_lbl} (acid-trap risk).",
                            "suggested_fix": "Reroute branch to exit at >= 90° or 135° chamfered junction.",
                        }
                    )
    return diagnostics


def run_board_audit(
    project_path: str | Path,
    allow_diffs: set[str] | None = None,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Run unified deterministic offline audit (geometry + 6-hop isomorphism)."""
    board = extract_from_path(project_path)
    geom_diags = check_trace_geometry(board)
    iso = verify_board_isomorphism(board, allow_diffs=allow_diffs, max_depth=max_depth)

    iso_diags: list[dict[str, Any]] = []
    for f in iso["fatal"]:
        iso_diags.append(
            {
                "rule_id": "ISO-6HOP",
                "severity": "ERROR",
                "layer": "MULTI",
                "net": f["net"],
                "refs": [f["ref"]],
                "pin": f["pin"],
                "pin_name": f["pinName"],
                "xy_mm": f["xyMm"],
                "ged": f["ged"],
                "missing_chains": f["missing"][:3],
                "extra_chains": f["extra"][:3],
                "reason": (
                    f"Multi-channel isomorphism mismatch on {f['ref']}.{f['pin']} ({f['pinName']}), "
                    f"net={f['net']}, GED={f['ged']}."
                ),
                "suggested_fix": (
                    f"Align intermediate components on {f['ref']}.{f['pin']} with peer channel consensus: "
                    f"expected {f['missing'][:2]}, found {f['extra'][:2]}."
                ),
            }
        )

    all_diags = geom_diags + iso_diags
    errors = [d for d in all_diags if d["severity"] == "ERROR"]
    warnings = [d for d in all_diags if d["severity"] == "WARN"]

    return {
        "schema_version": "1.0",
        "pass": len(errors) == 0,
        "board": {
            "title": board["meta"]["title"],
            "width_mm": board["meta"]["widthMm"],
            "height_mm": board["meta"]["heightMm"],
            "layers": len(board["meta"]["layers"]),
            "stats": board["meta"]["stats"],
        },
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "ortho_90_errors": sum(1 for d in errors if d["rule_id"] == "GEOM-ORTHO-90"),
            "iso_fatal_errors": len(iso_diags),
            "iso_groups": iso["groups"],
            "iso_pins_audited": iso["totalPins"],
            "iso_pins_identical": iso["identicalPins"],
            "iso_pins_waived": len(iso["waived"]),
        },
        "diagnostics": all_diags,
    }
