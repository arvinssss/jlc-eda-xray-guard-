"""jlc_xray_guard — Fast, zero-dependency Python CLI & SDK for EasyEDA Pro PCB verification."""

from .bundler import build_offline_html
from .epcb_parser import extract_from_path, resolve_pcb_path
from .esch_parser import extract_project_sch, extract_sch_from_path
from .fc_catalog import PART_CATALOG
from .fc_planner import default_fc_spec, plan_flight_controller
from .isomorphism import verify_board_isomorphism, verify_isomorphism
from .lceda_bridge import doctor, run_headless_drc
from .rules_gate import check_manufacturing_geometry, check_trace_geometry, run_board_audit
from .sch_diff import diff_sch_vs_pcb

__version__ = "0.1.0"
__all__ = [
    "__version__",
    "PART_CATALOG",
    "build_offline_html",
    "check_manufacturing_geometry",
    "check_trace_geometry",
    "default_fc_spec",
    "diff_sch_vs_pcb",
    "doctor",
    "extract_from_path",
    "extract_project_sch",
    "extract_sch_from_path",
    "plan_flight_controller",
    "resolve_pcb_path",
    "run_board_audit",
    "run_headless_drc",
    "verify_board_isomorphism",
    "verify_isomorphism",
]
