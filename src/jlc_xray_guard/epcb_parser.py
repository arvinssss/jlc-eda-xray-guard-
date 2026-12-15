#!/usr/bin/env python3
"""Universal EasyEDA Pro (.epcb2 / .epro2) extractor for PCB X-Ray Audit Studio.

Extracts all 4 embedded document classes (SYMBOL, DEVICE, FOOTPRINT, PCB) into a
compact, renderer-ready BoardData JSON structure with:
  - True pad geometries (RECT / OVAL / ELLIPSE / ROUND / POLYGON) and exact global mm coords
  - Footprint physical body outlines (layer 48) + silkscreen (layer 3) + Pin-1 markers
  - Full BOM values, tolerances, voltage/power ratings, LCSC C-codes, and Datasheet URLs
  - Official SYMBOL functional Pin Names (e.g. PA8, LIN1, IN+, G/D/S, +/-)
  - Structured electrical models (R/C/L/NTC/Diode/TVS/MOSFET polarity) for nodal simulation
  - All copper layers (LINE, VIA, FILL, POURED, TEARDROP), L6 mask windows, and keepout REGIONs

Zero third-party dependencies (Python stdlib only).
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import zipfile
from pathlib import Path
from typing import Any

MIL_TO_MM = 0.0254
POURED_TO_MM = 0.254  # EasyEDA Pro POURED.pourFill uses 10-mil coordinates

# Standard EasyEDA Pro layer definitions (copper + mask)
COPPER_LAYER_DEFAULTS: dict[int, dict[str, Any]] = {
    1:  {"code": "L1", "name": "Top Layer",     "oz": 2.0, "color": "#E86A6A", "order": 1},
    15: {"code": "L2", "name": "Inner 1",       "oz": 1.0, "color": "#58B4E8", "order": 2},
    16: {"code": "L3", "name": "Inner 2",       "oz": 1.0, "color": "#E9A94B", "order": 3},
    17: {"code": "L4", "name": "Inner 3",       "oz": 1.0, "color": "#4FD1A5", "order": 4},
    18: {"code": "L5", "name": "Inner 4",       "oz": 1.0, "color": "#A78BFA", "order": 5},
    19: {"code": "L6i","name": "Inner 5",       "oz": 1.0, "color": "#F472B6", "order": 6},
    20: {"code": "L7i","name": "Inner 6",       "oz": 1.0, "color": "#FBBF24", "order": 7},
    2:  {"code": "Bot","name": "Bottom Layer",  "oz": 2.0, "color": "#6495ED", "order": 99},
}


def _rot_pt(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    return x * c - y * s, x * s + y * c


def _r4(v: float) -> float:
    return round(float(v), 4)


def _r3(v: float) -> float:
    return round(float(v), 3)


def parse_edoc_sections_from_text(text: str) -> list[dict[str, Any]]:
    """Stream-parse EasyEDA Pro multi-document journal using raw_decode.

    Avoids naive `|` splitting because JSON string values (e.g. `source`) may
    contain literal pipe characters.
    """
    dec = json.JSONDecoder()
    sections: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or "||" not in raw:
            continue
        h_s, rest = raw.split("||", 1)
        rest = rest.lstrip()
        try:
            head = json.loads(h_s)
        except json.JSONDecodeError:
            continue
        if not rest or rest[0] not in "{[":
            body: Any = {}
        else:
            try:
                body, _ = dec.raw_decode(rest)
            except json.JSONDecodeError:
                continue
        if head.get("type") == "DOCHEAD":
            cur = {
                "docType": body.get("docType"),
                "uuid": body.get("uuid"),
                "records": [],
            }
            sections.append(cur)
        if cur is not None:
            cur["records"].append((head, body))
    return sections


def replay_live_records(records: list[tuple[dict[str, Any], Any]]) -> list[tuple[dict[str, Any], Any]]:
    """Replay append-only journal: empty body `{}` deletes prior `(type, id)`."""
    live: dict[tuple[str, str], tuple[dict[str, Any], Any]] = {}
    anon: list[tuple[dict[str, Any], Any]] = []
    for h, b in records:
        t = str(h.get("type", ""))
        rid = h.get("id")
        if rid is None:
            if b:
                anon.append((h, b))
            continue
        key = (t, str(rid))
        if b:
            live[key] = (h, b)
        else:
            live.pop(key, None)
    return anon + list(live.values())


def arc_points(
    p0: tuple[float, float], p1: tuple[float, float], angle_deg: float, steps: int = 16
) -> list[tuple[float, float]]:
    ax, ay = p0
    bx, by = p1
    dx, dy = bx - ax, by - ay
    d = math.hypot(dx, dy)
    if d < 1e-9:
        return [p1]
    th = math.radians(abs(angle_deg))
    sign = 1.0 if angle_deg > 0 else -1.0
    n_steps = max(4, min(steps, int(math.ceil(abs(angle_deg) / 15.0)) + 2))
    if abs(abs(angle_deg) - 180.0) < 1e-5:
        cx, cy, r = (ax + bx) / 2.0, (ay + by) / 2.0, d / 2.0
        a0 = math.atan2(ay - cy, ax - cx)
        sweep = math.pi
    else:
        sin_half = math.sin(th / 2.0)
        if abs(sin_half) < 1e-9:
            return [p1]
        r = d / (2.0 * sin_half)
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        nx, ny = -dy / d, dx / d
        h = math.sqrt(max(0.0, r * r - (d / 2.0) ** 2))
        found = None
        for s in (1.0, -1.0):
            cx, cy = mx + s * h * nx, my + s * h * ny
            a0 = math.atan2(ay - cy, ax - cx)
            a1 = math.atan2(by - cy, bx - cx)
            delta = a1 - a0
            if sign > 0:
                while delta < 0:
                    delta += 2.0 * math.pi
            else:
                while delta > 0:
                    delta -= 2.0 * math.pi
            if abs(abs(delta) - th) < 1e-2:
                found = (cx, cy, a0)
                break
        if found is None:
            return [p1]
        cx, cy, a0 = found
        sweep = th
    return [
        (cx + r * math.cos(a0 + sign * sweep * k / n_steps),
         cy + r * math.sin(a0 + sign * sweep * k / n_steps))
        for k in range(1, n_steps + 1)
    ]


def decode_path_flat(items: list[Any], circle_steps: int = 20) -> tuple[list[tuple[float, float]], tuple[float, float, float] | None]:
    """Decode a 1D EasyEDA path into polyline points (or circle tuple if CIRCLE)."""
    if not items:
        return [], None
    if items[0] == "CIRCLE" and len(items) >= 4:
        cx, cy, r = float(items[1]), float(items[2]), float(items[3])
        pts = [
            (cx + r * math.cos(2.0 * math.pi * k / circle_steps),
             cy + r * math.sin(2.0 * math.pi * k / circle_steps))
            for k in range(circle_steps)
        ]
        pts.append(pts[0])
        return pts, (cx, cy, r)
    pts: list[tuple[float, float]] = []
    cur: tuple[float, float] | None = None
    i = 0
    n = len(items)
    while i < n:
        it = items[i]
        if isinstance(it, str):
            if it == "L" and i + 2 < n:
                cur = (float(items[i + 1]), float(items[i + 2]))
                pts.append(cur)
                i += 3
            elif it == "ARC" and i + 3 < n and cur is not None:
                end = (float(items[i + 2]), float(items[i + 3]))
                pts.extend(arc_points(cur, end, float(items[i + 1])))
                cur = end
                i += 4
            elif it == "R" and i + 4 < n:
                # Rectangle shorthand x, y, w, h
                rx, ry, rw, rh = float(items[i + 1]), float(items[i + 2]), float(items[i + 3]), float(items[i + 4])
                pts.extend([(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh), (rx, ry)])
                cur = (rx, ry)
                i += 5
            else:
                i += 1
        elif isinstance(it, (int, float)) and i + 1 < n and isinstance(items[i + 1], (int, float)):
            cur = (float(it), float(items[i + 1]))
            pts.append(cur)
            i += 2
        else:
            i += 1
    return pts, None


def decode_path_multi(path: Any, circle_steps: int = 20) -> list[tuple[list[tuple[float, float]], tuple[float, float, float] | None]]:
    """Decode either 1D path `[x,y,'L',...]` or 2D path `[[...], [...]]`."""
    if not path or not isinstance(path, list):
        return []
    if isinstance(path[0], list):
        out = []
        for sub in path:
            if isinstance(sub, list) and sub:
                pts, circ = decode_path_flat(sub, circle_steps=circle_steps)
                if pts:
                    out.append((pts, circ))
        return out
    pts, circ = decode_path_flat(path, circle_steps=circle_steps)
    return [(pts, circ)] if pts else []


def simplify_ring(pts: list[tuple[float, float]], eps: float = 0.015) -> list[list[float]]:
    """Remove redundant nearly-collinear points along poured polygons to keep JSON compact."""
    if len(pts) <= 4:
        return [[_r3(x), _r3(y)] for x, y in pts]
    out: list[tuple[float, float]] = [pts[0]]
    for i in range(1, len(pts) - 1):
        ax, ay = out[-1]
        bx, by = pts[i]
        cx, cy = pts[i + 1]
        if math.hypot(bx - ax, by - ay) < eps:
            continue
        dx, dy = cx - ax, cy - ay
        d = math.hypot(dx, dy)
        if d > 1e-9:
            perp = abs((bx - ax) * dy - (by - ay) * dx) / d
            if perp < eps * 0.5:
                continue
        out.append((bx, by))
    out.append(pts[-1])
    return [[_r3(x), _r3(y)] for x, y in out]


def _obround_pts(hw: float, hh: float, n: int = 6) -> list[tuple[float, float]]:
    if hw <= 0 or hh <= 0:
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    if abs(hw - hh) < 1e-9:
        m = 16
        return [(hw * math.cos(2.0 * math.pi * k / m), hh * math.sin(2.0 * math.pi * k / m)) for k in range(m)]
    pts: list[tuple[float, float]] = []
    if hw > hh:
        d = hw - hh
        for k in range(n + 1):
            a = -math.pi / 2.0 + math.pi * k / n
            pts.append((d + hh * math.cos(a), hh * math.sin(a)))
        for k in range(n + 1):
            a = math.pi / 2.0 + math.pi * k / n
            pts.append((-d + hh * math.cos(a), hh * math.sin(a)))
    else:
        d = hh - hw
        for k in range(n + 1):
            a = math.pi * k / n
            pts.append((hw * math.cos(a), d + hw * math.sin(a)))
        for k in range(n + 1):
            a = math.pi + math.pi * k / n
            pts.append((hw * math.cos(a), -d + hw * math.sin(a)))
    return pts


def _parse_eng_number(text: str, unit_chars: str) -> float | None:
    """Parse engineering values like '5.23kΩ', '1mΩ', '47pF', '100nF', '22uF', '6.8uH', '4R7'."""
    if not text:
        return None
    s = text.strip().replace("μ", "u").replace("µ", "u").replace("Ω", "R").replace("ohm", "R").replace("OHM", "R")
    # Standard prefix + unit pattern
    pat = rf"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)\s*([pnumkKMGR]?)\s*([{unit_chars}])(?![A-Za-z])"
    m = re.search(pat, s)
    if m:
        val = float(m.group(1))
        pref = m.group(2)
        scale = {
            "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
            "": 1.0, "R": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9,
        }.get(pref, 1.0)
        return val * scale
    # R-notation like 4R7, 1mR, 6R8
    if "R" in unit_chars:
        m2 = re.search(r"(?<![A-Za-z0-9])(\d+)([mRkKM])(\d+)(?![A-Za-z0-9])", s)
        if m2:
            val = float(f"{m2.group(1)}.{m2.group(3)}")
            scale = {"m": 1e-3, "R": 1.0, "k": 1e3, "K": 1e3, "M": 1e6}.get(m2.group(2), 1.0)
            return val * scale
    return None


def _classify_component(
    ref: str, dev_title: str, tags: list[str], attrs: dict[str, Any], pin_map: dict[str, dict[str, str]]
) -> tuple[str, str, str, dict[str, Any]]:
    """Classify component kind, clean value, concise short label, and electrical model."""
    ref_u = ref.upper()
    tags_s = " ".join(tags)
    lcsc_name = str(attrs.get("LCSC Part Name", "") or "")
    raw_val = str(attrs.get("Value", "") or "").strip()
    desc = str(attrs.get("Description", "") or "")
    mpn = str(attrs.get("Manufacturer Part", "") or dev_title or "").strip()
    joined = f"{raw_val} {lcsc_name} {desc} {mpn}"

    elec: dict[str, Any] = {
        "rOhm": None, "cFarad": None, "lHenry": None,
        "diodeType": None, "vf": None, "vbr": None, "polarized": False,
        "anodePin": None, "cathodePin": None,
        "mosG": None, "mosD": None, "mosS": None,
    }

    # Determine kind from tags first, then designator prefix
    kind = "OTHER"
    if "NTC" in tags_s.upper() or "热敏电阻" in tags_s or "NTC" in mpn.upper() or ref_u.startswith("NTC") or ref_u.startswith("RT"):
        kind = "NTC"
    elif "TVS" in tags_s.upper() or "TVS" in lcsc_name.upper() or "SMBJ" in mpn.upper() or ref_u.startswith("TVS"):
        kind = "TVS"
    elif "二极管" in tags_s or ref_u.startswith("D"):
        kind = "D"
    elif "MOS" in tags_s.upper() or "场效应" in tags_s or "N沟道" in lcsc_name or "P沟道" in lcsc_name or ref_u.startswith("Q"):
        kind = "Q"
    elif "电阻" in tags_s or (ref_u.startswith("R") and not ref_u.startswith("REF")):
        kind = "R"
    elif "电容" in tags_s or (ref_u.startswith("C") and not ref_u.startswith("CN")):
        kind = "C"
    elif "电感" in tags_s or "磁珠" in tags_s or ref_u.startswith("L") or ref_u.startswith("FB"):
        kind = "L"
    elif "连接器" in tags_s or "针座" in tags_s or "插头" in tags_s or ref_u.startswith(("J", "P", "CN", "X", "TP")):
        kind = "J"
    elif any(k in tags_s for k in ("单片机", "微控制器", "驱动", "电源", "放大器", "比较器", "稳压", "LDO", "芯片")) or ref_u.startswith("U"):
        kind = "IC"

    # Extract electrical parameters
    if kind == "R":
        r = _parse_eng_number(raw_val, "R") or _parse_eng_number(lcsc_name, "R") or _parse_eng_number(desc, "R")
        elec["rOhm"] = r
        val = raw_val or (f"{r}Ω" if r is not None else mpn)
        tol = str(attrs.get("Tolerance", "") or "")
        short = val
        if tol and tol not in val:
            val = f"{val} {tol}"
    elif kind == "NTC":
        # Parse nominal 25C resistance e.g. 10K from KNTC0402/10KF3950 or attrs
        r = _parse_eng_number(raw_val, "R") or _parse_eng_number(desc, "R")
        if r is None:
            m_ntc = re.search(r"(\d+(?:\.\d+)?)\s*([kKM])", mpn)
            if m_ntc:
                r = float(m_ntc.group(1)) * (1e3 if m_ntc.group(2).lower() == "k" else 1e6)
        elec["rOhm"] = r or 10000.0
        b_match = re.search(r"(3\d{3}|4\d{3})", mpn + " " + desc)
        b_str = f" B{b_match.group(1)}" if b_match else ""
        r_lbl = f"{int(elec['rOhm']/1000)}kΩ" if elec["rOhm"] >= 1000 else f"{elec['rOhm']}Ω"
        val = f"{r_lbl} NTC{b_str}"
        short = f"{r_lbl} NTC"
    elif kind == "C":
        c = _parse_eng_number(raw_val, "F") or _parse_eng_number(lcsc_name, "F") or _parse_eng_number(desc, "F")
        elec["cFarad"] = c
        v_match = re.search(r"(\d+(?:\.\d+)?\s*V)", lcsc_name + " " + desc)
        volt = v_match.group(1).replace(" ", "") if v_match else ""
        val = raw_val or (lcsc_name.split()[0] if lcsc_name else mpn)
        short = val
        if volt and volt not in val:
            val = f"{val} {volt}"
        if any(k in joined for k in ("电解", "钽", "铝电解", "固态")):
            elec["polarized"] = True
    elif kind == "L":
        l_val = _parse_eng_number(raw_val, "H") or _parse_eng_number(lcsc_name, "H") or _parse_eng_number(desc, "H")
        elec["lHenry"] = l_val
        # Estimate typical power inductor DCR (~0.045 Ohm) if not explicit
        dcr = _parse_eng_number(str(attrs.get("DC Resistance (DCR)", "") or ""), "R")
        elec["rOhm"] = dcr if dcr is not None else 0.05
        m_u = re.search(r"(\d+(?:\.\d+)?\s*[pnuµμm]?H)", lcsc_name + " " + raw_val + " " + desc)
        val = m_u.group(1).replace(" ", "") if m_u else (raw_val or mpn)
        cur_m = re.search(r"(\d+(?:\.\d+)?\s*A)", lcsc_name + " " + desc)
        short = val
        if cur_m and cur_m.group(1) not in val:
            val = f"{val} {cur_m.group(1).replace(' ', '')}"
    elif kind in ("D", "TVS"):
        elec["polarized"] = True
        if kind == "TVS":
            elec["diodeType"] = "TVS"
            elec["vf"] = 0.72
            vm = re.search(r"(\d+(?:\.\d+)?)\s*V", lcsc_name + " " + desc)
            elec["vbr"] = float(vm.group(1)) if vm else 26.0
        elif "肖特基" in tags_s or "SCHOTTKY" in joined.upper() or mpn.upper().startswith(("B1", "B5", "SS", "BAT", "RB")):
            elec["diodeType"] = "SCHOTTKY"
            elec["vf"] = 0.28
        else:
            elec["diodeType"] = "SILICON"
            elec["vf"] = 0.62
        # Detect anode/cathode from symbol pin names
        for pnum, pinfo in pin_map.items():
            pn = pinfo.get("name", "").strip().upper()
            if pn in ("-", "K", "C", "CATHODE"):
                elec["cathodePin"] = pnum
            elif pn in ("+", "A", "ANODE"):
                elec["anodePin"] = pnum
        if elec["cathodePin"] is None and elec["anodePin"] is None and "1" in pin_map and "2" in pin_map:
            elec["cathodePin"], elec["anodePin"] = "1", "2"
        m_d = re.search(r"(1N\d+[A-Za-z0-9]*|BAT\d+[A-Za-z0-9]*|B\d+[A-Za-z0-9]*|SS\d+[A-Za-z0-9]*|SMBJ\d+[A-Za-z0-9]*|SMAJ\d+[A-Za-z0-9]*|ES\d+[A-Za-z0-9]*)", mpn)
        val = m_d.group(1) if m_d else (mpn.split("_")[0][:18])
        short = val
    elif kind == "Q":
        elec["polarized"] = True
        elec["diodeType"] = "MOS_BODY"
        elec["vf"] = 0.52
        g_pins, d_pins, s_pins = [], [], []
        for pnum, pinfo in pin_map.items():
            pn = pinfo.get("name", "").strip().upper()
            if pn.startswith("G"):
                g_pins.append(pnum)
            elif pn.startswith("D"):
                d_pins.append(pnum)
            elif pn.startswith("S"):
                s_pins.append(pnum)
        elec["mosG"] = g_pins
        elec["mosD"] = d_pins
        elec["mosS"] = s_pins
        val = mpn.split(",")[0]
        short = val[:12]
    elif kind == "IC":
        elec["polarized"] = True
        val = mpn.split("_")[0]
        short = val[:13]
    elif kind == "J":
        val = mpn if len(mpn) <= 18 else mpn[:18]
        short = ref
    else:
        val = raw_val or mpn
        short = val[:12] if val else ref

    return kind, val, short, elec


def extract_epcb2_text(text: str, source_name: str = "PCB1.epcb2") -> dict[str, Any]:
    """Parse raw .epcb2 text into the unified BoardData dict."""
    fp_hash = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]
    sections = parse_edoc_sections_from_text(text)

    symbols: dict[str, dict[str, Any]] = {}
    devices: dict[str, dict[str, Any]] = {}
    footprints: dict[str, dict[str, Any]] = {}
    pcb_sec: dict[str, Any] | None = None

    for sec in sections:
        dt = sec["docType"]
        uid = sec["uuid"]
        live = replay_live_records(sec["records"])
        if dt == "SYMBOL":
            meta: dict[str, Any] = {}
            pin_by_id: dict[str, dict[str, str]] = {}
            for h, b in live:
                t = h.get("type")
                if t == "META":
                    meta = b
                elif t == "ATTR":
                    pid = b.get("parentId")
                    k = b.get("key")
                    if pid and k in ("Pin Name", "Pin Number", "Pin Type"):
                        pin_by_id.setdefault(pid, {})[k] = str(b.get("value", ""))
            pin_map: dict[str, dict[str, str]] = {}
            for info in pin_by_id.values():
                pnum = info.get("Pin Number", "").strip()
                if pnum:
                    pin_map[pnum] = {
                        "name": info.get("Pin Name", pnum).strip(),
                        "type": info.get("Pin Type", "Undefined").strip(),
                    }
            symbols[uid] = {"meta": meta, "pins": pin_map}
        elif dt == "DEVICE":
            meta = {}
            for h, b in live:
                if h.get("type") == "META":
                    meta = b
            devices[uid] = meta
        elif dt == "FOOTPRINT":
            fp_meta: dict[str, Any] = {}
            fp_pads: list[dict[str, Any]] = []
            body_polys: list[list[tuple[float, float]]] = []
            silk_polys: list[list[tuple[float, float]]] = []
            silk_circles: list[tuple[float, float, float]] = []
            pin1_candidates: list[tuple[float, float, float]] = []  # (x, y, r)
            fp_slots: list[tuple[list[tuple[float, float]], tuple[float, float, float] | None]] = []
            for h, b in live:
                t = h.get("type")
                if t == "META":
                    fp_meta = b
                elif t == "PAD":
                    fp_pads.append(b)
                elif t in ("POLY", "FILL"):
                    lid = int(b.get("layerId", 0) or 0)
                    decoded = decode_path_multi(b.get("path"), circle_steps=16)
                    for pts, circ in decoded:
                        if lid == 48:  # COMPONENT_SHAPE
                            body_polys.append(pts)
                        elif lid == 12 and t == "FILL":  # Multi-layer NPTH mechanical slot / locator hole
                            fp_slots.append((pts, circ))
                        elif lid in (3, 4):  # TOP_SILK / BOT_SILK
                            if circ is not None:
                                silk_circles.append(circ)
                                if circ[2] <= 12.0:  # mil: small dot <= 0.3mm radius -> pin1 dot
                                    pin1_candidates.append(circ)
                            else:
                                silk_polys.append(pts)
                        elif lid in (13, 49) and circ is not None and circ[2] <= 12.0:
                            # Document / assembly pin-1 dot circle
                            pin1_candidates.append(circ)
            footprints[uid] = {
                "meta": fp_meta,
                "pads": fp_pads,
                "body_polys": body_polys,
                "silk_polys": silk_polys,
                "silk_circles": silk_circles,
                "pin1_candidates": pin1_candidates,
                "slots": fp_slots,
            }
        elif dt == "PCB":
            if pcb_sec is None or len(sec["records"]) > len(pcb_sec["records"]):
                pcb_sec = sec

    if pcb_sec is None:
        raise ValueError("未在 .epcb2 文件中找到 PCB 文档段")

    pcb_live = replay_live_records(pcb_sec["records"])

    comps_raw: dict[str, dict[str, Any]] = {}
    comp_attrs: dict[str, dict[str, str]] = {}
    pad_nets: dict[tuple[str, str], str] = {}
    outline_pts: list[list[float]] = []
    lines: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    fills: list[dict[str, Any]] = []
    pour_meta: dict[str, dict[str, Any]] = {}
    poured_raw: dict[str, list[Any]] = {}
    teardrops: list[dict[str, Any]] = []
    regions: list[dict[str, Any]] = []
    free_pads: list[dict[str, Any]] = []
    used_copper_layers: set[int] = set()
    pcb_title = Path(source_name).stem

    for h, b in pcb_live:
        t = h.get("type")
        if t == "META" and b.get("title"):
            pcb_title = str(b.get("title"))
        elif t == "COMPONENT":
            comps_raw[str(h["id"])] = b
        elif t == "ATTR" and b.get("parentId"):
            comp_attrs.setdefault(str(b["parentId"]), {})[str(b.get("key"))] = str(b.get("value", ""))
        elif t == "PAD_NET":
            rid = h.get("id", "")
            if isinstance(rid, str) and rid.startswith("["):
                arr = json.loads(rid)
                if len(arr) >= 3:
                    pad_nets[(str(arr[1]), str(arr[2]))] = str(b.get("padNet", ""))
        elif t == "POLY" and int(b.get("layerId", 0) or 0) == 11:
            decoded = decode_path_multi(b.get("path"), circle_steps=24)
            if decoded:
                outline_pts = [[_r3(x * MIL_TO_MM), _r3(y * MIL_TO_MM)] for x, y in decoded[0][0]]
        elif t == "LINE":
            lid = int(b.get("layerId", 0) or 0)
            if lid in COPPER_LAYER_DEFAULTS:
                used_copper_layers.add(lid)
                lines.append({
                    "idx": len(lines),
                    "net": str(b.get("netName", "") or ""),
                    "layer": lid,
                    "x1": _r4(float(b.get("startX", 0.0)) * MIL_TO_MM),
                    "y1": _r4(float(b.get("startY", 0.0)) * MIL_TO_MM),
                    "x2": _r4(float(b.get("endX", 0.0)) * MIL_TO_MM),
                    "y2": _r4(float(b.get("endY", 0.0)) * MIL_TO_MM),
                    "w": _r4(float(b.get("width", 6.0)) * MIL_TO_MM),
                })
        elif t == "ARC":
            lid = int(b.get("layerId", 0) or 0)
            if lid in COPPER_LAYER_DEFAULTS:
                used_copper_layers.add(lid)
                sx, sy = float(b.get("startX", 0.0)), float(b.get("startY", 0.0))
                ex, ey = float(b.get("endX", 0.0)), float(b.get("endY", 0.0))
                ang_a = float(b.get("angle", 0.0) or 0.0)
                w_mm = _r4(float(b.get("width", 6.0)) * MIL_TO_MM)
                net_a = str(b.get("netName", "") or "")
                pts_a = [(sx, sy)] + arc_points((sx, sy), (ex, ey), ang_a, steps=14)
                for p0, p1 in zip(pts_a, pts_a[1:]):
                    lines.append({
                        "idx": len(lines),
                        "net": net_a,
                        "layer": lid,
                        "x1": _r4(p0[0] * MIL_TO_MM),
                        "y1": _r4(p0[1] * MIL_TO_MM),
                        "x2": _r4(p1[0] * MIL_TO_MM),
                        "y2": _r4(p1[1] * MIL_TO_MM),
                        "w": w_mm,
                    })
        elif t == "VIA":
            vias.append({
                "idx": len(vias),
                "net": str(b.get("netName", "") or ""),
                "x": _r4(float(b.get("centerX", 0.0)) * MIL_TO_MM),
                "y": _r4(float(b.get("centerY", 0.0)) * MIL_TO_MM),
                "d": _r4(float(b.get("viaDiameter", 18.0)) * MIL_TO_MM),
                "hole": _r4(float(b.get("holeDiameter", 10.0)) * MIL_TO_MM),
            })
        elif t == "FILL":
            lid = int(b.get("layerId", 0) or 0)
            if lid in COPPER_LAYER_DEFAULTS or lid in (5, 6):  # Copper fills + solder mask windows
                if lid in COPPER_LAYER_DEFAULTS:
                    used_copper_layers.add(lid)
                for pts, _ in decode_path_multi(b.get("path"), circle_steps=20):
                    fills.append({
                        "idx": len(fills),
                        "net": str(b.get("netName", "") or ""),
                        "layer": lid,
                        "isMask": lid in (5, 6),
                        "poly": [[_r3(x * MIL_TO_MM), _r3(y * MIL_TO_MM)] for x, y in pts],
                    })
        elif t == "POUR":
            pid = str(h.get("id", ""))
            lid = int(b.get("layerId", 0) or 0)
            if lid in COPPER_LAYER_DEFAULTS:
                used_copper_layers.add(lid)
            pour_meta[pid] = {
                "net": str(b.get("netName", "") or ""),
                "layer": lid,
                "name": str(b.get("name", "") or f"POUR_{pid[:6]}"),
                "order": int(b.get("order", 0) or 0),
                "outline": [
                    [[_r3(x * MIL_TO_MM), _r3(y * MIL_TO_MM)] for x, y in pts]
                    for pts, _ in decode_path_multi(b.get("path"), circle_steps=16)
                ],
            }
        elif t == "POURED":
            rid = h.get("id", "")
            pid = ""
            if isinstance(rid, str) and rid.startswith("["):
                arr = json.loads(rid)
                if len(arr) >= 2:
                    pid = str(arr[1])
            if pid and isinstance(b.get("pourFill"), list):
                poured_raw[pid] = b["pourFill"]
        elif t == "TEARDROP":
            lid = int(b.get("layerId", 0) or 0)
            if lid in COPPER_LAYER_DEFAULTS:
                for pts, _ in decode_path_multi(b.get("path"), circle_steps=12):
                    teardrops.append({
                        "net": str(b.get("netName", "") or ""),
                        "layer": lid,
                        "poly": [[_r3(x * MIL_TO_MM), _r3(y * MIL_TO_MM)] for x, y in pts],
                    })
        elif t == "REGION":
            lid = int(b.get("layerId", 0) or 0)
            for pts, _ in decode_path_multi(b.get("path"), circle_steps=20):
                regions.append({
                    "layer": lid,
                    "prohibit": b.get("prohibitType") or [],
                    "poly": [[_r3(x * MIL_TO_MM), _r3(y * MIL_TO_MM)] for x, y in pts],
                })
        elif t == "PAD":
            free_pads.append(b)

    # Assemble pours as compound polygon groups [[outer, hole1, hole2, ...], ...] for evenodd hole rendering,
    # plus thermal-relief spoke segments (fill=False strokes) so copper connectivity graphs stay 100% exact!
    pours: list[dict[str, Any]] = []
    for pid, pm in sorted(pour_meta.items(), key=lambda kv: (kv[1]["layer"], kv[1]["order"])):
        groups: list[list[list[list[float]]]] = []
        spokes: list[dict[str, Any]] = []
        is_poured = pid in poured_raw and bool(poured_raw[pid])
        if is_poured:
            for item in poured_raw[pid]:
                if item.get("fill") is False:
                    w_mm = _r3(max(0.10, float(item.get("strokeWidth") or 1.0) * POURED_TO_MM))
                    for pts, _ in decode_path_multi(item.get("path"), circle_steps=8):
                        if len(pts) < 2:
                            continue
                        for i in range(len(pts) - 1):
                            x1, y1 = pts[i][0] * POURED_TO_MM, pts[i][1] * POURED_TO_MM
                            x2, y2 = pts[i + 1][0] * POURED_TO_MM, pts[i + 1][1] * POURED_TO_MM
                            if math.hypot(x2 - x1, y2 - y1) >= 0.01:
                                spokes.append({
                                    "x1": _r3(x1), "y1": _r3(y1),
                                    "x2": _r3(x2), "y2": _r3(y2),
                                    "w": w_mm,
                                })
                    continue
                rings: list[list[list[float]]] = []
                for pts, _ in decode_path_multi(item.get("path"), circle_steps=12):
                    pts_mm = [(x * POURED_TO_MM, y * POURED_TO_MM) for x, y in pts]
                    simp = [[round(x, 2), round(y, 2)] for x, y in [(p[0], p[1]) for p in simplify_ring(pts_mm, eps=0.035)]]
                    if len(simp) >= 3:
                        rings.append(simp)
                if rings:
                    groups.append(rings)
        elif pm["outline"]:
            groups.append(pm["outline"])
        pours.append({
            "idx": len(pours),
            "net": pm["net"],
            "layer": pm["layer"],
            "name": pm["name"],
            "poured": is_poured,
            "groups": groups,
            "spokes": spokes,
        })

    # Assemble components + pads + footprint mechanical slots with exact world transforms
    components: list[dict[str, Any]] = []
    pads: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []

    def xform_local_pt(lx: float, ly: float, cx: float, cy: float, ang: float, is_bot: bool) -> tuple[float, float]:
        if is_bot:
            # EasyEDA Pro bottom side == Rot(+ang)(MirrorY(local)) == _rot_pt(lx, -ly, +ang).
            # Mathematically identical to _rot_pt(-lx, ly, -ang) at 90/270 deg AND exact at 0/180 deg!
            rx, ry = _rot_pt(lx, -ly, ang)
        else:
            rx, ry = _rot_pt(lx, ly, ang)
        return (cx + rx) * MIL_TO_MM, (cy + ry) * MIL_TO_MM

    for cid, cb in comps_raw.items():
        ca = comp_attrs.get(cid, {})
        ref = ca.get("Designator", cid[:8]).strip()
        dev_uuid = ca.get("Device", "")
        if not dev_uuid and isinstance(cb.get("attrs"), dict) and cb["attrs"].get("DeviceName"):
            try:
                dev_uuid = json.loads(cb["attrs"]["DeviceName"]).get("uuid", "")
            except Exception:
                pass
        dev_meta = devices.get(dev_uuid, {})
        dev_attrs = dev_meta.get("attributes", {}) if isinstance(dev_meta, dict) else {}
        dev_tags = dev_meta.get("tags", []) if isinstance(dev_meta, dict) else []
        dev_title = str(dev_meta.get("title", "") if isinstance(dev_meta, dict) else "")

        fp_uuid = ca.get("Footprint", "") or str(dev_attrs.get("Footprint", ""))
        fp = footprints.get(fp_uuid, {"meta": {}, "pads": [], "body_polys": [], "silk_polys": [], "silk_circles": [], "pin1_candidates": [], "slots": []})
        sym_uuid = str(dev_attrs.get("Symbol", ""))
        sym = symbols.get(sym_uuid, {"meta": {}, "pins": {}})
        pin_map = sym.get("pins", {})

        cx = float(cb.get("x", 0.0))
        cy = float(cb.get("y", 0.0))
        ang = float(cb.get("angle", 0.0) or 0.0)
        comp_layer = int(cb.get("layerId", 1) or 1)
        is_bot = comp_layer == 2
        if comp_layer in COPPER_LAYER_DEFAULTS:
            used_copper_layers.add(comp_layer)

        kind, val, short_lbl, elec = _classify_component(ref, dev_title, dev_tags, dev_attrs, pin_map)

        # Transform body & silkscreen polygons
        body_polys_mm = [
            [[_r3(x), _r3(y)] for x, y in (xform_local_pt(px, py, cx, cy, ang, is_bot) for px, py in poly)]
            for poly in fp["body_polys"]
        ]
        silk_polys_mm = [
            [[_r3(x), _r3(y)] for x, y in (xform_local_pt(px, py, cx, cy, ang, is_bot) for px, py in poly)]
            for poly in fp["silk_polys"]
        ]
        silk_circles_mm = []
        for scx, scy, sr in fp["silk_circles"]:
            wx, wy = xform_local_pt(scx, scy, cx, cy, ang, is_bot)
            silk_circles_mm.append([_r3(wx), _r3(wy), _r3(sr * MIL_TO_MM)])

        # Build pads for this component
        comp_pad_ids: list[int] = []
        all_xs: list[float] = []
        all_ys: list[float] = []
        pad1_xy: tuple[float, float] | None = None

        for pb in fp["pads"]:
            pnum = str(pb.get("num", ""))
            net = pad_nets.get((cid, pnum), "") or str(pb.get("netName", "") or "")
            pinfo = pin_map.get(pnum, {})
            pname = pinfo.get("name", pnum)
            ptype = pinfo.get("type", "Undefined")

            plx = float(pb.get("centerX", 0.0))
            ply = float(pb.get("centerY", 0.0))
            wx, wy = xform_local_pt(plx, ply, cx, cy, ang, is_bot)

            raw_pl = int(pb.get("layerId", 1) or 1)
            if raw_pl == 12:
                pad_layer = 12
            elif is_bot:
                pad_layer = 2 if raw_pl == 1 else 1
            else:
                pad_layer = raw_pl

            dp = pb.get("defaultPad") or {}
            dp_type = str(dp.get("padType", "RECT")).upper()
            pang = float(pb.get("padAngle", 0.0) or 0.0)

            if dp_type == "POLYGON":
                dec_p = decode_path_multi(dp.get("path"), circle_steps=16)
                local_pts = dec_p[0][0] if dec_p else []
                pad_poly_mm = []
                for px, py in local_pts:
                    lx, ly = px, py
                    if pang:
                        rx, ry = _rot_pt(lx - plx, ly - ply, pang)
                        lx, ly = plx + rx, ply + ry
                    gx, gy = xform_local_pt(lx, ly, cx, cy, ang, is_bot)
                    pad_poly_mm.append([_r4(gx), _r4(gy)])
                if pad_poly_mm:
                    xs_p = [pt[0] for pt in pad_poly_mm]
                    ys_p = [pt[1] for pt in pad_poly_mm]
                    pw_mm = max(xs_p) - min(xs_p)
                    ph_mm = max(ys_p) - min(ys_p)
                else:
                    pw_mm = ph_mm = 0.5
            else:
                w_mil = float(dp.get("width", 0.0) or 0.0)
                h_mil = float(dp.get("height", 0.0) or 0.0)
                hw, hh = w_mil * 0.5, h_mil * 0.5
                if dp_type in ("OVAL", "ELLIPSE", "ROUND", "CIRCLE"):
                    local_pts = _obround_pts(hw, hh, n=6)
                else:
                    local_pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
                pad_poly_mm = []
                for px, py in local_pts:
                    rx, ry = _rot_pt(px, py, pang) if pang else (px, py)
                    gx, gy = xform_local_pt(plx + rx, ply + ry, cx, cy, ang, is_bot)
                    pad_poly_mm.append([_r4(gx), _r4(gy)])
                pw_mm = w_mil * MIL_TO_MM
                ph_mm = h_mil * MIL_TO_MM

            hole_obj = pb.get("hole") or {}
            if isinstance(hole_obj, dict):
                hw_h = float(hole_obj.get("width", 0.0) or 0.0) * MIL_TO_MM
                hh_h = float(hole_obj.get("height", 0.0) or 0.0) * MIL_TO_MM
                hole_mm = max(hw_h, hh_h)
            else:
                hole_mm = 0.0
            plated = bool(pb.get("plated", True))

            pidx = len(pads)
            pads.append({
                "idx": pidx,
                "compId": cid,
                "ref": ref,
                "num": pnum,
                "pinName": pname,
                "pinType": ptype,
                "net": net,
                "layer": pad_layer,
                "x": _r4(wx),
                "y": _r4(wy),
                "w": _r3(pw_mm),
                "h": _r3(ph_mm),
                "hole": _r3(hole_mm),
                "plated": plated,
                "poly": pad_poly_mm,
            })
            comp_pad_ids.append(pidx)
            if pnum == "1":
                pad1_xy = (wx, wy)
            for pt in pad_poly_mm:
                all_xs.append(pt[0])
                all_ys.append(pt[1])

        for poly in body_polys_mm + silk_polys_mm:
            for pt in poly:
                all_xs.append(pt[0])
                all_ys.append(pt[1])

        if all_xs and all_ys:
            comp_bbox = [_r3(min(all_xs)), _r3(min(all_ys)), _r3(max(all_xs)), _r3(max(all_ys))]
        else:
            wx0, wy0 = cx * MIL_TO_MM, cy * MIL_TO_MM
            comp_bbox = [_r3(wx0 - 0.5), _r3(wy0 - 0.5), _r3(wx0 + 0.5), _r3(wy0 + 0.5)]

        # Pin-1 visual marker: pick footprint dot closest to pad 1 if present, else pad 1 itself for polarized parts
        pin1_marker: list[float] | None = None
        if fp["pin1_candidates"]:
            best_c = fp["pin1_candidates"][0]
            if pad1_xy is not None:
                best_c = min(
                    fp["pin1_candidates"],
                    key=lambda c: math.hypot(
                        xform_local_pt(c[0], c[1], cx, cy, ang, is_bot)[0] - pad1_xy[0],
                        xform_local_pt(c[0], c[1], cx, cy, ang, is_bot)[1] - pad1_xy[1],
                    ),
                )
            mx, my = xform_local_pt(best_c[0], best_c[1], cx, cy, ang, is_bot)
            pin1_marker = [_r3(mx), _r3(my)]
        elif elec["polarized"] and pad1_xy is not None:
            pin1_marker = [_r3(pad1_xy[0]), _r3(pad1_xy[1])]

        # Extract concise key specs dict for inspector panel
        spec_keys = (
            "Tolerance", "Power(Watts)", "Voltage-Supply(Max)", "Temperature Coefficient",
            "Operating Temperature", "Gain", "Bandwidth", "Vcm - Common Mode Voltage",
            "Single Supply", "Differential Voltage", "Common Mode Rejection Ratio (CMRR)",
            "Type", "Features",
        )
        specs = {k: str(dev_attrs[k]) for k in spec_keys if dev_attrs.get(k) not in (None, "", "-")}

        fp_name = str(dev_attrs.get("Supplier Footprint", "") or fp["meta"].get("title", "") or "")
        if len(fp_name) > 28:
            fp_tags = fp["meta"].get("tags") or []
            if fp_tags:
                fp_name = str(fp_tags[0])

        comp_slots: list[dict[str, Any]] = []
        for s_pts, s_circ in fp.get("slots", []):
            poly_mm = [[_r4(x), _r4(y)] for x, y in (xform_local_pt(px, py, cx, cy, ang, is_bot) for px, py in s_pts)]
            if s_circ is not None:
                sx, sy = xform_local_pt(s_circ[0], s_circ[1], cx, cy, ang, is_bot)
                sr = s_circ[2] * MIL_TO_MM
                sw = sh = 2.0 * sr
            elif poly_mm:
                xs_s = [pt[0] for pt in poly_mm]
                ys_s = [pt[1] for pt in poly_mm]
                sx, sy = 0.5 * (min(xs_s) + max(xs_s)), 0.5 * (min(ys_s) + max(ys_s))
                sw, sh = max(xs_s) - min(xs_s), max(ys_s) - min(ys_s)
                sr = 0.5 * max(sw, sh)
            else:
                continue
            s_rec = {
                "ref": ref,
                "layer": 12,
                "x": _r4(sx),
                "y": _r4(sy),
                "w": _r3(sw),
                "h": _r3(sh),
                "r": _r3(sr),
                "poly": poly_mm,
            }
            comp_slots.append(s_rec)
            slots.append(s_rec)

        components.append({
            "id": cid,
            "ref": ref,
            "layer": comp_layer,
            "x": _r3(cx * MIL_TO_MM),
            "y": _r3(cy * MIL_TO_MM),
            "angle": round(ang, 2),
            "kind": kind,
            "value": val,
            "shortLabel": short_lbl,
            "mpn": str(dev_attrs.get("Manufacturer Part", "") or dev_title),
            "fp": fp_name,
            "fpFull": str(fp["meta"].get("title", "") or fp_name),
            "lcsc": str(dev_attrs.get("Supplier Part", "") or ""),
            "partClass": str(dev_attrs.get("JLCPCB Part Class", "") or ""),
            "manufacturer": str(dev_attrs.get("Manufacturer", "") or ""),
            "desc": str(dev_attrs.get("LCSC Part Name", "") or dev_attrs.get("Description", "") or ""),
            "datasheet": str(dev_attrs.get("Datasheet", "") or ""),
            "specs": specs,
            "elec": elec,
            "bbox": comp_bbox,
            "bodyPolys": body_polys_mm,
            "silkPolys": silk_polys_mm,
            "silkCircles": silk_circles_mm,
            "pin1Marker": pin1_marker,
            "padIds": comp_pad_ids,
            "slots": comp_slots,
        })

    # Add free board-level pads (e.g., M3 mounting holes)
    for pb in free_pads:
        wx = float(pb.get("centerX", 0.0)) * MIL_TO_MM
        wy = float(pb.get("centerY", 0.0)) * MIL_TO_MM
        dp = pb.get("defaultPad") or {}
        w_mm = float(dp.get("width", 0.0) or 0.0) * MIL_TO_MM
        h_mm = float(dp.get("height", 0.0) or 0.0) * MIL_TO_MM
        hole_obj = pb.get("hole") or {}
        hole_mm = float(hole_obj.get("width", 0.0) or 0.0) * MIL_TO_MM if isinstance(hole_obj, dict) else 0.0
        local_pts = _obround_pts(w_mm * 0.5, h_mm * 0.5, n=8)
        poly = [[_r4(wx + x), _r4(wy + y)] for x, y in local_pts]
        pads.append({
            "idx": len(pads),
            "compId": None,
            "ref": "BOARD",
            "num": str(pb.get("num", "MH")),
            "pinName": str(pb.get("num", "MH")),
            "pinType": "MECH",
            "net": str(pb.get("netName", "") or ""),
            "layer": int(pb.get("layerId", 12) or 12),
            "x": _r4(wx),
            "y": _r4(wy),
            "w": _r3(w_mm),
            "h": _r3(h_mm),
            "hole": _r3(hole_mm),
            "plated": bool(pb.get("plated", False)),
            "poly": poly,
        })

    # Sort components naturally by designator
    def nat_key(s: str) -> list[Any]:
        return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]

    components.sort(key=lambda c: nat_key(c["ref"]))

    # Build net index
    nets: dict[str, dict[str, list[int]]] = {}

    def ensure_net(n: str) -> dict[str, list[int]]:
        if n not in nets:
            nets[n] = {"padIds": [], "lineIds": [], "viaIds": [], "fillIds": [], "pourIds": []}
        return nets[n]

    for p in pads:
        if p["net"]:
            ensure_net(p["net"])["padIds"].append(p["idx"])
    for ln in lines:
        if ln["net"]:
            ensure_net(ln["net"])["lineIds"].append(ln["idx"])
    for v in vias:
        if v["net"]:
            ensure_net(v["net"])["viaIds"].append(v["idx"])
    for fl in fills:
        if fl["net"] and not fl["isMask"]:
            ensure_net(fl["net"])["fillIds"].append(fl["idx"])
    for pr in pours:
        if pr["net"]:
            ensure_net(pr["net"])["pourIds"].append(pr["idx"])

    # Determine board bounding box
    if outline_pts:
        oxs = [p[0] for p in outline_pts]
        oys = [p[1] for p in outline_pts]
        bbox = [_r3(min(oxs)), _r3(min(oys)), _r3(max(oxs)), _r3(max(oys))]
    else:
        xs = [p["x"] for p in pads] + [ln["x1"] for ln in lines]
        ys = [p["y"] for p in pads] + [ln["y1"] for ln in lines]
        bbox = [_r3(min(xs) - 2), _r3(min(ys) - 2), _r3(max(xs) + 2), _r3(max(ys) + 2)] if xs else [0, 0, 100, 100]

    # Build active layer stackup list with friendly names (L1..LN)
    ordered_lids = sorted(used_copper_layers, key=lambda lid: COPPER_LAYER_DEFAULTS[lid]["order"])
    if not ordered_lids:
        ordered_lids = [1, 2]
    # Infer pour net labels for inner planes
    pour_names_by_layer: dict[int, list[str]] = {}
    for pr in pours:
        pour_names_by_layer.setdefault(pr["layer"], []).append(pr["net"] or pr["name"])

    layers_meta: list[dict[str, Any]] = []
    n_layers = len(ordered_lids)
    for idx_l, lid in enumerate(ordered_lids, 1):
        base = COPPER_LAYER_DEFAULTS[lid]
        code = f"L{idx_l}"
        p_nets = sorted(set(pour_names_by_layer.get(lid, [])))
        if lid == 1:
            lname = "Top"
        elif lid == 2:
            lname = "Bottom"
        elif p_nets:
            lname = "/".join(p_nets[:2])
        else:
            lname = f"Inner{idx_l - 1}"
        oz = 2.0 if lid in (1, 2) and n_layers >= 4 else 1.0
        layers_meta.append({
            "id": lid,
            "code": code,
            "name": lname,
            "oz": oz,
            "color": base["color"],
        })

    return {
        "meta": {
            "title": pcb_title,
            "sourceFile": source_name,
            "fingerprint": fp_hash,
            "unit": "mm",
            "bbox": bbox,
            "widthMm": _r3(bbox[2] - bbox[0]),
            "heightMm": _r3(bbox[3] - bbox[1]),
            "layers": layers_meta,
            "stats": {
                "components": len(components),
                "pads": len(pads),
                "nets": len(nets),
                "lines": len(lines),
                "vias": len(vias),
                "fills": sum(1 for fl in fills if not fl["isMask"]),
                "maskWins": sum(1 for fl in fills if fl["isMask"]),
                "pours": len(pours),
                "teardrops": len(teardrops),
            },
        },
        "outline": outline_pts,
        "components": components,
        "pads": pads,
        "lines": lines,
        "vias": vias,
        "fills": fills,
        "pours": pours,
        "teardrops": teardrops,
        "regions": regions,
        "slots": slots,
        "nets": nets,
    }


def resolve_pcb_path(path: str | Path) -> tuple[Path, str | None]:
    """Resolve a `.epcb2`, `.epro2`, `.eprj3` file, or project folder to a PCB file.

    Returns `(resolved_file, optional_project_title)`.
    """
    p = Path(path).resolve()
    if p.is_dir():
        eprjs = sorted(p.glob("*.eprj3"))
        title = eprjs[0].stem if eprjs else p.name
        pcb_dir = p / "pcb"
        candidates = sorted(pcb_dir.glob("*.epcb2")) if pcb_dir.is_dir() else sorted(p.rglob("*.epcb2"))
        if not candidates:
            raise FileNotFoundError(f"No .epcb2 PCB file found inside project directory: {p}")
        return candidates[0], title

    if not p.is_file():
        raise FileNotFoundError(f"Input path does not exist: {p}")

    if p.suffix.lower() == ".eprj3":
        proj_dir = p.parent
        pcb_dir = proj_dir / "pcb"
        candidates = sorted(pcb_dir.glob("*.epcb2")) if pcb_dir.is_dir() else sorted(proj_dir.rglob("*.epcb2"))
        if not candidates:
            raise FileNotFoundError(f"No .epcb2 PCB file found for project: {p}")
        return candidates[0], p.stem

    return p, None


def extract_from_path(path: str | Path) -> dict[str, Any]:
    """Load an EasyEDA Pro board from `.epcb2`, `.epro2` ZIP, `.eprj3` file, or project folder."""
    p, override_title = resolve_pcb_path(path)
    if p.suffix.lower() == ".epro2" or zipfile.is_zipfile(p):
        with zipfile.ZipFile(p, "r") as zf:
            names = zf.namelist()
            epcbs = [n for n in names if n.lower().endswith((".epcb2", ".epru", ".epcb"))]
            if not epcbs:
                raise ValueError(f"No .epcb2 / .epru PCB document found inside archive: {p}")
            epcbs.sort(key=lambda n: (0 if n.lower().endswith(".epcb2") else 1, n))
            text = zf.read(epcbs[0]).decode("utf-8", errors="replace")
            data = extract_epcb2_text(text, source_name=p.name)
            data["meta"]["title"] = override_title or p.stem
            return data

    text = p.read_text(encoding="utf-8", errors="replace")
    data = extract_epcb2_text(text, source_name=p.name)
    if override_title:
        data["meta"]["title"] = override_title
    elif p.stem.upper() in ("PCB1", "PCB") and p.parent.name.lower() == "pcb":
        data["meta"]["title"] = p.parent.parent.name
    return data
