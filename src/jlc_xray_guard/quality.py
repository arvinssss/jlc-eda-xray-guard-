"""Layout & Routing Excellence Auditor with Mandatory Rebuild-From-Zero Policy.

Pure Python 3.10+ stdlib (zero third-party dependencies). Evaluates structural
placement and routing quality across 6 universal engineering pillars:
  Q1. Signal routing efficiency & detour ratio (catches spaghetti routing / wrong MCU orientation)
  Q2. Point-to-point signal via discipline (catches excessive layer-hopping & via spam)
  Q3. Inner poured reference-plane integrity (catches signal cuts & plane shattering)
  Q4. Critical interface & datasheet span geometry (diff-pair off-axis ESD detours, crystals, buck loops)
  Q5. Routing geometric hygiene & manufacturing chaos (90-deg, acute traps, stubs, overlaps, shorts)
  Q6. Placement courtyard collisions & component congestion

Hard Engineering Rule (`NO_LOCAL_PATCHING_ON_STRUCTURAL_FAILURE`):
  Boards that fail structural layout or routing excellence MUST NOT be locally patched
  (nudging traces/parts on top of a broken floorplan). The engine emits a strict
  `REBUILD_FROM_ZERO` verdict (`allow_local_patch = False`, CLI exit code 2) with
  actionable root-cause rebuild guidance while preserving the frozen schematic.
"""
from __future__ import annotations

import math
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

from .courtyard import run_layout_check
from .epcb_parser import extract_from_path
from .rules_gate import run_board_audit

SCHEMA_VERSION = "1.0"

_POWER_OR_BUS_TOKENS = (
    "GND", "PGND", "AGND", "DGND", "VBAT", "VIN", "VOUT", "VBUS", "VCC", "VDD",
    "3V3", "5V", "9V", "10V", "12V", "24V", "PWR", "BAT", "PHASE", "MOTOR",
    "SHUNT", "CURR", "TLM", "VDRV", "VMOT",
)
_HS_SIGNAL_TOKENS = (
    "SPI", "SCK", "CLK", "MISO", "MOSI", "USB", "_DP", "_DM", "HSE", "LSE",
    "OSC", "XTAL", "I2C", "SCL", "SDA", "CAN", "ETH", "MIPI", "LVDS", "SD_",
    "QSP",
)
_INNER_LAYERS = {15, 16, 17, 18, 19, 20}
_LAYER_LABELS = {
    1: "L1_Top",
    2: "Bottom",
    15: "Inner1",
    16: "Inner2",
    17: "Inner3",
    18: "Inner4",
    19: "Inner5",
    20: "Inner6",
}


def _is_power_or_heavy_bus(net: str) -> bool:
    u = (net or "").strip().upper()
    if not u:
        return True
    return any(tok in u for tok in _POWER_OR_BUS_TOKENS)


def _is_high_speed_signal(net: str) -> bool:
    u = (net or "").strip().upper()
    if not u or _is_power_or_heavy_bus(u):
        return False
    if "SWCLK" in u or "SWDIO" in u:
        return False
    return any(tok in u for tok in _HS_SIGNAL_TOKENS)


def _mst_length(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 2:
        return 0.0
    used = [False] * n
    used[0] = True
    total = 0.0
    for _ in range(n - 1):
        best = 1e18
        best_j = -1
        for i in range(n):
            if not used[i]:
                continue
            xi, yi = pts[i]
            for j in range(n):
                if not used[j]:
                    d = math.hypot(xi - pts[j][0], yi - pts[j][1])
                    if d < best:
                        best = d
                        best_j = j
        if best_j >= 0:
            used[best_j] = True
            total += best
    return total


def _grade_from_score(score: float) -> str:
    if score >= 92.0:
        return "S"
    if score >= 80.0:
        return "A"
    if score >= 68.0:
        return "B"
    if score >= 50.0:
        return "C"
    if score >= 30.0:
        return "D"
    return "F"


def _board_dims_mm(board: dict[str, Any]) -> tuple[float, float]:
    meta = board.get("meta") or {}
    w = float(meta.get("widthMm") or meta.get("width") or 0.0)
    h = float(meta.get("heightMm") or meta.get("height") or 0.0)
    if w > 0 and h > 0:
        return w, h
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
        return max(xs) - min(xs), max(ys) - min(ys)
    return 0.0, 0.0


def _make_finding(
    pillar: str,
    rule_id: str,
    severity: str,
    structural: bool,
    reason: str,
    rebuild_guidance: str,
    metrics: dict[str, Any] | None = None,
    xy_mm: list[float] | None = None,
) -> dict[str, Any]:
    return {
        "pillar": pillar,
        "rule_id": rule_id,
        "severity": severity,
        "structural_fail": structural,
        "reason": reason,
        "rebuild_guidance": rebuild_guidance,
        "metrics": metrics or {},
        "xy_mm": xy_mm or [0.0, 0.0],
    }


def evaluate_board_quality(
    board: dict[str, Any],
    *,
    audit_result: dict[str, Any] | None = None,
    layout_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score layout & routing structural excellence from an already-parsed board dict."""
    t0 = time.perf_counter()
    comps = board.get("components") or []
    pads = board.get("pads") or []
    lines = board.get("lines") or []
    vias = board.get("vias") or []
    pours = board.get("pours") or []
    w_mm, h_mm = _board_dims_mm(board)
    area_cm2 = max(0.1, (w_mm * h_mm) / 100.0) if (w_mm > 0 and h_mm > 0) else 1.0
    stage = "PLACEMENT_STAGE" if len(lines) == 0 else "ROUTED_STAGE"

    findings: list[dict[str, Any]] = []
    pillar_scores: dict[str, float] = {}
    telemetry: dict[str, Any] = {
        "stage": stage,
        "board_mm": [round(w_mm, 2), round(h_mm, 2)],
        "components": len(comps),
        "pads": len(pads),
        "lines": len(lines),
        "vias": len(vias),
        "via_density_per_cm2": round(len(vias) / area_cm2, 2) if w_mm > 0 else 0.0,
    }

    # Pre-index pads, traces, and vias by net and component
    net_pads: dict[str, list[dict[str, Any]]] = {}
    comp_pads: dict[str, list[dict[str, Any]]] = {}
    for p in pads:
        net = str(p.get("net") or "")
        ref = str(p.get("ref") or "")
        if net:
            net_pads.setdefault(net, []).append(p)
        if ref:
            comp_pads.setdefault(ref, []).append(p)

    net_len: Counter[str] = Counter()
    net_segs: Counter[str] = Counter()
    layer_trace_mm: Counter[int] = Counter()
    for ln in lines:
        seg_len = math.hypot(float(ln["x2"]) - float(ln["x1"]), float(ln["y2"]) - float(ln["y1"]))
        ly = int(ln.get("layer", 1))
        layer_trace_mm[ly] += seg_len
        net = str(ln.get("net") or "")
        if net:
            net_len[net] += seg_len
            net_segs[net] += 1

    net_vias: Counter[str] = Counter()
    for v in vias:
        net = str(v.get("net") or "")
        if net:
            net_vias[net] += 1

    telemetry["total_trace_mm"] = round(sum(layer_trace_mm.values()), 1)
    telemetry["layer_trace_mm"] = {_LAYER_LABELS.get(k, f"L{k}"): round(v, 1) for k, v in sorted(layer_trace_mm.items())}

    # ------------------------------------------------------------------
    # Q1: Signal Routing Efficiency & Detour Ratio (weight 22)
    # ------------------------------------------------------------------
    if stage == "ROUTED_STAGE":
        ratios: list[float] = []
        severe_detours: list[dict[str, Any]] = []
        hs_detours: list[dict[str, Any]] = []
        for net, plist in net_pads.items():
            if _is_power_or_heavy_bus(net):
                continue
            # Deduplicate co-located pads on same component (e.g. Type-C A6/B6)
            pts = [(float(p["x"]), float(p["y"])) for p in plist]
            distinct_refs = {str(p.get("ref") or "") for p in plist if p.get("ref")}
            if not (2 <= len(distinct_refs) <= 8):
                continue
            mst = _mst_length(pts)
            rlen = float(net_len.get(net, 0.0))
            if mst < 2.5 or rlen <= 0.1:
                continue
            ratio = rlen / mst
            excess = rlen - mst
            ratios.append(ratio)
            entry = {
                "net": net,
                "ratio": round(ratio, 2),
                "routed_mm": round(rlen, 1),
                "mst_mm": round(mst, 1),
                "excess_mm": round(excess, 1),
                "vias": int(net_vias.get(net, 0)),
                "xy_mm": [round(pts[0][0], 2), round(pts[0][1], 2)],
            }
            if (ratio >= 2.2 and excess >= 10.0) or (ratio >= 3.0 and excess >= 8.0):
                severe_detours.append(entry)
            if _is_high_speed_signal(net) and ratio >= 2.8 and rlen >= 35.0:
                hs_detours.append(entry)

        severe_detours.sort(key=lambda x: (x["ratio"], x["routed_mm"]), reverse=True)
        hs_detours.sort(key=lambda x: x["routed_mm"], reverse=True)
        ratios_sorted = sorted(ratios)
        avg_detour = sum(ratios_sorted) / len(ratios_sorted) if ratios_sorted else 1.0
        p90_detour = ratios_sorted[int((len(ratios_sorted) - 1) * 0.90)] if ratios_sorted else 1.0
        severe_pct = (100.0 * len(severe_detours) / len(ratios_sorted)) if ratios_sorted else 0.0
        telemetry["q1_detour"] = {
            "signal_nets_evaluated": len(ratios_sorted),
            "avg_detour": round(avg_detour, 2),
            "p90_detour": round(p90_detour, 2),
            "severe_count": len(severe_detours),
            "severe_pct": round(severe_pct, 1),
            "worst_detours": severe_detours[:8],
            "critical_hs_detours": hs_detours[:5],
        }
        q1_score = 100.0
        if p90_detour > 1.95:
            q1_score -= min(45.0, (p90_detour - 1.95) * 55.0)
        if severe_pct > 5.0:
            q1_score -= min(35.0, (severe_pct - 5.0) * 3.5)
        elif len(severe_detours) > 0:
            q1_score -= min(10.0, len(severe_detours) * 1.5)
        q1_score -= min(35.0, len(hs_detours) * 20.0)
        pillar_scores["Q1_signal_detour"] = round(max(0.0, q1_score), 1)

        if p90_detour > 2.15 or (len(severe_detours) >= 4 and severe_pct > 8.0) or hs_detours:
            top_ex = ", ".join(
                f"{d['net']}({d['routed_mm']}mm/{d['mst_mm']}mm={d['ratio']}x)"
                for d in (hs_detours or severe_detours)[:3]
            )
            findings.append(_make_finding(
                "Q1", "QUAL-SIGNAL-DETOUR", "ERROR", True,
                f"Systemic spaghetti routing detected: P90 detour={p90_detour:.2f}x, "
                f"{len(severe_detours)} severe detours ({severe_pct:.1f}%), "
                f"{len(hs_detours)} critical high-speed long detours [{top_ex}].",
                "DO NOT locally reroute traces. Re-evaluate MCU/IC rotation angle and functional-zone "
                "placement so high-speed buses (SPI/USB/I2C/SD) face their peripherals directly, then rebuild routing.",
                telemetry["q1_detour"],
                (hs_detours or severe_detours)[0]["xy_mm"] if (hs_detours or severe_detours) else None,
            ))

        # ------------------------------------------------------------------
        # Q2: Point-to-Point Signal Via Discipline (weight 14)
        # ------------------------------------------------------------------
        p2p_via_spam: list[dict[str, Any]] = []
        hs_via_spam: list[dict[str, Any]] = []
        for net, plist in net_pads.items():
            if _is_power_or_heavy_bus(net):
                continue
            distinct_refs = {str(p.get("ref") or "") for p in plist if p.get("ref")}
            if not (2 <= len(distinct_refs) <= 3):
                continue
            nv = int(net_vias.get(net, 0))
            if nv >= 4:
                item = {
                    "net": net,
                    "vias": nv,
                    "routed_mm": round(float(net_len.get(net, 0.0)), 1),
                    "high_speed": _is_high_speed_signal(net),
                    "xy_mm": [round(float(plist[0]["x"]), 2), round(float(plist[0]["y"]), 2)],
                }
                if nv >= 5:
                    p2p_via_spam.append(item)
                if item["high_speed"]:
                    hs_via_spam.append(item)
        p2p_via_spam.sort(key=lambda x: x["vias"], reverse=True)
        hs_via_spam.sort(key=lambda x: x["vias"], reverse=True)
        p2p_total = sum(
            1 for net, plist in net_pads.items()
            if not _is_power_or_heavy_bus(net)
            and 2 <= len({str(p.get("ref") or "") for p in plist if p.get("ref")}) <= 3
        )
        p2p_spam_pct = (100.0 * len(p2p_via_spam) / max(1, p2p_total))
        telemetry["q2_via_discipline"] = {
            "p2p_signal_nets": p2p_total,
            "p2p_excessive_vias_5plus": len(p2p_via_spam),
            "p2p_excessive_vias_pct": round(p2p_spam_pct, 1),
            "hs_excessive_vias_4plus": len(hs_via_spam),
            "worst_nets": (hs_via_spam + [x for x in p2p_via_spam if x not in hs_via_spam])[:8],
        }
        q2_score = 100.0
        if p2p_spam_pct > 4.0:
            q2_score -= min(55.0, (p2p_spam_pct - 4.0) * 5.5)
        elif len(p2p_via_spam) > 0:
            q2_score -= min(10.0, len(p2p_via_spam) * 2.5)
        q2_score -= min(50.0, len(hs_via_spam) * 18.0)
        pillar_scores["Q2_via_discipline"] = round(max(0.0, q2_score), 1)

        if (len(p2p_via_spam) >= 5 and p2p_spam_pct >= 6.0) or len(hs_via_spam) >= 2:
            sample_s = ", ".join(f"{x['net']}({x['vias']} vias)" for x in (hs_via_spam or p2p_via_spam)[:4])
            findings.append(_make_finding(
                "Q2", "QUAL-VIA-SPAM", "ERROR", True,
                f"Excessive layer-hopping on point-to-point signals: {len(p2p_via_spam)} nets with >=5 vias, "
                f"{len(hs_via_spam)} high-speed nets with >=4 vias [{sample_s}].",
                "DO NOT locally delete vias one-by-one. Re-plan component placement & pin fanout corridors "
                "from scratch to eliminate cross-over congestion.",
                telemetry["q2_via_discipline"],
                (hs_via_spam or p2p_via_spam)[0]["xy_mm"],
            ))

        # ------------------------------------------------------------------
        # Q3: Inner Poured Reference-Plane Integrity (weight 20)
        # ------------------------------------------------------------------
        inner_plane_reports: list[dict[str, Any]] = []
        shattered_planes: list[dict[str, Any]] = []
        poured_inner_layers: dict[int, dict[str, Any]] = {}
        for p in pours:
            ly = int(p.get("layer", 0))
            if ly in _INNER_LAYERS:
                prev = poured_inner_layers.get(ly)
                if prev is None or (p.get("poured") and not prev.get("poured")) or len(p.get("groups") or []) > len(prev.get("groups") or []):
                    poured_inner_layers[ly] = p
        for ly, pour in sorted(poured_inner_layers.items()):
            sig_segs = 0
            sig_mm = 0.0
            for ln in lines:
                if int(ln.get("layer", 0)) == ly and not _is_power_or_heavy_bus(str(ln.get("net") or "")):
                    sig_segs += 1
                    sig_mm += math.hypot(float(ln["x2"]) - float(ln["x1"]), float(ln["y2"]) - float(ln["y1"]))
            islands = len(pour.get("groups") or []) if pour.get("poured", True) else 0
            rep = {
                "layer": ly,
                "layer_name": _LAYER_LABELS.get(ly, f"L{ly}"),
                "pour_net": pour.get("net", ""),
                "poured": bool(pour.get("poured", True)),
                "signal_segments_cutting": sig_segs,
                "signal_mm_cutting": round(sig_mm, 1),
                "copper_islands": islands,
            }
            inner_plane_reports.append(rep)
            if sig_segs >= 25 or sig_mm >= 100.0 or islands >= 8:
                shattered_planes.append(rep)

        telemetry["q3_plane_integrity"] = {
            "poured_inner_planes": inner_plane_reports,
            "shattered_count": len(shattered_planes),
        }
        q3_score = 100.0
        for rep in inner_plane_reports:
            if rep["signal_segments_cutting"] > 5:
                q3_score -= min(45.0, rep["signal_segments_cutting"] * 0.30)
            if rep["copper_islands"] > 3:
                q3_score -= min(35.0, (rep["copper_islands"] - 3) * 1.5)
        pillar_scores["Q3_plane_integrity"] = round(max(0.0, q3_score), 1)

        if shattered_planes:
            summary_s = ", ".join(
                f"{r['layer_name']}({r['pour_net']}: {r['signal_segments_cutting']} sig segs / {r['signal_mm_cutting']}mm, {r['copper_islands']} islands)"
                for r in shattered_planes
            )
            findings.append(_make_finding(
                "Q3", "QUAL-PLANE-SHATTER", "ERROR", True,
                f"Inner poured reference plane(s) shattered by signal routing: {summary_s}.",
                "DO NOT locally patch copper pours. Re-establish clean stackup discipline & component "
                "orientation from scratch so outer/dedicated signal layers carry signals and GND/power planes stay intact.",
                telemetry["q3_plane_integrity"],
            ))
    else:
        pillar_scores["Q1_signal_detour"] = 100.0
        pillar_scores["Q2_via_discipline"] = 100.0
        pillar_scores["Q3_plane_integrity"] = 100.0

    # ------------------------------------------------------------------
    # Q4: Critical Interface & Datasheet Span Geometry (weight 16)
    # ------------------------------------------------------------------
    q4_score = 100.0
    diff_pair_reports: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    all_net_names = sorted(net_pads.keys())
    for n in all_net_names:
        nu = n.upper()
        mate = ""
        for suf_p, suf_m in (("_DP", "_DM"), ("USB_DP", "USB_DM"), ("_P", "_N"), ("CAN_H", "CAN_L")):
            if nu.endswith(suf_p):
                cand = n[: -len(suf_p)] + suf_m
                for c_real in all_net_names:
                    if c_real.upper() == cand.upper():
                        mate = c_real
                        break
            if mate:
                break
        if not mate:
            continue
        # Only evaluate real high-speed/diff protocols (avoid generic power/analog _P/_N false matches)
        if not any(k in nu for k in ("USB", "DP", "CAN", "ETH", "MIPI", "LVDS", "DIFF", "TX", "RX", "D_")):
            continue
        pair_key = tuple(sorted((n, mate)))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        lp = float(net_len.get(n, 0.0))
        lm = float(net_len.get(mate, 0.0))
        p_u = [p for p in net_pads[n] if str(p.get("ref") or "").upper().startswith("U")]
        p_j = [p for p in net_pads[n] if str(p.get("ref") or "").upper().startswith("J")]
        direct_mm = 0.0
        anchor_xy = [0.0, 0.0]
        if p_u and p_j:
            best_pair = min(
                ((math.hypot(float(a["x"]) - float(b["x"]), float(a["y"]) - float(b["y"])), a, b) for a in p_u for b in p_j),
                key=lambda t: t[0],
            )
            direct_mm = best_pair[0]
            anchor_xy = [round(float(best_pair[2]["x"]), 2), round(float(best_pair[2]["y"]), 2)]
        avg_routed = 0.5 * (lp + lm)
        skew = abs(lp - lm)
        detour = (avg_routed / direct_mm) if (direct_mm >= 1.5 and avg_routed > 0.1) else 1.0
        dp_rep = {
            "pair": [n, mate],
            "direct_span_mm": round(direct_mm, 2),
            "routed_mm": [round(lp, 2), round(lm, 2)],
            "skew_mm": round(skew, 2),
            "detour_ratio": round(detour, 2),
            "xy_mm": anchor_xy,
        }
        diff_pair_reports.append(dp_rep)
        if stage == "ROUTED_STAGE" and direct_mm >= 1.5 and detour >= 2.8 and avg_routed >= 12.0:
            q4_score -= 45.0
            findings.append(_make_finding(
                "Q4", "QUAL-DIFFPAIR-DETOUR", "ERROR", True,
                f"Differential pair {n}/{mate} detours {detour:.2f}x ({lp:.1f}/{lm:.1f}mm vs {direct_mm:.1f}mm direct span, skew {skew:.2f}mm) — off-axis ESD/connector placement.",
                "DO NOT locally bend diff traces. Re-floorplan Connector -> in-line ESD -> MCU pins on a straight flow-through axis from scratch.",
                dp_rep,
                anchor_xy,
            ))
        elif stage == "ROUTED_STAGE" and skew > 1.5:
            q4_score -= 15.0
            findings.append(_make_finding(
                "Q4", "QUAL-DIFFPAIR-SKEW", "WARN", False,
                f"Differential pair {n}/{mate} intra-pair length skew {skew:.2f}mm exceeds 1.5mm.",
                "Re-align connector/ESD/MCU corridor to match pair lengths cleanly.",
                dp_rep,
                anchor_xy,
            ))

    # Passive crystal/oscillator loop check (strictly 2..4 pad Y*/X* parts, never MCUs)
    xtal_reports: list[dict[str, Any]] = []
    for c in comps:
        ref = str(c.get("ref") or "")
        ru = ref.upper()
        cpads = comp_pads.get(ref, [])
        if not (2 <= len(cpads) <= 4):
            continue
        if not (ru.startswith(("Y", "X")) and not re.match(r"^XT\d", ru)):
            continue
        sig_nets = sorted({str(p.get("net") or "") for p in cpads if not _is_power_or_heavy_bus(str(p.get("net") or ""))})
        ic_spans: list[float] = []
        cap_spans: list[float] = []
        for snet in sig_nets:
            x_pts = [(float(p["x"]), float(p["y"])) for p in cpads if p.get("net") == snet]
            ic_pts = [(float(p["x"]), float(p["y"])) for p in net_pads.get(snet, []) if str(p.get("ref") or "").upper().startswith("U")]
            cap_pts = [(float(p["x"]), float(p["y"])) for p in net_pads.get(snet, []) if str(p.get("ref") or "").upper().startswith("C")]
            if x_pts and ic_pts:
                ic_spans.append(min(math.hypot(x1 - x2, y1 - y2) for x1, y1 in x_pts for x2, y2 in ic_pts))
            if x_pts and cap_pts:
                cap_spans.append(min(math.hypot(x1 - x2, y1 - y2) for x1, y1 in x_pts for x2, y2 in cap_pts))
        if ic_spans:
            max_ic = max(ic_spans)
            max_cap = max(cap_spans) if cap_spans else 0.0
            xrep = {
                "ref": ref,
                "max_ic_pad_span_mm": round(max_ic, 2),
                "max_load_cap_span_mm": round(max_cap, 2),
                "xy_mm": [round(float(c.get("x", 0)), 2), round(float(c.get("y", 0)), 2)],
            }
            xtal_reports.append(xrep)
            if max_ic > 9.5 or max_cap > 6.5:
                q4_score -= 30.0
                findings.append(_make_finding(
                    "Q4", "QUAL-XTAL-LOOP", "ERROR", True,
                    f"Crystal {ref} clock loop too wide: IC pad span={max_ic:.2f}mm, load-cap span={max_cap:.2f}mm.",
                    "Re-place crystal and load capacitors tight (<4mm) against MCU oscillator pins before routing.",
                    xrep, xrep["xy_mm"],
                ))
            elif max_ic > 5.0 or max_cap > 4.5:
                q4_score -= 12.0
                findings.append(_make_finding(
                    "Q4", "QUAL-XTAL-LOOP", "WARN", False,
                    f"Crystal {ref} placement loose: IC pad span={max_ic:.2f}mm, load-cap span={max_cap:.2f}mm.",
                    "Tighten crystal and load capacitors next to host IC pins during layout stage.",
                    xrep, xrep["xy_mm"],
                ))

    # Switching buck/boost hot-loop check (2-pad L* on SW/LX/PH node -> U*)
    buck_reports: list[dict[str, Any]] = []
    for c in comps:
        ref = str(c.get("ref") or "")
        if not ref.upper().startswith("L"):
            continue
        cpads = comp_pads.get(ref, [])
        if len(cpads) != 2:
            continue
        for p in cpads:
            net = str(p.get("net") or "")
            nu = net.upper()
            if not any(tok in nu for tok in ("_LX", "_SW", "LX", "SW_", "BUCK_SW")):
                continue
            ic_pts = [(float(q["x"]), float(q["y"])) for q in net_pads.get(net, []) if str(q.get("ref") or "").upper().startswith("U")]
            if ic_pts:
                d_ic = min(math.hypot(float(p["x"]) - ix, float(p["y"]) - iy) for ix, iy in ic_pts)
                brep = {"inductor": ref, "net": net, "pad_to_ic_mm": round(d_ic, 2), "xy_mm": [round(float(p["x"]), 2), round(float(p["y"]), 2)]}
                buck_reports.append(brep)
                if d_ic > 10.0:
                    q4_score -= 25.0
                    findings.append(_make_finding(
                        "Q4", "QUAL-BUCK-HOTLOOP", "ERROR", True,
                        f"Switching inductor {ref} ({net}) sits {d_ic:.2f}mm from switching IC (>10mm).",
                        "Re-floorplan switching regulator hot loop (IC + inductor + input/output caps) tightly together.",
                        brep, brep["xy_mm"],
                    ))

    telemetry["q4_critical_spans"] = {
        "diff_pairs": diff_pair_reports,
        "crystals": xtal_reports,
        "switching_inductors": buck_reports,
    }
    pillar_scores["Q4_critical_spans"] = round(max(0.0, q4_score), 1)

    # ------------------------------------------------------------------
    # Q5: Routing Geometric Hygiene & Manufacturing Chaos (weight 18)
    # ------------------------------------------------------------------
    q5_score = 100.0
    if audit_result is not None and stage == "ROUTED_STAGE":
        rc = Counter(str(d.get("rule_id") or "") for d in (audit_result.get("diagnostics") or []))
        hard_routing = (
            rc["GEOM-ORTHO-90"]
            + rc["GEOM-NON-OCTILINEAR"]
            + rc["GEOM-VIA-IN-PAD"]
            + rc["TOPO-UNCONNECTED-NET"]
            + rc["GEOM-CLEARANCE-SHORT"]
            + rc["GEOM-CLEARANCE"]
            + rc["GEOM-DRILL-COLLISION"]
            + rc["GEOM-EDGE-CLEARANCE"]
            + rc["GEOM-VIA-ANNULAR-WALL"]
            + sum(1 for d in (audit_result.get("diagnostics") or []) if d.get("rule_id") == "GEOM-NARROW-TRACE" and d.get("severity") == "ERROR")
        )
        soft_chaos = (
            rc["GEOM-ACUTE-TRAP"]
            + rc["TOPO-DANGLING-STUB"]
            + rc["TOPO-SAME-NET-OVERLAP"]
            + rc["TOPO-UNPOURED-OUTLINE"]
        )
        iso_errors = rc["ISO-6HOP"]
        chaos_total = hard_routing + soft_chaos
        telemetry["q5_routing_hygiene"] = {
            "hard_routing_errors": hard_routing,
            "soft_routing_warnings": soft_chaos,
            "chaos_total": chaos_total,
            "iso_errors": iso_errors,
            "breakdown": dict(sorted(rc.items())),
        }
        q5_score -= min(65.0, hard_routing * 6.5)
        q5_score -= min(35.0, soft_chaos * 0.9)
        if iso_errors > 0:
            q5_score -= min(40.0, iso_errors * 15.0)
        if rc["TOPO-UNCONNECTED-NET"] > 0 or rc["GEOM-CLEARANCE-SHORT"] > 0:
            q5_score = min(q5_score, 25.0)
        pillar_scores["Q5_routing_hygiene"] = round(max(0.0, q5_score), 1)

        if hard_routing >= 5 or chaos_total >= 15 or rc["TOPO-UNCONNECTED-NET"] > 0 or rc["GEOM-CLEARANCE-SHORT"] > 0:
            findings.append(_make_finding(
                "Q5", "QUAL-ROUTING-CHAOS", "ERROR", True,
                f"Systemic routing hygiene failure: {hard_routing} hard electrical/DFM errors + "
                f"{soft_chaos} geometric warnings (total={chaos_total}; "
                f"90deg={rc['GEOM-ORTHO-90']}, nonOct={rc['GEOM-NON-OCTILINEAR']}, acute={rc['GEOM-ACUTE-TRAP']}, "
                f"stub={rc['TOPO-DANGLING-STUB']}, overlap={rc['TOPO-SAME-NET-OVERLAP']}, "
                f"unconn={rc['TOPO-UNCONNECTED-NET']}, clr={rc['GEOM-CLEARANCE']+rc['GEOM-CLEARANCE-SHORT']}).",
                "DO NOT locally patch dozens of broken bends/stubs/clearances. Discard messy routing "
                "and re-route cleanly on a verified floorplan.",
                telemetry["q5_routing_hygiene"],
            ))
        if iso_errors > 0:
            findings.append(_make_finding(
                "Q5", "QUAL-ISO-MISMATCH", "ERROR", True,
                f"Unwaived multi-channel 6-Hop isomorphism mismatch(es): {iso_errors} fatal pin discrepancy(ies). "
                "Confirm intentional shared peripherals via --allow-diff or fix channel wiring.",
                "Audit replicated channel differences via `jlc-xray-guard iso` before trusting layout/routing.",
                {"iso_errors": iso_errors},
            ))
    else:
        pillar_scores["Q5_routing_hygiene"] = 100.0

    # ------------------------------------------------------------------
    # Q6: Placement Courtyard & Congestion (weight 10)
    # Single source of truth: strictly consistent with `layout-check` (`courtyard.py`),
    # zero hidden connector/footprint exemptions!
    # ------------------------------------------------------------------
    q6_score = 100.0
    if layout_result is not None:
        ld = layout_result.get("data") or {}
        body_collisions = list(ld.get("collisions") or [])
        pad_pad_viols = list(ld.get("padPadViolations") or [])
        pad_body_conflicts = list(ld.get("padBodyConflicts") or [])
        edge_overhangs = [
            c for c in (ld.get("edgeViolations") or [])
            if float(c.get("minMarginMm", 0.0)) < 0.0
        ]
        silk_box_viols = list(ld.get("silkBoxViolations") or [])
        silk_box_pad_viols = list(ld.get("silkBoxPadViolations") or [])
        hard_place = len(body_collisions) + len(pad_pad_viols) + len(pad_body_conflicts) + len(edge_overhangs)
        silk_box_total = len(silk_box_viols) + len(silk_box_pad_viols)
        layout_pass = bool(layout_result.get("pass"))
        tight_cnt = len(ld.get("tightGapsBbox") or [])
        congestion_ratio = tight_cnt / max(1, len(comps))
        telemetry["q6_placement"] = {
            "layout_check_pass": layout_pass,
            "hard_placement_violations": hard_place,
            "body_collisions": len(body_collisions),
            "pad_pad_violations": len(pad_pad_viols),
            "pad_body_conflicts": len(pad_body_conflicts),
            "board_edge_overhangs": len(edge_overhangs),
            "silk_box_violations": len(silk_box_viols),
            "silk_box_pad_violations": len(silk_box_pad_viols),
            "tight_bbox_pairs": tight_cnt,
            "congestion_ratio": round(congestion_ratio, 2),
            "min_edge_margin_mm": ld.get("minEdgeMarginMm"),
        }
        q6_score -= min(75.0, hard_place * 15.0)
        q6_score -= min(40.0, silk_box_total * 0.5)
        if congestion_ratio > 0.65:
            q6_score -= min(25.0, (congestion_ratio - 0.65) * 40.0)
        pillar_scores["Q6_placement"] = round(max(0.0, q6_score), 1)
        if hard_place > 0:
            findings.append(_make_finding(
                "Q6", "QUAL-PLACEMENT-COLLISION", "ERROR", True,
                f"Placement courtyard failure (consistent with layout-check): {hard_place} physical violations "
                f"(body={len(body_collisions)}, pad-pad={len(pad_pad_viols)}, "
                f"pad-under-body={len(pad_body_conflicts)}, edge-overhang={len(edge_overhangs)}; "
                f"minEdgeMargin={ld.get('minEdgeMarginMm')}mm).",
                "DO NOT force routing onto colliding placement or hide connector footprint conflicts. "
                "Fix footprints / re-architect zone floorplan until `layout-check` passes with 0 hard violations.",
                telemetry["q6_placement"],
            ))
        if silk_box_total > 0:
            findings.append(_make_finding(
                "Q6", "QUAL-SILKBOX-COLLISION", "ERROR", True,
                f"Placement silk-box failure (consistent with layout-check CY11/CY12): "
                f"{len(silk_box_viols)} silk-box overlaps + {len(silk_box_pad_viols)} silk-box-on-pad violations.",
                "Resolve footprint silk-box overlaps during placement stage (run `jlc-xray-guard layout-check`) before routing.",
                telemetry["q6_placement"],
            ))
        if hard_place == 0 and silk_box_total == 0 and congestion_ratio > 0.75:
            findings.append(_make_finding(
                "Q6", "QUAL-PLACEMENT-CONGESTION", "WARN", False,
                f"High placement congestion: {tight_cnt} tight-bbox pairs across {len(comps)} parts (ratio {congestion_ratio:.2f}).",
                "Open routing corridors between P0/P1 functional zones before committing to routing.",
                telemetry["q6_placement"],
            ))
    else:
        pillar_scores["Q6_placement"] = 100.0

    # ------------------------------------------------------------------
    # Composite Score & Hard Rebuild-From-Zero Policy Verdict
    # ------------------------------------------------------------------
    if stage == "PLACEMENT_STAGE":
        weights = {"Q4_critical_spans": 0.45, "Q6_placement": 0.55}
    elif layout_result is None:
        # Pure routing-only evaluation (--no-layout): renormalize Q1..Q5 weights to sum to 1.0
        weights = {
            "Q1_signal_detour": 0.244,
            "Q2_via_discipline": 0.156,
            "Q3_plane_integrity": 0.222,
            "Q4_critical_spans": 0.178,
            "Q5_routing_hygiene": 0.200,
        }
    else:
        weights = {
            "Q1_signal_detour": 0.22,
            "Q2_via_discipline": 0.14,
            "Q3_plane_integrity": 0.20,
            "Q4_critical_spans": 0.16,
            "Q5_routing_hygiene": 0.18,
            "Q6_placement": 0.10,
        }
    raw_score = round(sum(pillar_scores[k] * w for k, w in weights.items()), 1)
    structural_fails = [f for f in findings if f["structural_fail"]]

    passed = (raw_score >= 80.0) and (len(structural_fails) == 0)
    # Never display an A/S grade alongside a REBUILD_FROM_ZERO structural failure!
    total_score = raw_score if passed else round(min(raw_score, 59.0), 1)
    grade = _grade_from_score(total_score)
    if passed:
        verdict = "EXCELLENT_PASS"
        allow_local_patch = True
        policy_action = "PROCEED"
        policy_msg = (
            f"布局与布线达到优秀标准（{total_score:.1f}/100, {grade} 级，0 项结构性硬伤），"
            "可放行进入下一阶段或仅做非结构微调（如丝印整理、泪滴）。"
        )
    else:
        verdict = "REBUILD_FROM_ZERO"
        allow_local_patch = False
        policy_action = "REBUILD_FROM_ZERO"
        policy_msg = (
            f"布局或布线未通过卓越度门槛（{total_score:.1f}/100 [原始加权 {raw_score:.1f}], {grade} 级，触发 {len(structural_fails)} 项结构性失败）。"
            "【硬规则：严禁局部修布局布线！】在烂底子上打补丁是工程大坑——请保留已冻结的原理图，"
            "清空当前 PCB 布局/布线重头来过：重新执行 P0/P1/P2 电气分级 → 芯片手册约束与主控朝向规划 → 分区四步审稿 → 干净走线。"
        )

    eval_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "schema_version": SCHEMA_VERSION,
        "pass": passed,
        "score": total_score,
        "raw_score": raw_score,
        "grade": grade,
        "stage": stage,
        "verdict": verdict,
        "policy": {
            "rule": "NO_LOCAL_PATCHING_ON_STRUCTURAL_FAILURE",
            "action": policy_action,
            "allow_local_patch": allow_local_patch,
            "message": policy_msg,
        },
        "summary": {
            "structural_fails": len(structural_fails),
            "warnings": sum(1 for f in findings if f["severity"] == "WARN"),
            "pillar_scores": pillar_scores,
            "raw_score": raw_score,
            "elapsed_ms": eval_ms,
            "timing_ms": {"evaluate": eval_ms, "total": eval_ms},
        },
        "findings": findings,
        "telemetry": telemetry,
    }


def run_quality_audit(
    path: str | Path,
    *,
    allow_diffs: list[str] | None = None,
    skip_layout: bool = False,
) -> dict[str, Any]:
    """End-to-end Layout & Routing Excellence Audit from any EasyEDA Pro project path."""
    t_total = time.perf_counter()
    target = Path(path).resolve()

    t0 = time.perf_counter()
    board = extract_from_path(target)
    t_extract = round((time.perf_counter() - t0) * 1000.0, 1)

    t0 = time.perf_counter()
    allow_set = set(allow_diffs) if allow_diffs else None
    audit_res = (
        run_board_audit(target, allow_diffs=allow_set, board=board)
        if len(board.get("lines") or []) > 0
        else None
    )
    t_audit = round((time.perf_counter() - t0) * 1000.0, 1)

    t0 = time.perf_counter()
    layout_res = None if skip_layout else run_layout_check(target)
    t_layout = round((time.perf_counter() - t0) * 1000.0, 1)

    res = evaluate_board_quality(board, audit_result=audit_res, layout_result=layout_res)
    eval_ms = res["summary"]["timing_ms"]["evaluate"]
    total_ms = round((time.perf_counter() - t_total) * 1000.0, 1)
    res["summary"]["elapsed_ms"] = total_ms
    res["summary"]["timing_ms"] = {
        "extract": t_extract,
        "audit": t_audit,
        "layout_check": t_layout,
        "evaluate": eval_ms,
        "total": total_ms,
    }
    res["source"] = str(target)
    return res
