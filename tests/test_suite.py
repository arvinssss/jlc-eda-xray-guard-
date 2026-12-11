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

    def test_mcp_stdio_protocol_roundtrip(self) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC_DIR)
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "audit_board",
                    "arguments": {"project_path": str(EXAMPLES / "buck_40v3a_module")},
                },
            },
        ]
        stdin_payload = "\n".join(json.dumps(r) for r in reqs) + "\n"
        p = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "jlc_xray_guard", "mcp"],
            input=stdin_payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=20,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        resps = [json.loads(ln) for ln in p.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(resps), 3)
        self.assertEqual(resps[0]["result"]["serverInfo"]["name"], "jlc-eda-xray-guard")
        tool_names = {t["name"] for t in resps[1]["result"]["tools"]}
        self.assertTrue({"audit_board", "check_isomorphism", "inspect_board", "run_native_drc", "export_audit_html"} <= tool_names)
        call_payload = json.loads(resps[2]["result"]["content"][0]["text"])
        self.assertTrue(call_payload["pass"])
        self.assertEqual(call_payload["board"]["title"], "buck_40v3a_module")


if __name__ == "__main__":
    unittest.main()
