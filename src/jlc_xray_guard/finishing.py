"""EasyEDA Pro Pre-Tapeout Finishing Swiss-Army Micro-Tools (Zero Core Deps).

Pure Python 3.10+ stdlib core (optional Pillow for external PNG/JPG loading &
high-res ENIG preview rendering), strictly decoupled from `rules_gate` /
`isomorphism` / `sch_diff`.

Four deterministic, DRC-safe, 1-tap `Ctrl+Z` undoable finishing planners:
  1. `plan_tidy_silkscreen_v2`    — Factory-grade silkscreen typography (0.8mm),
                                    exposed-pad / edge / text collision guard,
                                    co-linear array baseline snapping & dual mode
                                    (`all` vs `dense_minimal`).
  2. `plan_connector_pin_labels`  — Auto-generates crisp pitch-aligned functional
                                    pin labels (`5V/G/TX1/RX1/DIO/CLK/...`) next
                                    to every connector/header (`J*/CN*/P*/H*`).
  3. `plan_gnd_stitching_vias`    — Computes 100% collision-free perimeter Faraday
                                    shield ring + open-GND thermal stitching vias
                                    avoiding all pads, traces, non-GND copper
                                    fills & existing vias across every layer.
  4. `plan_anime_art_stamp`       — Zero-DRC 4-tone ENIG matte-black/gold comic
                                    halftone & line-art engine with exact exposed-pad
                                    knockout (preserving silkscreen continuity over
                                    tented vias) and GND-pour-safe 24K gold mask
                                    highlights.
"""
from __future__ import annotations

import math
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from .epcb_parser import extract_from_path

SCHEMA_VERSION = "1.0"
MIL_PER_MM = 1.0 / 0.0254


# ============================================================================
# Shared Exact Geometry Helpers
# ============================================================================

def _board_bbox(board: dict[str, Any]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for item in board.get("outline") or []:
        if isinstance(item, list) and item:
            if isinstance(item[0], list):
                for pt in item:
                    if len(pt) >= 2:
                        xs.append(float(pt[0]))
                        ys.append(float(pt[1]))
            elif len(item) >= 2 and isinstance(item[0], (int, float)):
                xs.append(float(item[0]))
                ys.append(float(item[1]))
    if xs and ys:
        return min(xs), min(ys), max(xs), max(ys)
    pads = board.get("pads") or []
    if pads:
        return (
            min(float(p["x"]) for p in pads) - 2.0,
            min(float(p["y"]) for p in pads) - 2.0,
            max(float(p["x"]) for p in pads) + 2.0,
            max(float(p["y"]) for p in pads) + 2.0,
        )
    return 0.0, 0.0, 50.0, 50.0


def _any_overlap(box: tuple[float, float, float, float], obs: list[tuple[float, float, float, float]]) -> bool:
    x0, y0, x1, y1 = box
    for bx0, by0, bx1, by1 in obs:
        if x0 < bx1 and x1 > bx0 and y0 < by1 and y1 > by0:
            return True
    return False


def _overlap_area(box: tuple[float, float, float, float], obs: list[tuple[float, float, float, float]]) -> float:
    x0, y0, x1, y1 = box
    tot = 0.0
    for bx0, by0, bx1, by1 in obs:
        if x0 < bx1 and x1 > bx0 and y0 < by1 and y1 > by0:
            tot += (min(x1, bx1) - max(x0, bx0)) * (min(y1, by1) - max(y0, by0))
    return tot


def _box_inside(box: tuple[float, float, float, float], bounds: tuple[float, float, float, float]) -> bool:
    return box[0] >= bounds[0] and box[1] >= bounds[1] and box[2] <= bounds[2] and box[3] <= bounds[3]


def _pt_in_poly(x: float, y: float, poly: list[list[float]]) -> bool:
    n = len(poly)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = float(poly[i][0]), float(poly[i][1])
        xj, yj = float(poly[j][0]), float(poly[j][1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _pt_in_pour(x: float, y: float, pour: dict[str, Any]) -> bool:
    for grp in pour.get("groups") or []:
        if not grp:
            continue
        outer = grp[0]
        if not _pt_in_poly(x, y, outer):
            continue
        in_hole = False
        for hole in grp[1:]:
            if _pt_in_poly(x, y, hole):
                in_hole = True
                break
        if not in_hole:
            return True
    return False


def _pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _pad_bbox_mm(p: dict[str, Any], margin: float = 0.0) -> tuple[float, float, float, float]:
    poly = p.get("poly") or []
    if len(poly) >= 3:
        xs = [float(q[0]) for q in poly]
        ys = [float(q[1]) for q in poly]
        return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    cx, cy = float(p["x"]), float(p["y"])
    w = float(p.get("w", 0.5)) * 0.5
    h = float(p.get("h", 0.5)) * 0.5
    ang = abs(float(p.get("rot", 0.0))) % 180.0
    if 45.0 <= ang <= 135.0:
        w, h = h, w
    return cx - w - margin, cy - h - margin, cx + w + margin, cy + h + margin


def _comp_body_bbox_mm(c: dict[str, Any], margin: float = 0.0) -> tuple[float, float, float, float]:
    bpolys = c.get("bodyPolys") or []
    xs: list[float] = []
    ys: list[float] = []
    for poly in bpolys:
        for pt in poly:
            if len(pt) >= 2:
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
    if xs and ys:
        return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin
    bb = c.get("bbox")
    if bb and len(bb) >= 4:
        return float(bb[0]) - margin, float(bb[1]) - margin, float(bb[2]) + margin, float(bb[3]) + margin
    cx, cy = float(c.get("x", 0.0)), float(c.get("y", 0.0))
    return cx - 0.5 - margin, cy - 0.5 - margin, cx + 0.5 + margin, cy + 0.5 + margin


def _text_box_mm(
    cx: float, cy: float, text: str, font_mm: float, rot_deg: float, pad_mm: float = 0.08
) -> tuple[float, float, float, float]:
    n = max(1, len(text))
    w = max(font_mm * 0.85, n * font_mm * 0.60)
    h = max(font_mm * 0.85, font_mm * 1.10)
    vert = abs((rot_deg % 180.0) - 90.0) < 25.0
    hw = (h if vert else w) * 0.5 + pad_mm
    hh = (w if vert else h) * 0.5 + pad_mm
    return cx - hw, cy - hh, cx + hw, cy + hh


def _build_silk_obstacles(
    board: dict[str, Any],
    *,
    pad_margin_mm: float = 0.14,
    body_margin_mm: float = 0.05,
) -> tuple[
    list[tuple[float, float, float, float]],
    list[tuple[float, float, float, float]],
    list[tuple[float, float, float, float]],
    list[tuple[float, float, float, float]],
]:
    """Return (exposed_pads_top, exposed_pads_bot, bodies_top, bodies_bot) in mm.

    Note: In standard JLCPCB/factory solder-mask tenting, small signal vias
    (`hole <= 0.45 mm`) are covered by solder mask and silkscreen prints cleanly
    over them; ONLY exposed copper pads and large un-tented/mounting holes
    (`hole >= 0.8 mm`) are hard silkscreen blockers!
    """
    pad_top: list[tuple[float, float, float, float]] = []
    pad_bot: list[tuple[float, float, float, float]] = []
    bd_top: list[tuple[float, float, float, float]] = []
    bd_bot: list[tuple[float, float, float, float]] = []

    for p in board.get("pads") or []:
        ly = int(p.get("layer", 1))
        hole = float(p.get("hole", 0.0))
        m = 0.45 if hole >= 1.8 else pad_margin_mm
        box = _pad_bbox_mm(p, margin=m)
        if ly in (1, 12):
            pad_top.append(box)
        if ly in (2, 12):
            pad_bot.append(box)
    for v in board.get("vias") or []:
        if float(v.get("hole", 0.25)) >= 0.80:
            vx, vy = float(v["x"]), float(v["y"])
            r = max(0.45, float(v.get("d", 1.0)) * 0.5) + pad_margin_mm
            box = (vx - r, vy - r, vx + r, vy + r)
            pad_top.append(box)
            pad_bot.append(box)
    for c in board.get("components") or []:
        ly = int(c.get("layer", 1))
        box = _comp_body_bbox_mm(c, margin=body_margin_mm)
        if ly == 1:
            bd_top.append(box)
        elif ly == 2:
            bd_bot.append(box)
    return pad_top, pad_bot, bd_top, bd_bot


# ============================================================================
# Tool 1: Factory-Grade Silkscreen Tidy V2 (Array Baseline Snapping + Cost Guard)
# ============================================================================

def _is_dense_small_passive(c: dict[str, Any]) -> bool:
    kind = str(c.get("kind") or "").upper()
    fp = (str(c.get("fp") or "") + " " + str(c.get("fpFull") or "")).upper()
    if kind in ("R", "C", "FB", "BEAD") or str(c.get("ref") or "").upper().startswith(("R", "C", "FB")):
        if any(sz in fp for sz in ("0201", "0402", "0603")):
            return True
    return False


def _detect_component_arrays(
    comps: list[dict[str, Any]],
    *,
    axis_tol_mm: float = 0.40,
    max_pitch_mm: float = 5.5,
) -> dict[str, dict[str, Any]]:
    """Group co-linear same-side small components into horizontal rows or vertical columns."""
    groups: dict[str, dict[str, Any]] = {}
    small = [c for c in comps if _is_dense_small_passive(c)]

    for side in (1, 2):
        sc = [c for c in small if int(c.get("layer", 1)) == side]
        used: set[str] = set()
        by_y = sorted(sc, key=lambda c: (round(float(c["y"]), 2), float(c["x"])))
        i = 0
        while i < len(by_y):
            row = [by_y[i]]
            j = i + 1
            while j < len(by_y) and abs(float(by_y[j]["y"]) - float(row[0]["y"])) <= axis_tol_mm:
                if abs(float(by_y[j]["x"]) - float(row[-1]["x"])) <= max_pitch_mm:
                    row.append(by_y[j])
                j += 1
            if len(row) >= 2:
                bbs = [_comp_body_bbox_mm(c) for c in row]
                gid = f"H_L{side}_{len(groups)}"
                for idx, c in enumerate(row):
                    used.add(c["ref"])
                    groups[c["ref"]] = {
                        "group_id": gid,
                        "orientation": "H",
                        "members": len(row),
                        "index": idx,
                        "row_ymin": min(b[1] for b in bbs),
                        "row_ymax": max(b[3] for b in bbs),
                    }
            i = max(i + 1, j)

        rem = [c for c in sc if c["ref"] not in used]
        by_x = sorted(rem, key=lambda c: (round(float(c["x"]), 2), float(c["y"])))
        i = 0
        while i < len(by_x):
            col = [by_x[i]]
            j = i + 1
            while j < len(by_x) and abs(float(by_x[j]["x"]) - float(col[0]["x"])) <= axis_tol_mm:
                if abs(float(by_x[j]["y"]) - float(col[-1]["y"])) <= max_pitch_mm:
                    col.append(by_x[j])
                j += 1
            if len(col) >= 2:
                bbs = [_comp_body_bbox_mm(c) for c in col]
                gid = f"V_L{side}_{len(groups)}"
                for idx, c in enumerate(col):
                    groups[c["ref"]] = {
                        "group_id": gid,
                        "orientation": "V",
                        "members": len(col),
                        "index": idx,
                        "col_xmin": min(b[0] for b in bbs),
                        "col_xmax": max(b[2] for b in bbs),
                    }
            i = max(i + 1, j)
    return groups


def plan_tidy_silkscreen_v2(
    board_or_path: dict[str, Any] | str | Path,
    *,
    mode: str = "all",
    font_mm: float = 0.76,
    large_font_mm: float = 0.92,
    line_w_mm: float = 0.15,
    edge_inset_mm: float = 0.28,
    max_drift_mm: float = 2.6,
) -> dict[str, Any]:
    """Plan factory-aligned V2 silkscreen coordinates, typography & visibility per designator."""
    t0 = time.perf_counter()
    board = board_or_path if isinstance(board_or_path, dict) else extract_from_path(board_or_path)
    bx0, by0, bx1, by1 = _board_bbox(board)
    safe_bounds = (bx0 + edge_inset_mm, by0 + edge_inset_mm, bx1 - edge_inset_mm, by1 - edge_inset_mm)

    pad_top, pad_bot, bd_top, bd_bot = _build_silk_obstacles(board)
    comps = list(board.get("components") or [])
    arrays = _detect_component_arrays(comps)

    def _prio(c: dict[str, Any]) -> tuple[int, float, float]:
        ref = str(c.get("ref") or "")
        k = str(c.get("kind") or "").upper()
        if ref.upper().startswith(("J", "CN", "U", "L", "Y", "SW")) or k in ("IC", "J", "L", "SW"):
            return (0, float(c.get("y", 0)), float(c.get("x", 0)))
        if ref in arrays:
            return (1, float(c.get("y", 0)), float(c.get("x", 0)))
        return (2, float(c.get("y", 0)), float(c.get("x", 0)))

    comps_sorted = sorted(comps, key=_prio)
    placed_top: list[tuple[float, float, float, float]] = []
    placed_bot: list[tuple[float, float, float, float]] = []
    array_side_choice: dict[str, int] = {}

    moves: list[dict[str, Any]] = []
    hidden_refs: list[str] = []
    crowded_refs: list[str] = []
    array_snapped = 0

    for c in comps_sorted:
        ref = str(c.get("ref") or "").strip()
        if not ref:
            continue
        ly = int(c.get("layer", 1))
        if ly not in (1, 2):
            continue
        silk_layer = 3 if ly == 1 else 4
        if mode == "dense_minimal" and _is_dense_small_passive(c):
            hidden_refs.append(ref)
            moves.append({
                "ref": ref,
                "layer": silk_layer,
                "visible": False,
                "reason": "dense_minimal_hide_small_passive",
            })
            continue

        pad_obs = pad_top if ly == 1 else pad_bot
        bd_obs = bd_top if ly == 1 else bd_bot
        placed = placed_top if ly == 1 else placed_bot

        bb = _comp_body_bbox_mm(c)
        cx, cy = (bb[0] + bb[2]) * 0.5, (bb[1] + bb[3]) * 0.5
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        is_large = (max(bw, bh) >= 4.0) or ref.upper().startswith(("J", "U", "L", "SW"))
        f_mm = large_font_mm if is_large else font_mm
        gap = 0.30 if is_large else 0.24

        # Candidate list: (tx, ty, rot_deg, bonus_pref, is_array_slot)
        cands: list[tuple[float, float, float, float, bool]] = []
        arr = arrays.get(ref)
        if arr and arr["orientation"] == "H":
            gid = arr["group_id"]
            pref = array_side_choice.get(gid, 1)
            for idx_s, s in enumerate((pref, -pref)):
                ty = (arr["row_ymax"] + gap + f_mm * 0.55) if s > 0 else (arr["row_ymin"] - gap - f_mm * 0.55)
                cands.append((cx, ty, 0.0, -0.8 if idx_s == 0 else -0.3, True))
        elif arr and arr["orientation"] == "V":
            gid = arr["group_id"]
            pref = array_side_choice.get(gid, 1)
            for idx_s, s in enumerate((pref, -pref)):
                tx = (arr["col_xmax"] + gap + f_mm * 0.55) if s > 0 else (arr["col_xmin"] - gap - f_mm * 0.55)
                cands.append((tx, cy, 90.0, -0.8 if idx_s == 0 else -0.3, True))

        # Tight & mid cardinal hugs + diagonal pockets (keeping drift <= max_drift_mm)
        for mult in (1.0, 1.75, 2.6, 3.5):
            off_y = bh * 0.5 + gap * mult + f_mm * 0.52
            off_x = bw * 0.5 + gap * mult + f_mm * 0.52
            if off_y <= max_drift_mm + bh * 0.5:
                cands.append((cx, cy + off_y, 0.0, 0.0, False))
                cands.append((cx, cy - off_y, 0.0, 0.05, False))
                cands.append((cx + 0.8, cy + off_y, 0.0, 0.2, False))
                cands.append((cx - 0.8, cy + off_y, 0.0, 0.2, False))
                cands.append((cx + 0.8, cy - off_y, 0.0, 0.25, False))
                cands.append((cx - 0.8, cy - off_y, 0.0, 0.25, False))
            if off_x <= max_drift_mm + bw * 0.5:
                cands.append((cx + off_x, cy, 90.0, 0.1, False))
                cands.append((cx - off_x, cy, 90.0, 0.15, False))
                text_half = len(ref) * f_mm * 0.28
                cands.append((cx + off_x + text_half, cy, 0.0, 0.2, False))
                cands.append((cx - off_x - text_half, cy, 0.0, 0.25, False))

        # Large IC/Inductor center fallback (standard assembly-doc clarity when periphery is full)
        if min(bw, bh) >= 3.2:
            cands.append((cx, cy, 0.0, 1.5, False))

        best_choice: tuple[float, float, float, float, tuple[float, float, float, float], bool, bool] | None = None
        for tx, ty, rot, pref_bias, is_arr in cands:
            tb = _text_box_mm(tx, ty, ref, f_mm, rot)
            if not _box_inside(tb, safe_bounds):
                continue
            # Hard rules: NEVER overlap exposed pads or already-placed silkscreen text!
            if _any_overlap(tb, pad_obs) or _any_overlap(tb, placed):
                continue
            body_ov = _overlap_area(tb, bd_obs)
            drift = math.hypot(tx - cx, ty - cy)
            cost = drift * 0.45 + body_ov * 8.0 + pref_bias + (0.0 if rot == 0.0 else 0.12)
            strict_clean = (body_ov <= 1e-6)
            if best_choice is None or cost < best_choice[0]:
                best_choice = (cost, tx, ty, rot, tb, strict_clean, is_arr)

        if best_choice is not None:
            _cost, tx, ty, rot, tb, strict_ok, used_arr = best_choice
            placed.append(tb)
            if used_arr and arr:
                array_snapped += 1
                gid = arr["group_id"]
                if gid not in array_side_choice:
                    array_side_choice[gid] = (1 if ty >= cy else -1) if arr["orientation"] == "H" else (1 if tx >= cx else -1)
            moves.append({
                "ref": ref,
                "layer": silk_layer,
                "visible": True,
                "x_mm": round(tx, 3),
                "y_mm": round(ty, 3),
                "x_mil": round(tx * MIL_PER_MM, 2),
                "y_mil": round(ty * MIL_PER_MM, 2),
                "rotation": int(rot),
                "font_mm": round(f_mm, 3),
                "font_mil": round(f_mm * MIL_PER_MM, 1),
                "line_w_mil": round(line_w_mm * MIL_PER_MM, 1),
                "align_mode": 4,
                "pad_clean": True,
                "strict_4way_clean": strict_ok,
                "array_group": arr["group_id"] if used_arr and arr else None,
            })
        else:
            crowded_refs.append(ref)
            moves.append({
                "ref": ref,
                "layer": silk_layer,
                "visible": True,
                "x_mm": round(cx, 3),
                "y_mm": round(cy, 3),
                "x_mil": round(cx * MIL_PER_MM, 2),
                "y_mil": round(cy * MIL_PER_MM, 2),
                "rotation": 0,
                "font_mm": round(f_mm, 3),
                "font_mil": round(f_mm * MIL_PER_MM, 1),
                "line_w_mil": round(line_w_mm * MIL_PER_MM, 1),
                "align_mode": 4,
                "pad_clean": False,
                "strict_4way_clean": False,
                "crowded_fallback": True,
            })

    pad_clean_cnt = sum(1 for m in moves if m.get("pad_clean"))
    strict_cnt = sum(1 for m in moves if m.get("strict_4way_clean"))
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "TIDY_SILKSCREEN_V2",
        "mode": mode,
        "ok": True,
        "summary": {
            "total_components": len(comps_sorted),
            "planned_visible": sum(1 for m in moves if m.get("visible")),
            "planned_hidden": len(hidden_refs),
            "pad_and_text_clean": pad_clean_cnt,
            "strict_4way_clean": strict_cnt,
            "array_groups_detected": len({a["group_id"] for a in arrays.values()}),
            "array_members_snapped": array_snapped,
            "crowded_fallbacks": len(crowded_refs),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        },
        "moves": moves,
        "crowded_refs": crowded_refs[:20],
    }


# ============================================================================
# Tool 2: Connector / Header Pin-Function Silkscreen Auto-Labeler
# ============================================================================

def shorten_net_for_silkscreen(net: str) -> str:
    """Convert verbose schematic net names into crisp <=4-char PCB connector silkscreen tags."""
    raw = (net or "").strip()
    if not raw:
        return ""
    u = raw.upper()
    if u in ("GND", "PGND", "AGND", "DGND", "VSS", "GNDD", "GNDA"):
        return "G"
    if re.match(r"^\+?3V3", u) or u.startswith("VDD_3V3"):
        return "3V3"
    if re.match(r"^\+?5V", u) or u.startswith("VBUS"):
        return "5V"
    if re.match(r"^\+?9V", u):
        return "9V"
    if re.match(r"^\+?10V", u):
        return "10V"
    if re.match(r"^\+?12V", u):
        return "12V"
    if u.startswith(("VBAT", "VIN_VTX", "VIN")):
        return "BAT" if "BAT" in u else "VIN"
    m_u = re.match(r"^U(?:S)?ART(\d+)_(TX|RX)$", u)
    if m_u:
        return f"{m_u.group(2)}{m_u.group(1)}"
    m_i2c = re.match(r"^I2C\d*_(SCL|SDA)$", u)
    if m_i2c:
        return m_i2c.group(1)
    m_m = re.match(r"^M(\d+)_PWM$", u)
    if m_m:
        return f"M{m_m.group(1)}"
    for key, short in (
        ("SWDIO", "DIO"),
        ("SWCLK", "CLK"),
        ("NRST", "RST"),
        ("BOOT", "BT"),
        ("USB_DP", "D+"),
        ("USB_DM", "D-"),
        ("CAM_VID", "CAM"),
        ("OSD_VOUT", "VTX"),
        ("VTX_VID", "VTX"),
        ("CURR", "CUR"),
        ("TLM", "TLM"),
        ("SBUS", "SBUS"),
        ("CAN_H", "CH"),
        ("CAN_L", "CL"),
        ("TRIG", "TRG"),
        ("LED", "LED"),
        ("BUZZ", "BZ"),
    ):
        if key in u:
            return short
    cleaned = re.sub(r"[^A-Z0-9+-]", "", u)
    return cleaned[:4] if cleaned else ""


def plan_connector_pin_labels(
    board_or_path: dict[str, Any] | str | Path,
    *,
    font_mm: float = 0.70,
    line_w_mm: float = 0.14,
    edge_inset_mm: float = 0.25,
) -> dict[str, Any]:
    """Generate pitch-aligned functional pin labels (`5V/G/TX1/RX1/DIO/...`) for connectors."""
    t0 = time.perf_counter()
    board = board_or_path if isinstance(board_or_path, dict) else extract_from_path(board_or_path)
    bx0, by0, bx1, by1 = _board_bbox(board)
    safe_bounds = (bx0 + edge_inset_mm, by0 + edge_inset_mm, bx1 - edge_inset_mm, by1 - edge_inset_mm)

    pad_top, pad_bot, bd_top, bd_bot = _build_silk_obstacles(board, pad_margin_mm=0.10, body_margin_mm=0.04)
    pads_by_ref: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in board.get("pads") or []:
        if p.get("ref"):
            pads_by_ref[str(p["ref"])].append(p)

    placed_top: list[tuple[float, float, float, float]] = []
    placed_bot: list[tuple[float, float, float, float]] = []
    labels: list[dict[str, Any]] = []
    connectors_labeled: list[str] = []

    for c in sorted(board.get("components") or [], key=lambda x: str(x.get("ref") or "")):
        ref = str(c.get("ref") or "").strip()
        ru = ref.upper()
        if not (ru.startswith(("J", "CN", "P", "H")) and not re.match(r"^H\d+$", ru)):
            continue
        cpads = [p for p in pads_by_ref.get(ref, []) if p.get("net")]
        if not (2 <= len(cpads) <= 12):
            continue
        uniq_pads: list[dict[str, Any]] = []
        seen_xy: set[tuple[int, int]] = set()
        for p in cpads:
            k = (round(float(p["x"]) * 5), round(float(p["y"]) * 5))
            if k not in seen_xy:
                seen_xy.add(k)
                uniq_pads.append(p)
        if len(uniq_pads) < 2:
            continue

        ly = int(c.get("layer", 1))
        silk_layer = 3 if ly == 1 else 4
        pad_obs = pad_top if ly == 1 else pad_bot
        bd_obs = bd_top if ly == 1 else bd_bot
        placed = placed_top if ly == 1 else placed_bot

        xs = [float(p["x"]) for p in uniq_pads]
        ys = [float(p["y"]) for p in uniq_pads]
        span_x = max(xs) - min(xs)
        span_y = max(ys) - min(ys)
        bb = _comp_body_bbox_mm(c)
        cx_c, cy_c = (bb[0] + bb[2]) * 0.5, (bb[1] + bb[3]) * 0.5

        horizontal_row = span_x >= span_y
        cand_sides: list[tuple[float, float, float]] = []
        if horizontal_row:
            inward_y = 1.0 if (cy_c - by0) < (by1 - cy_c) else -1.0
            for sy in (inward_y, -inward_y):
                edge_y = bb[3] if sy > 0 else bb[1]
                cand_sides.append((0.0, sy, edge_y))
        else:
            inward_x = 1.0 if (cx_c - bx0) < (bx1 - cx_c) else -1.0
            for sx in (inward_x, -inward_x):
                edge_x = bb[2] if sx > 0 else bb[0]
                cand_sides.append((sx, 0.0, edge_x))

        best_batch: list[tuple[dict[str, Any], tuple[float, float, float, float]]] = []
        best_score = -1
        for sx, sy, edge_coord in cand_sides:
            batch: list[tuple[dict[str, Any], tuple[float, float, float, float]]] = []
            batch_boxes: list[tuple[float, float, float, float]] = []
            clean_hits = 0
            for p in uniq_pads:
                tag = shorten_net_for_silkscreen(str(p.get("net") or ""))
                if not tag:
                    continue
                px, py = float(p["x"]), float(p["y"])
                half_len = max(font_mm, len(tag) * font_mm * 0.58) * 0.5
                rot = 90.0 if horizontal_row else 0.0
                # Try tight then slightly stepped offset if a neighboring pad sits right at 0.40 mm
                chosen_item = None
                for off in (0.42, 0.90, 1.40):
                    lx = px if horizontal_row else (edge_coord + sx * (off + half_len))
                    ly_pos = (edge_coord + sy * (off + half_len)) if horizontal_row else py
                    tb = _text_box_mm(lx, ly_pos, tag, font_mm, rot, pad_mm=0.04)
                    if not _box_inside(tb, safe_bounds):
                        continue
                    if _any_overlap(tb, pad_obs) or _any_overlap(tb, placed) or _any_overlap(tb, batch_boxes):
                        continue
                    chosen_item = (lx, ly_pos, tb, not _any_overlap(tb, bd_obs))
                    break
                if chosen_item is None:
                    continue
                lx, ly_pos, tb, body_clear = chosen_item
                clean_hits += 3 if body_clear else 1
                batch_boxes.append(tb)
                batch.append((
                    {
                        "ref": ref,
                        "pin": str(p.get("num") or ""),
                        "net": str(p.get("net") or ""),
                        "text": tag,
                        "layer": silk_layer,
                        "x_mm": round(lx, 3),
                        "y_mm": round(ly_pos, 3),
                        "x_mil": round(lx * MIL_PER_MM, 2),
                        "y_mil": round(ly_pos * MIL_PER_MM, 2),
                        "rotation": int(rot),
                        "font_mil": round(font_mm * MIL_PER_MM, 1),
                        "line_w_mil": round(line_w_mm * MIL_PER_MM, 1),
                        "align_mode": 4,
                    },
                    tb,
                ))
            if clean_hits > best_score and len(batch) >= 2:
                best_score = clean_hits
                best_batch = batch

        if best_batch:
            connectors_labeled.append(ref)
            for item, tb in best_batch:
                placed.append(tb)
                labels.append(item)

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "LABEL_CONNECTOR_PINS",
        "ok": True,
        "summary": {
            "connectors_labeled": len(connectors_labeled),
            "labels_planned": len(labels),
            "connectors": connectors_labeled,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        },
        "labels": labels,
    }


# ============================================================================
# Tool 3: Collision-Free GND Faraday Shield & Thermal Via Stitching Planner
# ============================================================================

def plan_gnd_stitching_vias(
    board_or_path: dict[str, Any] | str | Path,
    *,
    gnd_net: str = "GND",
    pitch_mm: float = 3.5,
    grid_pitch_mm: float = 4.5,
    edge_inset_mm: float = 1.15,
    min_clearance_mm: float = 0.35,
    via_hole_mm: float = 0.30,
    via_dia_mm: float = 0.50,
    max_vias: int = 160,
) -> dict[str, Any]:
    """Compute 100% DRC-safe perimeter Faraday shield + open-GND stitching via coordinates."""
    t0 = time.perf_counter()
    board = board_or_path if isinstance(board_or_path, dict) else extract_from_path(board_or_path)
    bx0, by0, bx1, by1 = _board_bbox(board)
    vr = via_dia_mm * 0.5
    safe_bounds = (bx0 + edge_inset_mm, by0 + edge_inset_mm, bx1 - edge_inset_mm, by1 - edge_inset_mm)

    cell = 1.5
    box_grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] = defaultdict(list)
    via_grid: dict[tuple[int, int], list[tuple[float, float, float]]] = defaultdict(list)
    seg_grid: dict[tuple[int, int], list[tuple[float, float, float, float, float]]] = defaultdict(list)

    def _add_box_grid(grid: dict[tuple[int, int], list[Any]], box: tuple[float, float, float, float], val: Any) -> None:
        gx0, gy0 = int(math.floor(box[0] / cell)), int(math.floor(box[1] / cell))
        gx1, gy1 = int(math.floor(box[2] / cell)), int(math.floor(box[3] / cell))
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid[(gx, gy)].append(val)

    # 1. All pads (any net) + mounting holes
    for p in board.get("pads") or []:
        hole = float(p.get("hole", 0.0))
        extra = (1.2 if hole >= 1.8 else min_clearance_mm) + vr
        pb = _pad_bbox_mm(p, margin=extra)
        _add_box_grid(box_grid, pb, pb)

    # 2. All non-GND solid copper fills (busbars like VBAT_BUS / PHASE_U/V/W — NEVER punch a GND via through them!)
    for fl in board.get("fills") or []:
        if fl.get("isMask"):
            continue
        fnet = str(fl.get("net") or "").upper()
        if fnet == gnd_net.upper():
            continue
        poly = fl.get("poly") or []
        if len(poly) >= 3:
            fxs = [float(pt[0]) for pt in poly]
            fys = [float(pt[1]) for pt in poly]
            fb = (min(fxs) - vr - min_clearance_mm, min(fys) - vr - min_clearance_mm,
                  max(fxs) + vr + min_clearance_mm, max(fys) + vr + min_clearance_mm)
            _add_box_grid(box_grid, fb, fb)

    # 3. All existing vias (both copper clearance AND >=0.50mm hole-wall gap)
    for v in board.get("vias") or []:
        vx, vy = float(v["x"]), float(v["y"])
        vd = float(v.get("d", 0.45))
        vh = float(v.get("hole", 0.25))
        req = max(vr + vd * 0.5 + min_clearance_mm, (via_hole_mm + vh) * 0.5 + 0.50)
        _add_box_grid(via_grid, (vx - req, vy - req, vx + req, vy + req), (vx, vy, req))

    # 4. All traces across ALL layers
    for ln in board.get("lines") or []:
        x1, y1, x2, y2 = float(ln["x1"]), float(ln["y1"]), float(ln["x2"]), float(ln["y2"])
        w = float(ln.get("w", 0.20))
        req = vr + w * 0.5 + min_clearance_mm
        bb = (min(x1, x2) - req, min(y1, y2) - req, max(x1, x2) + req, max(y1, y2) + req)
        _add_box_grid(seg_grid, bb, (x1, y1, x2, y2, req))

    # 5. Active GND pours (any layer — L1/L2/L15/L18)
    gnd_pours = [
        p for p in (board.get("pours") or [])
        if str(p.get("net") or "").upper() == gnd_net.upper() and p.get("poured", True) and (p.get("groups") or [])
    ]

    placed: list[tuple[float, float]] = []
    min_self_gap = max(1.6, min(pitch_mm, grid_pitch_mm) * 0.72)

    def _is_clear(x: float, y: float) -> bool:
        if not (safe_bounds[0] <= x <= safe_bounds[2] and safe_bounds[1] <= y <= safe_bounds[3]):
            return False
        key = (int(math.floor(x / cell)), int(math.floor(y / cell)))
        for bx0_, by0_, bx1_, by1_ in box_grid.get(key, ()):
            if bx0_ <= x <= bx1_ and by0_ <= y <= by1_:
                return False
        for vx, vy, req in via_grid.get(key, ()):
            if (x - vx) ** 2 + (y - vy) ** 2 < req * req:
                return False
        for x1, y1, x2, y2, req in seg_grid.get(key, ()):
            if _pt_seg_dist(x, y, x1, y1, x2, y2) < req:
                return False
        for px, py in placed:
            if (x - px) ** 2 + (y - py) ** 2 < min_self_gap * min_self_gap:
                return False
        if gnd_pours:
            if not any(_pt_in_pour(x, y, gp) for gp in gnd_pours):
                return False
        return True

    vias_out: list[dict[str, Any]] = []

    def _try_add(x: float, y: float, role: str) -> bool:
        if len(vias_out) >= max_vias:
            return False
        if not _is_clear(x, y):
            return False
        placed.append((x, y))
        vias_out.append({
            "net": gnd_net,
            "role": role,
            "x_mm": round(x, 3),
            "y_mm": round(y, 3),
            "x_mil": round(x * MIL_PER_MM, 2),
            "y_mil": round(y * MIL_PER_MM, 2),
            "hole_mm": via_hole_mm,
            "dia_mm": via_dia_mm,
            "hole_mil": round(via_hole_mm * MIL_PER_MM, 2),
            "dia_mil": round(via_dia_mm * MIL_PER_MM, 2),
        })
        return True

    sx0, sy0, sx1, sy1 = safe_bounds
    if sx1 > sx0 + 2.0 and sy1 > sy0 + 2.0:
        n_x = max(2, int(round((sx1 - sx0) / pitch_mm)))
        n_y = max(2, int(round((sy1 - sy0) / pitch_mm)))
        for i in range(n_x + 1):
            x = sx0 + (sx1 - sx0) * i / n_x
            _try_add(x, sy0, "perimeter_shield")
            _try_add(x, sy1, "perimeter_shield")
        for j in range(1, n_y):
            y = sy0 + (sy1 - sy0) * j / n_y
            _try_add(sx0, y, "perimeter_shield")
            _try_add(sx1, y, "perimeter_shield")

    y = sy0 + grid_pitch_mm
    while y < sy1 - 1.5 and len(vias_out) < max_vias:
        x = sx0 + grid_pitch_mm
        while x < sx1 - 1.5 and len(vias_out) < max_vias:
            _try_add(x, y, "interior_gnd_grid")
            x += grid_pitch_mm
        y += grid_pitch_mm

    perim_cnt = sum(1 for v in vias_out if v["role"] == "perimeter_shield")
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "STITCH_GND_VIAS",
        "ok": True,
        "summary": {
            "gnd_net": gnd_net,
            "vias_planned": len(vias_out),
            "perimeter_vias": perim_cnt,
            "interior_grid_vias": len(vias_out) - perim_cnt,
            "via_spec_mm": f"{via_hole_mm}/{via_dia_mm}",
            "min_clearance_mm": min_clearance_mm,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        },
        "vias": vias_out,
    }


# ============================================================================
# Tool 4: Zero-DRC 4-Tone ENIG Anime / Emblem Art Stamp Engine
# ============================================================================

_BAYER_4X4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def _generate_builtin_chibi_cyber_emblem(cols: int, rows: int) -> tuple[list[list[float]], list[list[bool]]]:
    """Built-in crisp high-contrast anime cyber-cat mascot (zero external image required!)."""
    lum = [[0.0] * cols for _ in range(rows)]
    gold = [[False] * cols for _ in range(rows)]
    for r in range(rows):
        ny = (r + 0.5) / rows * 2.0 - 1.0  # -1 (top) .. +1 (bottom)
        for c in range(cols):
            nx = (c + 0.5) / cols * 2.0 - 1.0  # -1 (left) .. +1 (right)
            val = 0.0
            is_g = False

            # Outer cyber halo ring (24K gold accent) + tech corner ticks
            rad = math.hypot(nx, ny)
            if 0.89 <= rad <= 0.95:
                is_g = True
                val = 0.90

            # Sharp anime cat ears (thick crisp white outline + 24K gold inner triangles)
            in_left_ear = (-0.64 <= nx <= -0.14) and (-0.82 <= ny <= -0.18) and (ny >= -0.82 + abs(nx + 0.42) * 2.2)
            in_right_ear = (0.14 <= nx <= 0.64) and (-0.82 <= ny <= -0.18) and (ny >= -0.82 + abs(nx - 0.42) * 2.2)
            in_left_inner = (-0.53 <= nx <= -0.24) and (-0.66 <= ny <= -0.28) and (ny >= -0.66 + abs(nx + 0.41) * 2.4)
            in_right_inner = (0.24 <= nx <= 0.53) and (-0.66 <= ny <= -0.28) and (ny >= -0.66 + abs(nx - 0.41) * 2.4)
            if in_left_ear or in_right_ear:
                val = 0.95
            if in_left_inner or in_right_inner:
                val = 0.12
                is_g = True

            # Chibi head silhouette
            hx = nx / 0.68
            hy = (ny - 0.11) / 0.56
            hr = math.hypot(hx, hy)
            if hr <= 1.0:
                # Crisp white face & bold outline
                val = 0.98 if hr >= 0.87 else 0.88
                # Stylized cyber bangs across forehead
                fringe_y = -0.11 + 0.10 * math.sin(nx * 10.5)
                if ny < fringe_y:
                    val = 0.08
                    # Gleaming 24K gold hair highlight band!
                    if -0.31 <= ny <= -0.21 and abs(nx) < 0.46:
                        is_g = True
                        val = 0.92
                # Large expressive anime eyes
                for ex in (-0.27, 0.27):
                    ey = 0.11
                    er = math.hypot((nx - ex) / 0.175, (ny - ey) / 0.215)
                    if er <= 1.0:
                        val = 0.04
                        # Bright 24K gold upper catchlight + lower white sparkle
                        if math.hypot(nx - (ex - 0.06), ny - (ey - 0.07)) <= 0.068:
                            val = 1.0
                            is_g = True
                        elif math.hypot(nx - (ex + 0.055), ny - (ey + 0.075)) <= 0.042:
                            val = 1.0
                # Cute ':3' / 'w' cat mouth
                if 0.34 <= ny <= 0.46 and abs(nx) <= 0.17:
                    w_curve = 0.37 + 0.055 * abs(math.sin(nx * 19.0))
                    if abs(ny - w_curve) <= 0.036:
                        val = 0.04
                # Soft comic halftone blush
                for bx in (-0.44, 0.44):
                    if math.hypot((nx - bx) / 0.12, (ny - 0.29) / 0.065) <= 1.0:
                        val = 0.46

            # 4-point anime sparkle stars in gold!
            for sx, sy in ((-0.74, -0.68), (0.74, -0.64), (0.76, 0.56), (-0.75, 0.58)):
                dx, dy = abs(nx - sx), abs(ny - sy)
                if (dx < 0.024 and dy < 0.11) or (dy < 0.024 and dx < 0.11):
                    val = 1.0
                    is_g = True

            lum[r][c] = val
            gold[r][c] = is_g
    return lum, gold


def _load_image_luma(image_path: str | Path, cols: int, rows: int) -> tuple[list[list[float]], list[list[bool]]]:
    """Load PNG/JPG/BMP into [rows][cols] normalized luminance + specular gold mask (uses Pillow if installed)."""
    p = Path(image_path)
    if not p.is_file():
        raise FileNotFoundError(f"Art image not found: {p}")
    try:
        from PIL import Image, ImageOps  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "加载外部 PNG/JPG 图片需要可选依赖 Pillow（`pip install pillow`），或省略 --image 使用零依赖内置二次元徽章。"
        ) from exc

    img = Image.open(p).convert("RGBA")
    bg = Image.new("RGBA", img.size, (0, 0, 0, 255))
    comp = Image.alpha_composite(bg, img).convert("L")
    comp = ImageOps.autocontrast(comp, cutoff=2)
    comp = comp.resize((cols, rows), Image.Resampling.LANCZOS)
    px = comp.load()

    raw = [[px[c, r] / 255.0 for c in range(cols)] for r in range(rows)]
    lum = [[0.0] * cols for _ in range(rows)]
    gold = [[False] * cols for _ in range(rows)]
    for r in range(rows):
        for c in range(cols):
            v = raw[r][c]
            edge = 0.0
            if 0 < r < rows - 1 and 0 < c < cols - 1:
                gx = (raw[r - 1][c + 1] + 2 * raw[r][c + 1] + raw[r + 1][c + 1]) - (
                    raw[r - 1][c - 1] + 2 * raw[r][c - 1] + raw[r + 1][c - 1]
                )
                gy = (raw[r + 1][c - 1] + 2 * raw[r + 1][c] + raw[r + 1][c + 1]) - (
                    raw[r - 1][c - 1] + 2 * raw[r - 1][c] + raw[r - 1][c + 1]
                )
                edge = min(1.0, math.hypot(gx, gy) * 0.65)
            lum[r][c] = min(1.0, max(v, edge * 0.92))
            gold[r][c] = (v >= 0.86)
    return lum, gold


def _bitmap_to_merged_local_rects(
    grid: list[list[bool]],
    w_mil: float,
    h_mil: float,
) -> list[list[Any]]:
    """Run-length merge a boolean bitmap into compact EasyEDA ComplexPolygon local rectangles."""
    rows = len(grid)
    cols = len(grid[0]) if rows else 0
    if not rows or not cols:
        return []
    dx = w_mil / cols
    dy = h_mil / rows
    polys: list[list[Any]] = []
    for r in range(rows):
        row = grid[r]
        # EasyEDA Pro ComplexPolygon local Y runs upward (v=0 is bottom, v=h is top of image box).
        y0 = round((rows - 1 - r) * dy, 2)
        y1 = round((rows - r) * dy, 2)
        c = 0
        while c < cols:
            if not row[c]:
                c += 1
                continue
            c0 = c
            while c < cols and row[c]:
                c += 1
            x0 = round(c0 * dx, 2)
            x1 = round(c * dx, 2)
            polys.append([x0, y0, "L", x1, y0, x1, y1, x0, y1])
    return polys


def _find_best_art_canvas(
    board: dict[str, Any],
    side: str,
    edge_inset_mm: float = 1.6,
) -> tuple[float, float, float, float]:
    """Choose the cleanest square canvas box on the target side avoiding heavy pad clusters."""
    bx0, by0, bx1, by1 = _board_bbox(board)
    sx0, sy0, sx1, sy1 = bx0 + edge_inset_mm, by0 + edge_inset_mm, bx1 - edge_inset_mm, by1 - edge_inset_mm
    bw, bh = max(6.0, sx1 - sx0), max(6.0, sy1 - sy0)
    is_bottom = str(side).lower().startswith("b")
    cu_ly = 2 if is_bottom else 1
    side_pads = [_pad_bbox_mm(p, margin=0.45) for p in (board.get("pads") or []) if int(p.get("layer", 1)) in (cu_ly, 12)]
    mount_holes = [
        _pad_bbox_mm(p, margin=0.85)
        for p in (board.get("pads") or [])
        if float(p.get("hole", 0.0)) >= 1.8
    ]

    max_len = min(bw, bh, max(14.0, min(bw * 0.60, 32.0)))
    cand_lens = [max_len]
    if max_len > 25.0:
        cand_lens.append(24.5)
    elif max_len > 19.0:
        cand_lens.append(max_len * 0.80)

    best_box = (
        (sx0 + sx1) * 0.5 - max_len * 0.5,
        (sy0 + sy1) * 0.5 - max_len * 0.5,
        (sx0 + sx1) * 0.5 + max_len * 0.5,
        (sy0 + sy1) * 0.5 + max_len * 0.5,
    )
    best_score = 1e18
    cx_b, cy_b = (sx0 + sx1) * 0.5, (sy0 + sy1) * 0.5
    # Search candidate sizes & 5x5 centers inside safe board bounds for the cleanest unobstructed canvas!
    for side_len in cand_lens:
        area = max(1.0, side_len * side_len)
        for ix in range(5):
            fx = ix / 4.0
            x0 = sx0 + (bw - side_len) * fx
            for iy in range(5):
                fy = iy / 4.0
                y0 = sy0 + (bh - side_len) * fy
                box = (x0, y0, x0 + side_len, y0 + side_len)
                ov_pad = _overlap_area(box, side_pads) / area
                ov_mh = _overlap_area(box, mount_holes) / area
                dist_center = math.hypot((x0 + side_len * 0.5) - cx_b, (y0 + side_len * 0.5) - cy_b)
                # Prefer clean unobstructed canvas (especially avoiding mounting holes) + centered framing + generous size
                size_bonus = -0.008 * side_len
                score = ov_pad * 14.0 + ov_mh * 60.0 + dist_center * 0.015 + size_bonus
                if score < best_score:
                    best_score = score
                    best_box = box
    return best_box


def plan_anime_art_stamp(
    board_or_path: dict[str, Any] | str | Path,
    *,
    image_path: str | Path | None = None,
    side: str = "bottom",
    box_mm: tuple[float, float, float, float] | None = None,
    cell_mm: float = 0.25,
    knockout_margin_mm: float = 0.35,
    include_gold_highlights: bool = True,
    preview_png: str | Path | None = None,
) -> dict[str, Any]:
    """Plan DRC-safe 4-tone ENIG anime/emblem silkscreen + 24K gold mask artwork.

    - Silkscreen (`L3/L4`): knocks out exposed copper pads, large un-tented/mounting holes
      (`hole >= 0.8 mm`) & board-edge margin, while printing smoothly over tented signal vias
      so artwork stays crisp without Swiss-cheese holes!
    - 24K Gold Mask (`L5/L6`): strictly avoids ALL pads, ALL vias (keeping tented vias tented!),
      ALL non-GND traces & fills, and only opens mask inside verified GND pour copper -> 0 DRC!
    """
    t0 = time.perf_counter()
    board = board_or_path if isinstance(board_or_path, dict) else extract_from_path(board_or_path)
    is_bottom = str(side).lower().startswith("b")
    copper_layer = 2 if is_bottom else 1
    silk_layer = 4 if is_bottom else 3
    mask_layer = 6 if is_bottom else 5

    bx0, by0, bx1, by1 = _board_bbox(board)
    safe_edge = (bx0 + 0.40, by0 + 0.40, bx1 - 0.40, by1 - 0.40)

    if box_mm is not None:
        x0, y0, x1, y1 = (float(v) for v in box_mm)
    else:
        x0, y0, x1, y1 = _find_best_art_canvas(board, side)

    w_mm = max(4.0, x1 - x0)
    h_mm = max(4.0, y1 - y0)
    cols = max(32, min(140, int(round(w_mm / max(0.18, cell_mm)))))
    rows = max(32, min(140, int(round(h_mm / max(0.18, cell_mm)))))

    if image_path:
        lum, gold_src = _load_image_luma(image_path, cols, rows)
        art_source = str(Path(image_path).name)
    else:
        lum, gold_src = _generate_builtin_chibi_cyber_emblem(cols, rows)
        art_source = "builtin_chibi_cyber_mascot"

    # Silkscreen blockers: ONLY exposed pads on target side + large holes (>=0.8mm), NOT tented vias!
    silk_obs: list[tuple[float, float, float, float]] = []
    # Gold-mask blockers: ALL pads + ALL vias + non-GND fills/traces (strictly zero copper exposure risk!)
    gold_obs: list[tuple[float, float, float, float]] = []
    for p in board.get("pads") or []:
        pl = int(p.get("layer", 1))
        if pl in (copper_layer, 12):
            hole = float(p.get("hole", 0.0))
            m = 1.0 if hole >= 1.8 else knockout_margin_mm
            pb = _pad_bbox_mm(p, margin=m)
            silk_obs.append(pb)
            gold_obs.append(_pad_bbox_mm(p, margin=m + 0.15))
    for v in board.get("vias") or []:
        vx, vy = float(v["x"]), float(v["y"])
        vr = float(v.get("d", 0.45)) * 0.5
        gold_obs.append((vx - vr - 0.35, vy - vr - 0.35, vx + vr + 0.35, vy + vr + 0.35))
        if float(v.get("hole", 0.25)) >= 0.80:
            silk_obs.append((vx - vr - knockout_margin_mm, vy - vr - knockout_margin_mm,
                             vx + vr + knockout_margin_mm, vy + vr + knockout_margin_mm))
    for fl in board.get("fills") or []:
        if fl.get("isMask") or int(fl.get("layer", 0)) != copper_layer:
            continue
        if not str(fl.get("net") or "").upper().startswith("GND"):
            poly = fl.get("poly") or []
            if len(poly) >= 3:
                fxs = [float(pt[0]) for pt in poly]
                fys = [float(pt[1]) for pt in poly]
                gold_obs.append((min(fxs) - 0.40, min(fys) - 0.40, max(fxs) + 0.40, max(fys) + 0.40))

    non_gnd_segs = [
        (float(ln["x1"]), float(ln["y1"]), float(ln["x2"]), float(ln["y2"]), float(ln.get("w", 0.2)) * 0.5 + 0.40)
        for ln in (board.get("lines") or [])
        if int(ln.get("layer", 1)) == copper_layer and not str(ln.get("net") or "").upper().startswith("GND")
    ]
    gnd_pours_side = [
        p for p in (board.get("pours") or [])
        if int(p.get("layer", 0)) == copper_layer
        and str(p.get("net") or "").upper() in ("GND", "PGND", "AGND")
        and p.get("poured", True)
        and (p.get("groups") or [])
    ]

    silk_grid = [[False] * cols for _ in range(rows)]
    gold_grid = [[False] * cols for _ in range(rows)]
    knocked_out_cells = 0
    silk_cells = 0
    gold_cells = 0

    for r in range(rows):
        wy = y1 - (r + 0.5) / rows * h_mm
        for c in range(cols):
            wx = (x1 - (c + 0.5) / cols * w_mm) if is_bottom else (x0 + (c + 0.5) / cols * w_mm)
            if not (safe_edge[0] <= wx <= safe_edge[2] and safe_edge[1] <= wy <= safe_edge[3]):
                knocked_out_cells += 1
                continue

            c_box = (wx - 0.12, wy - 0.12, wx + 0.12, wy + 0.12)
            if _any_overlap(c_box, silk_obs):
                knocked_out_cells += 1
                continue

            thresh = (_BAYER_4X4[r & 3][c & 3] + 0.5) / 16.0
            want_silk = lum[r][c] > max(0.30, thresh * 0.86)
            want_gold = include_gold_highlights and gold_src[r][c]

            if want_gold and gnd_pours_side and not _any_overlap(c_box, gold_obs):
                on_gnd = any(_pt_in_pour(wx, wy, gp) for gp in gnd_pours_side)
                near_sig = any(_pt_seg_dist(wx, wy, x1_, y1_, x2_, y2_) < req for x1_, y1_, x2_, y2_, req in non_gnd_segs)
                if on_gnd and not near_sig:
                    gold_grid[r][c] = True
                    gold_cells += 1
                    continue

            if want_silk:
                silk_grid[r][c] = True
                silk_cells += 1

    w_mil = round(w_mm * MIL_PER_MM, 2)
    h_mil = round(h_mm * MIL_PER_MM, 2)
    origin_x_mil = round((x1 if is_bottom else x0) * MIL_PER_MM, 2)
    origin_y_mil = round(y1 * MIL_PER_MM, 2)

    silk_polys = _bitmap_to_merged_local_rects(silk_grid, w_mil, h_mil)
    gold_polys = _bitmap_to_merged_local_rects(gold_grid, w_mil, h_mil) if include_gold_highlights else []

    preview_written: str | None = None
    if preview_png is not None:
        preview_written = _render_art_preview_png(
            Path(preview_png), board, side, (x0, y0, x1, y1), silk_grid, gold_grid,
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": "ANIME_ART_STAMP",
        "ok": True,
        "art_source": art_source,
        "side": "bottom" if is_bottom else "top",
        "layers": {"silk": silk_layer, "gold_mask": mask_layer},
        "canvas_mm": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
        "origin_mil": [origin_x_mil, origin_y_mil],
        "size_mil": [w_mil, h_mil],
        "grid_cells": [cols, rows],
        "silk_polygons": silk_polys,
        "gold_mask_polygons": gold_polys,
        "preview_png": preview_written,
        "summary": {
            "silk_cells": silk_cells,
            "silk_merged_rects": len(silk_polys),
            "gold_highlight_cells": gold_cells,
            "gold_merged_rects": len(gold_polys),
            "knocked_out_cells": knocked_out_cells,
            "drc_safe_knockout": True,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        },
    }


def _render_art_preview_png(
    out_path: Path,
    board: dict[str, Any],
    side: str,
    canvas_mm: tuple[float, float, float, float],
    silk_grid: list[list[bool]],
    gold_grid: list[list[bool]],
) -> str | None:
    """Render a crisp matte-black + 24K ENIG gold + white silkscreen preview PNG (uses Pillow if installed)."""
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except ImportError:
        return None
    bx0, by0, bx1, by1 = _board_bbox(board)
    bw, bh = max(10.0, bx1 - bx0), max(10.0, by1 - by0)
    scale = min(1400.0 / bw, 1400.0 / bh)
    pad_px = 40
    W = int(round(bw * scale)) + pad_px * 2
    H = int(round(bh * scale)) + pad_px * 2
    img = Image.new("RGB", (W, H), (10, 13, 20))
    dr = ImageDraw.Draw(img)

    def to_px(wx: float, wy: float) -> tuple[float, float]:
        return pad_px + (wx - bx0) * scale, pad_px + (by1 - wy) * scale

    p0, p1 = to_px(bx0, by1), to_px(bx1, by0)
    dr.rectangle([p0[0], p0[1], p1[0], p1[1]], fill=(16, 19, 26), outline=(222, 182, 74), width=3)

    is_bottom = str(side).lower().startswith("b")
    cu_ly = 2 if is_bottom else 1
    # Subtle dark-grey tented vias (covered by matte-black solder mask in real manufacturing!)
    for v in board.get("vias") or []:
        cx, cy = to_px(float(v["x"]), float(v["y"]))
        rr = max(1.5, float(v.get("d", 0.45)) * 0.5 * scale)
        dr.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(28, 33, 44), outline=(38, 44, 56), width=1)
    # Exposed ENIG gold pads (real knocked-out keepouts)
    for p in board.get("pads") or []:
        if int(p.get("layer", 1)) in (cu_ly, 12):
            pb = _pad_bbox_mm(p)
            a, b = to_px(pb[0], pb[3]), to_px(pb[2], pb[1])
            dr.rectangle([a[0], a[1], b[0], b[1]], fill=(214, 174, 76), outline=(145, 112, 36), width=1)

    x0, y0, x1, y1 = canvas_mm
    rows = len(silk_grid)
    cols = len(silk_grid[0]) if rows else 0
    cw = (x1 - x0) / max(1, cols)
    ch = (y1 - y0) / max(1, rows)
    for r in range(rows):
        wy_top = y1 - r * ch
        wy_bot = wy_top - ch
        for c in range(cols):
            if not (silk_grid[r][c] or gold_grid[r][c]):
                continue
            wx_l = (x1 - (c + 1) * cw) if is_bottom else (x0 + c * cw)
            wx_r = wx_l + cw
            a, b = to_px(wx_l, wy_top), to_px(wx_r, wy_bot)
            col = (246, 209, 98) if gold_grid[r][c] else (240, 245, 252)
            dr.rectangle([a[0], a[1], b[0], b[1]], fill=col)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return str(out_path.resolve())
