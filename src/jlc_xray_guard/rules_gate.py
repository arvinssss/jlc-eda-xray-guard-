"""Deterministic PCB Geometry, Topology & Isomorphism Audit Engine.

Produces machine-readable Diagnostic JSON (`schema_version: "1.0"`) designed for
both human CI/CD gates and LLM closed-loop self-repair workflows (zero external deps).
"""
from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Iterator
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

# ---------------------------------------------------------------------------
# Manufacturing / DFM thresholds — JLC 6-layer 1 oz standard-process baseline.
# Kept as module constants so a board house (or a specific design) can override
# them from the CLI without touching rule code.
# ---------------------------------------------------------------------------
SNAP_EPS_MM = 0.005           # axis / collinearity snapping tolerance
MIN_TRACE_WARN_MM = 0.127     # JLC 6L 1oz minimum trace width
MIN_TRACE_ERROR_MM = 0.090    # hard DFM floor
VIA_ANNULAR_MIN_MM = 0.075    # JLC 6L minimum annular ring
VIA_HOLE_WALL_MIN_MM = 0.300  # minimum hole-wall to hole-wall gap
BOARD_EDGE_MIN_MM = 0.300     # copper to board outline
SAME_NET_OVERLAP_MIN_MM = 0.020
MIN_CLEARANCE_MM = 0.125      # JLC 6L 1oz hard different-net copper clearance floor
POWER_CLEARANCE_MM = 0.195    # high-voltage / power-rail clearance floor (~7.7 mil)
SHORT_CIRCUIT_MM = 0.015      # copper-to-copper electrical short threshold
MIN_SEG_LEN_MM = 0.050

DEFAULT_RULE_THRESHOLDS: dict[str, float] = {
    "snap_eps": SNAP_EPS_MM,
    "min_trace_warn": MIN_TRACE_WARN_MM,
    "min_trace_error": MIN_TRACE_ERROR_MM,
    "via_annular_min": VIA_ANNULAR_MIN_MM,
    "via_wall_min": VIA_HOLE_WALL_MIN_MM,
    "board_edge_min": BOARD_EDGE_MIN_MM,
    "same_net_overlap_min": SAME_NET_OVERLAP_MIN_MM,
    "min_clearance": MIN_CLEARANCE_MM,
    "power_clearance": POWER_CLEARANCE_MM,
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


# ---------------------------------------------------------------------------
# Manufacturing / DFM rules (P0). Pure-Python, deterministic, 2 mm spatial hash.
# ---------------------------------------------------------------------------
def _layer_label(layer: int) -> str:
    return LAYER_NAMES.get(layer, f"Layer_{layer}")


def _diag(
    rule_id: str,
    severity: str,
    layer: int | str,
    net: str | None,
    xy: tuple[float, float],
    reason: str,
    fix: str,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "severity": severity,
        "layer": _layer_label(layer) if isinstance(layer, int) else layer,
        "net": net or "(unassigned)",
        "refs": [],
        "xy_mm": [round(float(xy[0]), 3), round(float(xy[1]), 3)],
        "reason": reason,
        "suggested_fix": fix,
    }


def _dist_pt_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    l2 = vx * vx + vy * vy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / l2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _segments_cross(p: tuple[float, float], q: tuple[float, float],
                    r: tuple[float, float], s: tuple[float, float]) -> bool:
    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    d1, d2 = cross(r, s, p), cross(r, s, q)
    d3, d4 = cross(p, q, r), cross(p, q, s)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _dist_seg_seg(p: tuple[float, float], q: tuple[float, float],
                  r: tuple[float, float], s: tuple[float, float]) -> float:
    if _segments_cross(p, q, r, s):
        return 0.0
    return min(
        _dist_pt_seg(p[0], p[1], r[0], r[1], s[0], s[1]),
        _dist_pt_seg(q[0], q[1], r[0], r[1], s[0], s[1]),
        _dist_pt_seg(r[0], r[1], p[0], p[1], q[0], q[1]),
        _dist_pt_seg(s[0], s[1], p[0], p[1], q[0], q[1]),
    )


def _closest_on_seg(px: float, py: float, ax: float, ay: float,
                    bx: float, by: float) -> tuple[float, float]:
    vx, vy = bx - ax, by - ay
    l2 = vx * vx + vy * vy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / l2))
    return (ax + t * vx, ay + t * vy)


def _pt_rect_dist(px: float, py: float, cx: float, cy: float, w: float, h: float) -> float:
    dx = max(abs(px - cx) - w * 0.5, 0.0)
    dy = max(abs(py - cy) - h * 0.5, 0.0)
    return math.hypot(dx, dy)


def _rect_seg_dist(cx: float, cy: float, w: float, h: float,
                   a: tuple[float, float], b: tuple[float, float]) -> float:
    x0, x1 = cx - w * 0.5, cx + w * 0.5
    y0, y1 = cy - h * 0.5, cy + h * 0.5
    if x0 <= a[0] <= x1 and y0 <= a[1] <= y1:
        return 0.0
    if x0 <= b[0] <= x1 and y0 <= b[1] <= y1:
        return 0.0
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    for i in range(4):
        if _segments_cross(a, b, corners[i], corners[(i + 1) % 4]):
            return 0.0
    best = min(_dist_pt_seg(c[0], c[1], a[0], a[1], b[0], b[1]) for c in corners)
    best = min(best, _pt_rect_dist(a[0], a[1], cx, cy, w, h))
    best = min(best, _pt_rect_dist(b[0], b[1], cx, cy, w, h))
    return best


def _pad_seg_dist(pad: dict[str, Any], a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance from a segment to a pad, honouring polygon shape and pad rotation."""
    poly = pad.get("poly")
    if poly and len(poly) >= 3:
        pts = [(float(p[0]), float(p[1])) for p in poly]
        if _pt_in_poly(a[0], a[1], poly) or _pt_in_poly(b[0], b[1], poly):
            return 0.0
        return min(
            _dist_seg_seg(pts[i], pts[(i + 1) % len(pts)], a, b)
            for i in range(len(pts))
        )

    px, py = float(pad["x"]), float(pad["y"])
    w, h = float(pad.get("w", 0.4)), float(pad.get("h", 0.4))
    rot = math.radians(-float(pad.get("rot", 0.0)))
    cos_r, sin_r = math.cos(rot), math.sin(rot)

    def to_local(pt: tuple[float, float]) -> tuple[float, float]:
        dx, dy = pt[0] - px, pt[1] - py
        return (dx * cos_r - dy * sin_r, dx * sin_r + dy * cos_r)

    return _rect_seg_dist(0.0, 0.0, w, h, to_local(a), to_local(b))


def _cells_for_bbox(x0: float, y0: float, x1: float, y1: float, cell: float) -> Iterator[tuple[int, int]]:
    for cx in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
        for cy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
            yield cx, cy


def _iter_rings(node: Any) -> Iterator[list[list[float]]]:
    """Yield closed rings from arbitrarily nested pour/fill polygon structures."""
    if not isinstance(node, (list, tuple)) or len(node) < 3:
        return
    if all(
        isinstance(p, (list, tuple)) and len(p) >= 2
        and isinstance(p[0], (int, float)) and isinstance(p[1], (int, float))
        for p in node
    ):
        yield [[float(p[0]), float(p[1])] for p in node]
        return
    for child in node:
        yield from _iter_rings(child)


def _pt_in_pad_any(x: float, y: float, pad: dict[str, Any]) -> bool:
    poly = pad.get("poly")
    if poly and len(poly) >= 3:
        xs = [float(p[0]) for p in poly]
        ys = [float(p[1]) for p in poly]
        if min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys):
            return _pt_in_poly(x, y, poly)
        return False
    px, py = float(pad["x"]), float(pad["y"])
    w = float(pad.get("w", 0.4)) * 0.5
    h = float(pad.get("h", 0.4)) * 0.5
    ang = math.radians(-float(pad.get("rot", 0.0)))
    dx, dy = x - px, y - py
    lx = dx * math.cos(ang) - dy * math.sin(ang)
    ly = dx * math.sin(ang) + dy * math.cos(ang)
    return abs(lx) <= w and abs(ly) <= h


def _copper_regions(board: dict[str, Any]) -> list[tuple[int, str, tuple[float, float, float, float], list[list[float]]]]:
    """Same-net copper areas (fills + pour rings) used to anchor trace endpoints."""
    regions: list[tuple[int, str, tuple[float, float, float, float], list[list[float]]]] = []
    for fl in board.get("fills") or []:
        if fl.get("isMask"):
            continue
        poly = fl.get("poly") or []
        if len(poly) >= 3:
            xs = [float(p[0]) for p in poly]
            ys = [float(p[1]) for p in poly]
            regions.append((int(fl["layer"]), str(fl.get("net") or ""),
                            (min(xs), min(ys), max(xs), max(ys)), poly))
    for pour in board.get("pours") or []:
        ly = int(pour.get("layer") or 0)
        net = str(pour.get("net") or "")
        for ring in _iter_rings(pour.get("groups")):
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            regions.append((ly, net, (min(xs), min(ys), max(xs), max(ys)), ring))
    return regions


def _collinear_overlap(a: dict[str, Any], b: dict[str, Any], eps: float) -> float:
    ax, ay = float(a["x1"]), float(a["y1"])
    bx, by = float(a["x2"]), float(a["y2"])
    vx, vy = bx - ax, by - ay
    la = math.hypot(vx, vy)
    if la < MIN_SEG_LEN_MM:
        return 0.0
    cx, cy = float(b["x1"]), float(b["y1"])
    dx_, dy_ = float(b["x2"]), float(b["y2"])
    wx, wy = dx_ - cx, dy_ - cy
    lb = math.hypot(wx, wy)
    if lb < MIN_SEG_LEN_MM:
        return 0.0
    if abs(vx * wy - vy * wx) / (la * lb) > 0.02:
        return 0.0
    if abs(vx * (cy - ay) - vy * (cx - ax)) / la > eps:
        return 0.0
    if abs(vx * (dy_ - ay) - vy * (dx_ - ax)) / la > eps:
        return 0.0
    ux, uy = vx / la, vy / la
    t1 = (cx - ax) * ux + (cy - ay) * uy
    t2 = (dx_ - ax) * ux + (dy_ - ay) * uy
    return max(0.0, min(la, max(t1, t2)) - max(0.0, min(t1, t2)))


def _rule_non_octilinear(lines: list[dict[str, Any]], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    eps = th["snap_eps"]
    for ln in lines:
        x1, y1 = float(ln["x1"]), float(ln["y1"])
        x2, y2 = float(ln["x2"]), float(ln["y2"])
        dx, dy = abs(x2 - x1), abs(y2 - y1)
        if math.hypot(dx, dy) < MIN_SEG_LEN_MM:
            continue
        if dx <= eps or dy <= eps or abs(dx - dy) <= eps:
            continue
        ang = math.degrees(math.atan2(dy, dx))
        if ang > 90.0:
            ang = 180.0 - ang
        ly = int(ln["layer"])
        out.append(_diag(
            "GEOM-NON-OCTILINEAR", "ERROR", ly, ln.get("net"),
            ((x1 + x2) * 0.5, (y1 + y2) * 0.5),
            f"Trace runs at {ang:.1f}° on {_layer_label(ly)}; only 0/45/90° routing is permitted.",
            "Snap the segment to the orthogonal/45° grid or replace the corner with a chamfer.",
        ))
    return out


def _rule_narrow_trace(lines: list[dict[str, Any]], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    warn_mm, err_mm = th["min_trace_warn"], th["min_trace_error"]
    for ln in lines:
        w = float(ln.get("w", 0.0))
        if w >= warn_mm:
            continue
        sev = "ERROR" if w < err_mm else "WARN"
        ly = int(ln["layer"])
        out.append(_diag(
            "GEOM-NARROW-TRACE", sev, ly, ln.get("net"),
            ((float(ln["x1"]) + float(ln["x2"])) * 0.5, (float(ln["y1"]) + float(ln["y2"])) * 0.5),
            f"Trace width {w:.3f} mm on {_layer_label(ly)} is below the JLC 6-layer 1 oz "
            f"{'hard floor' if sev == 'ERROR' else 'recommended minimum'} "
            f"({err_mm if sev == 'ERROR' else warn_mm:.3f} mm).",
            f"Widen the trace to at least {warn_mm:.3f} mm, or request a thinner-copper process from the board house.",
        ))
    return out


def _rule_same_net_overlap(lines: list[dict[str, Any]], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    eps = th["snap_eps"]
    cell = 2.0
    buckets: dict[tuple[int, str, int, int], list[int]] = defaultdict(list)
    for i, ln in enumerate(lines):
        x0, x1 = sorted((float(ln["x1"]), float(ln["x2"])))
        y0, y1 = sorted((float(ln["y1"]), float(ln["y2"])))
        for cx, cy in _cells_for_bbox(x0, y0, x1, y1, cell):
            buckets[(int(ln["layer"]), str(ln.get("net") or ""), cx, cy)].append(i)
    seen: set[tuple[int, int]] = set()
    for (ly, net, _cx, _cy), idxs in buckets.items():
        if len(idxs) < 2:
            continue
        for a_i in range(len(idxs)):
            for b_i in range(a_i + 1, len(idxs)):
                i, j = idxs[a_i], idxs[b_i]
                pair = (i, j) if i < j else (j, i)
                if pair in seen:
                    continue
                seen.add(pair)
                ov = _collinear_overlap(lines[i], lines[j], eps)
                if ov <= th["same_net_overlap_min"]:
                    continue
                a = lines[i]
                out.append(_diag(
                    "TOPO-SAME-NET-OVERLAP", "WARN", ly, net,
                    ((float(a["x1"]) + float(a["x2"])) * 0.5, (float(a["y1"]) + float(a["y2"])) * 0.5),
                    f"Two {net or 'unassigned'} segments overlap collinearly by {ov:.3f} mm on {_layer_label(ly)}.",
                    "Merge the duplicated copper into a single segment; overlapping traces mask real clearance violations.",
                ))
    return out


def _rule_dangling_stub(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    lines = board.get("lines") or []
    pads = board.get("pads") or []
    vias = board.get("vias") or []
    regions = _copper_regions(board)
    cell = 2.0

    degree: dict[tuple[int, str, tuple[int, int]], int] = defaultdict(int)
    owner: dict[tuple[int, str, tuple[int, int]], int] = {}
    for i, ln in enumerate(lines):
        for x, y in ((float(ln["x1"]), float(ln["y1"])), (float(ln["x2"]), float(ln["y2"]))):
            key = (int(ln["layer"]), str(ln.get("net") or ""), _pt_key(x, y))
            degree[key] += 1
            owner.setdefault(key, i)

    seg_grid: dict[tuple[int, str, int, int], list[int]] = defaultdict(list)
    for i, ln in enumerate(lines):
        x0, x1 = sorted((float(ln["x1"]), float(ln["x2"])))
        y0, y1 = sorted((float(ln["y1"]), float(ln["y2"])))
        for cx, cy in _cells_for_bbox(x0, y0, x1, y1, cell):
            seg_grid[(int(ln["layer"]), str(ln.get("net") or ""), cx, cy)].append(i)

    pad_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, p in enumerate(pads):
        r = max(float(p.get("w", 0.4)), float(p.get("h", 0.4))) * 0.5 + 0.15
        for cx, cy in _cells_for_bbox(float(p["x"]) - r, float(p["y"]) - r,
                                      float(p["x"]) + r, float(p["y"]) + r, cell):
            pad_grid[(cx, cy)].append(i)

    via_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, v in enumerate(vias):
        cx, cy = int(math.floor(float(v["x"]) / cell)), int(math.floor(float(v["y"]) / cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                via_grid[(cx + dx, cy + dy)].append(i)

    for (ly, net, key), n in degree.items():
        if n != 1:
            continue
        x, y = key[0] * 0.01, key[1] * 0.01
        gkey = (int(math.floor(x / cell)), int(math.floor(y / cell)))

        pad_hit = False
        for j in pad_grid.get(gkey, ()):
            pad = pads[j]
            pad_net = str(pad.get("net") or "")
            if pad_net and pad_net != net:
                continue
            if _pt_in_pad(x, y, ly, pad):
                pad_hit = True
                break
        if pad_hit:
            continue

        via_hit = False
        for j in via_grid.get(gkey, ()):
            via = vias[j]
            via_net = str(via.get("net") or "")
            if via_net and via_net != net:
                continue
            if math.hypot(x - float(via["x"]), y - float(via["y"])) <= float(via.get("d", 0.4)) * 0.5 + 0.08:
                via_hit = True
                break
        if via_hit:
            continue
        if any(r_ly == ly and r_net == net and bx0 <= x <= bx1 and by0 <= y <= by1
               and _pt_in_poly(x, y, poly)
               for r_ly, r_net, (bx0, by0, bx1, by1), poly in regions):
            continue

        anchored = False
        for j in seg_grid.get((ly, net, gkey[0], gkey[1]), ()):
            if j == owner.get((ly, net, key)):
                continue
            ln = lines[j]
            if _dist_pt_seg(x, y, float(ln["x1"]), float(ln["y1"]),
                            float(ln["x2"]), float(ln["y2"])) <= float(ln.get("w", 0.0)) * 0.5 + 0.02:
                anchored = True
                break
        if anchored:
            continue

        out.append(_diag(
            "TOPO-DANGLING-STUB", "WARN", ly, net, (x, y),
            f"Trace endpoint at ({x:.3f}, {y:.3f}) on {_layer_label(ly)} touches no pad, via, "
            f"copper area or same-net trace (G43 dangling stub).",
            "Delete the dead-end segment or connect it to the intended net; stubs act as antennas and etch traps.",
        ))
    return out


def _rule_via_annular_wall(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    vias = board.get("vias") or []
    for v in vias:
        d = float(v.get("d", 0.0))
        hole = float(v.get("hole", 0.0))
        if hole <= 0.0:
            continue
        annular = (d - hole) * 0.5
        if annular < th["via_annular_min"]:
            out.append(_diag(
                "GEOM-VIA-ANNULAR-WALL", "ERROR", "MULTI", v.get("net"),
                (float(v["x"]), float(v["y"])),
                f"Via annular ring {annular:.3f} mm is below the JLC 6-layer minimum "
                f"({th['via_annular_min']:.3f} mm).",
                "Increase the via diameter or reduce the drill size to restore the annular ring.",
            ))

    cell = 2.0
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, v in enumerate(vias):
        grid[(int(math.floor(float(v["x"]) / cell)), int(math.floor(float(v["y"]) / cell)))].append(i)
    for i, v in enumerate(vias):
        cx, cy = int(math.floor(float(v["x"]) / cell)), int(math.floor(float(v["y"]) / cell))
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for j in grid.get((gx, gy), ()):
                    if j <= i:
                        continue
                    w = vias[j]
                    gap = (math.hypot(float(v["x"]) - float(w["x"]), float(v["y"]) - float(w["y"]))
                           - (float(v.get("hole", 0.0)) + float(w.get("hole", 0.0))) * 0.5)
                    if gap >= th["via_wall_min"]:
                        continue
                    out.append(_diag(
                        "GEOM-VIA-ANNULAR-WALL", "ERROR", "MULTI", v.get("net"),
                        ((float(v["x"]) + float(w["x"])) * 0.5, (float(v["y"]) + float(w["y"])) * 0.5),
                        f"Via hole-wall gap {gap:.3f} mm is below the JLC 6-layer minimum "
                        f"({th['via_wall_min']:.3f} mm).",
                        "Move the vias apart or reduce the drill size; insufficient wall clearance causes drill breakout.",
                    ))
    return out


def _rule_edge_clearance(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    outline = board.get("outline") or []
    if len(outline) < 3:
        return out
    pts = [(float(p[0]), float(p[1])) for p in outline]
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = [
        (pts[i], pts[i + 1]) for i in range(len(pts) - 1)
    ]
    if pts[0] != pts[-1]:
        edges.append((pts[-1], pts[0]))

    cell = 2.0
    edge_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for ei, (a, b) in enumerate(edges):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        steps = max(1, int(length / (cell * 0.5)))
        for s in range(steps + 1):
            t = s / steps
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            edge_grid[(int(math.floor(x / cell)), int(math.floor(y / cell)))].append(ei)

    limit = th["board_edge_min"]

    def candidates(x0: float, y0: float, x1: float, y1: float, pad: float) -> set[int]:
        found: set[int] = set()
        for cx, cy in _cells_for_bbox(x0 - pad, y0 - pad, x1 + pad, y1 + pad, cell):
            found.update(edge_grid.get((cx, cy), ()))
        return found

    for ln in board.get("lines") or []:
        x1, y1 = float(ln["x1"]), float(ln["y1"])
        x2, y2 = float(ln["x2"]), float(ln["y2"])
        half = float(ln.get("w", 0.0)) * 0.5
        cand = candidates(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2), half + limit)
        best, best_xy = limit, None
        for ei in cand:
            a, b = edges[ei]
            d = _dist_seg_seg((x1, y1), (x2, y2), a, b) - half
            if d < best:
                best = d
                mx, my = (a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5
                best_xy = _closest_on_seg(mx, my, x1, y1, x2, y2)
        if best_xy is not None:
            ly = int(ln["layer"])
            out.append(_diag(
                "GEOM-EDGE-CLEARANCE", "ERROR", ly, ln.get("net"), best_xy,
                f"Copper-to-board-edge clearance {best:.3f} mm is below the JLC 6-layer minimum "
                f"({limit:.3f} mm).",
                "Pull the trace inward or add a board-edge keep-out; tight edges cause routing/ V-cut damage.",
            ))

    for v in board.get("vias") or []:
        vx, vy, half = float(v["x"]), float(v["y"]), float(v.get("d", 0.0)) * 0.5
        cand = candidates(vx, vy, vx, vy, half + limit)
        best = limit
        for ei in cand:
            a, b = edges[ei]
            best = min(best, _dist_pt_seg(vx, vy, a[0], a[1], b[0], b[1]) - half)
        if best < limit:
            out.append(_diag(
                "GEOM-EDGE-CLEARANCE", "ERROR", "MULTI", v.get("net"), (vx, vy),
                f"Via-to-board-edge clearance {best:.3f} mm is below the JLC 6-layer minimum ({limit:.3f} mm).",
                "Move the via inward; vias too close to the outline risk drill breakout and V-cut damage.",
            ))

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
        cand = candidates(px - hx, py - hy, px + hx, py + hy, limit)
        best = limit
        for ei in cand:
            a, b = edges[ei]
            best = min(best, _pad_seg_dist(p, a, b))
        if best < limit:
            out.append(_diag(
                "GEOM-EDGE-CLEARANCE", "ERROR", int(p.get("layer", 1)), p.get("net"), (px, py),
                f"Pad-to-board-edge clearance {best:.3f} mm is below the JLC 6-layer minimum ({limit:.3f} mm).",
                "Shift the component inward; pads at the outline are damaged by V-cut and may short to the edge.",
            ))
    return out


def _rule_via_in_pad(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    vias = board.get("vias") or []
    pads = board.get("pads") or []
    cell = 2.0
    pad_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, p in enumerate(pads):
        r = max(float(p.get("w", 0.4)), float(p.get("h", 0.4))) * 0.5 + 0.1
        for cx, cy in _cells_for_bbox(float(p["x"]) - r, float(p["y"]) - r,
                                      float(p["x"]) + r, float(p["y"]) + r, cell):
            pad_grid[(cx, cy)].append(i)

    for v in vias:
        vx, vy = float(v["x"]), float(v["y"])
        gkey = (int(math.floor(vx / cell)), int(math.floor(vy / cell)))
        for j in pad_grid.get(gkey, ()):
            p = pads[j]
            if float(p.get("hole", 0.0)) > 0.0:
                continue
            w, h = float(p.get("w", 0.0)), float(p.get("h", 0.0))
            if min(w, h) > 0.60 or w * h >= 1.80:
                continue
            if not _pt_in_pad_any(vx, vy, p):
                continue
            out.append(_diag(
                "GEOM-VIA-IN-PAD", "ERROR", int(p.get("layer", 1)), p.get("net"), (vx, vy),
                f"Via placed inside fine-pitch pad {p.get('ref', '?')}.{p.get('num', '?')} "
                f"({w:.2f}x{h:.2f} mm) violates the R1 via-in-pad ban.",
                "Move the via outside the pad and fan out normally; via-in-pad on 0402 / fine-pitch pads "
                "causes wicking and voids. If via-in-pad is unavoidable, specify VIPPO resin-filled and "
                "capped vias at the board house.",
            ))
            break
    return out


_POWER_HV_TOKENS = (
    "VBAT", "VBUS", "VIN", "+12V", "12V_", "+24V", "24V_", "HV_", "_HV", "PH_", "_PH", "PHASE",
)


def _is_power_hv_net(net: str) -> bool:
    u = str(net or "").upper()
    return any(tok in u for tok in _POWER_HV_TOKENS)


class _FastRing:
    """BBox + horizontal Y-strip indexed polygon ring for O(1) point-in-polygon queries."""

    __slots__ = ("pts", "x0", "y0", "x1", "y1", "strip", "buckets", "y_base")

    def __init__(self, pts: list[list[float]], strip: float = 2.0) -> None:
        self.pts = pts
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.x0, self.x1 = min(xs), max(xs)
        self.y0, self.y1 = min(ys), max(ys)
        self.strip = strip
        self.y_base = int(math.floor(self.y0 / strip))
        self.buckets: list[list[tuple[float, float, float, float]]] | None = None
        if len(pts) > 28:
            n_b = int(math.floor(self.y1 / strip)) - self.y_base + 1
            buckets: list[list[tuple[float, float, float, float]]] = [[] for _ in range(max(1, n_b))]
            n = len(pts)
            for i in range(n):
                x1, y1 = pts[i][0], pts[i][1]
                x2, y2 = pts[(i + 1) % n][0], pts[(i + 1) % n][1]
                if y1 == y2:
                    continue
                b0 = max(0, int(math.floor(min(y1, y2) / strip)) - self.y_base)
                b1 = min(len(buckets) - 1, int(math.floor(max(y1, y2) / strip)) - self.y_base)
                edge = (x1, y1, x2, y2)
                for b in range(b0, b1 + 1):
                    buckets[b].append(edge)
            self.buckets = buckets

    def contains(self, x: float, y: float) -> bool:
        if x < self.x0 or x > self.x1 or y < self.y0 or y > self.y1:
            return False
        if self.buckets is None:
            return _pt_in_poly(x, y, self.pts)
        bi = int(math.floor(y / self.strip)) - self.y_base
        if bi < 0 or bi >= len(self.buckets):
            return False
        inside = False
        for x1, y1, x2, y2 in self.buckets[bi]:
            if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1):
                inside = not inside
        return inside


class _FastCopperRegion:
    """Even-odd compound copper region (outer ring + anti-pad holes) with fast bbox rejection."""

    __slots__ = ("layer", "x0", "y0", "x1", "y1", "rings")

    def __init__(self, layer: int, raw_rings: list[list[list[float]]]) -> None:
        self.layer = layer
        self.rings = [_FastRing(r) for r in raw_rings if len(r) >= 3]
        self.x0 = min(r.x0 for r in self.rings)
        self.y0 = min(r.y0 for r in self.rings)
        self.x1 = max(r.x1 for r in self.rings)
        self.y1 = max(r.y1 for r in self.rings)

    def contains(self, x: float, y: float, tol: float = 0.06) -> bool:
        if x < self.x0 - tol or x > self.x1 + tol or y < self.y0 - tol or y > self.y1 + tol:
            return False
        inside = False
        for r in self.rings:
            if r.contains(x, y):
                inside = not inside
        if inside:
            return True
        if tol > 0.0:
            for dx, dy in ((tol, 0.0), (-tol, 0.0), (0.0, tol), (0.0, -tol)):
                qx, qy = x + dx, y + dy
                if qx < self.x0 or qx > self.x1 or qy < self.y0 or qy > self.y1:
                    continue
                ins2 = False
                for r in self.rings:
                    if r.contains(qx, qy):
                        ins2 = not ins2
                if ins2:
                    return True
        return False


def _rule_unconnected_nets(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    """Detect physically disconnected copper islands (unrouted ratlines / severed traces) & unpoured outlines."""
    out: list[dict[str, Any]] = []
    raw_lines = board.get("lines") or []
    raw_vias = board.get("vias") or []
    raw_fills = [fl for fl in (board.get("fills") or []) if not fl.get("isMask")]
    raw_pours = board.get("pours") or []

    # 1. Warn explicitly when a pour outline exists without poured copper fill (forgot Shift+B!)
    poured_pours: list[dict[str, Any]] = []
    for pr in raw_pours:
        if pr.get("poured") is False:
            ly = int(pr.get("layer") or 1)
            net = str(pr.get("net") or "")
            out.append(_diag(
                "TOPO-UNPOURED-OUTLINE", "WARN", ly, net or None, (0.0, 0.0),
                f"Copper pour outline '{pr.get('name', 'POUR')}' on {LAYER_NAMES.get(ly, f'L{ly}')} "
                f"(net {net or '?'}) has no filled copper (poured=False).",
                "Rebuild all copper pours (Shift+B / pcb_PrimitivePour.rebuildAllCopperRegions) before saving or exporting Gerbers.",
            ))
        else:
            poured_pours.append(pr)

    # Skip ratline check on unrouted placement-only boards (zero traces, vias, fills, and poured copper)
    if not raw_lines and not raw_vias and not raw_fills and not poured_pours:
        return out

    pads_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    lines_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    vias_by_net: dict[str, list[dict[str, Any]]] = defaultdict(list)
    raw_regs_by_net: dict[str, list[tuple[int, list[list[list[float]]]]]] = defaultdict(list)

    for p in board.get("pads") or []:
        net = str(p.get("net") or "").strip()
        if net:
            pads_by_net[net].append(p)
    for l in raw_lines:
        net = str(l.get("net") or "").strip()
        if net:
            lines_by_net[net].append(l)
    for v in raw_vias:
        net = str(v.get("net") or "").strip()
        if net:
            vias_by_net[net].append(v)
    for fl in raw_fills:
        net = str(fl.get("net") or "").strip()
        poly = fl.get("poly") or []
        if net and len(poly) >= 3:
            ring = [[float(q[0]), float(q[1])] for q in poly]
            raw_regs_by_net[net].append((int(fl["layer"]), [ring]))
    for pr in poured_pours:
        net = str(pr.get("net") or "").strip()
        ly = int(pr.get("layer") or 0)
        if not net or not ly:
            continue
        # Thermal-relief spokes are real same-net copper bridge segments!
        for sp in pr.get("spokes") or []:
            lines_by_net[net].append({
                "layer": ly, "net": net,
                "x1": sp["x1"], "y1": sp["y1"],
                "x2": sp["x2"], "y2": sp["y2"],
                "w": sp.get("w", 0.25),
            })
        for grp in pr.get("groups") or []:
            rings: list[list[list[float]]] = []
            if isinstance(grp, list) and grp:
                if isinstance(grp[0], list) and grp[0] and isinstance(grp[0][0], (int, float)):
                    rings = [[[float(q[0]), float(q[1])] for q in grp]]
                else:
                    for r in grp:
                        if isinstance(r, list) and len(r) >= 3:
                            rings.append([[float(q[0]), float(q[1])] for q in r])
            if rings:
                raw_regs_by_net[net].append((ly, rings))

    cell = 2.5
    for net, pads in pads_by_net.items():
        if len(pads) < 2:
            continue
        lines = lines_by_net.get(net, [])
        vias = vias_by_net.get(net, [])
        raw_regs = raw_regs_by_net.get(net, [])
        nP, nL, nV, nR = len(pads), len(lines), len(vias), len(raw_regs)
        parent = list(range(nP + nL + nV + nR))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def union(i: int, j: int) -> None:
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[ri] = rj

        # Spatial hash for same-net lines/spokes per layer
        line_grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
        line_meta: list[tuple[int, float, float, float, float, float, float, float, float, float]] = []
        active_layers: set[int] = set()
        for idx, l in enumerate(lines):
            ly = int(l["layer"])
            active_layers.add(ly)
            x1, y1, x2, y2 = float(l["x1"]), float(l["y1"]), float(l["x2"]), float(l["y2"])
            w = float(l.get("w", 0.2))
            hw = w * 0.5 + 0.03
            bx0, bx1 = min(x1, x2) - hw, max(x1, x2) + hw
            by0, by1 = min(y1, y2) - hw, max(y1, y2) + hw
            line_meta.append((ly, x1, y1, x2, y2, w, bx0, by0, bx1, by1))
            for cx, cy in _cells_for_bbox(bx0, by0, bx1, by1, cell):
                line_grid[(ly, cx, cy)].append(idx)

        # 1. Line <-> Line (same layer)
        for i, (ly, x1, y1, x2, y2, w, bx0, by0, bx1, by1) in enumerate(line_meta):
            a1, a2 = (x1, y1), (x2, y2)
            seen_l: set[int] = set()
            for cx, cy in _cells_for_bbox(bx0, by0, bx1, by1, cell):
                for j in line_grid.get((ly, cx, cy), ()):
                    if j <= i or j in seen_l:
                        continue
                    seen_l.add(j)
                    if find(nP + i) == find(nP + j):
                        continue
                    _, jx1, jy1, jx2, jy2, jw, jbx0, jby0, jbx1, jby1 = line_meta[j]
                    if bx1 < jbx0 or jbx1 < bx0 or by1 < jby0 or jby1 < by0:
                        continue
                    if _dist_seg_seg(a1, a2, (jx1, jy1), (jx2, jy2)) <= (w + jw) * 0.5 + 0.03:
                        union(nP + i, nP + j)

        # 2. Via <-> Line (through-hole spans all copper layers)
        via_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for vi, v in enumerate(vias):
            vx, vy = float(v["x"]), float(v["y"])
            vr = float(v.get("d", 0.5)) * 0.5 + 0.04
            for cx, cy in _cells_for_bbox(vx - vr, vy - vr, vx + vr, vy + vr, cell):
                via_grid[(cx, cy)].append(vi)
                for ly in active_layers:
                    for li in line_grid.get((ly, cx, cy), ()):
                        if find(nP + nL + vi) == find(nP + li):
                            continue
                        _, x1, y1, x2, y2, w, _, _, _, _ = line_meta[li]
                        if _dist_pt_seg(vx, vy, x1, y1, x2, y2) <= vr + w * 0.5:
                            union(nP + nL + vi, nP + li)

        # 3. Pad <-> Line, Pad <-> Via, Pad <-> Pad
        pad_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for pi, p in enumerate(pads):
            px, py = float(p["x"]), float(p["y"])
            pr = max(float(p.get("w", 0.4)), float(p.get("h", 0.4))) * 0.5 + 0.06
            for cx, cy in _cells_for_bbox(px - pr, py - pr, px + pr, py + pr, cell):
                pad_grid[(cx, cy)].append(pi)

        for pi, p in enumerate(pads):
            pl = int(p.get("layer", 1))
            px, py = float(p["x"]), float(p["y"])
            pr = max(float(p.get("w", 0.4)), float(p.get("h", 0.4))) * 0.5 + 0.06
            search_layers = active_layers if pl == 12 else ({pl} if pl in active_layers else set())
            seen_cand: set[int] = set()
            for cx, cy in _cells_for_bbox(px - pr, py - pr, px + pr, py + pr, cell):
                for ly in search_layers:
                    for li in line_grid.get((ly, cx, cy), ()):
                        if li in seen_cand or find(pi) == find(nP + li):
                            continue
                        seen_cand.add(li)
                        _, x1, y1, x2, y2, w, _, _, _, _ = line_meta[li]
                        if _pad_seg_dist(p, (x1, y1), (x2, y2)) <= w * 0.5 + 0.04:
                            union(pi, nP + li)
                for vi in via_grid.get((cx, cy), ()):
                    if find(pi) == find(nP + nL + vi):
                        continue
                    v = vias[vi]
                    vx, vy = float(v["x"]), float(v["y"])
                    vr = float(v.get("d", 0.5)) * 0.5 + 0.04
                    if _pad_seg_dist(p, (vx, vy), (vx, vy)) <= vr:
                        union(pi, nP + nL + vi)
                for pj in pad_grid.get((cx, cy), ()):
                    if pj <= pi or find(pi) == find(pj):
                        continue
                    p2 = pads[pj]
                    pl2 = int(p2.get("layer", 1))
                    if pl != 12 and pl2 != 12 and pl != pl2:
                        continue
                    pr2 = max(float(p2.get("w", 0.4)), float(p2.get("h", 0.4))) * 0.5 + 0.04
                    if _pad_seg_dist(p, (float(p2["x"]), float(p2["y"])), (float(p2["x"]), float(p2["y"]))) <= pr2:
                        union(pi, pj)

        # Fast early exit: only compile pour/fill polygon indices when lines+spokes+vias haven't unified all pads!
        if len({find(pi) for pi in range(nP)}) > 1 and raw_regs:
            # Sort raw regions largest bbox first so giant planes (L15/L18) compile & unify pads immediately!
            def _raw_area(item: tuple[int, list[list[list[float]]]]) -> float:
                r0 = item[1][0]
                xs = [q[0] for q in r0]; ys = [q[1] for q in r0]
                return (max(xs) - min(xs)) * (max(ys) - min(ys))

            sorted_raw = sorted(raw_regs, key=_raw_area, reverse=True)
            # Lazily compile regions one by one (giant planes first) and exit the moment all pads unify!
            for ri, (rly, rrings) in enumerate(sorted_raw):
                rg = _FastCopperRegion(rly, rrings)
                rnode = nP + nL + nV + ri
                # Union vias touching this region
                for vi, v in enumerate(vias):
                    if find(nP + nL + vi) == find(rnode):
                        continue
                    vx, vy = float(v["x"]), float(v["y"])
                    vr = float(v.get("d", 0.5)) * 0.5 + 0.05
                    if rg.contains(vx, vy, tol=vr):
                        union(nP + nL + vi, rnode)
                # Union same-layer lines/spokes touching this region
                for li, (ly, x1, y1, x2, y2, w, bx0, by0, bx1, by1) in enumerate(line_meta):
                    if ly != rly or find(nP + li) == find(rnode):
                        continue
                    if bx1 < rg.x0 or bx0 > rg.x1 or by1 < rg.y0 or by0 > rg.y1:
                        continue
                    tol_l = w * 0.5 + 0.05
                    if (
                        rg.contains(x1, y1, tol=tol_l)
                        or rg.contains(x2, y2, tol=tol_l)
                        or rg.contains((x1 + x2) * 0.5, (y1 + y2) * 0.5, tol=tol_l)
                    ):
                        union(nP + li, rnode)
                # Union pads on this layer (or multi-layer) touching this region
                for pi, p in enumerate(pads):
                    pl = int(p.get("layer", 1))
                    if (pl != 12 and pl != rly) or find(pi) == find(rnode):
                        continue
                    px, py = float(p["x"]), float(p["y"])
                    hw = float(p.get("w", 0.4)) * 0.5
                    hh = float(p.get("h", 0.4)) * 0.5
                    if px + hw + 0.06 < rg.x0 or px - hw - 0.06 > rg.x1 or py + hh + 0.06 < rg.y0 or py - hh - 0.06 > rg.y1:
                        continue
                    if (
                        rg.contains(px, py, tol=max(hw, hh) * 0.35 + 0.06)
                        or rg.contains(px + hw, py, tol=0.06)
                        or rg.contains(px - hw, py, tol=0.06)
                        or rg.contains(px, py + hh, tol=0.06)
                        or rg.contains(px, py - hh, tol=0.06)
                    ):
                        union(pi, rnode)
                # Early exit as soon as all pads belong to 1 connected component!
                r0_pad = find(0)
                if all(find(pi) == r0_pad for pi in range(1, nP)):
                    break

        islands_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for pi, p in enumerate(pads):
            islands_map[find(pi)].append(p)
        if len(islands_map) < 2:
            continue

        islands = sorted(islands_map.values(), key=len, reverse=True)
        main_isl = islands[0]
        for isl in islands[1:]:
            best_d = float("inf")
            best_a, best_b = isl[0], main_isl[0]
            for pa in isl:
                ax, ay = float(pa["x"]), float(pa["y"])
                for pb in main_isl:
                    d = math.hypot(ax - float(pb["x"]), ay - float(pb["y"]))
                    if d < best_d:
                        best_d = d
                        best_a, best_b = pa, pb
            orphan_refs = [f"{p.get('ref', '?')}.{p.get('num', '?')}" for p in isl[:6]]
            more = f" (+{len(isl) - 6} more)" if len(isl) > 6 else ""
            d_obj = _diag(
                "TOPO-UNCONNECTED-NET", "ERROR", int(best_a.get("layer", 1)), net,
                (float(best_a["x"]), float(best_a["y"])),
                f"Net '{net}' is physically disconnected ({len(islands)} isolated copper islands): "
                f"orphan pad(s) {', '.join(orphan_refs)}{more} have no copper bridge to main net "
                f"(nearest connected pad {best_b.get('ref', '?')}.{best_b.get('num', '?')} is {best_d:.2f} mm away).",
                f"Route or restore the missing copper track/via/pour linking {', '.join(orphan_refs[:2])} "
                f"to {best_b.get('ref', '?')}.{best_b.get('num', '?')} on net '{net}'.",
            )
            d_obj["refs"] = orphan_refs
            out.append(d_obj)
    return out


def _rule_different_net_clearance(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    """Detect different-net electrical shorts (<0.015mm) & copper clearance violations (Track/Pad/Via)."""
    out: list[dict[str, Any]] = []
    min_clr = float(th.get("min_clearance", MIN_CLEARANCE_MM))
    pwr_clr = max(min_clr, float(th.get("power_clearance", POWER_CLEARANCE_MM)))
    max_clr = pwr_clr
    cell = 2.0

    lines = [l for l in (board.get("lines") or []) if str(l.get("net") or "").strip()]
    vias = [v for v in (board.get("vias") or []) if str(v.get("net") or "").strip()]
    pads = [p for p in (board.get("pads") or []) if str(p.get("net") or "").strip()]
    if not lines and not vias:
        return out

    line_grid: dict[tuple[int, int, int], list[int]] = defaultdict(list)
    line_meta: list[tuple[int, str, bool, float, float, float, float, float, float, float, float, float]] = []
    copper_layers: set[int] = set()
    for i, l in enumerate(lines):
        ly = int(l["layer"])
        copper_layers.add(ly)
        net = str(l["net"])
        is_pwr = _is_power_hv_net(net)
        x1, y1, x2, y2 = float(l["x1"]), float(l["y1"]), float(l["x2"]), float(l["y2"])
        hw = float(l.get("w", 0.2)) * 0.5
        bx0, bx1 = min(x1, x2) - hw - max_clr, max(x1, x2) + hw + max_clr
        by0, by1 = min(y1, y2) - hw - max_clr, max(y1, y2) + hw + max_clr
        line_meta.append((ly, net, is_pwr, x1, y1, x2, y2, hw, bx0, by0, bx1, by1))
        for cx, cy in _cells_for_bbox(bx0, by0, bx1, by1, cell):
            line_grid[(ly, cx, cy)].append(i)

    emitted: set[tuple[int, str, str, int, int]] = set()

    def _emit_clr(ly: int, n1: str, n2: str, desc1: str, desc2: str,
                  xy: tuple[float, float], gap: float, limit: float, refs: list[str] | None = None) -> None:
        a, b = (n1, n2) if n1 <= n2 else (n2, n1)
        dk = (ly, a, b, round(xy[0] * 2), round(xy[1] * 2))
        if dk in emitted:
            return
        emitted.add(dk)
        is_short = gap < SHORT_CIRCUIT_MM
        rule_id = "GEOM-CLEARANCE-SHORT" if is_short else "GEOM-CLEARANCE"
        reason = (
            f"DIRECT SHORT CIRCUIT ({gap:.3f} mm) between {desc1} and {desc2} on {LAYER_NAMES.get(ly, f'L{ly}')}."
            if is_short else
            f"Different-net copper clearance {gap:.3f} mm ({gap / 0.0254:.1f} mil) between {desc1} and {desc2} "
            f"on {LAYER_NAMES.get(ly, f'L{ly}')} is below limit ({limit:.3f} mm / {limit / 0.0254:.1f} mil)."
        )
        d_obj = _diag(
            rule_id, "ERROR", ly, n1, xy, reason,
            f"Reroute or narrow {desc1} / {desc2} to restore >= {limit:.3f} mm spacing.",
        )
        if refs:
            d_obj["refs"] = refs
        out.append(d_obj)

    # 1. Track <-> Track (same layer)
    for i, (ly, anet, apwr, ax1, ay1, ax2, ay2, ahw, bx0, by0, bx1, by1) in enumerate(line_meta):
        a1, a2 = (ax1, ay1), (ax2, ay2)
        seen_t: set[int] = set()
        for cx, cy in _cells_for_bbox(bx0, by0, bx1, by1, cell):
            for j in line_grid.get((ly, cx, cy), ()):
                if j <= i or j in seen_t:
                    continue
                seen_t.add(j)
                _, bnet, bpwr, bx1p, by1p, bx2p, by2p, bhw, jbx0, jby0, jbx1, jby1 = line_meta[j]
                if bnet == anet:
                    continue
                if bx1 < jbx0 or jbx1 < bx0 or by1 < jby0 or jby1 < by0:
                    continue
                limit = pwr_clr if (apwr or bpwr) else min_clr
                gap = _dist_seg_seg(a1, a2, (bx1p, by1p), (bx2p, by2p)) - ahw - bhw
                if gap < limit - 1e-4:
                    mx, my = (ax1 + ax2 + bx1p + bx2p) * 0.25, (ay1 + ay2 + by1p + by2p) * 0.25
                    _emit_clr(ly, anet, bnet, f"track '{anet}'", f"track '{bnet}'", (mx, my), gap, limit)

    # 2. Pad <-> Track (same layer or multi-layer)
    for p in pads:
        pl = int(p.get("layer", 1))
        pnet = str(p["net"])
        ppwr = _is_power_hv_net(pnet)
        px, py = float(p["x"]), float(p["y"])
        pr_half = max(float(p.get("w", 0.4)), float(p.get("h", 0.4))) * 0.5
        pr = pr_half + max_clr
        px0, px1, py0, py1 = px - pr_half, px + pr_half, py - pr_half, py + pr_half
        layers_chk = copper_layers if pl == 12 else ({pl} if pl in copper_layers else set())
        if not layers_chk:
            continue
        pref = f"{p.get('ref', '?')}.{p.get('num', '?')}"
        seen_pt: set[int] = set()
        for cx, cy in _cells_for_bbox(px - pr, py - pr, px + pr, py + pr, cell):
            for ly in layers_chk:
                for j in line_grid.get((ly, cx, cy), ()):
                    if j in seen_pt:
                        continue
                    seen_pt.add(j)
                    _, bnet, bpwr, bx1p, by1p, bx2p, by2p, bhw, jbx0, jby0, jbx1, jby1 = line_meta[j]
                    if bnet == pnet or px1 < jbx0 or px0 > jbx1 or py1 < jby0 or py0 > jby1:
                        continue
                    limit = pwr_clr if (ppwr or bpwr) else min_clr
                    gap = _pad_seg_dist(p, (bx1p, by1p), (bx2p, by2p)) - bhw
                    if gap < limit - 1e-4:
                        _emit_clr(ly, pnet, bnet, f"pad {pref}('{pnet}')", f"track '{bnet}'", (px, py), gap, limit, refs=[pref])

    # 3. Via <-> Track (hash vias by cell once, then iterate tracks on their single layer -> 6x fewer lookups!)
    if vias:
        via_grid: dict[tuple[int, int], list[tuple[str, bool, float, float, float]]] = defaultdict(list)
        for v in vias:
            vnet = str(v["net"])
            vx, vy = float(v["x"]), float(v["y"])
            vr = float(v.get("d", 0.5)) * 0.5
            vpwr = _is_power_hv_net(vnet)
            rec_v = (vnet, vpwr, vx, vy, vr)
            srch = vr + max_clr
            for cx, cy in _cells_for_bbox(vx - srch, vy - srch, vx + srch, vy + srch, cell):
                via_grid[(cx, cy)].append(rec_v)
        for ly, bnet, bpwr, bx1p, by1p, bx2p, by2p, bhw, jbx0, jby0, jbx1, jby1 in line_meta:
            cx0, cx1 = int(math.floor(jbx0 / cell)), int(math.floor(jbx1 / cell))
            cy0, cy1 = int(math.floor(jby0 / cell)), int(math.floor(jby1 / cell))
            if cx0 == cx1 and cy0 == cy1:
                for vnet, vpwr, vx, vy, vr in via_grid.get((cx0, cy0), ()):
                    if vnet == bnet or vx + vr < jbx0 or vx - vr > jbx1 or vy + vr < jby0 or vy - vr > jby1:
                        continue
                    limit = pwr_clr if (vpwr or bpwr) else min_clr
                    gap = _dist_pt_seg(vx, vy, bx1p, by1p, bx2p, by2p) - vr - bhw
                    if gap < limit - 1e-4:
                        _emit_clr(ly, vnet, bnet, f"via '{vnet}'", f"track '{bnet}'", (vx, vy), gap, limit)
            else:
                seen_v: set[int] = set()
                for cx in range(cx0, cx1 + 1):
                    for cy in range(cy0, cy1 + 1):
                        for rec_v in via_grid.get((cx, cy), ()):
                            vid = id(rec_v)
                            if vid in seen_v:
                                continue
                            seen_v.add(vid)
                            vnet, vpwr, vx, vy, vr = rec_v
                            if vnet == bnet or vx + vr < jbx0 or vx - vr > jbx1 or vy + vr < jby0 or vy - vr > jby1:
                                continue
                            limit = pwr_clr if (vpwr or bpwr) else min_clr
                            gap = _dist_pt_seg(vx, vy, bx1p, by1p, bx2p, by2p) - vr - bhw
                            if gap < limit - 1e-4:
                                _emit_clr(ly, vnet, bnet, f"via '{vnet}'", f"track '{bnet}'", (vx, vy), gap, limit)
    return out


def _rule_drill_collision(board: dict[str, Any], th: dict[str, float]) -> list[dict[str, Any]]:
    """Detect through-hole via colliding with a different-net through-hole pad (drill wall or copper overlap)."""
    out: list[dict[str, Any]] = []
    wall_min = float(th.get("via_wall_min", VIA_HOLE_WALL_MIN_MM))
    vias = board.get("vias") or []
    th_pads = [p for p in (board.get("pads") or []) if float(p.get("hole", 0.0)) > 0.0]
    if not vias or not th_pads:
        return out

    cell = 2.5
    pad_grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, p in enumerate(th_pads):
        px, py = float(p["x"]), float(p["y"])
        r = max(float(p.get("w", 0.8)), float(p.get("h", 0.8)), float(p.get("hole", 0.5))) * 0.5 + wall_min + 0.5
        for cx, cy in _cells_for_bbox(px - r, py - r, px + r, py + r, cell):
            pad_grid[(cx, cy)].append(idx)

    for v in vias:
        vx, vy = float(v["x"]), float(v["y"])
        vh = float(v.get("hole", 0.0))
        if vh <= 0.0:
            continue
        vnet = str(v.get("net") or "")
        gk = (int(math.floor(vx / cell)), int(math.floor(vy / cell)))
        for idx in pad_grid.get(gk, ()):
            p = th_pads[idx]
            pnet = str(p.get("net") or "")
            if vnet and pnet and vnet == pnet:
                continue
            ph = float(p.get("hole", 0.0))
            wall_gap = math.hypot(vx - float(p["x"]), vy - float(p["y"])) - 0.5 * (vh + ph)
            if wall_gap < wall_min - 1e-4:
                pref = f"{p.get('ref', '?')}.{p.get('num', '?')}"
                d_obj = _diag(
                    "GEOM-DRILL-COLLISION", "ERROR", 12, vnet or pnet or None, (vx, vy),
                    f"Via ('{vnet or 'NC'}', Ø{vh:.2f}mm) collides with through-hole pad {pref} "
                    f"('{pnet or 'NC'}', Ø{ph:.2f}mm): drill-wall gap {wall_gap:.3f} mm < {wall_min:.3f} mm.",
                    f"Move the via away from {pref} so drill walls keep >= {wall_min:.3f} mm clearance.",
                )
                d_obj["refs"] = [pref]
                out.append(d_obj)
                break
    return out


def check_manufacturing_geometry(
    board: dict[str, Any],
    thresholds: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Run deterministic manufacturing / DFM / connectivity / clearance rules (P0 rule pack).

    All thresholds are millimetres and default to the JLC 6-layer 1 oz baseline
    in ``DEFAULT_RULE_THRESHOLDS``. Override per call for a different board house.
    """
    th = {**DEFAULT_RULE_THRESHOLDS, **(thresholds or {})}
    lines = board.get("lines") or []
    diagnostics: list[dict[str, Any]] = []
    diagnostics.extend(_rule_non_octilinear(lines, th))
    diagnostics.extend(_rule_narrow_trace(lines, th))
    diagnostics.extend(_rule_same_net_overlap(lines, th))
    diagnostics.extend(_rule_dangling_stub(board, th))
    diagnostics.extend(_rule_via_annular_wall(board, th))
    diagnostics.extend(_rule_edge_clearance(board, th))
    diagnostics.extend(_rule_via_in_pad(board, th))
    diagnostics.extend(_rule_unconnected_nets(board, th))
    diagnostics.extend(_rule_different_net_clearance(board, th))
    diagnostics.extend(_rule_drill_collision(board, th))
    return diagnostics


def run_board_audit(
    project_path: str | Path,
    allow_diffs: set[str] | None = None,
    max_depth: int = 6,
    thresholds: dict[str, float] | None = None,
    board: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run unified deterministic offline audit (geometry + DFM + 6-hop isomorphism)."""
    t_start = time.perf_counter()
    board = board if board is not None else extract_from_path(project_path)
    geom_diags = check_trace_geometry(board)
    mfg_diags = check_manufacturing_geometry(board, thresholds)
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

    all_diags = geom_diags + mfg_diags + iso_diags
    errors = [d for d in all_diags if d["severity"] == "ERROR"]
    warnings = [d for d in all_diags if d["severity"] == "WARN"]

    def _n(rule_id: str) -> int:
        return sum(1 for d in all_diags if d["rule_id"] == rule_id)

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
            "non_octilinear": _n("GEOM-NON-OCTILINEAR"),
            "narrow_trace": _n("GEOM-NARROW-TRACE"),
            "same_net_overlaps": _n("TOPO-SAME-NET-OVERLAP"),
            "dangling_stubs": _n("TOPO-DANGLING-STUB"),
            "via_annular_wall": _n("GEOM-VIA-ANNULAR-WALL"),
            "edge_clearance": _n("GEOM-EDGE-CLEARANCE"),
            "via_in_pad": _n("GEOM-VIA-IN-PAD"),
            "unconnected_nets": _n("TOPO-UNCONNECTED-NET"),
            "unpoured_outlines": _n("TOPO-UNPOURED-OUTLINE"),
            "clearance_shorts": _n("GEOM-CLEARANCE-SHORT"),
            "clearance_errors": _n("GEOM-CLEARANCE"),
            "drill_collisions": _n("GEOM-DRILL-COLLISION"),
            "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
            "thresholds": {
                k: round(v, 4)
                for k, v in {**DEFAULT_RULE_THRESHOLDS, **(thresholds or {})}.items()
            },
        },
        "diagnostics": all_diags,
    }
