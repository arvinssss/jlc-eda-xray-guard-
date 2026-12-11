"""jlc_xray_guard — Fast, zero-dependency Python CLI & SDK for EasyEDA Pro PCB verification."""

from .bundler import build_offline_html
from .epcb_parser import extract_from_path, resolve_pcb_path
from .isomorphism import verify_board_isomorphism, verify_isomorphism
from .lceda_bridge import doctor, run_headless_drc
from .rules_gate import check_trace_geometry, run_board_audit

__version__ = "0.1.0"
__all__ = [
    "__version__",
    "build_offline_html",
    "check_trace_geometry",
    "doctor",
    "extract_from_path",
    "resolve_pcb_path",
    "run_board_audit",
    "run_headless_drc",
    "verify_board_isomorphism",
    "verify_isomorphism",
]
