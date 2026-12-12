#!/usr/bin/env python3
"""Python ctypes wrapper for pcb_placer_turbo.dll (C++20 Zen-4 AVX-512 + PGO Routability-Aware PCB Placer)."""
from __future__ import annotations

import ctypes
import pathlib
from typing import Any

def find_placer_lib() -> pathlib.Path | None:
    import os
    import sys

    env = os.environ.get("JLC_PLACER_TURBO_LIB")
    ext_order = [".dll", ".so", ".dylib"] if sys.platform == "win32" else (
        [".dylib", ".so", ".dll"] if sys.platform == "darwin" else [".so", ".dylib", ".dll"]
    )
    cands: list[pathlib.Path] = [pathlib.Path(env)] if env else []
    roots = [
        pathlib.Path(__file__).resolve().parents[3] / "native" / "build",
        pathlib.Path(__file__).resolve().parent,
    ]
    for root in roots:
        for ext in ext_order:
            cands.append(root / f"pcb_placer_turbo{ext}")
    for c in cands:
        if c.is_file():
            return c
    return None


# Role flag bitmasks (must match pcb_placer_turbo.cpp)
RF_FIXED        = 1 << 0
RF_ALLOW_ROT90  = 1 << 1
RF_ALLOW_ROT180 = 1 << 2
RF_ALLOW_BOT    = 1 << 3
RF_QFN_SHELF    = 1 << 4
RF_MOS_BARRIER  = 1 << 5
RF_EDGE_CONN    = 1 << 6
RF_NEAR_QFN_OK  = 1 << 7
RF_POFV_SHADOW  = 1 << 8
RF_TWO_PIN      = 1 << 9
RF_MCU_OR_DRV   = 1 << 10
RF_LOCK_LAYER   = 1 << 11

# Net kind codes
NK_POWER_PLANE = 0
NK_POWER_RAIL  = 1
NK_CRIT_GATE   = 2
NK_GATE_BUS    = 3
NK_PHASE_BEMF  = 4
NK_CRIT_PWR    = 5
NK_SIGNAL      = 6


class CostWeights(ctypes.Structure):
    _fields_ = [
        ("w_cy11_overlap", ctypes.c_double),
        ("w_cy11_tight", ctypes.c_double),
        ("w_cy12_pad", ctypes.c_double),
        ("w_m3_hole", ctypes.c_double),
        ("w_edge", ctypes.c_double),
        ("w_mos_tinning", ctypes.c_double),
        ("w_via_shadow", ctypes.c_double),
        ("w_via_shelf", ctypes.c_double),
        ("w_corridor", ctypes.c_double),
        ("w_hpwl", ctypes.c_double),
        ("w_crit_loop", ctypes.c_double),
        ("w_crossing", ctypes.c_double),
        ("w_pwr_barrier", ctypes.c_double),
        ("w_rudy_overflow", ctypes.c_double),
        ("w_rudy_peak", ctypes.c_double),
        ("w_self_cross", ctypes.c_double),
        ("w_anchor_drift", ctypes.c_double),
        ("min_silk_gap", ctypes.c_double),
        ("min_edge_margin", ctypes.c_double),
        ("rudy_cap", ctypes.c_double),
    ]


class AuditReport(ctypes.Structure):
    _fields_ = [
        ("total_energy", ctypes.c_double),
        ("weighted_hpwl_mm", ctypes.c_double),
        ("signal_hpwl_mm", ctypes.c_double),
        ("min_cy11_gap_mm", ctypes.c_double),
        ("cy11_violations", ctypes.c_int),
        ("cy11_overlaps", ctypes.c_int),
        ("cy12_pad_violations", ctypes.c_int),
        ("min_pad_gap_mm", ctypes.c_double),
        ("m3_violations", ctypes.c_int),
        ("min_m3_margin_mm", ctypes.c_double),
        ("edge_violations", ctypes.c_int),
        ("min_edge_margin_mm", ctypes.c_double),
        ("mos_tinning_violations", ctypes.c_int),
        ("via_shadow_violations", ctypes.c_int),
        ("min_qfn_shelf_mm", ctypes.c_double),
        ("via_shelf_violations", ctypes.c_int),
        ("corridor_violations", ctypes.c_int),
        ("ratline_crossings", ctypes.c_int),
        ("power_barrier_crossings", ctypes.c_int),
        ("two_pin_self_crossings", ctypes.c_int),
        ("rudy_peak", ctypes.c_double),
        ("rudy_overflow_sum", ctypes.c_double),
        ("crit_loop_excess_mm", ctypes.c_double),
        ("max_sym180_err_mm", ctypes.c_double),
        ("elapsed_ms", ctypes.c_double),
        ("evals_per_sec", ctypes.c_double),
        ("total_evals", ctypes.c_int64),
        ("hard_feasible", ctypes.c_int),
    ]

    def to_dict(self) -> dict[str, Any]:
        return {f[0]: getattr(self, f[0]) for f in self._fields_}


class MstEdgeOut(ctypes.Structure):
    _fields_ = [
        ("x1", ctypes.c_float),
        ("y1", ctypes.c_float),
        ("x2", ctypes.c_float),
        ("y2", ctypes.c_float),
        ("net_id", ctypes.c_int32),
        ("net_kind", ctypes.c_int32),
        ("crosses_other", ctypes.c_int32),
        ("crosses_barrier", ctypes.c_int32),
    ]


_LIB = None


def _load_lib() -> ctypes.CDLL:
    global _LIB
    if _LIB is not None:
        return _LIB
    dll = find_placer_lib()
    if dll is None:
        raise FileNotFoundError(
            "Native C++20 placer library not built. Run `python native/build.py` to compile pcb_placer_turbo.cpp."
        )
    lib = ctypes.CDLL(str(dll))
    lib.pl_create.argtypes = [ctypes.c_float, ctypes.c_float, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.pl_create.restype = ctypes.c_void_p

    lib.pl_destroy.argtypes = [ctypes.c_void_p]
    lib.pl_destroy.restype = None

    lib.pl_set_weights.argtypes = [ctypes.c_void_p, ctypes.POINTER(CostWeights)]
    lib.pl_set_weights.restype = None

    lib.pl_set_component.argtypes = [
        ctypes.c_void_p, ctypes.c_int,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
        ctypes.c_float,
        ctypes.c_int, ctypes.c_uint32,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
        ctypes.c_float, ctypes.c_float, ctypes.c_int, ctypes.c_int,
    ]
    lib.pl_set_component.restype = None

    lib.pl_set_pad.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
        ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_int,
    ]
    lib.pl_set_pad.restype = None

    lib.pl_set_net.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_float, ctypes.c_float,
        ctypes.c_int, ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
    ]
    lib.pl_set_net.restype = None

    lib.pl_add_m3_hole.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float]
    lib.pl_add_m3_hole.restype = None

    lib.pl_add_corridor.argtypes = [
        ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float,
        ctypes.c_uint32, ctypes.c_uint32,
    ]
    lib.pl_add_corridor.restype = None

    lib.pl_add_cluster.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int32)]
    lib.pl_add_cluster.restype = None

    lib.pl_finalize_model.argtypes = [ctypes.c_void_p]
    lib.pl_finalize_model.restype = None

    lib.pl_audit_exact.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(AuditReport),
    ]
    lib.pl_audit_exact.restype = None

    lib.pl_get_rudy_and_edges.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ctypes.POINTER(ctypes.c_float), ctypes.POINTER(MstEdgeOut), ctypes.c_int,
    ]
    lib.pl_get_rudy_and_edges.restype = ctypes.c_int

    lib.pl_optimize.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ctypes.c_int, ctypes.c_int, ctypes.c_uint64,
        ctypes.POINTER(AuditReport),
    ]
    lib.pl_optimize.restype = None

    lib.pl_bench_conflict_scan.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_int32), ctypes.POINTER(ctypes.c_int32),
        ctypes.c_int,
    ]
    lib.pl_bench_conflict_scan.restype = ctypes.c_double

    _LIB = lib
    return lib


class TurboPlacer:
    """High-level safe wrapper managing PlacerCtx lifecycle and numpy/ctypes buffers."""

    def __init__(self, w: float, h: float, n_comps: int, n_pads: int, n_nets: int):
        self.lib = _load_lib()
        self.n_comps = n_comps
        self.ctx = self.lib.pl_create(w, h, n_comps, n_pads, n_nets)
        if not self.ctx:
            raise RuntimeError("pl_create failed")

    def close(self) -> None:
        if getattr(self, "ctx", None):
            self.lib.pl_destroy(self.ctx)
            self.ctx = None

    def __del__(self) -> None:
        self.close()

    def set_weights(self, w: CostWeights) -> None:
        self.lib.pl_set_weights(self.ctx, ctypes.byref(w))

    def set_component(
        self, cid: int, lx0: float, lx1: float, ly0: float, ly1: float,
        vs_n: float, vs_s: float, vs_e: float, vs_w: float,
        shadow_expand: float, sym_partner: int, role_flags: int,
        ax0: float, ax1: float, ay0: float, ay1: float,
        init_x: float, init_y: float, init_rot_idx: int, init_lyr_idx: int,
    ) -> None:
        self.lib.pl_set_component(
            self.ctx, cid, lx0, lx1, ly0, ly1, vs_n, vs_s, vs_e, vs_w,
            shadow_expand, sym_partner, role_flags, ax0, ax1, ay0, ay1,
            init_x, init_y, init_rot_idx, init_lyr_idx,
        )

    def set_pad(self, pad_id: int, comp_id: int, lx: float, ly: float, lw: float, lh: float, is_th: bool) -> None:
        self.lib.pl_set_pad(self.ctx, pad_id, comp_id, lx, ly, lw, lh, 1 if is_th else 0)

    def set_net(self, net_id: int, kind: int, weight: float, max_loop_mm: float, comp_ids: list[int], pad_ids: list[int]) -> None:
        n = len(comp_ids)
        c_arr = (ctypes.c_int32 * n)(*comp_ids)
        p_arr = (ctypes.c_int32 * n)(*pad_ids)
        self.lib.pl_set_net(self.ctx, net_id, kind, weight, max_loop_mm, n, c_arr, p_arr)

    def add_m3_hole(self, x: float, y: float, r: float) -> None:
        self.lib.pl_add_m3_hole(self.ctx, x, y, r)

    def add_corridor(self, x0: float, x1: float, y0: float, y1: float, layer_mask: int, exempt_role_mask: int = 0) -> None:
        self.lib.pl_add_corridor(self.ctx, x0, x1, y0, y1, layer_mask, exempt_role_mask)

    def add_cluster(self, member_ids: list[int]) -> None:
        arr = (ctypes.c_int32 * len(member_ids))(*member_ids)
        self.lib.pl_add_cluster(self.ctx, len(member_ids), arr)

    def finalize(self) -> None:
        self.lib.pl_finalize_model(self.ctx)

    def _to_arrays(self, xs, ys, rots, lyrs):
        n = self.n_comps
        ax = (ctypes.c_float * n)(*xs)
        ay = (ctypes.c_float * n)(*ys)
        ar = (ctypes.c_int32 * n)(*rots)
        al = (ctypes.c_int32 * n)(*lyrs)
        return ax, ay, ar, al

    def audit(self, xs, ys, rots, lyrs) -> AuditReport:
        ax, ay, ar, al = self._to_arrays(xs, ys, rots, lyrs)
        rep = AuditReport()
        self.lib.pl_audit_exact(self.ctx, ax, ay, ar, al, ctypes.byref(rep))
        return rep

    def get_rudy_and_edges(self, xs, ys, rots, lyrs):
        ax, ay, ar, al = self._to_arrays(xs, ys, rots, lyrs)
        rudy = (ctypes.c_float * 1024)()
        edges = (MstEdgeOut * 1024)()
        n_e = self.lib.pl_get_rudy_and_edges(self.ctx, ax, ay, ar, al, rudy, edges, 1024)
        rudy_grid = [[float(rudy[r * 32 + c]) for c in range(32)] for r in range(32)]
        edge_list = [
            {
                "x1": float(edges[i].x1), "y1": float(edges[i].y1),
                "x2": float(edges[i].x2), "y2": float(edges[i].y2),
                "net_id": int(edges[i].net_id), "net_kind": int(edges[i].net_kind),
                "crosses_other": int(edges[i].crosses_other),
                "crosses_barrier": int(edges[i].crosses_barrier),
            }
            for i in range(n_e)
        ]
        return rudy_grid, edge_list

    def optimize(self, xs, ys, rots, lyrs, n_threads: int = 6, iters_per_thread: int = 250000, seed: int = 42):
        ax, ay, ar, al = self._to_arrays(xs, ys, rots, lyrs)
        rep = AuditReport()
        self.lib.pl_optimize(self.ctx, ax, ay, ar, al, n_threads, iters_per_thread, seed, ctypes.byref(rep))
        return list(ax), list(ay), list(ar), list(al), rep

    def bench_conflict_scan(self, xs, ys, rots, lyrs, n_scans: int = 200000) -> float:
        ax, ay, ar, al = self._to_arrays(xs, ys, rots, lyrs)
        return float(self.lib.pl_bench_conflict_scan(self.ctx, ax, ay, ar, al, n_scans))
