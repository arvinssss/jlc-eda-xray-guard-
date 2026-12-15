"""Optional C++20 AVX-512 native acceleration layer for `jlc-eda-xray-guard`.

All pure-Python audit, isomorphism, schematic diff, and X-Ray studio features work
without compiling native code. Building `native/build.py` unlocks sub-10 ms C++20
SIMD continuous clearance audits, 4-plane morphological pour neck-down checks,
octilinear PathFinder / push-and-shove routing, and AVX-512 SA placement.
"""
from __future__ import annotations

import math
import time
from typing import Any

from .pcb_placer_turbo import (
    AuditReport,
    CostWeights,
    MstEdgeOut,
    TurboPlacer,
    find_placer_lib,
)
from .pcb_turbo import (
    CAuditViol,
    CFill,
    CJob,
    CLine,
    CPad,
    CPourAudit,
    CVia,
    NativeBoardSync,
    audit_board,
    audit_pours,
    find_turbo_lib,
)


def native_status() -> dict[str, Any]:
    """Report whether the compiled C++20 native engines are available."""
    turbo = find_turbo_lib()
    placer = find_placer_lib()
    return {
        "pcb_turbo_available": turbo is not None,
        "pcb_turbo_path": str(turbo) if turbo else None,
        "pcb_placer_available": placer is not None,
        "pcb_placer_path": str(placer) if placer else None,
        "ready": turbo is not None and placer is not None,
    }


class _ExtractedBoardCtx:
    """Adapter bridging `epcb_parser.extract_from_path()` output into `pcb_turbo`."""

    def __init__(self, board: dict[str, Any]) -> None:
        outline = board.get("outline") or []
        if outline:
            xs = [float(p[0]) for p in outline]
            ys = [float(p[1]) for p in outline]
            ox, oy = min(xs), min(ys)
            self.board_w = max(xs) - ox
            self.board_h = max(ys) - oy
        else:
            ox, oy = 0.0, 0.0
            self.board_w = float(board.get("meta", {}).get("widthMm", 100.0))
            self.board_h = float(board.get("meta", {}).get("heightMm", 100.0))

        self.m3_holes: list[tuple[float, float]] = []
        self.all_pads: list[tuple[str, str, str, float, float, float, float, int]] = []
        for p in board.get("pads") or []:
            px = float(p["x"]) - ox
            py = float(p["y"]) - oy
            poly = p.get("poly") or []
            if len(poly) >= 3:
                pxs = [float(pt[0]) - ox for pt in poly]
                pys = [float(pt[1]) - oy for pt in poly]
                pw = max(pxs) - min(pxs)
                ph = max(pys) - min(pys)
            else:
                pw = float(p.get("w", 0.4))
                ph = float(p.get("h", 0.4))
            hole = float(p.get("hole", 0.0))
            ref = str(p.get("ref") or "")
            if ref.upper() == "BOARD" and hole >= 2.0:
                self.m3_holes.append((px, py))
                continue
            self.all_pads.append((
                ref,
                str(p.get("num") or ""),
                str(p.get("net") or ""),
                px, py, pw, ph,
                int(p.get("layer", 1)),
            ))

        self.vias: list[dict[str, Any]] = [
            {
                "x": float(v["x"]) - ox,
                "y": float(v["y"]) - oy,
                "hole": float(v.get("hole", 0.2)),
                "dia": float(v.get("d", 0.4)),
                "net": str(v.get("net") or ""),
                "tag": "",
            }
            for v in (board.get("vias") or [])
        ]

        self.lines: list[dict[str, Any]] = [
            {
                "x1": float(ln["x1"]) - ox,
                "y1": float(ln["y1"]) - oy,
                "x2": float(ln["x2"]) - ox,
                "y2": float(ln["y2"]) - oy,
                "w": float(ln.get("w", 0.2)),
                "layer": int(ln.get("layer", 1)),
                "net": str(ln.get("net") or ""),
                "tag": "",
            }
            for ln in (board.get("lines") or [])
        ]

        self.fills: list[dict[str, Any]] = []
        for fl in board.get("fills") or []:
            if fl.get("isMask"):
                continue
            poly = fl.get("poly") or []
            if len(poly) < 3:
                continue
            fxs = [float(pt[0]) - ox for pt in poly]
            fys = [float(pt[1]) - oy for pt in poly]
            self.fills.append({
                "x0": min(fxs), "y0": min(fys),
                "x1": max(fxs), "y1": max(fys),
                "layer": int(fl.get("layer", 1)),
                "net": str(fl.get("net") or ""),
            })


def auto_detect_plane_nets(board: dict[str, Any]) -> tuple[str, str]:
    """Infer primary ground and power plane net names for arbitrary PCB designs.

    Works across power supplies (PGND / VIN_48V / VOUT), MCU boards (GND / +3V3 / VCC),
    BMS packs, industrial boards, and motor drivers without hardcoding any project names.
    """
    from collections import Counter

    fanout: Counter[str] = Counter()
    for p in board.get("pads") or []:
        n = str(p.get("net") or "").strip()
        if n:
            fanout[n] += 1
    for v in board.get("vias") or []:
        n = str(v.get("net") or "").strip()
        if n:
            fanout[n] += 1

    pours = board.get("pours") or []
    fills = [f for f in (board.get("fills") or []) if not f.get("isMask")]
    all_pour_items = list(pours) + list(fills)

    def _is_gnd(name: str) -> bool:
        u = name.upper()
        return u in {"GND", "PGND", "AGND", "DGND", "VSS", "GNDA", "GNDD", "GND_PWR"} or "GND" in u or u.endswith("VSS")

    def _is_pwr(name: str) -> bool:
        u = name.upper()
        if _is_gnd(u):
            return False
        tokens = ("VBAT", "VIN", "VOUT", "VBUS", "VCC", "VDD", "VSYS", "+3V3", "+5V", "+12V", "+24V", "+48V", "3V3", "3.3V", "5V", "12V", "24V", "48V")
        return any(tok in u for tok in tokens)

    # 1. Ground plane: prefer exact GND -> PGND/VSS -> highest-fanout pour containing GND
    gnd_cands: list[str] = []
    for item in all_pour_items:
        n = str(item.get("net") or "").strip()
        if n and _is_gnd(n):
            gnd_cands.append(n)
    if not gnd_cands:
        gnd_cands = [n for n in fanout if _is_gnd(n)]

    gnd_net = ""
    if gnd_cands:
        uniq = sorted(set(gnd_cands), key=lambda n: (0 if n.upper() == "GND" else (1 if n.upper() in {"PGND", "VSS"} else 2), -fanout[n], n))
        gnd_net = uniq[0]

    # 2. Primary power plane: prefer inner-layer (layer >= 15) non-GND pour -> any non-GND pour -> power-rail net
    inner_pwr = [
        str(item.get("net") or "").strip()
        for item in all_pour_items
        if int(item.get("layer", 0)) >= 15
        and str(item.get("net") or "").strip()
        and str(item.get("net") or "").strip() != gnd_net
        and not _is_gnd(str(item.get("net") or "").strip())
    ]
    any_pwr_pour = [
        str(item.get("net") or "").strip()
        for item in all_pour_items
        if str(item.get("net") or "").strip()
        and str(item.get("net") or "").strip() != gnd_net
        and not _is_gnd(str(item.get("net") or "").strip())
    ]
    pwr_cands = inner_pwr or any_pwr_pour or [n for n in fanout if _is_pwr(n)]
    pwr_net = ""
    if pwr_cands:
        uniq_p = sorted(set(pwr_cands), key=lambda n: (0 if _is_pwr(n) else 1, -fanout[n], n))
        pwr_net = uniq_p[0]

    return gnd_net, pwr_net


def run_native_board_audit(
    board: dict[str, Any],
    *,
    clr_min: float = 0.200,
    wall_min: float = 0.300,
    include_pours: bool = True,
    gnd_net: str | None = None,
    pwr_net: str | None = None,
) -> dict[str, Any]:
    """Run C++20 full-board continuous clearance & morphological pour audit for any board."""
    auto_gnd, auto_pwr = auto_detect_plane_nets(board)
    eff_gnd = auto_gnd if gnd_net is None else gnd_net
    eff_pwr = auto_pwr if pwr_net is None else pwr_net

    ctx = _ExtractedBoardCtx(board)
    ctx._turbo_sync = NativeBoardSync(ctx, board_w=ctx.board_w, board_h=ctx.board_h, m3_holes=ctx.m3_holes)
    ctx._turbo_sync.sync()
    t0 = time.perf_counter()
    try:
        res = audit_board(
            ctx,
            clr_min=clr_min,
            wall_min=wall_min,
            check_fills_vs_all=False,
            check_l3_vbat=bool(eff_pwr),
            check_conn_all=bool(ctx.lines),
            gnd_net=eff_gnd,
            pwr_net=eff_pwr,
        )
        t_board = (time.perf_counter() - t0) * 1000.0
        pours: list[dict[str, Any]] = []
        t_pours = 0.0
        if include_pours:
            tp0 = time.perf_counter()
            pours = audit_pours(ctx, gnd_net=eff_gnd, pwr_net=eff_pwr)
            t_pours = (time.perf_counter() - tp0) * 1000.0
    finally:
        ctx._turbo_sync = None

    total_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "engine": "C++20 SIMD/Native (pcb_turbo)",
        "board_mm": [round(ctx.board_w, 2), round(ctx.board_h, 2)],
        "plane_nets": {"gnd": eff_gnd or None, "power": eff_pwr or None},
        "primitives": {
            "pads": len(ctx.all_pads),
            "vias": len(ctx.vias),
            "lines": len(ctx.lines),
            "fills": len(ctx.fills),
        },
        "clearance_violations": len(res["clr_viol"]),
        "clearance_samples": res["clr_viol"][:20],
        "min_wall_mm": round(res["min_wall"], 4) if math.isfinite(res["min_wall"]) else None,
        "power_plane_disc_vias": len(res["vbat_disc_vias"]),
        "vbat_disc_vias": len(res["vbat_disc_vias"]),
        "unconnected_nets": res["unconn"],
        "pour_planes": pours,
        "audit_board_ms": round(t_board, 2),
        "audit_pours_ms": round(t_pours, 2),
        "elapsed_ms": round(total_ms, 2),
    }


__all__ = [
    "AuditReport",
    "CAuditViol",
    "CFill",
    "CJob",
    "CLine",
    "CPad",
    "CPourAudit",
    "CVia",
    "CostWeights",
    "MstEdgeOut",
    "TurboPlacer",
    "auto_detect_plane_nets",
    "find_placer_lib",
    "find_turbo_lib",
    "native_status",
    "run_native_board_audit",
]
