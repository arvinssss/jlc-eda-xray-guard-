#!/usr/bin/env python3
"""Generate a deterministic fault-injected EasyEDA Pro (.eprj3) demo project.

Clones a clean sanitized reference board (`examples/esc_4in1_6layer_65x65`) into
`examples/fault_injection_demo` and injects two realistic, DRC-evading or DFM-violating
defects for repeatable negative-path verification:
  1. Fault A (ISO-6HOP): Replaces Channel-2 gate resistor `R_GH2U` value with `10kΩ`
     instead of `4.7Ω`, breaking 6-hop multi-channel isomorphism while still passing
     basic electrical connectivity.
  2. Fault B (GEOM-ORTHO-90): Appends two connected Layer-1 copper segments meeting
     at an exact 90-degree orthogonal corner on net `M2_GH_U`.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from jlc_xray_guard.epcb_parser import extract_from_path  # noqa: E402


def generate_faulty_demo(src_dir: Path, dst_dir: Path) -> dict[str, object]:
    src_dir = src_dir.resolve()
    dst_dir = dst_dir.resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Reference fixture not found: {src_dir}")

    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(src_dir, dst_dir)

    # Rename .eprj3 and update clean metadata
    old_eprjs = list(dst_dir.glob("*.eprj3"))
    if not old_eprjs:
        raise FileNotFoundError(f"No .eprj3 found in {dst_dir}")
    meta = json.loads(old_eprjs[0].read_text(encoding="utf-8"))
    meta["name"] = "fault_injection_demo"
    meta["content"] = "Fault-injected 6-layer ESC demo (CH2 R_GH2U value mismatch + L1 90-deg bend)"
    meta["owner_uuid"] = ""
    meta["creator_uuid"] = ""
    meta["modifier_uuid"] = ""
    old_eprjs[0].unlink()
    (dst_dir / "fault_injection_demo.eprj3").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    pcb_path = dst_dir / "pcb" / "PCB1.epcb2"
    lines = pcb_path.read_text(encoding="utf-8").splitlines()

    # Locate R_GH2U component id via its Designator ATTR
    target_comp_id = None
    for ln in lines:
        if '"key":"Designator"' in ln and '"value":"R_GH2U"' in ln:
            head_s, body_s = ln.split("||", 1)
            body = json.loads(body_s.rstrip("|"))
            target_comp_id = body.get("parentId")
            break
    if not target_comp_id:
        raise RuntimeError("Could not find component R_GH2U in reference PCB")

    # Fault A: Miswire R_GH2U pin 2 PAD_NET from M2_GH_U -> GND (classic copy-paste channel wiring bug)
    mutated_net = False
    out_lines: list[str] = []
    max_ticket = 500000
    for ln in lines:
        if "||" in ln:
            try:
                head = json.loads(ln.split("||", 1)[0])
                t = int(head.get("ticket", 0))
                if t > max_ticket:
                    max_ticket = t
            except Exception:
                pass
        if (
            not mutated_net
            and '"type":"PAD_NET"' in ln
            and target_comp_id in ln
            and '"padNet":"M2_GH_U"' in ln
            and "||" in ln
        ):
            head_s, body_s = ln.split("||", 1)
            body = json.loads(body_s.rstrip("|"))
            body["padNet"] = "GND"
            out_lines.append(f"{head_s}||{json.dumps(body, ensure_ascii=False, separators=(',', ':'))}|")
            mutated_net = True
        else:
            out_lines.append(ln)

    if not mutated_net:
        raise RuntimeError(f"Failed to mutate PAD_NET for {target_comp_id}")

    # Fault B: Append two L1 copper segments meeting at an exact 90-degree corner (1 mil = 0.0254 mm)
    # Placed in free routing space inside board bounds near (25.400 mm, 63.500 mm)
    x0, y0 = 960.0, 2500.0
    x1, y1 = 1000.0, 2500.0
    x2, y2 = 1000.0, 2540.0
    seg1_h = {"type": "LINE", "ticket": max_ticket + 10, "id": "fault_demo_90_seg1"}
    seg1_b = {
        "partitionId": "", "groupId": 0, "layerId": 1, "netName": "M2_GH_U",
        "startX": x0, "startY": y0, "endX": x1, "endY": y1,
        "width": 10.0, "lineType": 0, "locked": False,
    }
    seg2_h = {"type": "LINE", "ticket": max_ticket + 11, "id": "fault_demo_90_seg2"}
    seg2_b = {
        "partitionId": "", "groupId": 0, "layerId": 1, "netName": "M2_GH_U",
        "startX": x1, "startY": y1, "endX": x2, "endY": y2,
        "width": 10.0, "lineType": 0, "locked": False,
    }
    out_lines.append(f"{json.dumps(seg1_h, separators=(',', ':'))}||{json.dumps(seg1_b, separators=(',', ':'))}|")
    out_lines.append(f"{json.dumps(seg2_h, separators=(',', ':'))}||{json.dumps(seg2_b, separators=(',', ':'))}|")

    # ------------------------------------------------------------------
    # Faults C..I: one deterministic sample per P0 manufacturing rule.
    # All injected geometry uses the isolated net `FAULT_DEMO` so it cannot
    # corrupt the reference board's real nets or the 6-hop isomorphism gate.
    # ------------------------------------------------------------------
    board = extract_from_path(src_dir)
    xs = [float(p[0]) for p in board["outline"]]
    ys = [float(p[1]) for p in board["outline"]]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    mm_per_mil = 0.0254
    ticket = max_ticket + 100
    injected: list[dict[str, object]] = []

    def add_line(fid: str, net: str, x1: float, y1: float, x2: float, y2: float, width_mm: float) -> None:
        nonlocal ticket
        ticket += 1
        head = {"type": "LINE", "ticket": ticket, "id": fid}
        body = {
            "partitionId": "", "groupId": 0, "layerId": 1, "netName": net,
            "startX": round(x1 / mm_per_mil, 4), "startY": round(y1 / mm_per_mil, 4),
            "endX": round(x2 / mm_per_mil, 4), "endY": round(y2 / mm_per_mil, 4),
            "width": round(width_mm / mm_per_mil, 4), "lineType": 0, "locked": False,
        }
        out_lines.append(f"{json.dumps(head, separators=(',', ':'))}||{json.dumps(body, separators=(',', ':'))}|")

    def add_via(fid: str, net: str, x: float, y: float, d_mm: float, hole_mm: float) -> None:
        nonlocal ticket
        ticket += 1
        head = {"type": "VIA", "ticket": ticket, "id": fid}
        body = {
            "netName": net,
            "centerX": round(x / mm_per_mil, 4), "centerY": round(y / mm_per_mil, 4),
            "viaDiameter": round(d_mm / mm_per_mil, 4), "holeDiameter": round(hole_mm / mm_per_mil, 4),
        }
        out_lines.append(f"{json.dumps(head, separators=(',', ':'))}||{json.dumps(body, separators=(',', ':'))}|")

    bx, by = min_x + 2.0, min_y + 2.0

    # C: narrow trace (0.0762 mm < 0.090 mm hard floor)
    add_line("fault_narrow_trace", "FAULT_DEMO", bx, by, bx + 4.0, by, 0.0762)
    injected.append({"id": "GEOM-NARROW-TRACE", "detail": "0.0762 mm trace on L1"})

    # D: non-octilinear segment (dx=4, dy=3 -> 36.87 deg)
    add_line("fault_non_octilinear", "FAULT_DEMO", bx, by + 3.0, bx + 4.0, by + 6.0, 0.254)
    injected.append({"id": "GEOM-NON-OCTILINEAR", "detail": "36.87 deg trace on L1"})

    # E: same-net collinear overlap (3 mm shared span)
    add_line("fault_overlap_a", "FAULT_DEMO", bx, by + 9.0, bx + 4.0, by + 9.0, 0.254)
    add_line("fault_overlap_b", "FAULT_DEMO", bx + 3.0, by + 9.0, bx + 7.0, by + 9.0, 0.254)
    injected.append({"id": "TOPO-SAME-NET-OVERLAP", "detail": "3 mm collinear overlap on FAULT_DEMO"})

    # F: dangling stub (both ends floating, G43)
    add_line("fault_dangling_stub", "FAULT_DEMO", bx, by + 12.0, bx + 4.0, by + 12.0, 0.254)
    injected.append({"id": "TOPO-DANGLING-STUB", "detail": "floating 4 mm segment on L1"})

    # G: insufficient annular ring (0.508 dia / 0.4572 drill -> 0.0254 mm ring)
    add_via("fault_via_annular", "FAULT_DEMO", bx + 9.0, by, 0.508, 0.4572)
    injected.append({"id": "GEOM-VIA-ANNULAR-WALL", "detail": "0.0254 mm annular ring"})

    # H: insufficient hole-wall gap (0.5 mm pitch, 0.254 mm holes -> 0.246 mm wall)
    add_via("fault_via_wall_a", "FAULT_DEMO", bx + 9.0, by + 3.0, 0.45, 0.254)
    add_via("fault_via_wall_b", "FAULT_DEMO", bx + 9.0, by + 3.5, 0.45, 0.254)
    injected.append({"id": "GEOM-VIA-ANNULAR-WALL", "detail": "0.246 mm hole-wall gap"})

    # I: copper-to-board-edge clearance (0.15 mm centreline offset, 0.1524 mm width)
    add_line("fault_edge_clearance", "FAULT_DEMO",
             min_x + 0.15, by + 16.0, min_x + 0.15, by + 18.0, 0.1524)
    injected.append({"id": "GEOM-EDGE-CLEARANCE", "detail": "0.074 mm copper-to-edge on L1"})

    # J: via inside a fine-pitch pad (R1 ban)
    pad_target = next(
        (
            p for p in board["pads"]
            if float(p.get("hole", 0.0)) == 0.0
            and 0.0 < min(float(p.get("w", 0.0)), float(p.get("h", 0.0))) <= 0.60
            and float(p.get("w", 0.0)) * float(p.get("h", 0.0)) < 1.80
            and p.get("net")
        ),
        None,
    )
    if pad_target is not None:
        add_via("fault_via_in_pad", str(pad_target.get("net")),
                float(pad_target["x"]), float(pad_target["y"]), 0.3048, 0.1524)
        injected.append({
            "id": "GEOM-VIA-IN-PAD",
            "detail": f"via inside {pad_target.get('ref')}.{pad_target.get('num')} "
                      f"({float(pad_target['w']):.2f}x{float(pad_target['h']):.2f} mm)",
        })

    pcb_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return {
        "output": str(dst_dir),
        "injected_faults": [
            {"id": "ISO-6HOP", "target": "R_GH2U.2", "detail": "Miswired net M2_GH_U -> GND on CH2"},
            {"id": "GEOM-ORTHO-90", "net": "M2_GH_U", "layer": "L1", "corner_mm": [round(x1 * 0.0254, 3), round(y1 * 0.0254, 3)]},
            *injected,
        ],
    }


def main() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description="Generate fault-injected EasyEDA Pro test project.")
    ap.add_argument("--src", default=str(repo_root / "examples" / "esc_4in1_6layer_65x65"))
    ap.add_argument("--dst", default=str(repo_root / "examples" / "fault_injection_demo"))
    args = ap.parse_args()
    res = generate_faulty_demo(Path(args.src), Path(args.dst))
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
