"""Offline `SCH vs PCB` cross-reconciliation (zero dependencies, no EDA client).

Compares the pin-level netlist extracted from `.esch2` pages by
:mod:`jlc_xray_guard.esch_parser` against the real board netlist produced by
:mod:`jlc_xray_guard.epcb_parser`. Detects missing/extra components, pin-level
net mismatches and nets that only exist on one side.
"""
from __future__ import annotations

import time
from typing import Any

SCHEMA_VERSION = "1.0"


def _base_ref(ref: str) -> str:
    return str(ref or "").split(".")[0].strip()


def _norm_net(net: str) -> str:
    return "".join(str(net or "").split()).upper()


def _diag(rule_id: str, severity: str, ref: str, num: str, xy: list[float] | None,
          reason: str, fix: str) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "severity": severity,
        "layer": "SCH/PCB",
        "net": "",
        "refs": [f"{ref}.{num}" if num else ref],
        "xy_mm": xy or [0.0, 0.0],
        "reason": reason,
        "suggested_fix": fix,
    }


def _pcb_pin_map(
    pcb: dict[str, Any],
) -> tuple[dict[tuple[str, str], str], dict[tuple[str, str], list[float]], list[tuple[str, str, str, str, list[float]]]]:
    nets: dict[tuple[str, str], str] = {}
    xy: dict[tuple[str, str], list[float]] = {}
    conflicts: list[tuple[str, str, str, str, list[float]]] = []
    seen_conflicts: set[tuple[str, str, str, str]] = set()
    for pad in pcb.get("pads") or []:
        ref = _base_ref(str(pad.get("ref", "")))
        num = str(pad.get("num", ""))
        if not ref or not num or ref.upper() == "BOARD":
            # "BOARD" holds mounting holes / board-level primitives; it never
            # exists in the schematic and must not be reported as an orphan.
            continue
        key = (ref, num)
        net = str(pad.get("net") or "")
        pos = [round(float(pad.get("x", 0.0)), 3), round(float(pad.get("y", 0.0)), 3)]
        if key in nets and nets[key] and net and _norm_net(nets[key]) != _norm_net(net):
            ck = (ref, num, _norm_net(nets[key]), _norm_net(net))
            if ck not in seen_conflicts:
                seen_conflicts.add(ck)
                conflicts.append((ref, num, nets[key], net, pos))
            continue
        if key not in nets or (not nets[key] and net):
            nets[key] = net
        xy.setdefault(key, pos)
    return nets, xy, conflicts


def diff_sch_vs_pcb(sch: dict[str, Any], pcb: dict[str, Any]) -> dict[str, Any]:
    """Reconcile a schematic netlist against a PCB netlist."""
    t_start = time.perf_counter()
    pcb_nets, pcb_xy, dup_conflicts = _pcb_pin_map(pcb)

    sch_nets: dict[tuple[str, str], str] = {}
    sch_xy: dict[tuple[str, str], list[float]] = {}
    for pin in sch.get("pins") or []:
        ref = _base_ref(str(pin.get("ref", "")))
        num = str(pin.get("num", ""))
        if not ref or not num:
            continue
        key = (ref, num)
        sch_nets.setdefault(key, str(pin.get("net") or ""))
        sch_xy.setdefault(key, [round(float(pin.get("x_mm", 0.0)), 3), round(float(pin.get("y_mm", 0.0)), 3)])

    refs_sch = {ref for ref, _ in sch_nets}
    refs_pcb = {ref for ref, _ in pcb_nets}
    diagnostics: list[dict[str, Any]] = []

    for ref, num, net_a, net_b, pos in dup_conflicts:
        diag = _diag(
            "SCH-PCB-DUPLICATE-PIN-CONFLICT", "ERROR", ref, num, pos,
            f"PCB pads for {ref}.{num} carry two conflicting nets: '{net_a}' vs '{net_b}'.",
            "Inspect footprint duplicate pad numbers or re-import schematic changes cleanly.",
        )
        diag["net"] = net_a
        diagnostics.append(diag)

    for ref in sorted(refs_sch - refs_pcb):
        diagnostics.append(_diag(
            "SCH-REF-MISSING-IN-PCB", "ERROR", ref, "", None,
            f"Component {ref} exists in the schematic but has no pads on the PCB.",
            "Run 'Import Changes' in EasyEDA Pro, or remove the stale schematic symbol.",
        ))
    for ref in sorted(refs_pcb - refs_sch):
        diagnostics.append(_diag(
            "SCH-REF-MISSING-IN-SCH", "ERROR", ref, "", None,
            f"Component {ref} exists on the PCB but is absent from the schematic.",
            "Add the missing symbol to the schematic or delete the orphan footprint.",
        ))

    compared = 0
    mismatches = 0
    unresolved = 0

    for key in sorted(set(sch_nets) - set(pcb_nets)):
        ref, num = key
        if ref not in refs_pcb or not _norm_net(sch_nets[key]):
            continue
        diagnostics.append(_diag(
            "SCH-PIN-MISSING-IN-PCB", "WARN", ref, num, sch_xy.get(key),
            f"{ref}.{num} is wired to net '{sch_nets[key]}' in the schematic but has no pad on the PCB.",
            "Verify the footprint has a pad for this pin, or mark the pin as not connected.",
        ))
    for key in sorted(set(pcb_nets) - set(sch_nets)):
        ref, num = key
        if ref not in refs_sch or not _norm_net(pcb_nets[key]):
            continue
        diagnostics.append(_diag(
            "SCH-PIN-MISSING-IN-SCH", "WARN", ref, num, pcb_xy.get(key),
            f"{ref}.{num} carries net '{pcb_nets[key]}' on the PCB but the schematic has no such pin.",
            "Check for a footprint pin number mismatch, or add the pin to the schematic symbol.",
        ))

    for key in sorted(set(sch_nets) & set(pcb_nets)):
        ref, num = key
        s_net = _norm_net(sch_nets[key])
        p_net = _norm_net(pcb_nets[key])
        compared += 1
        if not s_net and not p_net:
            continue
        if s_net and not p_net:
            diagnostics.append(_diag(
                "SCH-NET-UNSYNCED", "WARN", ref, num, sch_xy.get(key),
                f"{ref}.{num} is on net '{sch_nets[key]}' in the schematic but unconnected on the PCB.",
                "Sync the net to the PCB, or confirm the pad is intentionally unconnected.",
            ))
            continue
        if not s_net and p_net:
            unresolved += 1
            diagnostics.append(_diag(
                "SCH-PIN-UNRESOLVED", "WARN", ref, num, pcb_xy.get(key),
                f"{ref}.{num} is on net '{pcb_nets[key]}' on the PCB but the schematic parser "
                f"could not resolve a net for this pin.",
                "Check that the pin is wired or carries a NetFlag; report a parser gap if the "
                "schematic is visibly connected.",
            ))
            continue
        if s_net != p_net:
            mismatches += 1
            diag = _diag(
                "SCH-PIN-NET-MISMATCH", "ERROR", ref, num, pcb_xy.get(key),
                f"{ref}.{num} net mismatch: schematic '{sch_nets[key]}' vs PCB '{pcb_nets[key]}'.",
                "Re-import the schematic netlist or fix the wrong wire/pad net assignment.",
            )
            diag["net"] = pcb_nets[key]
            diagnostics.append(diag)

    nets_sch = {_norm_net(v) for v in sch_nets.values() if v}
    nets_pcb = {_norm_net(v) for v in pcb_nets.values() if v}
    for net in sorted(nets_pcb - nets_sch):
        diagnostics.append(_diag(
            "SCH-NET-UNSYNCED", "WARN", "", "", None,
            f"Net '{net}' exists on the PCB but not in the schematic.",
            "Confirm the net is generated by a PCB-only rule, or sync it back to the schematic.",
        ))
    for net in sorted(nets_sch - nets_pcb):
        diagnostics.append(_diag(
            "SCH-NET-UNSYNCED", "WARN", "", "", None,
            f"Net '{net}' exists in the schematic but not on the PCB.",
            "Sync the net to the PCB, or confirm it is intentionally schematic-only.",
        ))

    errors = [d for d in diagnostics if d["severity"] == "ERROR"]
    warnings = [d for d in diagnostics if d["severity"] == "WARN"]

    return {
        "schema_version": SCHEMA_VERSION,
        "pass": len(errors) == 0,
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "refs_sch": len(refs_sch),
            "refs_pcb": len(refs_pcb),
            "pins_compared": compared,
            "pin_net_mismatches": mismatches,
            "pins_unresolved": unresolved,
            "nets_sch": len(nets_sch),
            "nets_pcb": len(nets_pcb),
            "missing_in_pcb": len(refs_sch - refs_pcb),
            "missing_in_sch": len(refs_pcb - refs_sch),
            "elapsed_ms": round((time.perf_counter() - t_start) * 1000.0, 1),
        },
        "diagnostics": diagnostics,
    }
