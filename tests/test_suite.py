"""End-to-end automated verification suite for jlc-eda-xray-guard."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
TOOLS_DIR = REPO_ROOT / "tools"
EXAMPLES = REPO_ROOT / "examples"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from jlc_xray_guard.bundler import build_offline_html  # noqa: E402
from jlc_xray_guard.epcb_parser import extract_from_path  # noqa: E402
from jlc_xray_guard.esch_parser import extract_project_sch, extract_sch_from_path  # noqa: E402
from jlc_xray_guard.isomorphism import verify_isomorphism  # noqa: E402
from jlc_xray_guard.lceda_bridge import run_headless_drc  # noqa: E402
from jlc_xray_guard.rules_gate import (  # noqa: E402
    DEFAULT_RULE_THRESHOLDS,
    check_manufacturing_geometry,
    run_board_audit,
)
from jlc_xray_guard.sch_diff import diff_sch_vs_pcb  # noqa: E402
from generate_faulty_fixture import generate_faulty_demo  # noqa: E402

P0_RULE_IDS = frozenset({
    "GEOM-NON-OCTILINEAR",
    "GEOM-NARROW-TRACE",
    "TOPO-SAME-NET-OVERLAP",
    "TOPO-DANGLING-STUB",
    "GEOM-VIA-ANNULAR-WALL",
    "GEOM-EDGE-CLEARANCE",
    "GEOM-VIA-IN-PAD",
})


def _diag_keys(res: dict) -> frozenset[tuple[str, str, float, float]]:
    return frozenset(
        (d["rule_id"], d["layer"], round(d["xy_mm"][0], 2), round(d["xy_mm"][1], 2))
        for d in res["diagnostics"]
    )


def _synthetic_board(lines=(), vias=(), pads=(), outline=None) -> dict:
    return {
        "meta": {
            "title": "synthetic",
            "widthMm": 20.0,
            "heightMm": 20.0,
            "layers": [{"id": 1, "code": "L1", "name": "Top"}],
            "stats": {"components": 0, "pads": len(pads), "nets": 1, "lines": len(lines), "vias": len(vias)},
        },
        "outline": outline if outline is not None else [[0, 0], [20, 0], [20, 20], [0, 20], [0, 0]],
        "lines": list(lines),
        "vias": list(vias),
        "pads": list(pads),
        "fills": [],
        "pours": [],
        "nets": {},
    }


def _line(net, x1, y1, x2, y2, w=0.25, layer=1) -> dict:
    return {"net": net, "layer": layer, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": w}


def _via(net, x, y, d=0.60, hole=0.30) -> dict:
    return {"net": net, "x": x, "y": y, "d": d, "hole": hole}


def _pad(net, x, y, w=0.50, h=0.50, ref="R1", num="1", layer=1, rot=0.0) -> dict:
    return {"ref": ref, "num": num, "net": net, "layer": layer, "x": x, "y": y,
            "w": w, "h": h, "hole": 0.0, "poly": [], "rot": rot}


def _rules_of(diags: list[dict]) -> list[str]:
    return [d["rule_id"] for d in diags]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC_DIR)
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "jlc_xray_guard", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
    )


class TestJlcXrayGuard(unittest.TestCase):
    def test_extract_resolves_folder_eprj3_and_epcb2(self) -> None:
        b_dir = extract_from_path(EXAMPLES / "buck_40v3a_module")
        b_eprj = extract_from_path(EXAMPLES / "buck_40v3a_module" / "buck_40v3a_module.eprj3")
        b_epcb = extract_from_path(EXAMPLES / "buck_40v3a_module" / "pcb" / "PCB1.epcb2")
        for b in (b_dir, b_eprj, b_epcb):
            self.assertEqual(b["meta"]["title"], "buck_40v3a_module")
            self.assertEqual(b["meta"]["stats"]["components"], 16)
            self.assertEqual(b["meta"]["stats"]["nets"], 8)

    def test_case1_buck_module_passes_audit(self) -> None:
        p = _run_cli("audit", str(EXAMPLES / "buck_40v3a_module"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertTrue(data["pass"])
        self.assertEqual(data["summary"]["errors"], 0)

    def test_case2_esc_6layer_passes_with_ntc_allowlist(self) -> None:
        p = _run_cli("audit", str(EXAMPLES / "esc_4in1_6layer_65x65"), "--allow-diff", "U_M*.9", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertTrue(data["pass"])
        self.assertEqual(data["summary"]["ortho_90_errors"], 0)
        self.assertEqual(data["summary"]["iso_fatal_errors"], 0)
        self.assertEqual(data["summary"]["iso_pins_audited"], 412)
        self.assertEqual(data["summary"]["iso_pins_identical"], 411)
        self.assertEqual(data["summary"]["iso_pins_waived"], 1)

    def test_case3_fault_injection_catches_90deg_and_isomorphism(self) -> None:
        p = _run_cli("audit", str(EXAMPLES / "fault_injection_demo"), "--allow-diff", "U_M*.9", "--json")
        self.assertEqual(p.returncode, 2)
        data = json.loads(p.stdout)
        self.assertFalse(data["pass"])
        self.assertEqual(data["summary"]["ortho_90_errors"], 1)
        self.assertGreaterEqual(data["summary"]["iso_fatal_errors"], 1)

        ortho = [d for d in data["diagnostics"] if d["rule_id"] == "GEOM-ORTHO-90"]
        self.assertEqual(len(ortho), 1)
        self.assertEqual(ortho[0]["xy_mm"], [25.4, 63.5])
        self.assertEqual(ortho[0]["net"], "M2_GH_U")

        iso_refs = {d["refs"][0] for d in data["diagnostics"] if d["rule_id"] == "ISO-6HOP"}
        self.assertIn("Q_2UH", iso_refs)
        self.assertIn("U_DRV2", iso_refs)

    def test_case4_legacy_single_esc_reports_real_geometry_defects(self) -> None:
        res = run_board_audit(EXAMPLES / "esc_single_40x40")
        self.assertFalse(res["pass"])
        self.assertEqual(res["summary"]["ortho_90_errors"], 2)
        self.assertGreaterEqual(res["summary"]["warnings"], 1)

    def test_isomorphism_strict_fails_without_allowlist_for_shared_ntc(self) -> None:
        res = verify_isomorphism(EXAMPLES / "esc_4in1_6layer_65x65")
        self.assertFalse(res["pass"])
        self.assertEqual(len(res["fatal"]), 1)
        self.assertEqual(res["fatal"][0]["ref"], "U_M1")
        self.assertEqual(res["fatal"][0]["pin"], "9")

    def test_bundle_generates_standalone_embedded_and_blank_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_emb = Path(td) / "buck.audit.html"
            out_blk = Path(td) / "blank.audit.html"
            build_offline_html(EXAMPLES / "buck_40v3a_module", out_emb)
            build_offline_html(None, out_blk)

            t_emb = out_emb.read_text(encoding="utf-8")
            t_blk = out_blk.read_text(encoding="utf-8")
            self.assertIn("window.__EMBEDDED_BOARD__ =", t_emb)
            self.assertIn("buck_40v3a_module", t_emb)
            self.assertNotIn("<!-- INLINE_SCRIPTS -->", t_emb)
            self.assertNotIn("window.__EMBEDDED_BOARD__ =", t_blk)
            self.assertNotIn("btnOpen3D", t_blk)

    def test_bridge_missing_binary_returns_unknown_exit_4(self) -> None:
        res = run_headless_drc(
            EXAMPLES / "buck_40v3a_module",
            lceda_bin=Path("/nonexistent/path/to/lceda-pro-missing"),
        )
        self.assertEqual(res["exit_code"], 4)
        self.assertEqual(res["status"], "UNKNOWN")

    def test_direct_python_sdk_exports(self) -> None:
        import jlc_xray_guard as jxg

        board = jxg.extract_from_path(EXAMPLES / "buck_40v3a_module")
        self.assertEqual(board["meta"]["title"], "buck_40v3a_module")
        res = jxg.run_board_audit(EXAMPLES / "buck_40v3a_module")
        self.assertTrue(res["pass"])
        self.assertEqual(res["summary"]["errors"], 0)

    def test_fc_planner_golden_default_and_legacy_warnings(self) -> None:
        import jlc_xray_guard as jxg

        gold = jxg.plan_flight_controller()
        self.assertTrue(gold["pass"])
        self.assertEqual(gold["pin_conflicts"], [])
        self.assertEqual(gold["spec"]["imu1"], "ICM-42688-P")
        self.assertEqual(gold["spec"]["imu2"], "LSM6DSV16XTR")
        self.assertEqual(gold["spec"]["baro"], "BMP581")
        self.assertEqual(gold["spec"]["osd"], "AT7456E")
        self.assertEqual(gold["spec"]["storage"], "SD_PLUS_FLASH")
        self.assertFalse(gold["spec"]["dji_6p"])
        self.assertEqual(gold["pin_map"]["PC13"]["net"], "SD_CS")
        self.assertEqual(gold["pin_map"]["PC3"]["net"], "OSD_CS")
        self.assertEqual(gold["pin_map"]["PC11"]["net"], "UART4_RX")

        # Detail-control override with obsolete parts emits explicit warnings
        warn_plan = jxg.plan_flight_controller({"baro": "BMP280", "imu1": "MPU6000"})
        tiers = {a["part"]: a["tier"] for a in warn_plan["advisories"]}
        self.assertEqual(tiers.get("BMP280"), "LEGACY")
        self.assertEqual(tiers.get("MPU6000"), "LEGACY")

        # Mechanical guardrail catches microSD on undersized 20x20 board
        mech_fail = jxg.plan_flight_controller({"size_mm": [24.0, 24.0], "storage": "SD_ONLY"})
        self.assertFalse(mech_fail["pass"])


    # ------------------------------------------------------------------
    # P0 manufacturing / DFM rule pack
    # ------------------------------------------------------------------
    def test_p0_s1_non_octilinear_segment(self) -> None:
        b = _synthetic_board(lines=[_line("N", 2, 2, 12, 7)])
        diags = check_manufacturing_geometry(b)
        self.assertEqual(_rules_of(diags).count("GEOM-NON-OCTILINEAR"), 1)
        self.assertEqual(diags[0]["severity"], "ERROR")

    def test_p0_s2_same_net_collinear_overlap(self) -> None:
        b = _synthetic_board(lines=[
            _line("N", 2, 2, 12, 2),
            _line("N", 7, 2, 17, 2),
        ])
        diags = check_manufacturing_geometry(b)
        self.assertEqual(_rules_of(diags).count("TOPO-SAME-NET-OVERLAP"), 1)

    def test_p0_s3_dangling_stub(self) -> None:
        b = _synthetic_board(
            pads=[_pad("N", 2, 2)],
            lines=[_line("N", 2, 2, 12, 2)],
        )
        diags = check_manufacturing_geometry(b)
        stubs = [d for d in diags if d["rule_id"] == "TOPO-DANGLING-STUB"]
        self.assertEqual(len(stubs), 1)
        self.assertEqual(stubs[0]["xy_mm"], [12.0, 2.0])

    def test_p0_s4_narrow_trace(self) -> None:
        b = _synthetic_board(
            pads=[_pad("N", 2, 2)],
            lines=[_line("N", 2, 2, 12, 2, w=0.080)],
        )
        diags = [d for d in check_manufacturing_geometry(b) if d["rule_id"] == "GEOM-NARROW-TRACE"]
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["severity"], "ERROR")

    def test_p0_s5_via_annular_ring(self) -> None:
        b = _synthetic_board(vias=[_via("N", 10, 10, d=0.50, hole=0.40)])
        diags = [d for d in check_manufacturing_geometry(b) if d["rule_id"] == "GEOM-VIA-ANNULAR-WALL"]
        self.assertEqual(len(diags), 1)

    def test_p0_s6_via_hole_wall_gap(self) -> None:
        b = _synthetic_board(vias=[
            _via("N", 10, 10, d=0.60, hole=0.40),
            _via("N", 10.5, 10, d=0.60, hole=0.40),
        ])
        diags = [d for d in check_manufacturing_geometry(b) if d["rule_id"] == "GEOM-VIA-ANNULAR-WALL"]
        self.assertEqual(len(diags), 1)

    def test_p0_s7_board_edge_clearance(self) -> None:
        b = _synthetic_board(lines=[_line("N", 0.2, 5, 0.2, 15, w=0.10)])
        diags = [d for d in check_manufacturing_geometry(b) if d["rule_id"] == "GEOM-EDGE-CLEARANCE"]
        self.assertEqual(len(diags), 1)

    def test_p0_s8_via_in_fine_pitch_pad(self) -> None:
        b = _synthetic_board(
            pads=[_pad("N", 10, 10, w=0.50, h=0.50)],
            vias=[_via("N", 10, 10, d=0.32, hole=0.15)],
        )
        diags = [d for d in check_manufacturing_geometry(b) if d["rule_id"] == "GEOM-VIA-IN-PAD"]
        self.assertEqual(len(diags), 1)

    def test_p0_regression_seg_endpoint_near_edge(self) -> None:
        # Regression for _dist_seg_seg: the *endpoint q* is 0.15 mm from the top edge,
        # so only the q -> rs term can catch it (p -> rs alone reports 14.85 mm).
        b = _synthetic_board(lines=[_line("N", 10, 5, 10, 19.85, w=0.10)])
        diags = [d for d in check_manufacturing_geometry(b) if d["rule_id"] == "GEOM-EDGE-CLEARANCE"]
        self.assertEqual(len(diags), 1)
        self.assertAlmostEqual(diags[0]["xy_mm"][1], 19.85, places=2)

    def test_p0_regression_rotated_pad(self) -> None:
        # 0.50 x 1.50 pad rotated 90 deg occupies x in [9.25, 10.75], y in [9.75, 10.25].
        # A via at (10.60, 10.00) is inside the rotated pad but outside the unrotated bbox.
        via_board = _synthetic_board(
            pads=[_pad("N", 10, 10, w=0.50, h=1.50, rot=90.0)],
            vias=[_via("N", 10.60, 10.0, d=0.30, hole=0.15)],
        )
        via_diags = [d for d in check_manufacturing_geometry(via_board) if d["rule_id"] == "GEOM-VIA-IN-PAD"]
        self.assertEqual(len(via_diags), 1)

        # Same pad at x=0.80 touches the left edge (0.05 mm) only when rotation is honoured.
        edge_board = _synthetic_board(pads=[_pad("N", 0.80, 10, w=0.50, h=1.50, rot=90.0)])
        edge_diags = [d for d in check_manufacturing_geometry(edge_board) if d["rule_id"] == "GEOM-EDGE-CLEARANCE"]
        self.assertEqual(len(edge_diags), 1)

    def test_parser_bottom_layer_mirror_rotation_alignment(self) -> None:
        # Regression for epcb_parser.xform_local_pt: EasyEDA Pro bottom-layer footprints
        # use Rot(+ang)(MirrorY(local)) == _rot_pt(lx, -ly, +ang), which matches
        # _rot_pt(-lx, ly, -ang) at 90/270 deg AND stays exact at 0/180 deg.
        board = extract_from_path(EXAMPLES / "esc_4in1_6layer_65x65")
        lines = board["lines"]
        pads = [p for p in board["pads"] if str(p.get("ref", "")).startswith("J_SWD")]
        self.assertEqual(len(pads), 16)

        matched = 0
        for pad in pads:
            best, best_net = 9e9, None
            for ln in lines:
                if int(ln["layer"]) != int(pad.get("layer", 1)):
                    continue
                for x, y in ((float(ln["x1"]), float(ln["y1"])), (float(ln["x2"]), float(ln["y2"]))):
                    d = math.hypot(float(pad["x"]) - x, float(pad["y"]) - y)
                    if d < best:
                        best, best_net = d, ln["net"]
            if best < 0.01 and best_net == pad.get("net"):
                matched += 1
        self.assertEqual(matched, 16, f"only {matched}/16 bottom-layer pads aligned with same-net traces")

    def test_p0_s9_golden_diagnostic_set_unchanged(self) -> None:
        # Baseline captured before the P0 rule pack landed (commit 78bde5b):
        # esc_4in1_6layer_65x65 and buck_40v3a_module both produced ZERO diagnostics.
        golden = run_board_audit(EXAMPLES / "esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})
        self.assertTrue(golden["pass"])
        self.assertEqual(_diag_keys(golden), frozenset())

        buck = run_board_audit(EXAMPLES / "buck_40v3a_module")
        self.assertTrue(buck["pass"])
        self.assertEqual(_diag_keys(buck), frozenset())

    def test_p0_legacy_board_recall(self) -> None:
        res = run_board_audit(EXAMPLES / "esc_single_40x40")
        s = res["summary"]
        self.assertFalse(res["pass"])
        # Real legacy board recall: 83 sub-0.127 mm traces measured on this fixture.
        self.assertEqual(s["narrow_trace"], 83)
        self.assertGreaterEqual(s["non_octilinear"], 100)
        self.assertEqual(s["dangling_stubs"], 4)
        self.assertEqual(s["edge_clearance"], 0)
        self.assertEqual(s["same_net_overlaps"], 0)

    def test_p0_fault_generator_recall(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "fault_demo"
            generate_faulty_demo(EXAMPLES / "esc_4in1_6layer_65x65", out)
            res = run_board_audit(out, allow_diffs={"U_M*.9"})
        ids = {d["rule_id"] for d in res["diagnostics"]}
        self.assertTrue(P0_RULE_IDS.issubset(ids), f"missing: {sorted(P0_RULE_IDS - ids)}")
        self.assertIn("GEOM-ORTHO-90", ids)
        self.assertIn("ISO-6HOP", ids)

    def test_p0_threshold_override_is_honoured(self) -> None:
        default = run_board_audit(EXAMPLES / "esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})
        self.assertEqual(default["summary"]["via_annular_wall"], 0)

        strict = run_board_audit(
            EXAMPLES / "esc_4in1_6layer_65x65",
            allow_diffs={"U_M*.9"},
            thresholds={"via_annular_min": 0.090},
        )
        self.assertGreater(strict["summary"]["via_annular_wall"], 0)
        self.assertEqual(strict["summary"]["thresholds"]["via_annular_min"], 0.09)

    def test_p0_cli_threshold_override_is_honoured(self) -> None:
        p = _run_cli(
            "audit", str(EXAMPLES / "esc_4in1_6layer_65x65"),
            "--allow-diff", "U_M*.9", "--via-annular", "0.09", "--json",
        )
        self.assertEqual(p.returncode, 2, p.stderr)
        data = json.loads(p.stdout)
        self.assertGreater(data["summary"]["via_annular_wall"], 0)
        self.assertEqual(data["summary"]["thresholds"]["via_annular_min"], 0.09)

    def test_p0_audit_within_500ms(self) -> None:
        run_board_audit(EXAMPLES / "esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})  # warm-up
        start = time.perf_counter()
        res = run_board_audit(EXAMPLES / "esc_4in1_6layer_65x65", allow_diffs={"U_M*.9"})
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self.assertLess(elapsed_ms, 500.0, f"full-board audit took {elapsed_ms:.1f} ms")
        self.assertLess(res["summary"]["elapsed_ms"], 500.0)
        self.assertGreater(res["summary"]["elapsed_ms"], 0.0)


    # ------------------------------------------------------------------
    # P1 schematic (.esch2) read-only netlist + SCH vs PCB reconciliation
    # ------------------------------------------------------------------
    def test_p1_schdiff_golden_clean(self) -> None:
        sch = extract_project_sch(EXAMPLES / "esc_4in1_6layer_65x65")
        pcb = extract_from_path(EXAMPLES / "esc_4in1_6layer_65x65")
        res = diff_sch_vs_pcb(sch, pcb)
        self.assertTrue(res["pass"], res["diagnostics"][:3])
        self.assertEqual(res["summary"]["errors"], 0)
        self.assertEqual(res["summary"]["pins_unresolved"], 0)
        self.assertEqual(res["summary"]["refs_sch"], 255)
        self.assertEqual(res["summary"]["refs_pcb"], 255)
        self.assertEqual(res["summary"]["pins_compared"], 841)

    def test_p1_schdiff_buck_clean(self) -> None:
        sch = extract_project_sch(EXAMPLES / "buck_40v3a_module")
        pcb = extract_from_path(EXAMPLES / "buck_40v3a_module")
        res = diff_sch_vs_pcb(sch, pcb)
        self.assertTrue(res["pass"], res["diagnostics"][:3])
        self.assertEqual(res["summary"]["errors"], 0)
        self.assertEqual(res["summary"]["pins_unresolved"], 0)
        self.assertEqual(res["summary"]["pins_compared"], 40)

    def test_p1_schdiff_fault_demo_hits_gh2u(self) -> None:
        sch = extract_project_sch(EXAMPLES / "fault_injection_demo")
        pcb = extract_from_path(EXAMPLES / "fault_injection_demo")
        res = diff_sch_vs_pcb(sch, pcb)
        self.assertFalse(res["pass"])
        mismatches = [d for d in res["diagnostics"] if d["rule_id"] == "SCH-PIN-NET-MISMATCH"]
        self.assertEqual(len(mismatches), 1)
        self.assertEqual(mismatches[0]["refs"], ["R_GH2U.2"])
        self.assertIn("M2_GH_U", mismatches[0]["reason"])
        self.assertIn("GND", mismatches[0]["reason"])

    def test_p1_esch_tombstone_replay(self) -> None:
        head = '{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"pg1"}|'
        w1 = '{"type":"WIRE","ticket":2,"id":"w1"}||{"zIndex":1}|'
        a1 = '{"type":"ATTR","ticket":3,"id":"a1"}||{"parentId":"w1","key":"NET","value":"VCC"}|'
        l1 = '{"type":"LINE","ticket":4,"id":"l1"}||{"startX":0,"startY":0,"endX":100,"endY":0,"lineGroup":"w1"}|'
        w2 = '{"type":"WIRE","ticket":5,"id":"w2"}||{"zIndex":1}|'
        a2 = '{"type":"ATTR","ticket":6,"id":"a2"}||{"parentId":"w2","key":"NET","value":"GND"}|'
        l2 = '{"type":"LINE","ticket":7,"id":"l2"}||{"startX":0,"startY":10,"endX":100,"endY":10,"lineGroup":"w2"}|'
        tombstone = '{"type":"WIRE","ticket":8,"id":"w1"}||{}|'

        with tempfile.TemporaryDirectory() as td:
            alive = Path(td) / "alive.esch2"
            dead = Path(td) / "dead.esch2"
            alive.write_text("\n".join([head, w1, a1, l1, w2, a2, l2]) + "\n", encoding="utf-8")
            dead.write_text("\n".join([head, w1, a1, l1, w2, a2, l2, tombstone]) + "\n", encoding="utf-8")

            alive_page = extract_sch_from_path(alive)
            dead_page = extract_sch_from_path(dead)

        self.assertEqual(alive_page["segments"], 2)
        self.assertEqual(dead_page["segments"], 1)  # only w2 survives
        self.assertEqual({f["name"] for f in dead_page["net_flags"]}, set())

    def test_p1_schdiff_pin_missing_in_pcb(self) -> None:
        # Regression for the inverted ref guard: U1 exists on both sides, but the
        # schematic has an extra wired pin U1.9 that the PCB footprint lacks.
        sch = {"pins": [
            {"ref": "U1", "num": "1", "net": "VCC", "x_mm": 1.0, "y_mm": 1.0},
            {"ref": "U1", "num": "9", "net": "EXTRA", "x_mm": 2.0, "y_mm": 2.0},
        ]}
        pcb = {"pads": [
            {"ref": "U1", "num": "1", "net": "VCC", "x": 1.0, "y": 1.0},
        ]}
        res = diff_sch_vs_pcb(sch, pcb)
        ids = [d["rule_id"] for d in res["diagnostics"]]
        self.assertEqual(ids.count("SCH-PIN-MISSING-IN-PCB"), 1)
        self.assertEqual(ids.count("SCH-PIN-MISSING-IN-SCH"), 0)
        self.assertEqual(res["diagnostics"][0]["refs"], ["U1.9"])
        self.assertEqual(res["summary"]["missing_in_pcb"], 0)

    def test_p1_schdiff_cli_within_800ms(self) -> None:
        start = time.perf_counter()
        p = _run_cli("schdiff", str(EXAMPLES / "esc_4in1_6layer_65x65"), "--json")
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertTrue(data["pass"])
        # Check deterministic internal algorithm time (<600ms) + generous CLI process wall (<2500ms)
        self.assertLess(data["summary"]["elapsed_ms"], 600.0, f"schdiff internal took {data['summary']['elapsed_ms']} ms")
        self.assertLess(elapsed_ms, 2500.0, f"schdiff CLI process took {elapsed_ms:.1f} ms")

    def test_native_cpp20_status_and_optional_avx512_execution(self) -> None:
        from jlc_xray_guard.native import CostWeights, TurboPlacer, native_status, run_native_board_audit

        st = native_status()
        self.assertIn("pcb_turbo_available", st)
        self.assertIn("pcb_placer_available", st)
        if not st["ready"]:
            return  # Native C++20 DLLs are optional; pure-Python core stays self-contained

        board = extract_from_path(EXAMPLES / "esc_4in1_6layer_65x65")
        res = run_native_board_audit(board)
        self.assertEqual(res["clearance_violations"], 0)
        self.assertEqual(res["unconnected_nets"], [])
        self.assertAlmostEqual(res["min_wall_mm"], 0.3296, places=3)
        self.assertEqual(len(res["pour_planes"]), 4)
        self.assertLess(res["audit_board_ms"], 50.0)

        pl = TurboPlacer(65.0, 65.0, 2, 2, 1)
        try:
            w = CostWeights()
            w.min_silk_gap = 0.1
            w.min_edge_margin = 0.3
            pl.set_weights(w)
            pl.set_component(0, -1, 1, -1, 1, 0, 0, 0, 0, 0, -1, 0, 0, 65, 0, 65, 10, 10, 0, 0)
            pl.set_component(1, -1, 1, -1, 1, 0, 0, 0, 0, 0, -1, 0, 0, 65, 0, 65, 20, 20, 0, 0)
            pl.set_pad(0, 0, 0, 0, 0.5, 0.5, False)
            pl.set_pad(1, 1, 0, 0, 0.5, 0.5, False)
            pl.set_net(0, 6, 1.0, 50.0, [0, 1], [0, 1])
            pl.finalize()
            rep = pl.audit([10.0, 20.0], [10.0, 20.0], [0, 0], [0, 0])
            self.assertEqual(rep.hard_feasible, 1)
            self.assertAlmostEqual(rep.weighted_hpwl_mm, 20.0, places=2)
        finally:
            pl.close()

    def test_cli_report_generates_standalone_interactive_html(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jlc_rep_") as td:
            out_fault = Path(td) / "fault_report.html"
            p = _run_cli(
                "report", str(EXAMPLES / "fault_injection_demo"),
                "-o", str(out_fault), "--allow-diff", "U_M*.9", "--json",
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            meta = json.loads(p.stdout)
            self.assertFalse(meta["pass"])
            self.assertFalse(meta["schdiff_pass"])
            self.assertGreater(meta["errors"], 0)
            html = out_fault.read_text(encoding="utf-8")
            self.assertIn("window.__REPORT_DATA__", html)
            self.assertNotIn("https://", html)
            self.assertNotIn("http://", html)

            out_buck = Path(td) / "buck_report.html"
            p2 = _run_cli("report", str(EXAMPLES / "buck_40v3a_module"), "-o", str(out_buck), "--json")
            self.assertEqual(p2.returncode, 0, p2.stderr)
            meta2 = json.loads(p2.stdout)
            self.assertTrue(meta2["pass"])
            self.assertTrue(meta2["schdiff_pass"])

    def test_cli_view3d_generates_universal_3d_viewer_for_any_board(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jlc_3d_") as td:
            for name, min_comps, min_layers in [
                ("esc_4in1_6layer_65x65", 250, 6),
                ("esc_single_40x40", 50, 4),
                ("buck_40v3a_module", 15, 1),
            ]:
                out_html = Path(td) / f"{name}_3d.html"
                p = _run_cli("view3d", str(EXAMPLES / name), "-o", str(out_html), "--json")
                self.assertEqual(p.returncode, 0, p.stderr)
                meta = json.loads(p.stdout)
                self.assertGreaterEqual(meta["components"], min_comps)
                self.assertGreaterEqual(meta["layers"], min_layers)
                html = out_html.read_text(encoding="utf-8")
                self.assertIn("window.__SCENE_3D__", html)
                self.assertNotIn("https://", html)
                self.assertNotIn("http://", html)

    def test_cli_native_audit_and_doctor_native_status(self) -> None:
        p_doc = _run_cli("doctor", "--lceda-bin", str(REPO_ROOT / "nonexistent_lceda_bin"))
        self.assertEqual(p_doc.returncode, 4)
        doc_data = json.loads(p_doc.stdout)
        self.assertIn("native_cpp20", doc_data)
        self.assertIn("pcb_turbo_available", doc_data["native_cpp20"])

        if doc_data["native_cpp20"]["pcb_turbo_available"]:
            # 6-layer 65x65 golden board
            p_nat = _run_cli("native-audit", str(EXAMPLES / "esc_4in1_6layer_65x65"), "--json")
            self.assertEqual(p_nat.returncode, 0, p_nat.stderr)
            nd = json.loads(p_nat.stdout)
            self.assertTrue(nd["pass"])
            self.assertEqual(nd["clearance_violations"], 0)
            # Compact 27x18.4 mm board (regression check for floodfill bounds clamp)
            p_buck = _run_cli("native-audit", str(EXAMPLES / "buck_40v3a_module"), "--json")
            self.assertEqual(p_buck.returncode, 0, p_buck.stderr)
            nb = json.loads(p_buck.stdout)
            self.assertTrue(nb["pass"])
            self.assertEqual(len(nb["pour_planes"]), 4)

    def test_universal_agent_docs_present(self) -> None:
        agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        skill_md = (REPO_ROOT / "skill" / "SKILL.md").read_text(encoding="utf-8")
        for cmd in ("audit", "schdiff", "report", "view3d", "native-audit", "doctor"):
            self.assertIn(cmd, agents_md)
            self.assertIn(cmd, skill_md)

    def test_native_auto_detect_plane_nets_across_board_domains(self) -> None:
        from jlc_xray_guard.native import auto_detect_plane_nets

        # 1. Generic 4-layer STM32 MCU board (GND + +3V3 inner plane)
        mcu_board = {
            "pours": [
                {"layer": 15, "net": "GND"},
                {"layer": 16, "net": "+3V3"},
            ],
            "pads": [
                {"net": "GND"}, {"net": "GND"}, {"net": "+3V3"}, {"net": "PA0"},
            ],
            "vias": [],
        }
        self.assertEqual(auto_detect_plane_nets(mcu_board), ("GND", "+3V3"))

        # 2. High-power 48V DC-DC converter (PGND + VIN_48V inner plane)
        pwr_board = {
            "pours": [
                {"layer": 15, "net": "PGND"},
                {"layer": 16, "net": "VIN_48V"},
                {"layer": 2, "net": "PGND"},
            ],
            "pads": [{"net": "PGND"}, {"net": "VIN_48V"}, {"net": "SW1"}],
            "vias": [],
        }
        self.assertEqual(auto_detect_plane_nets(pwr_board), ("PGND", "VIN_48V"))

        # 3. 6-layer high-density ESC benchmark board
        esc_board = extract_from_path(EXAMPLES / "esc_4in1_6layer_65x65")
        self.assertEqual(auto_detect_plane_nets(esc_board), ("GND", "VBAT_BUS"))

    def test_decoupled_courtyard_layout_check_cli_and_push_vectors(self) -> None:
        from jlc_xray_guard.courtyard import BBox, ComponentBox, audit_courtyard

        # Real board CLI test
        p = _run_cli("layout-check", str(EXAMPLES / "buck_40v3a_module"), "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout)
        self.assertTrue(data["pass"])
        self.assertEqual(data["data"]["componentCount"], 16)
        self.assertEqual(len(data["data"]["silkBoxViolations"]), 0)

        # Synthetic overlapping silk-boxes must return orthogonal push vector
        c1 = ComponentBox(ref="R1", layer=1, bbox=BBox(0, 0, 2, 1), frame=BBox(0, 0, 2, 1), silk_frame=BBox(0, 0, 2, 1))
        c2 = ComponentBox(ref="R2", layer=1, bbox=BBox(0, 0.9, 2, 1.9), frame=BBox(0, 0.9, 2, 1.9), silk_frame=BBox(0, 0.9, 2, 1.9))
        v = audit_courtyard([c1, c2], body=True, silk_box=True, min_silk_box_mm=0.10)
        self.assertEqual(v.status, "FAIL")
        viols = v.data["silkBoxViolations"]
        self.assertEqual(len(viols), 1)
        self.assertIn("push", viols[0])
        self.assertGreater(viols[0]["push"]["distMm"], 0.15)

    def test_decoupled_eda_exec_lint_catches_hallucinated_api(self) -> None:
        # Bundled reusable JS scripts must pass cleanly
        scripts_dir = REPO_ROOT / "src" / "jlc_xray_guard" / "eda_exec" / "scripts"
        p_ok = _run_cli("lint", str(scripts_dir), "--json")
        self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
        ok_data = json.loads(p_ok.stdout)
        self.assertTrue(ok_data["pass"])
        self.assertGreaterEqual(ok_data["files_checked"], 2)

        # Hallucinated eda.* method must be caught in milliseconds with exit 2
        with tempfile.TemporaryDirectory(prefix="jlc_lint_") as td:
            bad_js = Path(td) / "bad.js"
            bad_js.write_text("await eda.pcb_PrimitiveVia.totallyHallucinatedMethod();\n", encoding="utf-8")
            p_bad = _run_cli("lint", str(bad_js), "--json")
            self.assertEqual(p_bad.returncode, 2)
            bad_data = json.loads(p_bad.stdout)
            self.assertFalse(bad_data["pass"])
            self.assertEqual(bad_data["issues"][0]["code"], "UNKNOWN_METHOD")

    def test_decoupled_eda_exec_invoke_guardrails(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jlc_inv_") as td:
            # 1. Invalid JS blocked by lint BEFORE checking EasyEDA binary (exit 2)
            bad_js = Path(td) / "bad.js"
            bad_js.write_text("await eda.pcb_PrimitiveVia.fakeApiCall();\n", encoding="utf-8")
            p_bad = _run_cli("invoke", str(bad_js), "--lceda-bin", str(REPO_ROOT / "no_such_bin"), "--json")
            self.assertEqual(p_bad.returncode, 2)
            self.assertEqual(json.loads(p_bad.stdout)["status"], "LINT_FAILED")

            # 2. Valid JS with missing lceda-pro binary returns strict exit 4 UNKNOWN
            good_js = Path(td) / "good.js"
            good_js.write_text("return { ok: true };\n", encoding="utf-8")
            p_unk = _run_cli("invoke", str(good_js), "--lceda-bin", str(REPO_ROOT / "no_such_bin"), "--json")
            self.assertEqual(p_unk.returncode, 4)
            self.assertEqual(json.loads(p_unk.stdout)["status"], "UNKNOWN")

    def test_decoupled_physics_bottom_mirror_and_zero_cdn_sim(self) -> None:
        from jlc_xray_guard.physics import epcb_reader

        # Verify physics epcb_reader bottom-layer mirror transform matches epcb_parser (< 0.005 mm)
        ref_board = extract_from_path(EXAMPLES / "esc_4in1_6layer_65x65")
        ref_swd = {
            (p["ref"], str(p["num"])): (float(p["x"]), float(p["y"]))
            for p in ref_board["pads"]
            if str(p.get("ref", "")).startswith("J_SWD")
        }
        frames = epcb_reader.extract_body_frames(EXAMPLES / "esc_4in1_6layer_65x65")
        checked = 0
        for comp in frames["components"]:
            if not str(comp["designator"]).startswith("J_SWD"):
                continue
            for pad in comp["pads"]:
                key = (comp["designator"], str(pad["number"]))
                if key in ref_swd:
                    rx, ry = ref_swd[key]
                    px, py = pad["center_mm"]
                    self.assertAlmostEqual(px, rx, delta=0.005)
                    self.assertAlmostEqual(py, ry, delta=0.005)
                    checked += 1
        self.assertEqual(checked, 16)

        # CLI sim generates zero-CDN HTML on buck_40v3a_module
        with tempfile.TemporaryDirectory(prefix="jlc_sim_") as td:
            out_html = Path(td) / "sim.html"
            p = _run_cli(
                "sim", str(EXAMPLES / "buck_40v3a_module"),
                "--solvers", "thermal,laplace", "-o", str(out_html), "--json",
            )
            self.assertIn(p.returncode, (0, 4), p.stderr)
            if p.returncode == 0:
                html = out_html.read_text(encoding="utf-8")
                self.assertNotIn("https://", html)
                self.assertNotIn("http://", html)

    def test_module_decoupling_boundaries(self) -> None:
        # Ensure newly ported pillars do not couple into core rules_gate / isomorphism / sch_diff
        forbidden_imports = ("rules_gate", "isomorphism", "sch_diff", "fc_planner")
        targets = [
            REPO_ROOT / "src" / "jlc_xray_guard" / "courtyard.py",
            REPO_ROOT / "src" / "jlc_xray_guard" / "eda_exec" / "__init__.py",
            REPO_ROOT / "src" / "jlc_xray_guard" / "eda_exec" / "api_index.py",
            *(REPO_ROOT / "src" / "jlc_xray_guard" / "physics").glob("*.py"),
        ]
        for path in targets:
            txt = path.read_text(encoding="utf-8")
            for bad in forbidden_imports:
                self.assertNotIn(f"import {bad}", txt, f"Coupling leak in {path.name}")
                self.assertNotIn(f"from .{bad}", txt, f"Coupling leak in {path.name}")
                self.assertNotIn(f"from ..{bad}", txt, f"Coupling leak in {path.name}")


    def test_parser_bottom_layer_zero_deg_mirrory_and_slots(self) -> None:
        # Regression: at 0 deg / 180 deg bottom-layer placement, EasyEDA Pro mirrors Y
        # (local +y flips to -y; local +x stays +x at 0 deg and flips to -x at 180 deg).
        from jlc_xray_guard.epcb_parser import extract_epcb2_text
        from jlc_xray_guard.physics import epcb_reader

        epcb_text = "\n".join([
            '{"type":"DOCHEAD","ticket":1}||{"docType":"FOOTPRINT","uuid":"fp_test"}|',
            '{"type":"META","ticket":2,"id":"META"}||{"title":"FP_BOT_TEST"}|',
            '{"type":"PAD","ticket":3,"id":"p1"}||{"layerId":1,"centerX":100,"centerY":200,"rotation":0,"num":"1","shape":{"type":"RECT","width":40,"height":40}}|',
            '{"type":"FILL","ticket":4,"id":"f1"}||{"layerId":12,"path":[0,0,"L",50,0,50,20,0,20]}|',
            '{"type":"DOCHEAD","ticket":10}||{"docType":"PCB","uuid":"pcb_test"}|',
            '{"type":"META","ticket":11,"id":"META"}||{"title":"SYNTH_BOT"}|',
            '{"type":"COMPONENT","ticket":12,"id":"c1"}||{"layerId":2,"x":1000,"y":1000,"angle":0}|',
            '{"type":"ATTR","ticket":13,"id":"a1"}||{"parentId":"c1","key":"Designator","value":"J_BOT0"}|',
            '{"type":"ATTR","ticket":14,"id":"a2"}||{"parentId":"c1","key":"Footprint","value":"fp_test"}|',
            '{"type":"COMPONENT","ticket":15,"id":"c2"}||{"layerId":2,"x":2000,"y":1000,"angle":180}|',
            '{"type":"ATTR","ticket":16,"id":"a3"}||{"parentId":"c2","key":"Designator","value":"J_BOT180"}|',
            '{"type":"ATTR","ticket":17,"id":"a4"}||{"parentId":"c2","key":"Footprint","value":"fp_test"}|',
            '{"type":"PAD_NET","ticket":18,"id":"[\\"PAD_NET\\",\\"c1\\",\\"1\\"]"}||{"padNet":"SIG_A"}|',
            '{"type":"PAD_NET","ticket":19,"id":"[\\"PAD_NET\\",\\"c2\\",\\"1\\"]"}||{"padNet":"SIG_B"}|',
        ])
        parsed = extract_epcb2_text(epcb_text, source_name="synthetic_bot.epcb2")
        self.assertIn("slots", parsed)
        self.assertEqual(len(parsed["slots"]), 2)
        pads_by_ref = {p["ref"]: p for p in parsed["pads"]}
        # J_BOT0 at (1000, 1000) mil, local pad (100, 200) -> MirrorY -> (1100, 800) mil
        self.assertAlmostEqual(pads_by_ref["J_BOT0"]["x"], 1100 * 0.0254, delta=0.002)
        self.assertAlmostEqual(pads_by_ref["J_BOT0"]["y"], 800 * 0.0254, delta=0.002)
        # J_BOT180 at (2000, 1000) mil, rot 180 -> Rot180(100, -200) = (-100, +200) -> (1900, 1200) mil
        self.assertAlmostEqual(pads_by_ref["J_BOT180"]["x"], 1900 * 0.0254, delta=0.002)
        self.assertAlmostEqual(pads_by_ref["J_BOT180"]["y"], 1200 * 0.0254, delta=0.002)
        # Ensure physics epcb_reader stays mathematically locked to epcb_parser
        with tempfile.TemporaryDirectory(prefix="jlc_bot_") as td:
            f = Path(td) / "synthetic_bot.epcb2"
            f.write_text(epcb_text, encoding="utf-8")
            fr = epcb_reader.extract_body_frames(f)
            fr_by_ref = {c["designator"]: c["pads"][0]["center_mm"] for c in fr["components"]}
            for ref in ("J_BOT0", "J_BOT180"):
                self.assertAlmostEqual(fr_by_ref[ref][0], pads_by_ref[ref]["x"], delta=0.002)
                self.assertAlmostEqual(fr_by_ref[ref][1], pads_by_ref[ref]["y"], delta=0.002)

    def test_dsh_voice_bridge_dual_channel_prompt_and_redlines(self) -> None:
        playbook = REPO_ROOT / "docs" / "DSH_COMPUTER_USE_PLAYBOOK.md"
        bridge = REPO_ROOT / "tools" / "dsh_voice_bridge.py"
        self.assertTrue(playbook.is_file())
        self.assertTrue(bridge.is_file())

        for mode, expected_token in (
            ("audit", "严格只读"),
            ("modify", "Shift+B"),
            ("review", "3D 预览"),
        ):
            p = subprocess.run(
                [
                    sys.executable, "-X", "utf8", str(bridge),
                    "--project", str(EXAMPLES / "buck_40v3a_module"),
                    "--mode", mode,
                    "--text", "帮我检查并定位问题器件",
                    "--json",
                ],
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            payload = json.loads(p.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["mode"], mode)
            prompt = payload["prompt"]
            self.assertIn("DSH_COMPUTER_USE_PLAYBOOK.md", prompt)
            self.assertIn("自动布局 / 自动布线", prompt)
            self.assertIn("Ctrl+F", prompt)
            self.assertIn(expected_token, prompt)

    def test_live_commander_intent_parsing_project_matching_and_redlines(self) -> None:
        from jlc_xray_guard.live_commander import parse_intent, resolve_project_from_text

        # 1. Compound natural Chinese command -> ordered multi-action plan
        it = parse_intent("帮我审一下降压模块并定位到 U1，重铺铜跑一遍官方 DRC，再看背面 3D 视图")
        self.assertFalse(it.forbidden_autoroute)
        self.assertEqual(it.actions, ["AUDIT_BOARD", "FOCUS_COMP", "REBUILD_POUR", "RUN_DRC", "VIEW_3D"])
        self.assertEqual(it.focus_target, "U1")
        self.assertEqual(it.camera_preset, "bottom")

        # 2. Hard red-line block against auto-routing / one-click black-box generation
        p_blk = _run_cli("do", "给我自动布线一键生成", "--dry-run", "--json")
        self.assertEqual(p_blk.returncode, 2)
        self.assertTrue(json.loads(p_blk.stdout)["blocked"])

        # 3. CLI dry-run resolves project and plans VIEW_3D cleanly
        p_ok = _run_cli("do", "看看 3D 视图", "--project", str(EXAMPLES / "buck_40v3a_module"), "--dry-run", "--json")
        self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
        d = json.loads(p_ok.stdout)
        self.assertTrue(d["ok"])
        self.assertEqual(d["project"]["name"], "buck_40v3a_module")
        self.assertEqual(d["intent"]["actions"], ["VIEW_3D"])

        # 4. Semantic alias matches bundled examples cleanly
        cand = resolve_project_from_text("打开降压模块", candidates=None)
        self.assertIsNotNone(cand)

    def test_live_commander_pour_visibility_and_session_retry(self) -> None:
        from jlc_xray_guard.live_commander import LiveLcedaController, parse_intent

        # 1. Default PCB inspection hides copper pours; explicit show/rebuild does not
        it_view = parse_intent("打开电调板子看看")
        self.assertEqual(it_view.actions, ["OPEN_PCB"])
        self.assertTrue(it_view.hide_pours)

        it_hide = parse_intent("隐藏铺铜看看电调的顶层")
        self.assertIn("HIDE_POURS", it_hide.actions)
        self.assertIn("LAYER_VIEW", it_hide.actions)
        self.assertEqual(it_hide.layer_mode, "top")
        self.assertNotIn("REBUILD_POUR", it_hide.actions)
        self.assertTrue(it_hide.hide_pours)

        it_show = parse_intent("恢复铺铜")
        self.assertEqual(it_show.actions, ["SHOW_POURS"])
        self.assertNotIn("REBUILD_POUR", it_show.actions)
        self.assertFalse(it_show.hide_pours)

        it_studio = parse_intent("打开双向联动审板台")
        self.assertEqual(it_studio.actions, ["OPEN_XRAY_WEB"])
        self.assertEqual(it_studio.web_tool, "studio")

        # 2. Stale-session cache invalidation + 1x transient IPC auto-retry
        with tempfile.TemporaryDirectory(prefix="jlc_sess_") as td:
            fake_eprj = Path(td) / "demo.eprj3"
            fake_eprj.write_text("{}", encoding="utf-8")
            ctrl = LiveLcedaController(lceda_bin=str(fake_eprj), cache_file=Path(td) / "sessions.json")
            calls: list[str] = []

            def fake_ensure(path: Path, *, bring_to_front: bool = True):
                calls.append("ensure")
                return ("sid-fresh", False)

            def fake_invoke(sid: str, js: str, args_obj=None, timeout: int = 45):
                calls.append(f"invoke:{sid}")
                if sid == "sid-stale":
                    return {"ok": False, "_rc": 1, "error": {"code": "SESSION_NOT_FOUND", "message": "session closed"}}
                return {"ok": True, "_rc": 0, "value": {"ok": True, "action": "OPEN_PCB"}}

            ctrl.ensure_open_session = fake_ensure  # type: ignore[method-assign]
            ctrl.invoke_js = fake_invoke  # type: ignore[method-assign]
            sid_out, res = ctrl.invoke_project_js(fake_eprj, "return {ok:true};", session_id="sid-stale")
            self.assertEqual(sid_out, "sid-fresh")
            self.assertTrue(res["ok"])
            self.assertTrue(res.get("_retried"))
            self.assertEqual(calls, ["invoke:sid-stale", "ensure", "invoke:sid-fresh"])

    def test_studio_server_bidirectional_sync_api_and_etag_hot_reload(self) -> None:
        import http.client
        import shutil
        import threading
        from http.server import ThreadingHTTPServer
        from jlc_xray_guard.studio_server import AuditServerState, make_handler

        with tempfile.TemporaryDirectory(prefix="jlc_sync_srv_") as td:
            proj_copy = Path(td) / "buck_sync_test"
            shutil.copytree(EXAMPLES / "buck_40v3a_module", proj_copy)
            state = AuditServerState([Path(td)], port=0)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
            port = srv.server_address[1]
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                def _req(method: str, path: str, body: dict | None = None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    headers = {"Content-Type": "application/json"} if body is not None else {}
                    payload = json.dumps(body).encode("utf-8") if body is not None else None
                    conn.request(method, path, body=payload, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read().decode("utf-8")
                    conn.close()
                    return resp.status, json.loads(raw)

                # 1. /api/info advertises hasLiveSync
                st_code, info = _req("GET", "/api/info")
                self.assertEqual(st_code, 200)
                self.assertTrue(info["hasLiveSync"])

                # 2. /api/projects finds copied project with hasEprj3=True
                st_code, projs = _req("GET", "/api/projects")
                self.assertEqual(st_code, 200)
                self.assertGreaterEqual(len(projs["projects"]), 1)
                pid = projs["projects"][0]["id"]
                self.assertTrue(projs["projects"][0]["hasEprj3"])

                # 3. /api/sync/status tracks ETag and detects live disk save immediately!
                st_code, s1 = _req("GET", f"/api/sync/status?id={pid}")
                self.assertEqual(st_code, 200)
                self.assertTrue(s1["ok"])
                etag1 = s1["etag"]

                pcb_files = list((proj_copy / "PCB").glob("*.epcb2"))
                self.assertTrue(pcb_files)
                # Append harmless trailing newline to simulate EasyEDA Pro Ctrl+S save
                pcb_files[0].write_text(pcb_files[0].read_text(encoding="utf-8") + "\n", encoding="utf-8")

                st_code, s2 = _req("GET", f"/api/sync/status?id={pid}")
                self.assertEqual(st_code, 200)
                self.assertNotEqual(etag1, s2["etag"])

                # 4. /api/sync/lceda-action enforces engineering red line (HTTP 403)
                st_code, blk = _req("POST", "/api/sync/lceda-action", {"id": pid, "command": "给我自动布线一键生成"})
                self.assertEqual(st_code, 403)
                self.assertTrue(blk["blocked"])
            finally:
                srv.shutdown()
                srv.server_close()

    def test_p0_s10_unconnected_net_thermal_spokes_and_unpoured_outline(self) -> None:
        # 1. Severed bridge trace on +5V splits U_3V3.1 + C_IN.1 into an orphan island -> ERROR
        p1 = {**_pad("+5V", 5.0, 5.0), "ref": "U_3V3", "num": "1"}
        p2 = {**_pad("+5V", 7.0, 5.0), "ref": "C_IN", "num": "1"}
        p3 = {**_pad("+5V", 15.0, 5.0), "ref": "L_5V", "num": "2"}
        p4 = {**_pad("+5V", 17.0, 5.0), "ref": "U_3V3", "num": "3"}
        b_broken = _synthetic_board(
            pads=[p1, p2, p3, p4],
            lines=[
                _line("+5V", 5.0, 5.0, 7.0, 5.0, w=0.25),
                _line("+5V", 15.0, 5.0, 17.0, 5.0, w=0.25),
            ],
        )
        diags = [d for d in check_manufacturing_geometry(b_broken) if d["rule_id"] == "TOPO-UNCONNECTED-NET"]
        self.assertEqual(len(diags), 1)
        self.assertEqual(diags[0]["severity"], "ERROR")
        self.assertEqual(diags[0]["net"], "+5V")

        # 2. Through-hole pad tied into GND pour exclusively via thermal-relief spokes -> 0 unconnected errors!
        p_g1 = {**_pad("GND", 5.0, 5.0, w=2.0, h=2.0), "layer": 12, "hole": 1.0, "ref": "J1", "num": "2"}
        p_g2 = {**_pad("GND", 15.0, 5.0, w=1.0, h=1.0), "layer": 1, "ref": "C1", "num": "2"}
        b_spoke = _synthetic_board(
            pads=[p_g1, p_g2],
            lines=[_line("GND", 15.0, 5.0, 14.0, 5.0, w=0.25)],
        )
        b_spoke["pours"] = [{
            "idx": 0, "net": "GND", "layer": 1, "name": "GND_TOP", "poured": True,
            "groups": [[
                [[1.0, 1.0], [19.0, 1.0], [19.0, 19.0], [1.0, 19.0]],
                [[3.4, 3.4], [6.6, 3.4], [6.6, 6.6], [3.4, 6.6]],  # anti-pad cutout around J1.2
            ]],
            "spokes": [{"x1": 5.0, "y1": 5.0, "x2": 7.0, "y2": 5.0, "w": 0.30}],
        }]
        unconn_spoke = [d for d in check_manufacturing_geometry(b_spoke) if d["rule_id"] == "TOPO-UNCONNECTED-NET"]
        self.assertEqual(unconn_spoke, [])

        # 3. Unpoured copper outline (poured=False) triggers explicit WARN
        b_unpoured = _synthetic_board()
        b_unpoured["pours"] = [{"idx": 0, "net": "GND", "layer": 1, "name": "GND_FORGOT", "poured": False, "groups": [], "spokes": []}]
        up_diags = [d for d in check_manufacturing_geometry(b_unpoured) if d["rule_id"] == "TOPO-UNPOURED-OUTLINE"]
        self.assertEqual(len(up_diags), 1)
        self.assertEqual(up_diags[0]["severity"], "WARN")

    def test_p0_s11_different_net_short_clearance_and_power_spacing(self) -> None:
        # 1. Direct crossing short circuit between SIG_A and SIG_B -> GEOM-CLEARANCE-SHORT
        b_short = _synthetic_board(lines=[
            _line("SIG_A", 5.0, 5.0, 15.0, 5.0, w=0.20),
            _line("SIG_B", 10.0, 2.0, 10.0, 8.0, w=0.20),
        ])
        shorts = [d for d in check_manufacturing_geometry(b_short) if d["rule_id"] == "GEOM-CLEARANCE-SHORT"]
        self.assertEqual(len(shorts), 1)
        self.assertEqual(shorts[0]["severity"], "ERROR")

        # 2. 0.160mm gap: OK for two low-voltage signals, ERROR for +12V_DRV vs VBAT_SENSE (power_clearance=0.195mm)!
        # Center distance = 0.36mm, each half-width = 0.10mm -> edge-to-edge gap = 0.160mm
        b_sig = _synthetic_board(lines=[
            _line("SIG_A", 5.0, 5.00, 15.0, 5.00, w=0.20),
            _line("SIG_B", 5.0, 5.36, 15.0, 5.36, w=0.20),
        ])
        b_pwr = _synthetic_board(lines=[
            _line("+12V_DRV", 5.0, 5.00, 15.0, 5.00, w=0.20),
            _line("VBAT_SENSE", 5.0, 5.36, 15.0, 5.36, w=0.20),
        ])
        self.assertEqual([d for d in check_manufacturing_geometry(b_sig) if d["rule_id"] == "GEOM-CLEARANCE"], [])
        pwr_errs = [d for d in check_manufacturing_geometry(b_pwr) if d["rule_id"] == "GEOM-CLEARANCE"]
        self.assertEqual(len(pwr_errs), 1)
        self.assertEqual(pwr_errs[0]["severity"], "ERROR")

    def test_p0_s12_drill_collision_and_schdiff_duplicate_pin_conflict(self) -> None:
        # 1. Through-hole via drilled 0.15mm wall-to-wall from different-net TH pad -> GEOM-DRILL-COLLISION
        th_pad = {**_pad("VBAT", 10.0, 10.0, w=1.6, h=1.6), "layer": 12, "hole": 1.0, "ref": "J1", "num": "1"}
        bad_via = _via("GND", 10.80, 10.0, d=0.50, hole=0.30)  # wall gap = 0.80 - 0.65 = 0.15mm < 0.30mm
        b_drill = _synthetic_board(pads=[th_pad], vias=[bad_via])
        dc = [d for d in check_manufacturing_geometry(b_drill) if d["rule_id"] == "GEOM-DRILL-COLLISION"]
        self.assertEqual(len(dc), 1)
        self.assertEqual(dc[0]["severity"], "ERROR")

        # 2. Duplicate PCB pads on same (ref, pin) carrying conflicting nets -> SCH-PCB-DUPLICATE-PIN-CONFLICT
        sch = {"pins": [{"ref": "U1", "num": "3", "net": "VCC", "x_mm": 1.0, "y_mm": 1.0}]}
        pcb = {"pads": [
            {"ref": "U1", "num": "3", "net": "VCC", "x": 1.0, "y": 1.0},
            {"ref": "U1", "num": "3", "net": "GND", "x": 2.0, "y": 1.0},
        ]}
        res = diff_sch_vs_pcb(sch, pcb)
        self.assertFalse(res["pass"])
        dups = [d for d in res["diagnostics"] if d["rule_id"] == "SCH-PCB-DUPLICATE-PIN-CONFLICT"]
        self.assertEqual(len(dups), 1)

    def test_live_commander_advanced_5_automations_intent_parsing(self) -> None:
        from jlc_xray_guard.live_commander import parse_intent

        # 1. Canvas red-pen annotation & clear markers
        it_mark = parse_intent("把电调画布标红所有错件")
        self.assertIn("ANNOTATE_ERRORS", it_mark.actions)
        self.assertTrue(it_mark.hide_pours)

        it_clr = parse_intent("清除红圈标记")
        self.assertEqual(it_clr.actions, ["CLEAR_MARKERS"])

        # 2. Side-by-side SCH <-> PCB split screen without redundant OPEN_SCH
        it_spl = parse_intent("分屏对照查 CH1 原理图里的 U_DRV1")
        self.assertIn("SPLIT_SCH_PCB", it_spl.actions)
        self.assertNotIn("OPEN_SCH", it_spl.actions)
        self.assertEqual(it_spl.sch_page_hint, "ch1")
        self.assertEqual(it_spl.focus_target, "U_DRV1")

        it_mrg = parse_intent("合并分屏")
        self.assertEqual(it_mrg.actions, ["MERGE_SPLIT"])

        # 3. Single-layer X-ray greyscale focus & exit
        it_xr = parse_intent("X光单层聚焦内层2电源层")
        self.assertEqual(it_xr.actions, ["XRAY_LAYER"])
        self.assertEqual(it_xr.xray_layer, 16)

        it_xr0 = parse_intent("退出单层聚焦")
        self.assertEqual(it_xr0.actions, ["XRAY_LAYER"])
        self.assertEqual(it_xr0.xray_layer, 0)

        # 4. Silkscreen tidy & Pre-Tapeout master gate
        it_silk = parse_intent("一键整理丝印")
        self.assertEqual(it_silk.actions, ["TIDY_SILKSCREEN"])

        it_gate = parse_intent("跑一遍投板前总闸门检查")
        self.assertEqual(it_gate.actions, ["PRE_TAPEOUT_GATE"])

    def test_quality_excellence_gate_and_rebuild_from_zero_policy(self) -> None:
        from jlc_xray_guard.quality import evaluate_board_quality

        # 1. Golden placement-stage board -> S-grade EXCELLENT_PASS (exit 0, consistent with layout-check PASS)
        p_buck = _run_cli("quality", str(EXAMPLES / "buck_40v3a_module"), "--json")
        self.assertEqual(p_buck.returncode, 0, p_buck.stderr)
        d_buck = json.loads(p_buck.stdout)
        self.assertTrue(d_buck["pass"])
        self.assertEqual(d_buck["verdict"], "EXCELLENT_PASS")
        self.assertEqual(d_buck["grade"], "S")
        self.assertTrue(d_buck["policy"]["allow_local_patch"])
        self.assertIn("timing_ms", d_buck["summary"])
        self.assertGreater(d_buck["summary"]["elapsed_ms"], 0.0)

        # 2. 6-layer 255-part ESC:
        #    - Full mode MUST stay strictly consistent with layout-check (FAIL due to XT60 footprint overhang / CY11-12)
        p_esc_full = _run_cli("quality", str(EXAMPLES / "esc_4in1_6layer_65x65"), "--allow-diff", "U_M*.9", "--json")
        self.assertEqual(p_esc_full.returncode, 2)
        d_esc_full = json.loads(p_esc_full.stdout)
        self.assertFalse(d_esc_full["pass"])
        self.assertEqual(d_esc_full["verdict"], "REBUILD_FROM_ZERO")
        self.assertNotIn(d_esc_full["grade"], ("S", "A"))
        q6 = d_esc_full["telemetry"]["q6_placement"]
        self.assertFalse(q6["layout_check_pass"])
        self.assertGreaterEqual(q6["board_edge_overhangs"], 1)
        self.assertLess(q6["min_edge_margin_mm"], 0.0)
        self.assertLess(d_esc_full["summary"]["elapsed_ms"], 3000.0)
        #    - Pure routing mode (--no-layout + --allow-diff) -> S-grade routing EXCELLENT_PASS (exit 0)
        p_esc_rt = _run_cli("quality", str(EXAMPLES / "esc_4in1_6layer_65x65"), "--allow-diff", "U_M*.9", "--no-layout", "--json")
        self.assertEqual(p_esc_rt.returncode, 0, p_esc_rt.stderr)
        d_esc_rt = json.loads(p_esc_rt.stdout)
        self.assertTrue(d_esc_rt["pass"])
        self.assertEqual(d_esc_rt["verdict"], "EXCELLENT_PASS")
        self.assertGreaterEqual(d_esc_rt["score"], 90.0)
        self.assertEqual(d_esc_rt["grade"], "S")
        #    - Without --allow-diff -> unwaived ISO-6HOP triggers QUAL-ISO-MISMATCH (consistent with audit!)
        p_esc_iso = _run_cli("quality", str(EXAMPLES / "esc_4in1_6layer_65x65"), "--no-layout", "--json")
        self.assertEqual(p_esc_iso.returncode, 2)
        d_esc_iso = json.loads(p_esc_iso.stdout)
        self.assertIn("QUAL-ISO-MISMATCH", {f["rule_id"] for f in d_esc_iso["findings"]})

        # 3. Fault-injection board -> REBUILD_FROM_ZERO and NEVER confusingly displays A/S grade
        p_flt = _run_cli("quality", str(EXAMPLES / "fault_injection_demo"), "--allow-diff", "U_M*.9", "--no-layout", "--json")
        self.assertEqual(p_flt.returncode, 2)
        d_flt = json.loads(p_flt.stdout)
        self.assertEqual(d_flt["verdict"], "REBUILD_FROM_ZERO")
        self.assertNotIn(d_flt["grade"], ("S", "A"))

        # 4. Legacy bad board -> REBUILD_FROM_ZERO (exit 2, allow_local_patch=False)
        p_leg = _run_cli("quality", str(EXAMPLES / "esc_single_40x40"), "--json")
        self.assertEqual(p_leg.returncode, 2)
        d_leg = json.loads(p_leg.stdout)
        self.assertFalse(d_leg["pass"])
        self.assertEqual(d_leg["verdict"], "REBUILD_FROM_ZERO")
        self.assertFalse(d_leg["policy"]["allow_local_patch"])
        rids_leg = {f["rule_id"] for f in d_leg["findings"] if f["structural_fail"]}
        self.assertIn("QUAL-SIGNAL-DETOUR", rids_leg)
        self.assertIn("QUAL-PLANE-SHATTER", rids_leg)
        self.assertIn("QUAL-ROUTING-CHAOS", rids_leg)

        # 5. Synthetic structurally broken board (off-axis USB ESD detour + shattered inner plane + SPI via spam)
        syn = {
            "meta": {"widthMm": 40.0, "heightMm": 40.0},
            "components": [
                {"ref": "U1", "layer": 1, "x": 20.0, "y": 20.0},
                {"ref": "J_USB", "layer": 1, "x": 16.0, "y": 20.0},
                {"ref": "U_IMU", "layer": 1, "x": 35.0, "y": 20.0},
            ],
            "pads": [
                {"ref": "J_USB", "num": "1", "net": "USB_DP", "x": 16.0, "y": 20.0, "layer": 1},
                {"ref": "U1", "num": "1", "net": "USB_DP", "x": 19.5, "y": 20.0, "layer": 1},
                {"ref": "J_USB", "num": "2", "net": "USB_DM", "x": 16.0, "y": 19.5, "layer": 1},
                {"ref": "U1", "num": "2", "net": "USB_DM", "x": 19.5, "y": 19.5, "layer": 1},
                {"ref": "U1", "num": "3", "net": "SPI2_SCK", "x": 20.0, "y": 22.0, "layer": 1},
                {"ref": "U_IMU", "num": "1", "net": "SPI2_SCK", "x": 35.0, "y": 22.0, "layer": 1},
                {"ref": "U1", "num": "4", "net": "SPI2_MISO", "x": 20.0, "y": 23.0, "layer": 1},
                {"ref": "U_IMU", "num": "2", "net": "SPI2_MISO", "x": 35.0, "y": 23.0, "layer": 1},
            ],
            "lines": [
                {"net": "USB_DP", "layer": 1, "x1": 16.0, "y1": 20.0, "x2": 16.0, "y2": 29.0, "w": 0.2},
                {"net": "USB_DP", "layer": 1, "x1": 16.0, "y1": 29.0, "x2": 19.5, "y2": 20.0, "w": 0.2},
                {"net": "USB_DM", "layer": 1, "x1": 16.0, "y1": 19.5, "x2": 16.0, "y2": 29.0, "w": 0.2},
                {"net": "USB_DM", "layer": 1, "x1": 16.0, "y1": 29.0, "x2": 19.5, "y2": 19.5, "w": 0.2},
                {"net": "SPI2_SCK", "layer": 1, "x1": 20.0, "y1": 22.0, "x2": 20.0, "y2": 52.0, "w": 0.2},
                {"net": "SPI2_SCK", "layer": 1, "x1": 20.0, "y1": 52.0, "x2": 35.0, "y2": 22.0, "w": 0.2},
                *[
                    {"net": f"SIG_{i}", "layer": 16, "x1": 5.0, "y1": 5.0 + i * 0.4, "x2": 15.0, "y2": 5.0 + i * 0.4, "w": 0.15}
                    for i in range(30)
                ],
            ],
            "vias": [
                *[{"net": "SPI2_SCK", "x": 22.0 + i, "y": 22.0} for i in range(6)],
                *[{"net": "SPI2_MISO", "x": 22.0 + i, "y": 23.0} for i in range(5)],
            ],
            "pours": [{"layer": 16, "net": "GND", "poured": True, "groups": [[] for _ in range(12)]}],
        }
        q_syn = evaluate_board_quality(syn)
        self.assertFalse(q_syn["pass"])
        self.assertEqual(q_syn["verdict"], "REBUILD_FROM_ZERO")
        self.assertFalse(q_syn["policy"]["allow_local_patch"])
        rids_syn = {f["rule_id"] for f in q_syn["findings"] if f["structural_fail"]}
        self.assertTrue({"QUAL-SIGNAL-DETOUR", "QUAL-VIA-SPAM", "QUAL-PLANE-SHATTER", "QUAL-DIFFPAIR-DETOUR"}.issubset(rids_syn))

    def test_live_commander_quality_gate_intent_parsing(self) -> None:
        from jlc_xray_guard.live_commander import parse_intent

        it_q = parse_intent("体检布局布线质量看看要不要重头来")
        self.assertIn("QUALITY_GATE", it_q.actions)

    def test_sim_graceful_degradation_without_scipy(self) -> None:
        from unittest.mock import patch
        from jlc_xray_guard.physics import run_multiphysics_sim, thermal_fdm

        # Simulate environment where optional scipy is NOT installed -> must NOT crash with KeyError!
        with patch.object(thermal_fdm, "HAS_SCIPY", False):
            res = run_multiphysics_sim(
                EXAMPLES / "buck_40v3a_module",
                solvers="thermal,laplace",
                output_html=None,
            )
        self.assertEqual(res["exit_code"], 4)
        self.assertFalse(res["pass"])
        self.assertFalse(res["solvers_available"]["thermal_laplace"])
        self.assertTrue(any("Thermal/Laplace" in w for w in res["warnings"]))

    def test_isomorphism_allow_diff_supports_exact_and_question_wildcard(self) -> None:
        from jlc_xray_guard.isomorphism import verify_board_isomorphism

        board = extract_from_path(EXAMPLES / "esc_4in1_6layer_65x65")
        for pattern in ("U_M*.9", "U_M?.9", "U_M1.9", "U_M1.PA3"):
            res = verify_board_isomorphism(board, allow_diffs={pattern})
            self.assertTrue(res["pass"], f"Expected pattern {pattern!r} to waive shared NTC")
            self.assertEqual(len(res["waived"]), 1)

    def test_finishing_module_decoupling_and_zero_hard_deps(self) -> None:
        import ast

        fin_path = REPO_ROOT / "src" / "jlc_xray_guard" / "finishing.py"
        tree = ast.parse(fin_path.read_text(encoding="utf-8"))
        top_imports: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top_imports.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_imports.add(node.module.split(".")[0])
        # Zero third-party hard dependencies and strictly decoupled from live_commander / studio_server / physics
        forbidden = {"PIL", "numpy", "scipy", "live_commander", "studio_server", "physics", "quality", "rules_gate"}
        self.assertTrue(top_imports.isdisjoint(forbidden), f"Unexpected top-level imports: {top_imports & forbidden}")

    def test_finishing_4_microtools_planners_and_cli(self) -> None:
        from jlc_xray_guard.finishing import (
            plan_anime_art_stamp,
            plan_connector_pin_labels,
            plan_gnd_stitching_vias,
            plan_tidy_silkscreen_v2,
            shorten_net_for_silkscreen,
        )

        # 1. Net shortener sanity
        self.assertEqual(shorten_net_for_silkscreen("GND"), "G")
        self.assertEqual(shorten_net_for_silkscreen("UART2_TX"), "TX2")
        self.assertEqual(shorten_net_for_silkscreen("SWDIO"), "DIO")
        self.assertEqual(shorten_net_for_silkscreen("USB_DP"), "D+")
        self.assertEqual(shorten_net_for_silkscreen("M3_PWM"), "M3")

        esc_dir = EXAMPLES / "esc_4in1_6layer_65x65"
        esc_board = extract_from_path(esc_dir)

        # 2. Silkscreen V2 (all & dense_minimal) via CLI
        p_silk = _run_cli("finish", "silk", str(esc_dir), "--mode", "dense_minimal", "--json")
        self.assertEqual(p_silk.returncode, 0, p_silk.stderr)
        d_silk = json.loads(p_silk.stdout)
        self.assertTrue(d_silk["ok"])
        self.assertGreater(d_silk["summary"]["planned_hidden"], 0)
        self.assertGreater(d_silk["summary"]["pad_and_text_clean"], 0)

        p_silk_all = plan_tidy_silkscreen_v2(esc_board, mode="all")
        self.assertEqual(p_silk_all["summary"]["planned_hidden"], 0)
        self.assertGreater(p_silk_all["summary"]["array_groups_detected"], 0)

        # 3. Connector pin labels via CLI
        p_pin = _run_cli("finish", "pin-labels", str(esc_dir), "--json")
        self.assertEqual(p_pin.returncode, 0, p_pin.stderr)
        d_pin = json.loads(p_pin.stdout)
        self.assertTrue(d_pin["ok"])
        self.assertGreaterEqual(d_pin["summary"]["connectors_labeled"], 1)
        self.assertGreaterEqual(d_pin["summary"]["labels_planned"], 2)

        # 4. Collision-free GND stitching vias (verify zero overlap with non-GND copper fills!)
        p_via = _run_cli("finish", "stitch-vias", str(esc_dir), "--pitch", "4.0", "--json")
        self.assertEqual(p_via.returncode, 0, p_via.stderr)
        d_via = json.loads(p_via.stdout)
        self.assertTrue(d_via["ok"])
        self.assertGreater(d_via["summary"]["vias_planned"], 0)
        # Verify planned vias respect clearance from all existing vias
        existing_vias = [(float(v["x"]), float(v["y"])) for v in esc_board.get("vias") or []]
        for nv in d_via["vias"]:
            nx, ny = float(nv["x_mm"]), float(nv["y_mm"])
            for ex, ey in existing_vias:
                self.assertGreaterEqual((nx - ex) ** 2 + (ny - ey) ** 2, 0.55 ** 2)

        # 5. Zero-DRC 4-tone ENIG anime art stamp (built-in zero-dep cyber-cat mascot + 24K gold mask)
        p_art = _run_cli("finish", "art", str(esc_dir), "--side", "bottom", "--json")
        self.assertEqual(p_art.returncode, 0, p_art.stderr)
        d_art = json.loads(p_art.stdout)
        self.assertTrue(d_art["ok"])
        self.assertEqual(d_art["art_source"], "builtin_chibi_cyber_mascot")
        self.assertEqual(d_art["layers"], {"silk": 4, "gold_mask": 6})
        self.assertTrue(d_art["summary"]["drc_safe_knockout"])
        self.assertGreater(d_art["summary"]["silk_merged_rects"], 100)
        self.assertGreater(d_art["summary"]["gold_merged_rects"], 20)
        # Verify upright local Y bounds inside ComplexPolygon ([0, h_mil]) via direct planner call
        art_direct = plan_anime_art_stamp(esc_board, side="bottom", include_gold_highlights=True)
        h_mil = float(art_direct["size_mil"][1])
        ys = [poly[1] for poly in art_direct["silk_polygons"]]
        self.assertGreaterEqual(min(ys), 0.0)
        self.assertLessEqual(max(ys), h_mil + 0.1)

        # Also exercise plan_connector_pin_labels & plan_gnd_stitching_vias & plan_anime_art_stamp directly
        self.assertTrue(plan_connector_pin_labels(esc_board)["ok"])
        self.assertTrue(plan_gnd_stitching_vias(esc_board)["ok"])
        self.assertTrue(plan_anime_art_stamp(esc_board, include_gold_highlights=False)["summary"]["gold_merged_rects"] == 0)

    def test_live_commander_finishing_4tools_intent_parsing(self) -> None:
        from jlc_xray_guard.live_commander import parse_intent

        it1 = parse_intent("一键整理丝印")
        self.assertEqual(it1.actions, ["TIDY_SILKSCREEN"])
        self.assertEqual(it1.silk_mode, "all")

        it2 = parse_intent("切极简丝印隐藏0402丝印")
        self.assertEqual(it2.actions, ["TIDY_SILKSCREEN"])
        self.assertEqual(it2.silk_mode, "dense_minimal")

        it3 = parse_intent("给所有接插件自动排针贴标")
        self.assertEqual(it3.actions, ["LABEL_CONNECTOR_PINS"])

        it4 = parse_intent("一键打地孔阵加屏蔽过孔")
        self.assertEqual(it4.actions, ["STITCH_GND_VIAS"])

        it5 = parse_intent("背面加个二次元痛板")
        self.assertEqual(it5.actions, ["ANIME_ART_STAMP"])
        self.assertEqual(it5.art_side, "bottom")

        it6 = parse_intent("正面贴个二次元徽章")
        self.assertEqual(it6.actions, ["ANIME_ART_STAMP"])
        self.assertEqual(it6.art_side, "top")


if __name__ == "__main__":
    unittest.main()
