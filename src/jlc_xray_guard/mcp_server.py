"""Zero-Dependency JSON-RPC 2.0 MCP Stdio Server for jlc-eda-xray-guard.

Complements EasyEDA Pro's official built-in `lceda-pro --mcp stdio` server by
exposing high-level deterministic verification, 6-hop isomorphism diffing,
isolated headless native DRC, and standalone X-Ray report export as MCP tools.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .bundler import build_offline_html
from .epcb_parser import extract_from_path
from .isomorphism import verify_isomorphism
from .lceda_bridge import doctor as bridge_doctor, run_headless_drc
from .rules_gate import run_board_audit

TOOLS: list[dict[str, Any]] = [
    {
        "name": "audit_board",
        "description": (
            "Run deterministic offline PCB geometry (90-deg / acute bends) and 6-hop "
            "multi-channel isomorphism audit on an EasyEDA Pro project (.eprj3 folder, "
            ".epcb2, or .epro2) and return machine-readable Diagnostic JSON."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "Path to .eprj3 folder, .eprj3 file, .epcb2, or .epro2."},
                "allow_diffs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional intentional per-channel difference allowlist (e.g. ['U_M*.9']).",
                },
                "max_depth": {"type": "integer", "default": 6, "description": "Max passive traversal hops (default 6)."},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "check_isomorphism",
        "description": (
            "Verify 6-hop full-chain pin isomorphism across replicated component channels "
            "(e.g. 4-in-1 ESC, multi-phase VRM) using multiset Graph Edit Distance (GED)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "allow_diffs": {"type": "array", "items": {"type": "string"}},
                "max_depth": {"type": "integer", "default": 6},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "inspect_board",
        "description": "Extract structured metadata, stackup layers, component stats, and top nets from an EasyEDA Pro board.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "run_native_drc",
        "description": (
            "Execute official EasyEDA Pro (`lceda-pro --headless`) native DRC on an isolated "
            "temporary clone of an .eprj3 project without modifying user files."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "Path to .eprj3 file or project folder."},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "export_audit_html",
        "description": "Generate a standalone zero-dependency offline PCB X-Ray Audit Studio HTML file for visual review.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "output_html": {"type": "string"},
            },
            "required": ["project_path", "output_html"],
        },
    },
]


def _handle_tool_call(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "audit_board":
        return run_board_audit(
            args["project_path"],
            allow_diffs=set(args.get("allow_diffs") or []),
            max_depth=int(args.get("max_depth", 6)),
        )
    if name == "check_isomorphism":
        return verify_isomorphism(
            args["project_path"],
            allow_diffs=set(args.get("allow_diffs") or []),
            max_depth=int(args.get("max_depth", 6)),
        )
    if name == "inspect_board":
        board = extract_from_path(args["project_path"])
        return {
            "meta": board["meta"],
            "component_refs_sample": [c["ref"] for c in board["components"][:40]],
            "net_count": len(board["nets"]),
            "lceda_cli": bridge_doctor(),
        }
    if name == "run_native_drc":
        return run_headless_drc(args["project_path"])
    if name == "export_audit_html":
        out = build_offline_html(Path(args["project_path"]), Path(args["output_html"]))
        return {"ok": True, "output_html": str(out), "size_bytes": out.stat().st_size}
    raise ValueError(f"Unknown tool: {name}")


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def serve_mcp_stdio() -> None:
    """Run newline-delimited JSON-RPC 2.0 MCP server over stdin/stdout."""
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError as exc:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}})
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            continue
        if method == "initialize":
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "jlc-eda-xray-guard", "version": __version__},
                    },
                }
            )
            continue
        if method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
            continue
        if method == "tools/call":
            tname = params.get("name", "")
            targs = params.get("arguments") or {}
            try:
                payload = _handle_tool_call(tname, targs)
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                            "isError": False,
                        },
                    }
                )
            except Exception as exc:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"Tool error: {exc}"}],
                            "isError": True,
                        },
                    }
                )
            continue

        if req_id is not None:
            _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
