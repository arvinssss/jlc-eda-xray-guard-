"""End-to-end automated verification suite for jlc-eda-xray-guard."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
EXAMPLES = REPO_ROOT / "examples"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from jlc_xray_guard.bundler import build_offline_html  # noqa: E402
from jlc_xray_guard.epcb_parser import extract_from_path  # noqa: E402
from jlc_xray_guard.isomorphism import verify_isomorphism  # noqa: E402
from jlc_xray_guard.lceda_bridge import run_headless_drc  # noqa: E402
from jlc_xray_guard.rules_gate import run_board_audit  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
