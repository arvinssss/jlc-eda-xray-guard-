"""Decoupled numerical multi-physics PCB simulation suite (`jlc_xray_guard.physics`).

Zero coupling to `rules_gate`, `isomorphism`, `courtyard`, or `eda_exec`.
Solvers:
  1. 2D Laplace PDE copper current-density & IR-drop (`current_laplace.py`)
  2. 2.5D anisotropic electro-thermal FDM + JEDEC DELPHI die junction (`thermal_fdm.py`)
  3. 3D PEEC Biot-Savart + 2D Yee FDTD near-field EMC/crosstalk (`emi_fdtd.py`)
  4. Optional local LTspice transient waveform runner (`spice_runner.py`)
  5. Zero-CDN standalone interactive Multi-Physics Laboratory HTML (`report_html.py`)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import current_laplace, emi_fdtd, epcb_reader, report_html, spice_runner, thermal_fdm


def run_multiphysics_sim(
    project_path: str | Path,
    *,
    before_path: str | Path | None = None,
    solvers: str = "thermal,emi,laplace,spice",
    i_out_a: float = 3.0,
    output_html: str | Path | None = None,
) -> dict[str, Any]:
    """Run decoupled multi-physics numerical simulation on any EasyEDA Pro project."""
    geom = epcb_reader.load_board_geometry(str(project_path))
    geom_before = epcb_reader.load_board_geometry(str(before_path)) if before_path else None
    modes = {x.strip() for x in solvers.lower().split(",") if x.strip()}

    spice = (
        spice_runner.run_sy8303_spice_suite(
            (geom_before or geom).get("parasitics"),
            geom.get("bom_electrical"),
        )
        if "spice" in modes
        else {"available": False, "skipped": True}
    )
    thermal = (
        thermal_fdm.run_thermal_comparison(
            board_w=geom["board_width_mm"],
            board_h=geom["board_height_mm"],
            i_out_A=float(i_out_a),
            geom=geom,
            geom_before=geom_before,
        )
        if ("thermal" in modes or "laplace" in modes)
        else {"available": False, "skipped": True}
    )
    emi = (
        emi_fdtd.run_fdtd_comparison(
            board_w=geom["board_width_mm"],
            board_h=geom["board_height_mm"],
            geom=geom,
            geom_before=geom_before,
        )
        if "emi" in modes
        else {"available": False, "skipped": True}
    )

    warnings: list[str] = []
    if "spice" in modes and not spice.get("available"):
        warnings.append(f"SPICE skipped/unavailable: {spice.get('error', 'not installed')}")
    if ("thermal" in modes or "laplace" in modes) and not thermal.get("available"):
        warnings.append(f"Thermal/Laplace PDE unavailable: {thermal.get('error', 'install numpy/scipy')}")
    if "emi" in modes and not emi.get("available"):
        warnings.append(f"FDTD EMI unavailable: {emi.get('error', 'install numpy')}")

    html_out: str | None = None
    if output_html is not None:
        payload = report_html.pack_lab_payload(geom, spice, thermal, emi, geom_before=geom_before)
        html_out = str(report_html.write_multiphysics_html(payload, output_html).resolve())

    any_solved = any(
        bool(x.get("available"))
        for x in (thermal, emi, spice)
    )
    return {
        "schema_version": "1.0",
        "project": geom["project_name"],
        "board_mm": [round(float(geom["board_width_mm"]), 2), round(float(geom["board_height_mm"]), 2)],
        "solvers_available": {
            "thermal_laplace": bool(thermal.get("available")),
            "emi_fdtd": bool(emi.get("available")),
            "spice": bool(spice.get("available")),
        },
        "pass": any_solved,
        "exit_code": 0 if any_solved else 4,
        "warnings": warnings,
        "parasitics": geom.get("parasitics"),
        "thermal_summary": thermal.get("summary") if thermal.get("available") else None,
        "emi_summary": emi.get("summary") if emi.get("available") else None,
        "spice_summary": spice.get("summary") if spice.get("available") else None,
        "html": html_out,
    }


__all__ = [
    "current_laplace",
    "emi_fdtd",
    "epcb_reader",
    "report_html",
    "run_multiphysics_sim",
    "spice_runner",
    "thermal_fdm",
]
