"""jlc_xray_guard — Fast, zero-dependency Python CLI & SDK for EasyEDA Pro PCB verification."""

from .bundler import build_offline_html
from .epcb_parser import extract_from_path, resolve_pcb_path
from .esch_parser import extract_project_sch, extract_sch_from_path
from .fc_catalog import PART_CATALOG
from .fc_planner import default_fc_spec, plan_flight_controller
from .finishing import (
    plan_anime_art_stamp,
    plan_connector_pin_labels,
    plan_gnd_stitching_vias,
    plan_tidy_silkscreen_v2,
)
from .isomorphism import verify_board_isomorphism, verify_isomorphism
from .lceda_bridge import doctor, run_headless_drc
from .quality import evaluate_board_quality, run_quality_audit
from .report_builder import build_audit_report_html, collect_board_report_entry
from .rules_gate import check_manufacturing_geometry, check_trace_geometry, run_board_audit
from .sch_diff import diff_sch_vs_pcb
from .view3d_builder import build_view3d_html, extract_3d_scene

__version__ = "0.3.0"
__all__ = [
    "__version__",
    "PART_CATALOG",
    "build_audit_report_html",
    "build_offline_html",
    "build_view3d_html",
    "check_manufacturing_geometry",
    "check_trace_geometry",
    "collect_board_report_entry",
    "default_fc_spec",
    "diff_sch_vs_pcb",
    "doctor",
    "evaluate_board_quality",
    "extract_3d_scene",
    "extract_from_path",
    "extract_project_sch",
    "extract_sch_from_path",
    "plan_anime_art_stamp",
    "plan_connector_pin_labels",
    "plan_flight_controller",
    "plan_gnd_stitching_vias",
    "plan_tidy_silkscreen_v2",
    "resolve_pcb_path",
    "run_board_audit",
    "run_headless_drc",
    "run_quality_audit",
    "verify_board_isomorphism",
    "verify_isomorphism",
]
