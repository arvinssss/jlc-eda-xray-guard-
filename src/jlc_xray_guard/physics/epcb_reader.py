"""Direct stdlib-only parser for EasyEDA Pro .eprj3 / .epcb2 / .esch2 projects.

Replays the .epcb2 / .esch2 record stream by (type, id) so tombstoned/deleted
records (empty body `{}`) are never resurrected, and extracts exact board outline,
live components, pad bboxes, net assignments, routed tracks/vias, and BOM values.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

MIL_TO_MM = 0.0254


def _rot_pt(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    return x * c - y * s, x * s + y * c


def _parse_edoc_sections(path: Path) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            raw = raw.strip()
            if not raw or "||" not in raw:
                continue
            head_s, body_s = raw.split("||", 1)
            body_s = body_s.rstrip("|")
            try:
                head = json.loads(head_s)
                body = json.loads(body_s) if body_s else {}
            except json.JSONDecodeError:
                continue
            if head.get("type") == "DOCHEAD":
                cur = {"docType": body.get("docType"), "uuid": body.get("uuid"), "records": []}
                sections.append(cur)
            if cur is not None:
                cur["records"].append((head, body))
    return sections


def _replay_live_records(records: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Replay journaled EasyEDA Pro records: empty body `{}` deletes prior `(type, id)`."""
    live: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    anon: list[tuple[dict[str, Any], dict[str, Any]]] = []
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


def resolve_project_files(project_path: str | Path) -> tuple[Path, Path | None, Path | None]:
    p = Path(project_path).resolve()
    if p.is_file():
        proj_dir = p.parent.parent if p.parent.name.lower() == "pcb" else p.parent
        is_epcb = p.suffix.lower() == ".epcb2" or ".epcb2." in p.name.lower()
        pcb_files = [p] if is_epcb else sorted((proj_dir / "pcb").glob("*.epcb2"))
        sch_files = sorted((proj_dir / "sch").rglob("*.esch2")) if (proj_dir / "sch").is_dir() else []
        return proj_dir, (pcb_files[0] if pcb_files else None), (sch_files[0] if sch_files else None)
    proj_dir = p
    pcb_dir = proj_dir / "pcb" if (proj_dir / "pcb").is_dir() else proj_dir
    pcb_files = sorted(pcb_dir.glob("*.epcb2"))
    sch_dir = proj_dir / "sch" if (proj_dir / "sch").is_dir() else proj_dir
    sch_files = sorted(sch_dir.rglob("*.esch2"))
    return proj_dir, (pcb_files[0] if pcb_files else None), (sch_files[0] if sch_files else None)


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


#: 器件外形层（COMPONENT_SHAPE，精确本体）与顶层丝印（TOP_SILK，无外形层时退回）
BODY_SHAPE_LAYER = 48
BODY_SILK_LAYER = 3


def arc_points(p0: tuple[float, float], p1: tuple[float, float], angle_deg: float,
               steps: int = 24) -> list[tuple[float, float]]:
    """把 EasyEDA 的 ``ARC angle endX endY`` 采样成折线点（含终点，不含起点）。"""
    ax, ay = p0
    bx, by = p1
    dx, dy = bx - ax, by - ay
    d = math.hypot(dx, dy)
    if d < 1e-9:
        return [p1]
    th = math.radians(abs(angle_deg))
    sign = 1.0 if angle_deg > 0 else -1.0
    if abs(abs(angle_deg) - 180.0) < 1e-6:
        cx, cy, r = (ax + bx) / 2, (ay + by) / 2, d / 2
        a0 = math.atan2(ay - cy, ax - cx)
        sweep = math.pi
    else:
        r = d / (2 * math.sin(th / 2))
        mx, my = (ax + bx) / 2, (ay + by) / 2
        nx, ny = -dy / d, dx / d
        h = math.sqrt(max(0.0, r * r - (d / 2) ** 2))
        center = None
        for s in (1.0, -1.0):
            cx, cy = mx + s * h * nx, my + s * h * ny
            a0 = math.atan2(ay - cy, ax - cx)
            a1 = math.atan2(by - cy, bx - cx)
            delta = a1 - a0
            if sign > 0:
                while delta < 0:
                    delta += 2 * math.pi
            else:
                while delta > 0:
                    delta -= 2 * math.pi
            if abs(abs(delta) - th) < 1e-3:
                center = (cx, cy, a0)
                break
        if center is None:
            return [p1]
        cx, cy, a0 = center
        sweep = th
    return [(cx + r * math.cos(a0 + sign * sweep * t / steps),
             cy + r * math.sin(a0 + sign * sweep * t / steps)) for t in range(1, steps + 1)]


def path_points(path: list[Any] | None) -> list[tuple[float, float]]:
    """解析 POLY/FILL 的 ``path``：支持 ``x y "L" x y "ARC" angle x y`` 与 ``["CIRCLE", x, y, r]``。"""
    if not path:
        return []
    items = path
    if len(items) == 1 and isinstance(items[0], list):
        items = items[0]
    if items and items[0] == "CIRCLE":
        _, x, y, r = items
        return [(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)]
    pts: list[tuple[float, float]] = []
    cur: tuple[float, float] | None = None
    i = 0
    while i < len(items):
        it = items[i]
        if isinstance(it, str):
            if it == "L" and i + 2 < len(items):
                cur = (float(items[i + 1]), float(items[i + 2]))
                pts.append(cur)
                i += 3
            elif it == "ARC" and i + 3 < len(items) and cur is not None:
                end = (float(items[i + 2]), float(items[i + 3]))
                pts.extend(arc_points(cur, end, float(items[i + 1])))
                cur = end
                i += 4
            else:
                i += 1
        elif isinstance(it, (int, float)) and i + 1 < len(items) and isinstance(items[i + 1], (int, float)):
            cur = (float(it), float(items[i + 1]))
            pts.append(cur)
            i += 2
        else:
            i += 1
    return pts


def _pts_bbox(pts: list[tuple[float, float]], half: float = 0.0) -> list[float] | None:
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return [min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half]


def _obround_pts(hw: float, hh: float, n: int = 8) -> list[tuple[float, float]]:
    """椭圆/长圆焊盘轮廓：长短轴不等时按长圆（obround）取点，等轴时按圆。

    长圆 ⊇ 同尺寸椭圆，取长圆是保守方向（宁可多报，不漏报）；
    相比外接矩形，四个角不再凭空多出铜，0.35x1.45 的长圆角上差 ~0.07mm。
    """
    if hw <= 0 or hh <= 0:
        return [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    if abs(hw - hh) < 1e-9:
        return [(hw * math.cos(2 * math.pi * k / (4 * n)),
                 hh * math.sin(2 * math.pi * k / (4 * n))) for k in range(4 * n)]
    pts: list[tuple[float, float]] = []
    if hw > hh:
        d = hw - hh
        for k in range(n + 1):
            a = -math.pi / 2 + math.pi * k / n
            pts.append((d + hh * math.cos(a), hh * math.sin(a)))
        for k in range(n + 1):
            a = math.pi / 2 + math.pi * k / n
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


def _pad_poly_mm(pb: dict[str, Any], cx: float, cy: float, ang: float, mirror_x: bool = False) -> list[list[float]] | None:
    """焊盘真实多边形（doc 坐标 mm，y 向下）。

    POLYGON 直接用 path；OVAL/ELLIPSE/ROUND 按长圆/圆采样；其余按矩形四角。
    POLYGON 的 path 是封装坐标系绝对坐标，不能再叠加 centerX/centerY；
    矩形/长圆焊盘的轮廓相对焊盘中心，需要平移。
    """
    dp = pb.get("defaultPad") or {}
    ptype = str(dp.get("padType", "RECT")).upper()
    if ptype == "POLYGON":
        local = path_points(dp.get("path"))
        off = (0.0, 0.0)
    else:
        w = float(dp.get("width", 0.0) or 0.0) * 0.5
        h = float(dp.get("height", 0.0) or 0.0) * 0.5
        if ptype in ("OVAL", "ELLIPSE", "ROUND", "CIRCLE"):
            local = _obround_pts(w, h)
        else:
            local = [(-w, -h), (w, -h), (w, h), (-w, h)]
        off = (float(pb.get("centerX", 0.0)), float(pb.get("centerY", 0.0)))
    if not local:
        return None
    pang = float(pb.get("padAngle", 0.0) or 0.0)
    pts = []
    for px, py in local:
        lx, ly = px + off[0], py + off[1]
        if pang:
            lx, ly = _rot_pt(lx - off[0], ly - off[1], pang)
            lx, ly = lx + off[0], ly + off[1]
        if mirror_x:
            ax, ay = _rot_pt(-lx, ly, -ang)
        else:
            ax, ay = _rot_pt(lx, ly, ang)
        pts.append([round((cx + ax) * MIL_TO_MM, 4), round((cy + ay) * MIL_TO_MM, 4)])
    return pts


def extract_body_frames(project_path: str | Path) -> dict[str, Any]:
    """从 .epcb2 取每个器件的本体框（优先 layer48 器件外形，退回 layer3 顶层丝印）。

    layer48 是器件轮廓，线宽只是画法、不计入本体；layer3 是油墨，按半线宽外扩。
    实时扩展 API 不暴露封装内部图元（``pcb_PrimitiveLine.getAll()`` 只有顶层直线），
    所以本体框只能从保存后的 .epcb2 读。返回的焊盘中心用于校验文件是否为最新。
    """
    proj_dir, epcb, _ = resolve_project_files(project_path)
    if epcb is None or not epcb.is_file():
        raise FileNotFoundError(f"未在工程目录下找到 .epcb2 文件: {proj_dir}")
    secs = _parse_edoc_sections(epcb)

    fps: dict[str, dict[str, Any]] = {}
    for sec in secs:
        if sec["docType"] != "FOOTPRINT":
            continue
        shape = silk = None
        n_shape = n_silk = 0
        skipped = 0
        title = ""
        pads: list[dict[str, Any]] = []
        for h, b in _replay_live_records(sec["records"]):
            t = h.get("type")
            if t == "META":
                title = str(b.get("title", ""))
            elif t in ("POLY", "FILL") and b.get("layerId") in (BODY_SHAPE_LAYER, BODY_SILK_LAYER):
                # 器件外形层(layer48)是轮廓，线宽只是画法，不加；丝印(layer3)才是油墨宽度，按半线宽算
                half = (float(b.get("width", 0) or 0) * 0.5
                        if b.get("layerId") == BODY_SILK_LAYER else 0.0)
                bb = _pts_bbox(path_points(b.get("path")), half)
                if bb is None:
                    continue
                if b.get("layerId") == BODY_SHAPE_LAYER:
                    shape = _union_bbox(shape, bb)
                    n_shape += 1
                else:
                    silk = _union_bbox(silk, bb)
                    n_silk += 1
            elif t in ("RECT", "CIRCLE", "LINE", "ARC") and b.get("layerId") in (BODY_SHAPE_LAYER, BODY_SILK_LAYER):
                # 本体层上出现非 POLY/FILL 图元：本解析器不认，计数后由调用方告警，
                # 避免「静默当没有本体框」而退回整体 bbox 得出错误结论。
                skipped += 1
            elif t == "PAD":
                pads.append(b)
        fps[sec["uuid"]] = {"title": title, "shape": shape, "silk": silk,
                            "pads": pads, "n_shape": n_shape, "n_silk": n_silk,
                            "skipped": skipped}

    pcb = next((s for s in secs if s["docType"] == "PCB"), None)
    if pcb is None:
        raise ValueError(f"{epcb} 中未找到 PCB 文档段")
    comps_raw: dict[str, Any] = {}
    attrs: dict[str, dict[str, str]] = {}
    pad_nets: dict[tuple[str, str], str] = {}
    outline: list[tuple[float, float]] = []
    free_raw: list[dict[str, Any]] = []
    routed = {"tracks": 0, "vias": 0, "pours": 0, "fills": 0}
    for h, b in _replay_live_records(pcb["records"]):
        t = h.get("type")
        if t == "COMPONENT":
            comps_raw[h["id"]] = b
        elif t == "ATTR" and b.get("parentId"):
            attrs.setdefault(b["parentId"], {})[str(b.get("key"))] = str(b.get("value", ""))
        elif t == "PAD_NET":
            raw_id = h.get("id", "")
            if isinstance(raw_id, str) and raw_id.startswith("["):
                arr = json.loads(raw_id)
                if len(arr) >= 3:
                    pad_nets[(str(arr[1]), str(arr[2]))] = str(b.get("padNet", ""))
        elif t == "POLY" and b.get("layerId") == 11:
            outline.extend(path_points(b.get("path")))
        elif t == "PAD":
            free_raw.append(b)
        elif t == "VIA":
            routed["vias"] += 1
        elif t == "POUR":
            routed["pours"] += 1
        elif t in ("LINE", "ARC") and b.get("layerId") in (1, 2, 12):
            routed["tracks"] += 1
        elif t in ("POLY", "FILL") and b.get("layerId") in (1, 2, 12):
            routed["fills"] += 1

    out_comps = []
    for cid, cb in comps_raw.items():
        a = attrs.get(cid, {})
        fp = fps.get(a.get("Footprint", ""), {"title": "", "shape": None, "silk": None,
                                                  "pads": [], "n_shape": 0, "n_silk": 0})
        cx, cy = float(cb.get("x", 0.0)), float(cb.get("y", 0.0))
        ang = float(cb.get("angle", 0.0) or 0.0)
        comp_layer = int(cb.get("layerId", 1) or 1)
        is_bot = comp_layer == 2

        def place(bb: list[float] | None) -> list[float] | None:
            if bb is None:
                return None
            xs, ys = [], []
            for lx, ly in ((bb[0], bb[1]), (bb[2], bb[1]), (bb[2], bb[3]), (bb[0], bb[3])):
                if is_bot:
                    rx, ry = _rot_pt(-lx, ly, -ang)
                else:
                    rx, ry = _rot_pt(lx, ly, ang)
                xs.append((cx + rx) * MIL_TO_MM)
                ys.append((cy + ry) * MIL_TO_MM)
            return [min(xs), min(ys), max(xs), max(ys)]

        shape = place(fp["shape"])
        silk = place(fp["silk"])
        body, src = (shape, "shape48") if shape else ((silk, "silk3") if silk else (None, "none"))
        pads = []
        for pb in fp["pads"]:
            num = str(pb.get("num", ""))
            plx = float(pb.get("centerX", 0.0))
            ply = float(pb.get("centerY", 0.0))
            if is_bot:
                rx, ry = _rot_pt(-plx, ply, -ang)
            else:
                rx, ry = _rot_pt(plx, ply, ang)
            raw_pl = int(pb.get("layerId", 1) or 1)
            if is_bot and raw_pl == 1:
                pad_layer = 2
            elif is_bot and raw_pl == 2:
                pad_layer = 1
            else:
                pad_layer = raw_pl
            pads.append({
                "number": num,
                "net": pad_nets.get((cid, num), ""),
                "layer": pad_layer,
                "center_mm": [round((cx + rx) * MIL_TO_MM, 4), round((cy + ry) * MIL_TO_MM, 4)],
                "poly_mm": _pad_poly_mm(pb, cx, cy, ang, mirror_x=is_bot),
            })
        out_comps.append({
            "designator": a.get("Designator", "?"),
            "footprint": fp.get("title") or a.get("Footprint", ""),
            "x_mm": round(cx * MIL_TO_MM, 3),
            "y_mm": round(cy * MIL_TO_MM, 3),
            "angle": ang,
            "layer": int(cb.get("layerId", 1) or 1),
            "body_mm": [round(v, 4) for v in body] if body else None,
            "shape_mm": [round(v, 4) for v in shape] if shape else None,
            "silk_mm": [round(v, 4) for v in silk] if silk else None,
            "body_src": src,
            "body_prims": fp["n_shape"] if src == "shape48" else fp["n_silk"],
            "shape_prims": int(fp.get("n_shape") or 0),
            "silk_prims": int(fp.get("n_silk") or 0),
            "body_skipped": int(fp.get("skipped") or 0),
            "pads": pads,
        })
    out_comps.sort(key=lambda c: c["designator"])
    board = _pts_bbox(outline)
    free_pads = []
    for pb in free_raw:
        poly = _pad_poly_mm(pb, 0.0, 0.0, 0.0)
        bb = _pts_bbox([tuple(p) for p in poly]) if poly else None
        dp = pb.get("defaultPad") or {}
        hole = pb.get("hole") or {}
        free_pads.append({
            "number": str(pb.get("num", "")),
            "net": str(pb.get("netName") or ""),
            "layer": int(pb.get("layerId", 1) or 1),
            "pad_type": str(dp.get("padType", "")),
            "size_mm": [round(float(dp.get("width", 0) or 0) * MIL_TO_MM, 3),
                        round(float(dp.get("height", 0) or 0) * MIL_TO_MM, 3)],
            "hole_mm": round(float(hole.get("width", 0) or 0) * MIL_TO_MM, 3) if hole else None,
            "bbox_mm": [round(v, 4) for v in bb] if bb else None,
            "poly_mm": poly,
        })
    return {
        "epcb2": str(epcb),
        "board_mm": [round(v * MIL_TO_MM, 4) for v in board] if board else None,
        "components": out_comps,
        "free_pads": free_pads,
        "routed": routed,
    }


def _union_bbox(a: list[float] | None, b: list[float] | None) -> list[float] | None:
    if a is None:
        return b
    if b is None:
        return a
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]



def _poly_area(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5


def _seg_intersect(a: tuple[float, float], b: tuple[float, float],
                   c: tuple[float, float], d: tuple[float, float]) -> bool:
    def ccw(p, q, r):
        return (r[1] - p[1]) * (q[0] - p[0]) > (q[1] - p[1]) * (r[0] - p[0])
    return (ccw(a, c, d) != ccw(b, c, d)) and (ccw(a, b, c) != ccw(a, b, d))


def _parse_cap_uf(val_str: str) -> float | None:
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(p|n|u|µ|m)?f", (val_str or "").lower())
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or ""
    scale = {"p": 1e-6, "n": 1e-3, "u": 1.0, "µ": 1.0, "m": 1e3, "": 1e6}[unit]
    return num * scale


def _parse_res_ohm(val_str: str) -> float | None:
    s = (val_str or "").lower().replace("ω", "").replace("ohm", "").strip()
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*(m|k|meg)?$", s)
    if not m:
        return None
    num = float(m.group(1))
    u = m.group(2) or ""
    return num * {"": 1.0, "m": 1e-3, "k": 1e3, "meg": 1e6}[u]


def load_board_geometry(project_path: str | Path) -> dict[str, Any]:
    """Parse exact live board outline, components, pads, tracks, vias, BOM & parasitics."""
    proj_dir, epcb, esch = resolve_project_files(project_path)
    if epcb is None or not epcb.is_file():
        raise FileNotFoundError(f"未在工程目录下找到 .epcb2 文件: {proj_dir}")

    pcb_secs = _parse_edoc_sections(epcb)

    # 1. Schematic BOM + symbol pin names (with tombstone replay)
    sch_info: dict[str, dict[str, Any]] = {}
    sym_pins_by_uuid: dict[str, dict[str, str]] = {}
    sym_pins_by_title: dict[str, dict[str, str]] = {}
    if esch is not None and esch.is_file():
        sch_secs = _parse_edoc_sections(esch)
        for sec in sch_secs:
            live_recs = _replay_live_records(sec["records"])
            if sec["docType"] == "SYMBOL":
                title = ""
                pins: dict[str, Any] = {}
                pattrs: dict[str, dict[str, str]] = {}
                for h, b in live_recs:
                    t = h.get("type")
                    if t == "META":
                        title = str(b.get("title", ""))
                    elif t == "PIN":
                        pins[h["id"]] = b
                    elif t == "ATTR" and b.get("parentId"):
                        pattrs.setdefault(b["parentId"], {})[str(b.get("key"))] = str(b.get("value", ""))
                pmap = {}
                for pid in pins:
                    a = pattrs.get(pid, {})
                    num = a.get("Pin Number", "").strip()
                    name = a.get("Pin Name", "").strip()
                    if num:
                        pmap[num] = name
                if sec.get("uuid"):
                    sym_pins_by_uuid[str(sec["uuid"])] = pmap
                if title:
                    sym_pins_by_title[title] = pmap
            elif sec["docType"] in ("SCH_PAGE", "SCH"):
                comps: dict[str, Any] = {}
                attrs: dict[str, dict[str, str]] = {}
                for h, b in live_recs:
                    t = h.get("type")
                    if t == "COMPONENT":
                        comps[h["id"]] = b
                    elif t == "ATTR" and b.get("parentId"):
                        attrs.setdefault(b["parentId"], {})[str(b.get("key"))] = str(b.get("value", ""))
                for cid in comps:
                    a = attrs.get(cid, {})
                    des = a.get("Designator", "").strip()
                    if des:
                        sch_info[des] = {
                            "name": a.get("Name", ""),
                            "value": a.get("Value", ""),
                            "lcsc": a.get("Supplier Part", ""),
                            "mpn": a.get("Manufacturer Part", ""),
                            "symbol": a.get("Symbol", ""),
                            "vrwm": a.get("Reverse Stand-Off Voltage (Vrwm)", ""),
                        }

    # 2. Footprints
    footprints: dict[str, dict[str, Any]] = {}
    for sec in pcb_secs:
        if sec["docType"] == "FOOTPRINT":
            live_fp = _replay_live_records(sec["records"])
            title = ""
            pads = []
            silk_pts = []
            for h, b in live_fp:
                t = h.get("type")
                if t == "META":
                    title = str(b.get("title", ""))
                elif t == "PAD":
                    pads.append((h["id"], b))
                elif t in ("LINE", "POLY", "RECT") and b.get("layerId") in (3, 13, 14, 15, 47, 48):
                    if "startX" in b and "startY" in b:
                        silk_pts.append((float(b["startX"]), float(b["startY"])))
                        silk_pts.append((float(b["endX"]), float(b["endY"])))
                    elif isinstance(b.get("path"), list):
                        nums = [float(v) for v in b["path"] if isinstance(v, (int, float))]
                        for i in range(0, len(nums) - 1, 2):
                            silk_pts.append((nums[i], nums[i + 1]))
            footprints[sec["uuid"]] = {"title": title, "pads": pads, "silk_pts": silk_pts}

    # 3. Active PCB document (replay tombstones strictly!)
    pcb_sec = next((s for s in pcb_secs if s["docType"] == "PCB"), None)
    if pcb_sec is None:
        raise ValueError(f"{epcb} 中未找到 PCB 文档段")

    live_pcb = _replay_live_records(pcb_sec["records"])
    comps_raw: dict[str, Any] = {}
    attrs: dict[str, dict[str, str]] = {}
    pad_nets: dict[tuple[str, str], str] = {}
    outlines: list[dict[str, Any]] = []
    lines_cu: list[dict[str, Any]] = []
    vias_cu: list[dict[str, Any]] = []
    pours_cu: list[dict[str, Any]] = []

    for h, b in live_pcb:
        t = h.get("type")
        if t == "COMPONENT":
            comps_raw[h["id"]] = b
        elif t == "ATTR" and b.get("parentId"):
            attrs.setdefault(b["parentId"], {})[str(b.get("key"))] = str(b.get("value", ""))
        elif t == "PAD_NET":
            raw_id = h.get("id", "")
            if isinstance(raw_id, str) and raw_id.startswith("["):
                arr = json.loads(raw_id)
                if len(arr) >= 4:
                    _, cid, pnum, pid = arr[:4]
                    net = str(b.get("padNet", ""))
                    pad_nets[(cid, pid)] = net
                    pad_nets[(cid, str(pnum))] = net
        elif t == "POLY" and b.get("layerId") == 11:
            outlines.append(b)
        elif t == "LINE" and b.get("layerId") in (1, 2):
            lines_cu.append(b)
        elif t == "VIA":
            vias_cu.append(b)
        elif t == "POUR" and b.get("layerId") in (1, 2):
            pours_cu.append(b)

    components: list[dict[str, Any]] = []
    for cid, cb in comps_raw.items():
        a = attrs.get(cid, {})
        des = a.get("Designator", "?")
        fp = footprints.get(a.get("Footprint", ""), {"title": "", "pads": [], "silk_pts": []})
        cx, cy = float(cb.get("x", 0.0)), float(cb.get("y", 0.0))
        angle = float(cb.get("angle", 0.0) or 0.0)
        layer = int(cb.get("layerId", 1) or 1)
        sinfo = sch_info.get(des, {})
        sym_key = sinfo.get("symbol", "")
        pin_map = (
            sym_pins_by_uuid.get(sym_key)
            or sym_pins_by_title.get(sym_key)
            or sym_pins_by_title.get(sinfo.get("mpn", ""), {})
        )

        comp_pads = []
        bxs, bys = [], []
        for pid, pb in fp["pads"]:
            lx, ly = float(pb.get("centerX", 0.0)), float(pb.get("centerY", 0.0))
            rx, ry = _rot_pt(lx, ly, angle)
            ax_mm, ay_mm = (cx + rx) * MIL_TO_MM, (cy + ry) * MIL_TO_MM
            pnum = str(pb.get("num", ""))
            net = pad_nets.get((cid, pid)) or pad_nets.get((cid, pnum)) or ""
            dp = pb.get("defaultPad") or {}
            pw, ph = float(dp.get("width", 0.0)), float(dp.get("height", 0.0))
            tot_ang = (angle + float(pb.get("padAngle", 0.0) or 0.0)) % 360.0
            eff_w, eff_h = (ph, pw) if (abs(tot_ang - 90) < 1 or abs(tot_ang - 270) < 1) else (pw, ph)
            ew_mm, eh_mm = eff_w * MIL_TO_MM, eff_h * MIL_TO_MM
            hole = pb.get("hole")
            hole_mm = (float(hole.get("width", 0.0)) * MIL_TO_MM) if isinstance(hole, dict) else 0.0
            bxs.extend([ax_mm - ew_mm / 2, ax_mm + ew_mm / 2])
            bys.extend([ay_mm - eh_mm / 2, ay_mm + eh_mm / 2])
            comp_pads.append({
                "number": pnum,
                "pin_name": pin_map.get(pnum, pnum),
                "net": net,
                "x_mm": round(ax_mm, 3),
                "y_mm": round(ay_mm, 3),
                "w_mm": round(ew_mm, 3),
                "h_mm": round(eh_mm, 3),
                "layer": int(pb.get("layerId", 1) or 1),
                "hole_mm": round(hole_mm, 3),
            })

        for sx, sy in fp["silk_pts"]:
            rx, ry = _rot_pt(sx, sy, angle)
            bxs.append((cx + rx) * MIL_TO_MM)
            bys.append((cy + ry) * MIL_TO_MM)

        components.append({
            "designator": des,
            "name": sinfo.get("name", cb.get("attrs", {}).get("Name", "")),
            "value": sinfo.get("value", ""),
            "lcsc": sinfo.get("lcsc", ""),
            "mpn": sinfo.get("mpn", ""),
            "vrwm": sinfo.get("vrwm", ""),
            "footprint": fp["title"],
            "x_mm": round(cx * MIL_TO_MM, 3),
            "y_mm": round(cy * MIL_TO_MM, 3),
            "angle": angle,
            "layer": layer,
            "bbox_mm": [
                round(min(bxs), 3) if bxs else round(cx * MIL_TO_MM, 3),
                round(min(bys), 3) if bys else round(cy * MIL_TO_MM, 3),
                round(max(bxs), 3) if bxs else round(cx * MIL_TO_MM, 3),
                round(max(bys), 3) if bys else round(cy * MIL_TO_MM, 3),
            ],
            "pads": sorted(comp_pads, key=lambda p: (int(p["number"]) if p["number"].isdigit() else 999, p["number"])),
        })

    components.sort(key=lambda c: c["designator"])

    outline_mm: list[list[float]] = []
    for poly_b in outlines:
        nums = [float(v) for v in poly_b.get("path", []) if isinstance(v, (int, float))]
        for i in range(0, len(nums) - 1, 2):
            outline_mm.append([round(nums[i] * MIL_TO_MM, 3), round(nums[i + 1] * MIL_TO_MM, 3)])

    w_mm = round(max(p[0] for p in outline_mm) - min(p[0] for p in outline_mm), 3) if outline_mm else 27.0
    h_mm = round(max(p[1] for p in outline_mm) - min(p[1] for p in outline_mm), 3) if outline_mm else 18.4

    tracks_mm = []
    for ln in lines_cu:
        if all(k in ln for k in ("startX", "startY", "endX", "endY")):
            tracks_mm.append({
                "layer": int(ln.get("layerId", 1)),
                "net": str(ln.get("netName", "")),
                "x1": round(float(ln["startX"]) * MIL_TO_MM, 3),
                "y1": round(float(ln["startY"]) * MIL_TO_MM, 3),
                "x2": round(float(ln["endX"]) * MIL_TO_MM, 3),
                "y2": round(float(ln["endY"]) * MIL_TO_MM, 3),
                "w_mm": round(float(ln.get("width", 10)) * MIL_TO_MM, 3),
            })

    vias_mm = []
    for vi in vias_cu:
        if "centerX" in vi and "centerY" in vi:
            vias_mm.append({
                "net": str(vi.get("netName", "")),
                "x_mm": round(float(vi["centerX"]) * MIL_TO_MM, 3),
                "y_mm": round(float(vi["centerY"]) * MIL_TO_MM, 3),
                "hole_mm": round(float(vi.get("holeDiameter", 12)) * MIL_TO_MM, 3),
            })

    bom_electrical = extract_bom_electrical(components)
    parasitics = extract_buck_parasitics(components)

    return {
        "project_name": proj_dir.name,
        "epcb2": str(epcb),
        "esch2": str(esch) if esch else None,
        "board_width_mm": w_mm,
        "board_height_mm": h_mm,
        "board_outline_mm": outline_mm,
        "routed": (len(tracks_mm) > 0) or (len(pours_cu) > 0),
        "live_counts": {"tracks": len(tracks_mm), "vias": len(vias_mm), "pours": len(pours_cu)},
        "tracks_mm": tracks_mm,
        "vias_mm": vias_mm,
        "components": components,
        "bom_electrical": bom_electrical,
        "parasitics": parasitics,
    }


def extract_bom_electrical(components: list[dict[str, Any]]) -> dict[str, Any]:
    """Extract electrical BOM values (R1, R2, R_FS, C_BS, TVS Vrwm, Vout, Fsw) from components."""
    by_des = {c["designator"]: c for c in components}
    r1 = _parse_res_ohm(by_des.get("R1", {}).get("value") or by_des.get("R1", {}).get("name", "")) or 75e3
    r2 = _parse_res_ohm(by_des.get("R2", {}).get("value") or by_des.get("R2", {}).get("name", "")) or 10e3
    r_fs = _parse_res_ohm(by_des.get("R_FS", {}).get("value") or by_des.get("R_FS", {}).get("name", "")) or 200e3
    c_bs_uf = _parse_cap_uf(by_des.get("C_BS", {}).get("value") or by_des.get("C_BS", {}).get("name", "")) or 0.01
    c_ff_uf = _parse_cap_uf(by_des.get("C_FF", {}).get("value") or by_des.get("C_FF", {}).get("name", "")) or 47e-6
    tvs_str = by_des.get("D_TVS", {}).get("vrwm") or by_des.get("D_TVS", {}).get("mpn", "")
    m_v = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*v", tvs_str.lower()) or re.search(r"smaj([0-9]+)", tvs_str.lower())
    tvs_vrwm = float(m_v.group(1)) if m_v else 40.0
    vout_nom = round(0.600 * (1.0 + r1 / r2), 3)
    fsw_khz = round(1e8 / r_fs, 1)  # 10^5 kHz / (R_FS in kOhm)
    return {
        "r1_ohm": r1,
        "r2_ohm": r2,
        "r_fs_ohm": r_fs,
        "c_bs_nF": round(c_bs_uf * 1e3, 2),
        "c_ff_pF": round(c_ff_uf * 1e6, 1),
        "tvs_mpn": by_des.get("D_TVS", {}).get("mpn", ""),
        "tvs_vrwm_V": tvs_vrwm,
        "vout_nom_V": vout_nom,
        "fsw_kHz": fsw_khz,
    }


def extract_buck_parasitics(components: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute physical loop areas, inductances, edge gaps & hazards directly from component pads."""
    by_des = {c["designator"]: c for c in components}

    def pad_rec(des: str, pnum: str) -> dict[str, Any] | None:
        c = by_des.get(des)
        if not c:
            return None
        for p in c["pads"]:
            if str(p["number"]) == str(pnum):
                return p
        return None

    def pad_xy(des: str, pnum: str) -> tuple[float, float] | None:
        p = pad_rec(des, pnum)
        return (float(p["x_mm"]), float(p["y_mm"])) if p else None

    out: dict[str, Any] = {}
    u_in, u_g4, u_g3 = pad_xy("U1", "5"), pad_xy("U1", "4"), pad_xy("U1", "3")
    u_lx, u_bs, u_en, u_fb = pad_xy("U1", "6"), pad_xy("U1", "7"), pad_xy("U1", "8"), pad_xy("U1", "1")
    c2_in, c2_g = pad_xy("C_IN2", "1"), pad_xy("C_IN2", "2")
    c1_in, c1_g = pad_xy("C_IN1", "1"), pad_xy("C_IN1", "2")
    l1_lx, l1_vo = pad_xy("L1", "1"), pad_xy("L1", "2")
    ren_en = pad_xy("R_EN", "2")
    jin_en = pad_xy("J_IN", "3")

    if all(p is not None for p in (u_in, u_g4, c2_in, c2_g)):
        poly = [c2_in, u_in, u_g4, c2_g]
        tr = _dist(c2_in, u_in) + _dist(u_g4, c2_g)
        perim = tr + _dist(u_in, u_g4) + _dist(c2_g, c2_in)
        out["hf_loop_area_mm2"] = round(_poly_area(poly), 2)
        out["hf_loop_trace_mm"] = round(tr, 2)
        # 2-layer 1.6mm FR-4 microstrip-over-ground partial inductance + 0402 ESL (0.45nH) + TSOT23-8 leads (1.35nH)
        out["L_hot_solid_nH"] = round(0.52 * tr + 1.80, 2)
        out["L_hot_split_nH"] = round(1.02 * perim + 1.80, 2)

    if all(p is not None for p in (u_in, u_g4, c1_in, c1_g)):
        poly = [c1_in, u_in, u_g4, c1_g]
        tr = _dist(c1_in, u_in) + _dist(u_g4, c1_g)
        out["bulk_loop_area_mm2"] = round(_poly_area(poly), 2)
        out["L_bulk_solid_nH"] = round(0.52 * tr + 2.35, 2)

    if u_lx and l1_lx:
        d_lx = _dist(u_lx, l1_lx)
        out["lx_len_mm"] = round(d_lx, 2)
        p_u6, p_l1 = pad_rec("U1", "6"), pad_rec("L1", "1")
        if p_u6 and p_l1 and ("w_mm" in p_u6 and "w_mm" in p_l1):
            dx_e = max(0.0, abs(p_u6["x_mm"] - p_l1["x_mm"]) - 0.5 * (p_u6.get("w_mm", 0.0) + p_l1.get("w_mm", 0.0)))
            dy_e = max(0.0, abs(p_u6["y_mm"] - p_l1["y_mm"]) - 0.5 * (p_u6.get("h_mm", 0.0) + p_l1.get("h_mm", 0.0)))
            edge_gap = math.hypot(dx_e, dy_e)
            out["lx_edge_gap_mm"] = round(edge_gap, 2)
            # Wide copper strap inductance scales primarily with copper gap length (~0.32 nH/mm for wide strap)
            out["L_lx_nH"] = round(0.32 * edge_gap + 0.55, 2)
        else:
            out["L_lx_nH"] = round(0.38 * d_lx, 2)

        # Check whether C_BS physically obstructs the straight corridor between U1.P6 and L1.P1
        cbs = by_des.get("C_BS")
        if cbs:
            pads_cbs = cbs.get("pads") or []
            pxs = [p["x_mm"] for p in pads_cbs] or [cbs["x_mm"]]
            pys = [p["y_mm"] for p in pads_cbs] or [cbs["y_mm"]]
            x_lo, x_hi = min(u_lx[0], l1_lx[0]) - 0.55, max(u_lx[0], l1_lx[0]) + 0.55
            y_lo, y_hi = min(u_lx[1], l1_lx[1]), max(u_lx[1], l1_lx[1])
            out["cbs_blocks_lx"] = any((x_lo <= x <= x_hi) and (y_lo <= y <= y_hi) for x, y in zip(pxs, pys))

    if all(p is not None for p in (u_en, ren_en, u_lx, l1_lx)):
        out["en_len_mm"] = round(_dist(u_en, ren_en), 2)
        # Check MST of EN net (J_IN.3 - R_EN.2 - U1.8) against BK_LX segment
        c1 = _seg_intersect(u_en, ren_en, u_lx, l1_lx)
        c2 = _seg_intersect(jin_en, ren_en, u_lx, l1_lx) if jin_en else False
        out["en_ratline_crosses_lx"] = bool(c1 or c2)
        out["en_crosses_lx"] = bool(c1)

    if u_fb and u_lx:
        out["fb_to_u1_lx_mm"] = round(_dist(u_fb, u_lx), 2)

    if "J_IN" in by_des and "J_OUT" in by_des:
        dx = by_des["J_OUT"]["x_mm"] - by_des["J_IN"]["x_mm"]
        dy = by_des["J_OUT"]["y_mm"] - by_des["J_IN"]["y_mm"]
        out["hdr_dx_mm"] = round(dx, 3)
        out["hdr_dy_mm"] = round(dy, 3)
        out["hdr_grid_err_mm"] = round(dx - round(dx / 2.54) * 2.54, 3)

    return out
