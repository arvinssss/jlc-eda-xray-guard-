"""器件真实占地面（Courtyard）与丝印干涉门禁（纯 Python 几何核 + 离线/在线通用）。

为什么不能只信 JLCEDA 原生 DRC：
  JLCEDA Pro v4.1.97 在设置 Clearance=0 / Physical=0 后，只校验焊盘/铜箔之间的
  电气间距，**不会**报错元件外框（Layer 3 丝印黄框）或位号丝印（pcb_PrimitiveString）
  互相压叠、甚至器件本体悬出板框之外。

这里通过 ``eda.pcb_Primitive.getPrimitivesBBox([cid])`` 拿到含丝印外框 + 焊盘的
真实包围盒（单位 mil，按 ``39.37007874 mil/mm`` 转 mm），在 Python 侧做确定性核验：
  * ``CY1`` 同面器件外框重叠（``gapMm <= 0``）→ 阻断 FAIL
  * ``CY2`` 同面器件外框间距过紧（``0 < gapMm < min_gap_mm``，默认 ``0.35mm``）→ 警告（``--strict`` 阻断）
  * ``CY3`` 板边安全边距不足（``< 0`` 出界直接阻断；``0 <= margin < min_edge_mm``，默认 ``0.50mm``，警告/``--strict`` 阻断）
  * ``CY4`` 丝印文字冲突（``pcb_PrimitiveString`` 之间重叠/过近，或压到异件外框）→ 警告（``--strict`` 阻断）

  ``--body silk``（本体模式）：以封装自带的丝印框（黄框图元并集 ``frameMm``）替代整体外框作为「本体」，
  CY1~CY4 全部改按本体框计算（``--body-shrink`` 可让每侧内缩，吸收阻容封装偏宽的丝印），并新增：
  * ``CY6`` 器件无丝印框，退回整体外框（``frameMm`` 缺失）→ 警告
  * ``CY7`` 异件焊盘落入本体框内（pad-under-body）→ 阻断 FAIL
  整体外框（含焊盘）的碰撞/过紧对在 ``data.collisionsBbox`` / ``data.tightGapsBbox`` 里保留，不参与判定。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping

PASS = "PASS"
FAIL = "FAIL"
PARTIAL = "PARTIAL"
UNKNOWN = "UNKNOWN"


@dataclass
class Verdict:
    """Self-contained verdict container keeping `courtyard.py` 100% decoupled."""
    check: str = "courtyard"
    status: str = PASS
    fatal: list[str] = field(default_factory=list)
    warn: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def add_fatal(self, msg: str) -> "Verdict":
        self.fatal.append(msg)
        self.status = FAIL
        return self

    def add_warn(self, msg: str) -> "Verdict":
        self.warn.append(msg)
        if self.status == PASS:
            self.status = PARTIAL
        return self

    def add_unknown(self, msg: str) -> "Verdict":
        self.unknown.append(msg)
        if self.status not in (FAIL,):
            self.status = UNKNOWN
        return self

    @property
    def exit_code(self) -> int:
        if self.status == FAIL:
            return 2
        if self.status == UNKNOWN:
            return 4
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "status": self.status,
            "pass": self.status in (PASS, PARTIAL),
            "exit_code": self.exit_code,
            "fatal": list(self.fatal),
            "warn": list(self.warn),
            "unknown": list(self.unknown),
            "data": self.data,
        }


MIL_PER_MM = 39.37007874015748

DEFAULT_MIN_GAP_MM = 0.35
DEFAULT_MIN_EDGE_MM = 0.50
DEFAULT_MIN_SILK_GAP_MM = 0.15
#: 本体模式下铜箔（焊盘↔焊盘 / 焊盘↔异件本体）的最小间距阈值；嘉立创工艺 0.20mm 起
DEFAULT_MIN_COPPER_MM = 0.20
#: 正向布局纯黄框门禁（剔除位号文字后，layer3 封装丝印黄框之间）的默认最小呼吸缝
DEFAULT_MIN_SILK_BOX_MM = 0.10


def mil_to_mm(val: float) -> float:
    return float(val) / MIL_PER_MM


def mm_to_mil(val: float) -> float:
    return float(val) * MIL_PER_MM


@dataclass(frozen=True)
class BBox:
    """轴对齐包围盒（单位 mm）。"""

    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def __post_init__(self) -> None:
        x0, x1 = float(self.min_x), float(self.max_x)
        if x0 > x1:
            object.__setattr__(self, "min_x", x1)
            object.__setattr__(self, "max_x", x0)
        y0, y1 = float(self.min_y), float(self.max_y)
        if y0 > y1:
            object.__setattr__(self, "min_y", y1)
            object.__setattr__(self, "max_y", y0)

    @property
    def width(self) -> float:
        return self.max_x - self.min_x

    @property
    def height(self) -> float:
        return self.max_y - self.min_y

    @property
    def center(self) -> tuple[float, float]:
        return ((self.min_x + self.max_x) * 0.5, (self.min_y + self.max_y) * 0.5)

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    def to_dict(self) -> dict[str, float]:
        return {
            "minX": round(self.min_x, 4),
            "minY": round(self.min_y, 4),
            "maxX": round(self.max_x, 4),
            "maxY": round(self.max_y, 4),
            "widthMm": round(self.width, 4),
            "heightMm": round(self.height, 4),
        }

    @classmethod
    def from_raw(cls, raw: Mapping[str, Any], *, unit: str = "mm",
                 mil_per_mm: float = MIL_PER_MM) -> "BBox":
        """从 JS/JSON 返回的多种 bbox 结构归一化出 mm 包围盒。"""
        scale = (1.0 / mil_per_mm) if unit == "mil" else 1.0
        if all(k in raw for k in ("minX", "minY", "maxX", "maxY")):
            return cls(
                float(raw["minX"]) * scale,
                float(raw["minY"]) * scale,
                float(raw["maxX"]) * scale,
                float(raw["maxY"]) * scale,
            )
        if all(k in raw for k in ("min_x", "min_y", "max_x", "max_y")):
            return cls(
                float(raw["min_x"]) * scale,
                float(raw["min_y"]) * scale,
                float(raw["max_x"]) * scale,
                float(raw["max_y"]) * scale,
            )
        if all(k in raw for k in ("left", "bottom", "right", "top")):
            return cls(
                float(raw["left"]) * scale,
                float(raw["bottom"]) * scale,
                float(raw["right"]) * scale,
                float(raw["top"]) * scale,
            )
        if all(k in raw for k in ("x", "y", "width", "height")):
            x = float(raw["x"]) * scale
            y = float(raw["y"]) * scale
            w = float(raw["width"]) * scale
            h = float(raw["height"]) * scale
            return cls(x, y, x + w, y + h)
        raise ValueError(f"无法识别的包围盒字段: {sorted(raw.keys())}")


@dataclass(frozen=True)
class ComponentBox:
    ref: str
    bbox: BBox
    layer: int = 1
    cid: str = ""
    footprint: str = ""
    #: 封装自带丝印图元并集（黄框 = 本体）；器件没有丝印图元时为 None
    frame: BBox | None = None
    frame_prims: int = 0
    #: 纯封装丝印框（layer3/layer4 图形，不含位号文字 ATTR）；正向布局 --silk-box 门禁专用
    silk_frame: BBox | None = None


@dataclass(frozen=True)
class SilkLabel:
    text: str
    bbox: BBox
    layer: int = 3
    sid: str = ""
    parent_ref: str = ""


@dataclass(frozen=True)
class PadBox:
    pad_id: str
    bbox: BBox
    layer: int = 1
    net: str = ""
    ref: str = ""
    pad_number: str = ""
    #: 真实焊盘多边形（doc 坐标 mm）；拿不到时退回 bbox
    poly: tuple[tuple[float, float], ...] | None = None


def rect_poly(box: BBox) -> tuple[tuple[float, float], ...]:
    return ((box.min_x, box.min_y), (box.max_x, box.min_y),
            (box.max_x, box.max_y), (box.min_x, box.max_y))


def _seg_dist(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _seg_cross(a, b, c, d) -> bool:
    def ccw(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    d1, d2 = ccw(c, d, a), ccw(c, d, b)
    d3, d4 = ccw(a, b, c), ccw(a, b, d)
    return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))


def _point_in_poly(pt, poly) -> bool:
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def polys_overlap(a, b) -> bool:
    """两个多边形是否真的相交/包含（共边不算）。"""
    if not a or not b:
        return False
    # Fast AABB pre-filter eliminates >99% of disjoint polygon pairs in O(V)
    ax0 = ax1 = a[0][0]
    ay0 = ay1 = a[0][1]
    for p in a[1:]:
        if p[0] < ax0:
            ax0 = p[0]
        elif p[0] > ax1:
            ax1 = p[0]
        if p[1] < ay0:
            ay0 = p[1]
        elif p[1] > ay1:
            ay1 = p[1]
    bx0 = bx1 = b[0][0]
    by0 = by1 = b[0][1]
    for p in b[1:]:
        if p[0] < bx0:
            bx0 = p[0]
        elif p[0] > bx1:
            bx1 = p[0]
        if p[1] < by0:
            by0 = p[1]
        elif p[1] > by1:
            by1 = p[1]
    if ax1 <= bx0 or bx1 <= ax0 or ay1 <= by0 or by1 <= ay0:
        return False
    na, nb = len(a), len(b)
    for i in range(na):
        p1, p2 = a[i], a[(i + 1) % na]
        for j in range(nb):
            if _seg_cross(p1, p2, b[j], b[(j + 1) % nb]):
                return True
    return _point_in_poly(a[0], b) or _point_in_poly(b[0], a)


def bbox_penetration_mm(a: BBox, b: BBox) -> float:
    """两框的重叠深度下界（取两轴重叠量的较小者）；不重叠为 0。"""
    dx = min(a.max_x, b.max_x) - max(a.min_x, b.min_x)
    dy = min(a.max_y, b.max_y) - max(a.min_y, b.min_y)
    return min(dx, dy) if (dx > 0 and dy > 0) else 0.0


def pad_label(p: PadBox) -> str:
    """焊盘显示名：器件焊盘用 R101.2，板级独立焊盘用 @1(VBAT_IN)。"""
    if p.ref and p.pad_number:
        return f"{p.ref}.{p.pad_number}"
    if p.pad_number and p.net:
        return f"@{p.pad_number}({p.net})"
    return f"@{p.pad_number}" if p.pad_number else (p.net or p.pad_id or "pad")


def poly_gap_mm(a, b) -> float:
    """两个多边形的真实最小距离（mm）；相交或包含返回 0。"""
    best = float("inf")
    na, nb = len(a), len(b)
    for i in range(na):
        p1, p2 = a[i], a[(i + 1) % na]
        for j in range(nb):
            q1, q2 = b[j], b[(j + 1) % nb]
            if _seg_cross(p1, p2, q1, q2):
                return 0.0
            best = min(best, _seg_dist(p1, q1, q2), _seg_dist(p2, q1, q2),
                       _seg_dist(q1, p1, p2), _seg_dist(q2, p1, p2))
    if _point_in_poly(a[0], b) or _point_in_poly(b[0], a):
        return 0.0
    return best


def _side_mask(layer: int) -> int:
    """Bitmask of occupied physical sides: Top=1 (bit 0), Bottom=2 (bit 1), Multi/TH=12 (bits 0|1)."""
    if layer == 1 or layer == 3:
        return 1
    if layer == 2 or layer == 4:
        return 2
    if layer == 12:
        return 3
    return 1 << (layer + 2) if 0 <= layer < 28 else 0


def _side_layers(layer: int) -> set[int]:
    """把板层号归一成物理占面集合：Top=1, Bottom=2, Multi/Through=12。"""
    lyr = int(layer)
    if lyr == 12:
        return {1, 2}
    if lyr in (1, 3):  # Top / TopSilkscreen
        return {1}
    if lyr in (2, 4):  # Bottom / BottomSilkscreen
        return {2}
    return {lyr}


def same_side(layer_a: int, layer_b: int) -> bool:
    if layer_a == layer_b:
        return True
    ma = _side_mask(layer_a)
    mb = _side_mask(layer_b)
    return bool(ma & mb) if (ma and mb) else False


def _is_axis_aligned_rect(poly: tuple[tuple[float, float], ...] | None, bb: BBox, eps: float = 1e-4) -> bool:
    """True when poly is already an exact axis-aligned rectangle matching bb (box_gap_mm == poly_gap_mm)."""
    if not poly or len(poly) != 4:
        return False
    for px, py in poly:
        if not ((abs(px - bb.min_x) <= eps or abs(px - bb.max_x) <= eps)
                and (abs(py - bb.min_y) <= eps or abs(py - bb.max_y) <= eps)):
            return False
    return True


def box_gap_mm(a: BBox, b: BBox) -> float:
    """计算两矩形之间的最短欧氏距离（mm）。

    分离时返回正值（``> 0``）；相切返回 ``0.0``；重叠时返回负穿透深度（``< 0``）。
    """
    dx = max(a.min_x - b.max_x, b.min_x - a.max_x, 0.0)
    dy = max(a.min_y - b.max_y, b.min_y - a.max_y, 0.0)
    if dx > 0.0 or dy > 0.0:
        return math.hypot(dx, dy)
    ox = min(a.max_x, b.max_x) - max(a.min_x, b.min_x)
    oy = min(a.max_y, b.max_y) - max(a.min_y, b.min_y)
    return -min(max(0.0, ox), max(0.0, oy))


def push_apart_vector_mm(a: BBox, b: BBox, target_gap_mm: float = DEFAULT_MIN_SILK_BOX_MM) -> dict[str, Any]:
    """计算让 ``b`` 相对 ``a`` 达到 ``target_gap_mm`` 净距的最小单轴正交推开向量（保持网格对齐）。

    坐标系与 ``courtyard`` / ``.epcb2`` 一致：``+X`` 向右，``+Y`` 向板顶（``y_down`` 减小方向）。
    """
    eps = 1e-4
    tgt = max(0.0, float(target_gap_mm)) + eps
    dx_sep = max(a.min_x - b.max_x, b.min_x - a.max_x, 0.0)
    dy_sep = max(a.min_y - b.max_y, b.min_y - a.max_y, 0.0)

    cands: list[tuple[float, float, float, str, str]] = []
    if dx_sep > 0.0 and dy_sep > 0.0:
        cur = math.hypot(dx_sep, dy_sep)
        if cur >= float(target_gap_mm):
            return {"axis": "none", "distMm": 0.0, "moveBMm": [0.0, 0.0], "moveAMm": [0.0, 0.0], "boardDirB": "无需移动"}
        need_x = max(0.0, math.sqrt(max(0.0, tgt * tgt - dy_sep * dy_sep)) - dx_sep)
        need_y = max(0.0, math.sqrt(max(0.0, tgt * tgt - dx_sep * dx_sep)) - dy_sep)
        if b.min_x >= a.max_x:
            cands.append((need_x, need_x, 0.0, "+X", "右(+X)"))
        else:
            cands.append((need_x, -need_x, 0.0, "-X", "左(-X)"))
        if b.min_y >= a.max_y:
            cands.append((need_y, 0.0, need_y, "+Y", "上(+Y,向板顶)"))
        else:
            cands.append((need_y, 0.0, -need_y, "-Y", "下(-Y,向板底)"))
    else:
        d_right = (a.max_x + tgt) - b.min_x
        d_left = (a.min_x - tgt) - b.max_x
        d_up = (a.max_y + tgt) - b.min_y
        d_down = (a.min_y - tgt) - b.max_y
        if d_right > 0.0:
            cands.append((abs(d_right), d_right, 0.0, "+X", "右(+X)"))
        if d_left < 0.0:
            cands.append((abs(d_left), d_left, 0.0, "-X", "左(-X)"))
        if d_up > 0.0:
            cands.append((abs(d_up), 0.0, d_up, "+Y", "上(+Y,向板顶)"))
        if d_down < 0.0:
            cands.append((abs(d_down), 0.0, d_down, "-Y", "下(-Y,向板底)"))

    if not cands:
        return {"axis": "none", "distMm": 0.0, "moveBMm": [0.0, 0.0], "moveAMm": [0.0, 0.0], "boardDirB": "无需移动"}
    dist, mx, my, axis, bdir = min(cands, key=lambda t: t[0])
    return {
        "axis": axis,
        "distMm": round(dist, 4),
        "moveBMm": [round(mx, 4), round(my, 4)],
        "moveAMm": [round(-mx, 4), round(-my, 4)],
        "boardDirB": bdir,
    }


_CO_ARRAY_FP_RE = re.compile(r"(HDR|CONN|PIN|JST|XH|PH|排针|排母|焊盘)", re.IGNORECASE)
_CO_ARRAY_REF_RE = re.compile(r"^(PAD|J|CN|P|H|TP)\d+$", re.IGNORECASE)
_STD_PITCHES_MM = (1.00, 1.25, 1.27, 1.50, 2.00, 2.50, 2.54, 3.50, 3.81, 3.96, 5.00, 5.08)


def is_co_array_header_pair(
    a: ComponentBox,
    b: ComponentBox,
    body_by_ref: Mapping[str, BBox] | None = None,
) -> bool:
    """识别故意按固定节距连排放置的 1P 排针/信号焊盘对（如 PAD101–PAD107 @ 2.54mm）。

    同时满足：① 同封装且属于接插件/焊盘阵列命名；② 共线（X 或 Y 偏差 <= 0.03mm）；
    ③ 塑封本体不互相侵入（gap >= -0.02mm）且中心距贴合标准接插件节距或本体边长。
    阻容、二极管、MOS、IC 永远不会被误豁免。
    """
    fp_a = (a.footprint or "").strip()
    fp_b = (b.footprint or "").strip()
    if fp_a and fp_b and fp_a != fp_b:
        return False
    is_hdr_fp = bool(fp_a and _CO_ARRAY_FP_RE.search(fp_a))
    is_hdr_ref = bool(_CO_ARRAY_REF_RE.match(a.ref or "") and _CO_ARRAY_REF_RE.match(b.ref or ""))
    if not (is_hdr_fp or is_hdr_ref):
        return False
    ba = (body_by_ref or {}).get(a.ref) or a.frame or a.bbox
    bb = (body_by_ref or {}).get(b.ref) or b.frame or b.bbox
    if box_gap_mm(ba, bb) < -0.02:
        return False
    ax, ay = ba.center
    bx, by = bb.center
    dx, dy = abs(ax - bx), abs(ay - by)
    if min(dx, dy) > 0.03:
        return False
    pitch = max(dx, dy)
    if any(abs(pitch - p) <= 0.05 for p in _STD_PITCHES_MM):
        return True
    span = ba.width if dx >= dy else ba.height
    return span > 0.5 and abs(pitch - span) <= 0.05


def _inset(box: BBox, per_side: float) -> BBox:
    """每侧内缩 ``per_side`` mm（负数即外扩）；缩到中心后不再变小。"""
    if not per_side:
        return box
    cx, cy = box.center
    hw = max(0.0, box.width * 0.5 - per_side)
    hh = max(0.0, box.height * 0.5 - per_side)
    return BBox(cx - hw, cy - hh, cx + hw, cy + hh)


def edge_margins_mm(box: BBox, board: BBox) -> dict[str, float]:
    """计算器件外框到板框四边的净距离（mm）；负值表示超出板框。"""
    left = box.min_x - board.min_x
    right = board.max_x - box.max_x
    bottom = box.min_y - board.min_y
    top = board.max_y - box.max_y
    return {
        "left": round(left, 4),
        "right": round(right, 4),
        "bottom": round(bottom, 4),
        "top": round(top, 4),
        "min": round(min(left, right, bottom, top), 4),
    }


def pairwise_boxes(items: list[ComponentBox], min_gap_mm: float
                   ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], float | None]:
    """同面器件两两外框间距：返回 (重叠对, 过紧对, 全板最小间距)。"""
    collisions: list[dict[str, Any]] = []
    tight: list[dict[str, Any]] = []
    min_gap: float | None = None
    for i in range(len(items)):
        a = items[i]
        for j in range(i + 1, len(items)):
            b = items[j]
            if not same_side(a.layer, b.layer):
                continue
            gap = box_gap_mm(a.bbox, b.bbox)
            if abs(gap) < 1e-9:
                gap = 0.0  # 贴住（-0.0）不算重叠
            if min_gap is None or gap < min_gap:
                min_gap = gap
            rec = {"a": a.ref, "b": b.ref, "layers": [a.layer, b.layer], "gapMm": round(gap, 4)}
            if gap < 0.0:
                collisions.append(rec)
            elif gap < min_gap_mm:
                tight.append(rec)
    return collisions, tight, min_gap


def _extract_bbox(item: Mapping[str, Any]) -> BBox | None:
    if isinstance(item.get("bboxMm"), Mapping):
        return BBox.from_raw(item["bboxMm"], unit="mm")
    if isinstance(item.get("bboxMil"), Mapping):
        return BBox.from_raw(item["bboxMil"], unit="mil")
    if isinstance(item.get("bbox"), Mapping):
        unit = str(item.get("unit") or "mm").lower()
        return BBox.from_raw(item["bbox"], unit=unit)
    if any(k in item for k in ("minX", "min_x")):
        unit = str(item.get("unit") or "mm").lower()
        return BBox.from_raw(item, unit=unit)
    return None


def payload_to_courtyard_inputs(
    payload: Mapping[str, Any],
) -> tuple[list[ComponentBox], BBox | None, list[SilkLabel], list[str]]:
    """把 JS 侧 ``js/courtyard.js``（或离线 JSON）转成强类型输入。"""
    src = payload.get("data") if isinstance(payload.get("data"), Mapping) else payload
    notes: list[str] = []

    outline_raw = src.get("outlineMm") or src.get("boardOutlineMm") or src.get("outline")
    board_outline: BBox | None = None
    if isinstance(outline_raw, Mapping):
        unit = str(outline_raw.get("unit") or ("mil" if "outlineMil" in src else "mm")).lower()
        try:
            board_outline = BBox.from_raw(outline_raw, unit=unit)
        except ValueError as exc:
            notes.append(f"板框解析失败: {exc}")
    elif isinstance(src.get("outlineMil"), Mapping):
        try:
            board_outline = BBox.from_raw(src["outlineMil"], unit="mil")
        except ValueError as exc:
            notes.append(f"板框(mil)解析失败: {exc}")

    components: list[ComponentBox] = []
    for raw in src.get("components") or []:
        if not isinstance(raw, Mapping):
            continue
        bb = _extract_bbox(raw)
        if bb is None:
            notes.append(f"器件 {raw.get('ref') or raw.get('cid') or '?'} 缺少 bbox")
            continue
        frame_raw = raw.get("frameMm")
        frame = None
        if isinstance(frame_raw, Mapping):
            try:
                frame = BBox.from_raw(frame_raw, unit="mm")
            except ValueError as exc:
                notes.append(f"器件 {raw.get('ref') or '?'} 丝印框解析失败: {exc}")
        silk_raw = raw.get("silkMm")
        silk_frame = None
        if isinstance(silk_raw, Mapping):
            try:
                silk_frame = BBox.from_raw(silk_raw, unit="mm")
            except ValueError as exc:
                notes.append(f"器件 {raw.get('ref') or '?'} 纯黄框解析失败: {exc}")
        components.append(ComponentBox(
            ref=str(raw.get("ref") or raw.get("designator") or raw.get("cid") or "?"),
            bbox=bb,
            layer=int(raw.get("layer") or 1),
            cid=str(raw.get("cid") or raw.get("id") or ""),
            footprint=str(raw.get("footprint") or ""),
            frame=frame,
            frame_prims=int(raw.get("framePrims") or 0),
            silk_frame=silk_frame,
        ))

    silk_labels: list[SilkLabel] = []
    for raw in src.get("silkStrings") or src.get("strings") or []:
        if not isinstance(raw, Mapping):
            continue
        bb = _extract_bbox(raw)
        if bb is None:
            continue
        silk_labels.append(SilkLabel(
            text=str(raw.get("text") or ""),
            bbox=bb,
            layer=int(raw.get("layer") or 3),
            sid=str(raw.get("sid") or raw.get("id") or ""),
            parent_ref=str(raw.get("parentRef") or ""),
        ))

    return components, board_outline, silk_labels, notes


def extract_pads_from_payload(payload: Mapping[str, Any]) -> list[PadBox]:
    """从 `js/courtyard.js` 或离线 JSON 提取裸露焊盘包围盒（用于 CY5 丝印压焊盘检查）。"""
    src = payload.get("data") if isinstance(payload.get("data"), Mapping) else payload
    pads: list[PadBox] = []
    for raw in src.get("pads") or []:
        if not isinstance(raw, Mapping):
            continue
        bb = _extract_bbox(raw)
        if bb is None:
            continue
        pads.append(PadBox(
            pad_id=str(raw.get("pid") or raw.get("id") or ""),
            bbox=bb,
            layer=int(raw.get("layer") or 1),
            net=str(raw.get("net") or ""),
            ref=str(raw.get("ref") or ""),
            pad_number=str(raw.get("padNumber") or raw.get("num") or ""),
        ))
    return pads


def merge_body_frames(
    components: Iterable[ComponentBox],
    pads: Iterable[PadBox],
    frames: Mapping[str, Any],
    *,
    tol_mm: float = 0.05,
) -> tuple[list[ComponentBox], list[str], list[dict[str, Any]]]:
    """把 .epcb2 解析出的本体框按位号合并进实时器件。

    实时扩展 API 不暴露封装内部图元，本体框只能从保存后的 .epcb2 读；
    这里用「同一 (位号, 焊盘号) 的焊盘中心」比对实时与文件，偏差 > ``tol_mm``
    说明文件未保存到最新，调用方应把结果判为 UNKNOWN 而不是静默使用旧框。

    返回 ``(合并后的器件, 缺框位号, 过期列表)``。
    """
    comp_list = list(components)
    frame_by_ref = {str(c.get("designator")): c for c in (frames.get("components") or [])}
    live_pad_center: dict[tuple[str, str], tuple[float, float]] = {}
    for p in pads:
        if p.ref and p.pad_number:
            live_pad_center[(p.ref, p.pad_number)] = (
                (p.bbox.min_x + p.bbox.max_x) * 0.5,
                (p.bbox.min_y + p.bbox.max_y) * 0.5,
            )
    out: list[ComponentBox] = []
    missing: list[str] = []
    stale: list[dict[str, Any]] = []
    for comp in comp_list:
        fr = frame_by_ref.get(comp.ref)
        if fr is None or not fr.get("body_mm"):
            missing.append(comp.ref)
            out.append(comp)
            continue
        worst = 0.0
        for p in fr.get("pads") or []:
            lc = live_pad_center.get((comp.ref, str(p.get("number"))))
            if lc is None:
                continue
            cx, cy = p.get("center_mm") or (0.0, 0.0)
            worst = max(worst, math.hypot(lc[0] - cx, lc[1] - cy))
        if worst > tol_mm:
            stale.append({"ref": comp.ref, "padCenterDevMm": round(worst, 3)})
        body = BBox(*[float(v) for v in fr["body_mm"]])
        silk_mm = fr.get("silk_mm")
        silk_box = BBox(*[float(v) for v in silk_mm]) if silk_mm else body
        fp_name = comp.footprint or str(fr.get("footprint") or "")
        out.append(replace(
            comp,
            footprint=fp_name,
            frame=body,
            frame_prims=int(fr.get("body_prims") or 1),
            silk_frame=silk_box,
        ))
    return out, missing, stale


def frames_to_courtyard_inputs(
    frames: Mapping[str, Any],
) -> tuple[list[ComponentBox], BBox | None, list[PadBox], list[str]]:
    """纯离线模式：直接从 ``epcb_reader.extract_body_frames`` 构建器件、板框与真实多边形焊盘。"""
    board_mm = frames.get("board_mm")
    outline = BBox(*[float(v) for v in board_mm]) if board_mm else None
    comps: list[ComponentBox] = []
    pads: list[PadBox] = []
    missing: list[str] = []

    for c in frames.get("components") or []:
        ref = str(c.get("designator") or "?")
        layer = int(c.get("layer") or 1)
        fp_name = str(c.get("footprint") or "")
        body_mm = c.get("body_mm")
        silk_mm = c.get("silk_mm")
        body = BBox(*[float(v) for v in body_mm]) if body_mm else None
        silk = BBox(*[float(v) for v in silk_mm]) if silk_mm else body

        env_pts: list[tuple[float, float]] = []
        for bb_src in (body, silk):
            if bb_src is not None:
                env_pts.extend([(bb_src.min_x, bb_src.min_y), (bb_src.max_x, bb_src.max_y)])

        for p in c.get("pads") or []:
            num = str(p.get("number") or "")
            poly_raw = p.get("poly_mm")
            poly_t = tuple((float(q[0]), float(q[1])) for q in poly_raw) if poly_raw else None
            if poly_t:
                xs = [pt[0] for pt in poly_t]
                ys = [pt[1] for pt in poly_t]
                pbb = BBox(min(xs), min(ys), max(xs), max(ys))
                env_pts.extend([(pbb.min_x, pbb.min_y), (pbb.max_x, pbb.max_y)])
            else:
                cx, cy = p.get("center_mm") or (0.0, 0.0)
                pbb = BBox(float(cx) - 0.1, float(cy) - 0.1, float(cx) + 0.1, float(cy) + 0.1)
            pads.append(PadBox(
                pad_id=f"{ref}.{num}",
                bbox=pbb,
                layer=int(p.get("layer") or 1),
                net=str(p.get("net") or ""),
                ref=ref,
                pad_number=num,
                poly=poly_t,
            ))

        if env_pts:
            overall = BBox(
                min(pt[0] for pt in env_pts),
                min(pt[1] for pt in env_pts),
                max(pt[0] for pt in env_pts),
                max(pt[1] for pt in env_pts),
            )
        else:
            cx_m, cy_m = float(c.get("x_mm") or 0.0), float(c.get("y_mm") or 0.0)
            overall = BBox(cx_m - 0.25, cy_m - 0.25, cx_m + 0.25, cy_m + 0.25)

        if body is None:
            missing.append(ref)
        comps.append(ComponentBox(
            ref=ref,
            bbox=overall,
            layer=layer,
            cid=ref,
            footprint=fp_name,
            frame=body,
            frame_prims=int(c.get("body_prims") or (1 if body else 0)),
            silk_frame=silk,
        ))

    for fp in frames.get("free_pads") or []:
        bb_raw = fp.get("bbox_mm")
        if not bb_raw:
            continue
        poly_raw = fp.get("poly_mm")
        pads.append(PadBox(
            pad_id=f"free:{fp.get('number')}:{fp.get('net')}",
            bbox=BBox(*[float(x) for x in bb_raw]),
            layer=int(fp.get("layer") or 12),
            net=str(fp.get("net") or ""),
            ref="",
            pad_number=str(fp.get("number") or ""),
            poly=tuple((float(q[0]), float(q[1])) for q in poly_raw) if poly_raw else None,
        ))

    return comps, outline, pads, missing


def audit_courtyard(
    components: Iterable[ComponentBox],
    board_outline: BBox | None = None,
    silk_labels: Iterable[SilkLabel] = (),
    *,
    pads: Iterable[PadBox] = (),
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
    min_edge_mm: float = DEFAULT_MIN_EDGE_MM,
    min_silk_gap_mm: float = DEFAULT_MIN_SILK_GAP_MM,
    strict: bool = False,
    body: bool = False,
    body_shrink_mm: float = 0.0,
    min_copper_mm: float = DEFAULT_MIN_COPPER_MM,
    silk_box: bool = False,
    min_silk_box_mm: float = DEFAULT_MIN_SILK_BOX_MM,
) -> Verdict:
    """执行真实外框（Courtyard）、板边距、丝印冲突与丝印压焊盘（DFM）审计。

    ``body=True`` 时以封装丝印框（每侧内缩 ``body_shrink_mm``）作为本体，并加查 CY6/CY7。
    """
    comps = list(components)
    silks = list(silk_labels)
    pad_list = list(pads)
    v = Verdict(check="courtyard")

    if not comps:
        return v.add_unknown("CY0 没有任何带包围盒的器件数据")

    # 本体模式：封装丝印框替代整体外框；无丝印框的器件退回整体外框
    comps_bbox = comps
    comps_true = comps          # 真实本体，不含 --margin 外扩，供 CY7/CY9 使用
    body_no_frame: list[str] = []
    if body:
        effective: list[ComponentBox] = []
        true_body: list[ComponentBox] = []
        for c in comps:
            if c.frame is None:
                body_no_frame.append(c.ref)
                effective.append(c)
                true_body.append(c)
            else:
                effective.append(replace(c, bbox=_inset(c.frame, body_shrink_mm)))
                true_body.append(replace(c, bbox=c.frame))
        comps_true = true_body
        comps = effective
    if body and len(body_no_frame) == len(comps):
        return v.add_unknown(
            "CY6 所有器件都没有本体框（实时扩展 API 不提供封装内部丝印）；"
            "请改用 `lceda body` 从保存后的 .epcb2 读 layer48 器件外形"
        )

    collisions, tight_gaps, min_pair_gap = pairwise_boxes(comps, min_gap_mm)
    label = "本体框" if body else "器件外框"
    collisions_bbox: list[dict[str, Any]] = []
    tight_gaps_bbox: list[dict[str, Any]] = []
    if body:
        collisions_bbox, tight_gaps_bbox, _ = pairwise_boxes(comps_bbox, min_gap_mm)

    for c in collisions[:20]:
        v.add_fatal(
            f"CY1 {label}碰撞：{c['a']} ↔ {c['b']}（gap={c['gapMm']:.3f}mm <= 0）"
        )
    if len(collisions) > 20:
        v.add_fatal(f"CY1 另有 {len(collisions) - 20} 对{label}碰撞")

    for t in tight_gaps[:20]:
        msg = (
            f"CY2 {label}间距过紧：{t['a']} ↔ {t['b']}"
            f"（gap={t['gapMm']:.3f}mm < {min_gap_mm:.2f}mm）"
        )
        if strict:
            v.add_fatal(msg)
        else:
            v.add_warn(msg)
    if len(tight_gaps) > 20:
        extra = f"CY2 另有 {len(tight_gaps) - 20} 对{label}间距 < {min_gap_mm:.2f}mm"
        v.add_fatal(extra) if strict else v.add_warn(extra)
    if body_no_frame:
        shown = ", ".join(body_no_frame[:12])
        v.add_warn(
            f"CY6 {len(body_no_frame)} 个器件无丝印框，已退回整体外框：{shown}"
            + (" …" if len(body_no_frame) > 12 else "")
        )

    # 2) 板边安全距
    edge_violations: list[dict[str, Any]] = []
    min_edge_seen: float | None = None
    if board_outline is None:
        v.add_unknown("CY3 缺少板框包围盒（BoardOutline layer=11），无法校验板边安全距")
    else:
        for comp in comps:
            margins = edge_margins_mm(comp.bbox, board_outline)
            m = margins["min"]
            if min_edge_seen is None or m < min_edge_seen:
                min_edge_seen = m
            if m < min_edge_mm:
                edge_violations.append({
                    "ref": comp.ref,
                    "layer": comp.layer,
                    "minMarginMm": m,
                    "sides": margins,
                })
        for ev in edge_violations[:20]:
            m = ev["minMarginMm"]
            if m < 0.0:
                v.add_fatal(
                    f"CY3 器件超出板框：{ev['ref']}（margin={m:.3f}mm < 0）"
                )
            else:
                msg = (
                    f"CY3 板边安全距不足：{ev['ref']}"
                    f"（margin={m:.3f}mm < {min_edge_mm:.2f}mm）"
                )
                v.add_fatal(msg) if strict else v.add_warn(msg)

    # 3) 丝印文字（pcb_PrimitiveString）冲突
    silk_conflicts: list[dict[str, Any]] = []
    for i in range(len(silks)):
        s1 = silks[i]
        for j in range(i + 1, len(silks)):
            s2 = silks[j]
            if not same_side(s1.layer, s2.layer):
                continue
            gap = box_gap_mm(s1.bbox, s2.bbox)
            if gap < min_silk_gap_mm:
                silk_conflicts.append({
                    "kind": "silk-vs-silk",
                    "a": s1.text or s1.sid or f"str#{i}",
                    "b": s2.text or s2.sid or f"str#{j}",
                    "layer": s1.layer,
                    "gapMm": round(gap, 4),
                })
        for comp in comps:
            if s1.parent_ref and s1.parent_ref in (comp.ref, comp.cid):
                continue
            # 自定义独立丝印若文本与该器件位号完全一致（如隐藏默认位号后手摆 'L1' 在电感顶盖内），
            # 属于本器件位号标注，不由 CY4 误判异件冲突（若压到焊盘仍由下方 CY5 拦截）
            if not s1.parent_ref and s1.text.strip() and s1.text.strip().upper() == comp.ref.strip().upper():
                continue
            if not same_side(s1.layer, comp.layer):
                continue
            gap = box_gap_mm(s1.bbox, comp.bbox)
            if gap <= 0.0:
                silk_conflicts.append({
                    "kind": "silk-vs-comp",
                    "a": s1.text or s1.sid or f"str#{i}",
                    "b": comp.ref,
                    "layer": s1.layer,
                    "gapMm": round(gap, 4),
                })

    for sc in silk_conflicts[:20]:
        msg = (
            f"CY4 丝印冲突（{sc['kind']}）：{sc['a']} ↔ {sc['b']}"
            f"（gap={sc['gapMm']:.3f}mm）"
        )
        v.add_fatal(msg) if strict else v.add_warn(msg)
    if len(silk_conflicts) > 20:
        extra = f"CY4 另有 {len(silk_conflicts) - 20} 处丝印冲突"
        v.add_fatal(extra) if strict else v.add_warn(extra)

    # 4) CY5 丝印文字压同面裸露铜焊盘（阻焊开窗会导致丝印残缺或沾锡虚焊）
    pad_silk_conflicts: list[dict[str, Any]] = []
    for i, s1 in enumerate(silks):
        for pad in pad_list:
            # 焊盘仅在 Top(1) / Bottom(2) / MultiLayer(12) 露铜
            if pad.layer not in (1, 2, 12):
                continue
            if not same_side(s1.layer, pad.layer):
                continue
            gap = box_gap_mm(s1.bbox, pad.bbox)
            if gap < -0.02:
                pad_silk_conflicts.append({
                    "kind": "silk-vs-pad",
                    "silk": s1.text or s1.sid or f"str#{i}",
                    "pad": pad_label(pad),
                    "net": pad.net,
                    "layer": s1.layer,
                    "gapMm": round(gap, 4),
                })

    for pc in pad_silk_conflicts[:20]:
        msg = (
            f"CY5 丝印压裸露焊盘：{pc['silk']} ↔ {pc['pad']}"
            f"（overlap={-pc['gapMm']:.3f}mm）"
        )
        v.add_fatal(msg) if strict else v.add_warn(msg)
    if len(pad_silk_conflicts) > 20:
        extra = f"CY5 另有 {len(pad_silk_conflicts) - 20} 处丝印压焊盘"
        v.add_fatal(extra) if strict else v.add_warn(extra)

    # 5) CY7 异件焊盘落入本体框内（pad-under-body；仅本体模式）
    pad_body_conflicts: list[dict[str, Any]] = []
    pad_body_same_net: list[dict[str, Any]] = []
    body_for_pads = comps_true          # 真实本体，不受 --margin 外扩影响
    # 器件自身的网络集合：焊盘压在同网的异件本体上属于设计意图
    # （如相线出线盘压在 MOS 漏极焊盘上、封装本体本来就在自己焊盘上方），
    # 不算电气冲突，但单独列出保留可见性。
    comp_nets: dict[str, set[str]] = {}
    for p in pad_list:
        if p.ref and p.net:
            comp_nets.setdefault(p.ref, set()).add(p.net)
    if body:
        if not pad_list:
            v.add_unknown("CY7 本体模式未采集到焊盘，无法检查焊盘压入本体框")
        for pad in pad_list:
            # 焊盘仅在 Top(1) / Bottom(2) / MultiLayer(12) 露铜
            if pad.layer not in (1, 2, 12):
                continue
            for c in body_for_pads:
                if pad.ref and pad.ref == c.ref:
                    continue
                if not same_side(pad.layer, c.layer):
                    continue
                if box_gap_mm(pad.bbox, c.bbox) >= 0.0:
                    continue
                if pad.poly:
                    hit = polys_overlap(pad.poly, rect_poly(c.bbox))
                else:
                    hit = True
                if not hit:
                    continue
                rec = {
                    "kind": "pad-under-body",
                    "pad": pad_label(pad),
                    "ref": c.ref,
                    "net": pad.net,
                    "layer": pad.layer,
                    "sameNet": bool(pad.net and pad.net in comp_nets.get(c.ref, ())),
                    "overlapMm": round(bbox_penetration_mm(pad.bbox, c.bbox), 4),
                }
                (pad_body_same_net if rec["sameNet"] else pad_body_conflicts).append(rec)

    for pc in pad_body_conflicts[:20]:
        v.add_fatal(
            f"CY7 焊盘压入异器件本体：{pc['pad']} ↔ {pc['ref']}"
            f"（重叠 ≤{pc['overlapMm']:.3f}mm）"
        )
    if len(pad_body_conflicts) > 20:
        v.add_fatal(f"CY7 另有 {len(pad_body_conflicts) - 20} 处焊盘压入异器件本体")

    # 6) 铜箔间距（本体模式）：焊盘↔焊盘、焊盘↔异件本体
    #    本体只是装配判据，铜才是电气判据。输出**全部**违规项，不只最小值。
    min_pad_gap: float | None = None
    min_pad_gap_pair: list[str] | None = None
    min_pad_body: float | None = None
    min_pad_body_pair: list[str] | None = None
    min_pad_body_same_net: float | None = None
    min_pad_body_same_net_pair: list[str] | None = None
    min_same_ref: float | None = None
    min_same_ref_pair: list[str] | None = None
    pad_pad_viol: list[dict[str, Any]] = []
    pad_pad_tight: list[dict[str, Any]] = []
    pad_body_viol: list[dict[str, Any]] = []
    pad_body_tight: list[dict[str, Any]] = []
    if body:
        copper = [p for p in pad_list if p.layer in (1, 2, 12) and p.bbox]
        copper_is_rect = [_is_axis_aligned_rect(p.poly, p.bbox) for p in copper]
        copper_mask = [_side_mask(p.layer) for p in copper]
        body_mask = [_side_mask(c.layer) for c in body_for_pads]
        tight_cutoff = max(min_copper_mm + 0.35, 0.60)
        for i in range(len(copper)):
            a = copper[i]
            ma = copper_mask[i]
            ab = a.bbox
            a_rect = copper_is_rect[i]
            for j in range(i + 1, len(copper)):
                if not (ma & copper_mask[j]):
                    continue
                b = copper[j]
                bb = b.bbox
                # Fast exact lower-bound prune: bbox gap <= poly gap!
                dx = ab.min_x - bb.max_x if ab.min_x > bb.max_x else (bb.min_x - ab.max_x if bb.min_x > ab.max_x else 0.0)
                dy = ab.min_y - bb.max_y if ab.min_y > bb.max_y else (bb.min_y - ab.max_y if bb.min_y > ab.max_y else 0.0)
                if dx > tight_cutoff or dy > tight_cutoff:
                    if min_pad_gap is not None and min_same_ref is not None and dx > min_pad_gap and dx > min_same_ref:
                        continue
                    if min_pad_gap is not None and min_same_ref is not None and dy > min_pad_gap and dy > min_same_ref:
                        continue
                bg = math.hypot(dx, dy) if (dx > 0.0 or dy > 0.0) else -min(
                    max(0.0, min(ab.max_x, bb.max_x) - max(ab.min_x, bb.min_x)),
                    max(0.0, min(ab.max_y, bb.max_y) - max(ab.min_y, bb.min_y)),
                )
                same_ref = bool(a.ref and a.ref == b.ref)
                if same_ref:
                    if min_same_ref is not None and bg > min_same_ref and bg > tight_cutoff:
                        continue
                else:
                    if min_pad_gap is not None and bg > min_pad_gap and bg > tight_cutoff:
                        continue
                need_poly = (a.poly and b.poly and bg <= tight_cutoff and not (a_rect and copper_is_rect[j]))
                g = poly_gap_mm(a.poly, b.poly) if need_poly else (0.0 if bg < 0.0 else bg)
                same_net = bool(a.net and a.net == b.net)
                la, lb = pad_label(a), pad_label(b)
                rec = {
                    "a": la, "b": lb, "netA": a.net, "netB": b.net,
                    "gapMm": round(g, 4), "sameRef": same_ref, "sameNet": same_net,
                    "layers": [a.layer, b.layer],
                }
                if same_ref:
                    # 同封装邻脚由封装决定，改布局也动不了，单列最小值和清单
                    if min_same_ref is None or g < min_same_ref:
                        min_same_ref, min_same_ref_pair = g, [la, lb]
                    if g <= tight_cutoff:
                        pad_pad_tight.append(rec)
                    continue
                if same_net:
                    if g <= tight_cutoff:
                        pad_pad_tight.append(rec)
                    continue
                if min_pad_gap is None or g < min_pad_gap:
                    min_pad_gap, min_pad_gap_pair = g, [la, lb]
                if g < min_copper_mm:
                    pad_pad_viol.append(rec)
                elif g <= tight_cutoff:
                    pad_pad_tight.append(rec)
        for pi, pad in enumerate(copper):
            mp = copper_mask[pi]
            pb = pad.bbox
            p_rect = copper_is_rect[pi]
            for ci, c in enumerate(body_for_pads):
                if not (mp & body_mask[ci]):
                    continue
                if pad.ref and pad.ref == c.ref:
                    continue
                cb = c.bbox
                dx = pb.min_x - cb.max_x if pb.min_x > cb.max_x else (cb.min_x - pb.max_x if cb.min_x > pb.max_x else 0.0)
                dy = pb.min_y - cb.max_y if pb.min_y > cb.max_y else (cb.min_y - pb.max_y if cb.min_y > pb.max_y else 0.0)
                if dx > tight_cutoff or dy > tight_cutoff:
                    if min_pad_body is not None and min_pad_body_same_net is not None and (dx > max(min_pad_body, min_pad_body_same_net) or dy > max(min_pad_body, min_pad_body_same_net)):
                        continue
                bg = math.hypot(dx, dy) if (dx > 0.0 or dy > 0.0) else -min(
                    max(0.0, min(pb.max_x, cb.max_x) - max(pb.min_x, cb.min_x)),
                    max(0.0, min(pb.max_y, cb.max_y) - max(pb.min_y, cb.min_y)),
                )
                same_net = bool(pad.net and pad.net in comp_nets.get(c.ref, ()))
                if same_net:
                    if min_pad_body_same_net is not None and bg > min_pad_body_same_net and bg > tight_cutoff:
                        continue
                else:
                    if min_pad_body is not None and bg > min_pad_body and bg > tight_cutoff:
                        continue
                need_poly = (pad.poly and bg <= tight_cutoff and not p_rect)
                g = poly_gap_mm(pad.poly, rect_poly(cb)) if need_poly else (0.0 if bg < 0.0 else bg)
                rec = {"pad": pad_label(pad), "ref": c.ref, "net": pad.net,
                       "gapMm": round(g, 4), "sameNet": same_net}
                if same_net:
                    if min_pad_body_same_net is None or g < min_pad_body_same_net:
                        min_pad_body_same_net = g
                        min_pad_body_same_net_pair = [pad_label(pad), c.ref]
                    if g <= tight_cutoff:
                        pad_body_tight.append(rec)
                    continue
                if min_pad_body is None or g < min_pad_body:
                    min_pad_body, min_pad_body_pair = g, [pad_label(pad), c.ref]
                if g < min_copper_mm:
                    pad_body_viol.append(rec)
                elif g <= tight_cutoff:
                    pad_body_tight.append(rec)

        for rec in pad_pad_viol[:10]:
            msg = (f"CY8 焊盘↔焊盘 {rec['gapMm']:.3f}mm < {min_copper_mm:.2f}mm："
                   f"{rec['a']}({rec['netA']}) ↔ {rec['b']}({rec['netB']})")
            v.add_fatal(msg) if strict else v.add_warn(msg)
        if len(pad_pad_viol) > 10:
            extra = f"CY8 另有 {len(pad_pad_viol) - 10} 处焊盘间距 < {min_copper_mm:.2f}mm"
            v.add_fatal(extra) if strict else v.add_warn(extra)
        for rec in pad_body_viol[:10]:
            msg = (f"CY9 焊盘↔异件本体 {rec['gapMm']:.3f}mm < {min_copper_mm:.2f}mm："
                   f"{rec['pad']}({rec['net']}) ↔ {rec['ref']}")
            v.add_fatal(msg) if strict else v.add_warn(msg)
        if len(pad_body_viol) > 10:
            extra = (f"CY9 另有 {len(pad_body_viol) - 10} 处焊盘↔异件本体 "
                     f"< {min_copper_mm:.2f}mm")
            v.add_fatal(extra) if strict else v.add_warn(extra)

    pad_pad_viol.sort(key=lambda r: r["gapMm"])
    pad_pad_tight.sort(key=lambda r: r["gapMm"])
    pad_body_viol.sort(key=lambda r: r["gapMm"])
    pad_body_tight.sort(key=lambda r: r["gapMm"])

    # 7) 正向布局纯黄框门禁（--silk-box）：剔除可隐藏/可移动位号文字后，
    #    强制异件封装 layer3 丝印黄框之间留出 >= min_silk_box_mm 均匀黑缝，且黄框绝不压异件焊盘。
    min_silk_box_gap: float | None = None
    min_silk_box_pair: list[str] | None = None
    silk_box_violations: list[dict[str, Any]] = []
    silk_box_pad_violations: list[dict[str, Any]] = []
    silk_box_co_array: list[dict[str, Any]] = []
    silk_box_same_net_pad: list[dict[str, Any]] = []
    if silk_box:
        body_by_ref = {c.ref: c.bbox for c in comps_true}
        comp_by_ref = {c.ref: c for c in comps_bbox}
        sboxes: list[tuple[ComponentBox, BBox]] = [
            (c, c.silk_frame or c.frame or c.bbox) for c in comps_bbox
        ]
        for i in range(len(sboxes)):
            ca, ba = sboxes[i]
            for j in range(i + 1, len(sboxes)):
                cb, bb = sboxes[j]
                if not same_side(ca.layer, cb.layer):
                    continue
                g = box_gap_mm(ba, bb)
                if abs(g) < 1e-9:
                    g = 0.0
                if is_co_array_header_pair(ca, cb, body_by_ref):
                    if g < min_silk_box_mm:
                        silk_box_co_array.append({
                            "a": ca.ref, "b": cb.ref, "footprint": ca.footprint,
                            "gapMm": round(g, 4),
                        })
                    continue
                if min_silk_box_gap is None or g < min_silk_box_gap:
                    min_silk_box_gap, min_silk_box_pair = g, [ca.ref, cb.ref]
                if g < min_silk_box_mm:
                    push = push_apart_vector_mm(ba, bb, min_silk_box_mm)
                    silk_box_violations.append({
                        "a": ca.ref,
                        "b": cb.ref,
                        "layers": [ca.layer, cb.layer],
                        "gapMm": round(g, 4),
                        "push": push,
                    })

        copper_for_silk = [p for p in pad_list if p.layer in (1, 2, 12) and p.bbox]
        for pad in copper_for_silk:
            p_comp = comp_by_ref.get(pad.ref) if pad.ref else None
            pb = pad.bbox
            for cc, bc in sboxes:
                if pad.ref and pad.ref == cc.ref:
                    continue
                if not same_side(pad.layer, cc.layer):
                    continue
                # Fast exact AABB rejection before expensive polygon overlap check
                if pb.max_x <= bc.min_x or bc.max_x <= pb.min_x or pb.max_y <= bc.min_y or bc.max_y <= pb.min_y:
                    continue
                if p_comp is not None and is_co_array_header_pair(p_comp, cc, body_by_ref):
                    continue
                hit = (polys_overlap(pad.poly, rect_poly(bc)) if pad.poly
                       else True)
                if not hit:
                    continue
                same_net = bool(pad.net and pad.net in comp_nets.get(cc.ref, ()))
                overlap_mm = round(bbox_penetration_mm(pad.bbox, bc), 4)
                if (not pad.ref) and same_net:
                    silk_box_same_net_pad.append({
                        "silkRef": cc.ref,
                        "pad": pad_label(pad),
                        "net": pad.net,
                        "overlapMm": overlap_mm,
                    })
                    continue
                push = push_apart_vector_mm(pad.bbox, bc, max(0.05, min_silk_box_mm * 0.5))
                silk_box_pad_violations.append({
                    "silkRef": cc.ref,
                    "pad": pad_label(pad),
                    "net": pad.net,
                    "sameNet": same_net,
                    "overlapMm": overlap_mm,
                    "push": push,
                })

        silk_box_violations.sort(key=lambda r: r["gapMm"])
        silk_box_pad_violations.sort(key=lambda r: -r["overlapMm"])

        for sv in silk_box_violations[:20]:
            p = sv["push"]
            v.add_fatal(
                f"CY11 纯黄框碰撞/过挤：{sv['a']} ↔ {sv['b']}"
                f"（gap={sv['gapMm']:.3f}mm < {min_silk_box_mm:.2f}mm；"
                f"建议 {sv['b']} 向{p['boardDirB']}推 {p['distMm']:.3f}mm，"
                f"Δ=({p['moveBMm'][0]:+.3f}, {p['moveBMm'][1]:+.3f})mm）"
            )
        if len(silk_box_violations) > 20:
            v.add_fatal(f"CY11 另有 {len(silk_box_violations) - 20} 对纯黄框间距 < {min_silk_box_mm:.2f}mm")

        for spv in silk_box_pad_violations[:20]:
            p = spv["push"]
            v.add_fatal(
                f"CY12 纯黄框压异件焊盘：{spv['silkRef']} 黄框 ↔ {spv['pad']}"
                f"（重叠 ≤{spv['overlapMm']:.3f}mm；"
                f"建议 {spv['silkRef']} 向{p['boardDirB']}推 {p['distMm']:.3f}mm）"
            )
        if len(silk_box_pad_violations) > 20:
            v.add_fatal(f"CY12 另有 {len(silk_box_pad_violations) - 20} 处纯黄框压异件焊盘")

    v.data = {
        "componentCount": len(comps),
        "silkStringCount": len(silks),
        "padCount": len(pad_list),
        "boardOutlineMm": board_outline.to_dict() if board_outline else None,
        "thresholds": {
            "minGapMm": min_gap_mm,
            "minEdgeMm": min_edge_mm,
            "minSilkGapMm": min_silk_gap_mm,
            "strict": strict,
            "body": body,
            "bodyShrinkMm": body_shrink_mm,
            "minCopperMm": min_copper_mm,
            "silkBox": silk_box,
            "minSilkBoxMm": min_silk_box_mm,
        },
        "bodyNoFrame": body_no_frame,
        "collisionsBbox": collisions_bbox,
        "tightGapsBbox": tight_gaps_bbox,
        "minPairwiseGapMm": round(min_pair_gap, 4) if min_pair_gap is not None else None,
        "minPadGapMm": round(min_pad_gap, 4) if min_pad_gap is not None else None,
        "minPadGapPair": min_pad_gap_pair,
        "minPadGapSameRefMm": round(min_same_ref, 4) if min_same_ref is not None else None,
        "minPadGapSameRefPair": min_same_ref_pair,
        "minPadToBodyMm": round(min_pad_body, 4) if min_pad_body is not None else None,
        "minPadToBodyPair": min_pad_body_pair,
        "minPadToBodySameNetMm": (round(min_pad_body_same_net, 4)
                                  if min_pad_body_same_net is not None else None),
        "minPadToBodySameNetPair": min_pad_body_same_net_pair,
        "padPadViolations": pad_pad_viol,
        "padPadTightest": pad_pad_tight[:10],
        "padBodyViolations": pad_body_viol,
        "padBodyTightest": pad_body_tight[:10],
        "minSilkBoxGapMm": round(min_silk_box_gap, 4) if min_silk_box_gap is not None else None,
        "minSilkBoxGapPair": min_silk_box_pair,
        "silkBoxViolations": silk_box_violations,
        "silkBoxPadViolations": silk_box_pad_violations,
        "silkBoxCoArrayExempt": silk_box_co_array,
        "silkBoxSameNetPadOverlaps": silk_box_same_net_pad,
        "minEdgeMarginMm": round(min_edge_seen, 4) if min_edge_seen is not None else None,
        "collisions": collisions,
        "tightGaps": tight_gaps,
        "edgeViolations": edge_violations,
        "silkConflicts": silk_conflicts,
        "padSilkConflicts": pad_silk_conflicts,
        "padBodyConflicts": pad_body_conflicts,
        "padBodySameNetOverlaps": pad_body_same_net,
    }

    if v.fatal:
        v.status = FAIL
    elif v.unknown:
        v.status = "UNKNOWN"
    elif v.warn:
        v.status = PARTIAL
    else:
        v.status = PASS
    return v


def run_layout_check(
    project_path: str | Path,
    *,
    silk_box: bool = True,
    body: bool = True,
    min_gap_mm: float = DEFAULT_MIN_GAP_MM,
    min_silk_box_mm: float = DEFAULT_MIN_SILK_BOX_MM,
    min_edge_mm: float = DEFAULT_MIN_EDGE_MM,
    min_copper_mm: float = DEFAULT_MIN_COPPER_MM,
    strict: bool = False,
) -> dict[str, Any]:
    """Run offline L1 (body) + L2 (pure silk-box) placement gate on any EasyEDA Pro project.

    Returns orthogonal `push` escape vectors for every silk-box collision.
    """
    from .physics.epcb_reader import extract_body_frames

    frames = extract_body_frames(project_path)
    comps, outline, pads, missing = frames_to_courtyard_inputs(frames)
    v = audit_courtyard(
        comps,
        board_outline=outline,
        pads=pads,
        min_gap_mm=min_gap_mm,
        min_edge_mm=min_edge_mm,
        strict=strict,
        body=body,
        min_copper_mm=min_copper_mm,
        silk_box=silk_box,
        min_silk_box_mm=min_silk_box_mm,
    )
    out = v.to_dict()
    out["schema_version"] = "1.0"
    out["source_epcb2"] = frames.get("epcb2")
    out["missing_frames"] = missing
    return out
