"""Read-only EasyEDA Pro `.esch2` schematic parser (pure Python, zero dependencies).

Extracts a pin-level netlist from schematic pages so it can be reconciled against
the PCB netlist produced by :mod:`jlc_xray_guard.epcb_parser`.

Format facts (verified against three real fixtures):
- `.esch2` is a multi-document journal: `DOCHEAD` opens each SYMBOL / DEVICE /
  FOOTPRINT / SCH_PAGE section, ids are scoped per document.
- `COMPONENT` carries `ATTR("Symbol")` == the target `SYMBOL` document `uuid`.
- Net names live in `ATTR key="NET"` on `WIRE` records, plus `ATTR key="Name"`
  on one-pin `NetFlag` / `NetPort` components. `TEXT` primitives are annotation
  only and are never treated as net names.
- A component pin's electrical end is its symbol-local `(x, y)` (mils), placed by
  `world = component.xy + Rot_ccw(angle) * (mirror_x ? -x : x, y)`.
"""
from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path
from typing import Any

from .epcb_parser import parse_edoc_sections_from_text, replay_live_records

MIL_TO_MM = 0.0254
SNAP_UNIT = 10  # 0.1 mil integer keys
TOL_UNITS = 5  # 0.5 mil geometric tolerance
GRID_MIL = 50.0


def _attr_map(live: list[tuple[dict[str, Any], Any]]) -> dict[str, dict[str, str]]:
    attrs: dict[str, dict[str, str]] = {}
    for h, b in live:
        if h.get("type") != "ATTR" or not isinstance(b, dict):
            continue
        parent = b.get("parentId")
        if parent is None:
            continue
        attrs.setdefault(str(parent), {})[str(b.get("key"))] = str(b.get("value") or "")
    return attrs


def _symbol_pins(section: dict[str, Any]) -> list[dict[str, Any]]:
    live = replay_live_records(section["records"])
    attrs = _attr_map(live)
    pins: list[dict[str, Any]] = []
    for h, b in live:
        if h.get("type") != "PIN" or not isinstance(b, dict):
            continue
        meta = attrs.get(str(h["id"]), {})
        pins.append({
            "id": str(h["id"]),
            "num": meta.get("Pin Number", ""),
            "name": meta.get("Pin Name", ""),
            "x": float(b.get("x", 0.0)),
            "y": float(b.get("y", 0.0)),
        })
    return pins


def _pin_world(cx: float, cy: float, angle: float, mirror: bool,
               px: float, py: float) -> tuple[float, float]:
    if mirror:
        px = -px
    t = math.radians(angle)
    c, s = math.cos(t), math.sin(t)
    return cx + px * c - py * s, cy + px * s + py * c


class _DSU:
    """Union-find over snapped integer point keys (0.1 mil)."""

    def __init__(self) -> None:
        self.parent: dict[tuple[int, int], tuple[int, int]] = {}

    def add(self, key: tuple[int, int]) -> None:
        self.parent.setdefault(key, key)

    def find(self, key: tuple[int, int]) -> tuple[int, int]:
        root = key
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[key] != root:
            self.parent[key], key = root, self.parent[key]
        return root

    def union(self, a: tuple[int, int], b: tuple[int, int]) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _key(x: float, y: float) -> tuple[int, int]:
    return (int(round(x * SNAP_UNIT)), int(round(y * SNAP_UNIT)))


def _grid_cells(x1: float, y1: float, x2: float, y2: float) -> set[tuple[int, int]]:
    cells: set[tuple[int, int]] = set()
    length = math.hypot(x2 - x1, y2 - y1)
    steps = max(1, int(length / (GRID_MIL * 0.5)))
    for i in range(steps + 1):
        t = i / steps
        cells.add((int(math.floor((x1 + (x2 - x1) * t) / GRID_MIL)),
                   int(math.floor((y1 + (y2 - y1) * t) / GRID_MIL))))
    return cells


def _dist_pt_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    l2 = vx * vx + vy * vy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / l2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _page_netlist(section: dict[str, Any], symbols: dict[str, list[dict[str, Any]]],
                  page_name: str) -> dict[str, Any]:
    live = replay_live_records(section["records"])
    attrs = _attr_map(live)

    wire_net = {
        str(h["id"]): attrs.get(str(h["id"]), {}).get("NET", "")
        for h, b in live
        if h.get("type") == "WIRE"
    }

    segments: list[dict[str, Any]] = []
    for h, b in live:
        if h.get("type") != "LINE" or not isinstance(b, dict):
            continue
        group = str(b.get("lineGroup") or "")
        if not group or group not in wire_net:
            continue
        segments.append({
            "net": wire_net[group],
            "x1": float(b.get("startX", 0.0)),
            "y1": float(b.get("startY", 0.0)),
            "x2": float(b.get("endX", 0.0)),
            "y2": float(b.get("endY", 0.0)),
        })

    dsu = _DSU()
    for seg in segments:
        k1, k2 = _key(seg["x1"], seg["y1"]), _key(seg["x2"], seg["y2"])
        dsu.add(k1)
        dsu.add(k2)
        dsu.union(k1, k2)

    pins: list[dict[str, Any]] = []
    net_flags: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []

    for h, b in live:
        if h.get("type") != "COMPONENT" or not isinstance(b, dict):
            continue
        meta = attrs.get(str(h["id"]), {})
        sym_pins = symbols.get(str(meta.get("Symbol") or ""))
        if sym_pins is None:
            continue
        cx, cy = float(b.get("x", 0.0)), float(b.get("y", 0.0))
        angle = float(b.get("rotation", 0.0) or 0.0)
        mirror = bool(b.get("isMirror"))
        ref = str(meta.get("Designator") or "").strip()

        if not ref:
            # NetFlag / NetPort: exactly one pin plus an explicit Name.
            if len(sym_pins) == 1 and meta.get("Name"):
                px, py = _pin_world(cx, cy, angle, mirror, sym_pins[0]["x"], sym_pins[0]["y"])
                key = _key(px, py)
                dsu.add(key)
                net_flags.append({"name": str(meta["Name"]), "x_mil": px, "y_mil": py, "page": page_name})
            continue

        if str(meta.get("Convert to PCB") or "").lower() == "no":
            continue

        components.append({"ref": ref, "page": page_name,
                           "x_mil": cx, "y_mil": cy, "rotation": angle, "mirror": mirror})
        for pin in sym_pins:
            px, py = _pin_world(cx, cy, angle, mirror, pin["x"], pin["y"])
            key = _key(px, py)
            dsu.add(key)
            pins.append({
                "ref": ref, "num": str(pin["num"]), "name": str(pin["name"]),
                "x_mil": px, "y_mil": py, "page": page_name, "_key": key,
            })

    # T-junctions: a point sitting on another segment joins that segment.
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, seg in enumerate(segments):
        for cell in _grid_cells(seg["x1"], seg["y1"], seg["x2"], seg["y2"]):
            grid[cell].append(idx)

    for key in list(dsu.parent.keys()):
        x, y = key[0] / SNAP_UNIT, key[1] / SNAP_UNIT
        cx = int(math.floor(x / GRID_MIL))
        cy = int(math.floor(y / GRID_MIL))
        checked: set[int] = set()
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for idx in grid.get((cx + dx, cy + dy), ()):
                    if idx in checked:
                        continue
                    checked.add(idx)
                    seg = segments[idx]
                    if _dist_pt_seg(x, y, seg["x1"], seg["y1"], seg["x2"], seg["y2"]) <= TOL_UNITS / SNAP_UNIT:
                        dsu.union(key, _key(seg["x1"], seg["y1"]))

    labels: dict[tuple[int, int], str] = {}
    ambiguous: set[tuple[int, int]] = set()

    def _label(key: tuple[int, int], net: str) -> None:
        if not net:
            return
        root = dsu.find(key)
        current = labels.get(root)
        if current is None:
            labels[root] = net
        elif current != net:
            ambiguous.add(root)

    for seg in segments:
        _label(_key(seg["x1"], seg["y1"]), seg["net"])
    for flag in net_flags:
        _label(_key(flag["x_mil"], flag["y_mil"]), flag["name"])

    for pin in pins:
        root = dsu.find(pin["_key"])
        pin["net"] = "" if root in ambiguous else labels.get(root, "")
        pin["x_mm"] = round(pin["x_mil"] * MIL_TO_MM, 4)
        pin["y_mm"] = round(pin["y_mil"] * MIL_TO_MM, 4)
        del pin["_key"]

    return {
        "page": page_name,
        "components": components,
        "pins": pins,
        "net_flags": [{"name": f["name"], "x_mm": round(f["x_mil"] * MIL_TO_MM, 4),
                       "y_mm": round(f["y_mil"] * MIL_TO_MM, 4), "page": f["page"]} for f in net_flags],
        "segments": len(segments),
        "ambiguous_nets": len(ambiguous),
    }


def extract_sch_from_path(path: str | Path) -> dict[str, Any]:
    """Parse a single `.esch2` page into a pin-level netlist."""
    p = Path(path)
    sections = parse_edoc_sections_from_text(p.read_text(encoding="utf-8"))
    symbols = {str(s["uuid"]): _symbol_pins(s) for s in sections if s.get("docType") == "SYMBOL"}
    page = next((s for s in sections if s.get("docType") == "SCH_PAGE"), None)
    if page is None:
        raise ValueError(f"No SCH_PAGE document in {p.name}")
    return _page_netlist(page, symbols, p.stem)


def extract_project_sch(project_dir: str | Path) -> dict[str, Any]:
    """Parse every `.esch2` page of a project and merge the pin-level netlist."""
    root = Path(project_dir)
    if root.is_file():
        root = root.parent
    files = sorted(root.glob("sch/**/*.esch2")) or sorted(root.glob("**/*.esch2"))
    if not files:
        raise FileNotFoundError(f"No .esch2 found under {root}")

    pages = [extract_sch_from_path(f) for f in files]
    pins: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    for page in pages:
        pins.extend(page["pins"])
        components.extend(page["components"])

    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for pin in pins:
        key = (pin["ref"], pin["num"])
        existing = merged.get(key)
        if existing is None:
            merged[key] = pin
        elif not existing.get("net") and pin.get("net"):
            # Multi-page duplicate pin: keep the first geometry, adopt the net
            # that actually resolved on another page.
            merged[key] = pin

    return {
        "meta": {
            "pages": [p["page"] for p in pages],
            "files": len(files),
            "components": len({c["ref"] for c in components}),
            "pins": len(merged),
            "ambiguous_nets": sum(p["ambiguous_nets"] for p in pages),
        },
        "components": components,
        "pins": list(merged.values()),
        "net_flags": [f for p in pages for f in p["net_flags"]],
    }
