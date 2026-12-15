"""6-Hop Full-Chain Multi-Channel Isomorphism Verifier (G45).

Across all homologous replicated component clusters on an EasyEDA Pro board
(e.g., `U_M1..4`, `U_DRV1..4`, `Q_1UH..4UH`, `D_BS*`, `D_TLM*`, `J_M*`, `J_SWD*`),
verifies that every corresponding pin traverses the exact same intermediate
component chain (component kind, value, footprint, diode A/K polarity, MOSFET
G/D/S terminal, up to `max_depth` passive hops) independent of routing length.
"""
from __future__ import annotations

import fnmatch
import re
from collections import Counter
from pathlib import Path
from typing import Any

from .epcb_parser import extract_from_path

POWER_NET_RE = re.compile(
    r"^(GND|AGND|PGND|DGND|VSS|VBAT.*|VIN.*|VBUS.*|\+?3V3.*|\+?5V.*|\+?12V.*|\+?24V.*|VCC.*|VDD.*|AVDD.*|DVDD.*)$",
    re.IGNORECASE,
)


def is_power_rail(net: str) -> bool:
    return not net or bool(POWER_NET_RE.match(net.strip()))


def comp_group_key(comp: dict[str, Any]) -> tuple[str, str] | None:
    """Group replicated designators like `Q_1UH..4UH` -> `('Q_*UH', '1')` or `U_M1..4` -> `('U_M*', '1')`."""
    ref = comp["ref"]
    m = re.match(r"^([A-Za-z]+_[A-Za-z]*?)(\d)([A-Za-z][A-Za-z0-9]*)$", ref)
    if m:
        return f"{m.group(1)}*{m.group(3)}", m.group(2)
    m = re.match(r"^([A-Za-z_]+[A-Za-z])(\d{1,2})$", ref)
    if m:
        return f"{m.group(1)}*", m.group(2)
    return None


def terminal_label(comp: dict[str, Any] | None, pad: dict[str, Any]) -> str:
    if not comp:
        return f"BOARD:{pad['num']}"
    kind = comp["kind"]
    elec = comp.get("elec") or {}
    if kind in ("D", "TVS"):
        role = (
            "K(-)"
            if pad["num"] == elec.get("cathodePin")
            else ("A(+)" if pad["num"] == elec.get("anodePin") else pad["pinName"])
        )
        return f"{kind}:{comp['shortLabel']}({comp['fp']})[{role}]"
    if kind == "Q":
        if pad["num"] in (elec.get("mosG") or []):
            role = "G"
        elif pad["num"] in (elec.get("mosD") or []):
            role = "D"
        elif pad["num"] in (elec.get("mosS") or []):
            role = "S"
        else:
            role = pad["pinName"]
        return f"Q:{comp['shortLabel']}({comp['fp']})[{role}]"
    if kind == "IC":
        return f"IC:{comp['shortLabel']}[{pad['pinName'] or pad['num']}]"
    if kind == "J":
        plbl = "PIN" if re.fullmatch(r"\d+", pad["pinName"] or pad["num"]) else pad["pinName"]
        return f"J:{comp['value']}({comp['fp']})[{plbl}]"
    return f"{kind}:{comp['shortLabel']}({comp['fp']})"


def full_chain_edges(
    board: dict[str, Any],
    comp_by_id: dict[str, dict[str, Any]],
    start_comp: dict[str, Any],
    start_pad: dict[str, Any],
    max_depth: int = 6,
) -> list[str]:
    net = start_pad["net"]
    if not net:
        return ["NC"]
    if is_power_rail(net):
        return [f"RAIL:{net}"]

    def expand_net(cur_net: str, from_cid: str, visited: frozenset[str], depth: int) -> list[str]:
        if not cur_net:
            return ["NC"]
        if is_power_rail(cur_net):
            return [f"RAIL:{cur_net}"]
        if cur_net in visited:
            return ["CYCLE"]
        if depth >= max_depth:
            return ["..."]
        nxt_vis = visited | {cur_net}
        ni = board["nets"].get(cur_net)
        if not ni:
            return ["UNROUTED"]
        branches: list[str] = []
        seen: set[str] = set()
        for pid in ni["padIds"]:
            p = board["pads"][pid]
            c = comp_by_id.get(p["compId"]) if p["compId"] else None
            if not c or c["id"] == from_cid:
                continue
            lbl = terminal_label(c, p)
            dk = f"{c['id']}:{lbl}"
            if dk in seen:
                continue
            seen.add(dk)
            if c["kind"] in ("R", "C", "L", "D", "TVS", "NTC"):
                far_nets = sorted(
                    {
                        board["pads"][i]["net"]
                        for i in c["padIds"]
                        if board["pads"][i]["net"] and board["pads"][i]["net"] != cur_net
                    }
                )
                if not far_nets:
                    branches.append(f"{lbl} => NC")
                else:
                    far_parts = sorted(
                        " + ".join(expand_net(n2, c["id"], nxt_vis, depth + 1)) for n2 in far_nets
                    )
                    branches.append(f"{lbl} => ({' | '.join(far_parts)})")
            else:
                branches.append(lbl)
        branches.sort()
        return branches or ["OPEN"]

    return expand_net(net, start_comp["id"], frozenset(), 0)


def multiset_ged(edges_a: list[str], edges_b: list[str]) -> tuple[int, list[str], list[str]]:
    ca, cb = Counter(edges_a), Counter(edges_b)
    missing, extra = [], []
    for k in sorted(set(ca) | set(cb)):
        if ca[k] < cb[k]:
            missing.extend([k] * (cb[k] - ca[k]))
        elif ca[k] > cb[k]:
            extra.extend([k] * (ca[k] - cb[k]))
    return len(missing) + len(extra), missing, extra


def verify_board_isomorphism(
    board: dict[str, Any],
    allow_diffs: set[str] | None = None,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Run 6-hop full-chain isomorphism verification on an already-extracted `BoardData`."""
    allow = allow_diffs or set()
    comp_by_id = {c["id"]: c for c in board["components"]}

    buckets: dict[str, dict[str, Any]] = {}
    for c in board["components"]:
        if c["kind"] not in ("IC", "Q", "D", "J"):
            continue
        gk = comp_group_key(c)
        if not gk:
            continue
        gkey, ch = gk
        bkey = f"{gkey}|{c['mpn']}|{len(c['padIds'])}"
        buckets.setdefault(bkey, {"key": gkey, "value": c["value"], "members": []})["members"].append((int(ch), c))

    total_groups = 0
    total_pins = 0
    iso_pins = 0
    waived_findings: list[dict[str, Any]] = []
    fatal_findings: list[dict[str, Any]] = []

    for bkt in sorted(buckets.values(), key=lambda x: x["key"]):
        if len(bkt["members"]) < 2:
            continue
        total_groups += 1
        bkt["members"].sort(key=lambda t: t[0])
        first_pads = sorted(
            (board["pads"][i] for i in bkt["members"][0][1]["padIds"]),
            key=lambda p: (int(p["num"]) if p["num"].isdigit() else 9999, p["num"]),
        )
        for p0 in first_pads:
            pnum, pname = p0["num"], p0["pinName"]
            total_pins += len(bkt["members"])
            ch_edges = []
            for ch, comp in bkt["members"]:
                p = next((board["pads"][i] for i in comp["padIds"] if board["pads"][i]["num"] == pnum), None)
                edges = full_chain_edges(board, comp_by_id, comp, p, max_depth=max_depth) if p else ["MISSING_PAD"]
                xy = [p["x"], p["y"]] if p else [
                    round((comp["bbox"][0] + comp["bbox"][2]) * 0.5, 3),
                    round((comp["bbox"][1] + comp["bbox"][3]) * 0.5, 3),
                ]
                ch_edges.append((ch, comp["ref"], p["net"] if p else "", xy, edges, " ; ".join(edges)))
            consensus_sig = Counter(x[5] for x in ch_edges).most_common(1)[0][0]
            consensus_edges = next(x[4] for x in ch_edges if x[5] == consensus_sig)

            pin_token_num = f"{bkt['key']}.{pnum}"
            pin_token_name = f"{bkt['key']}.{pname}"

            def _is_pin_waived(member_ref: str) -> bool:
                if not allow:
                    return False
                cands = (
                    pin_token_num,
                    pin_token_name,
                    f"{member_ref}.{pnum}",
                    f"{member_ref}.{pname}",
                )
                for pat in allow:
                    for tok in cands:
                        if tok == pat or fnmatch.fnmatchcase(tok, pat):
                            return True
                return False

            for ch, ref, net, xy, edges, _sig in ch_edges:
                ged, miss, ext = multiset_ged(edges, consensus_edges)
                if ged > 0:
                    rec = {
                        "group": bkt["key"],
                        "ref": ref,
                        "pin": pnum,
                        "pinName": pname,
                        "net": net or "NC",
                        "xyMm": xy,
                        "ged": ged,
                        "missing": miss,
                        "extra": ext,
                    }
                    if _is_pin_waived(ref):
                        waived_findings.append(rec)
                    else:
                        fatal_findings.append(rec)
                else:
                    iso_pins += 1

    return {
        "pass": len(fatal_findings) == 0,
        "board": board["meta"]["title"],
        "groups": total_groups,
        "totalPins": total_pins,
        "identicalPins": iso_pins,
        "waived": waived_findings,
        "fatal": fatal_findings,
    }


def verify_isomorphism(
    pcb_path: str | Path,
    allow_diffs: set[str] | None = None,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Load an EasyEDA Pro board and run 6-hop multi-channel isomorphism verification."""
    board = extract_from_path(pcb_path)
    return verify_board_isomorphism(board, allow_diffs=allow_diffs, max_depth=max_depth)
