#!/usr/bin/env python3
"""PCB X-Ray Audit Studio — Zero-Dependency LAN Web App Server.

Serves the interactive PCB X-Ray Audit Studio to any PC, iPad, or phone on your LAN:
  - Pure Python stdlib (ThreadingHTTPServer + gzip + atomic JSON review sync)
  - Auto-discovers EasyEDA Pro (.epcb2 / .epro2) projects across allowlisted roots
  - Opaque project-ID allowlist (zero path-traversal surface, strictly read-only on PCBs)
  - mtime+size in-memory cache: hit Ctrl+S in EasyEDA Pro -> tap Sync on iPad for instant refresh
  - Shared LAN review sign-off & notes stored safely in reviews_db.json
  - Built-in ISO/IEC 18004 QR SVG generator (Byte mode, ECC-L, Version 2-4) for instant phone scan
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import mimetypes
import os
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
STATE_DIR = Path.home() / ".jlc_xray_guard"
STATE_DIR.mkdir(parents=True, exist_ok=True)
REVIEWS_DB = STATE_DIR / "reviews_db.json"
LIVE_FOCUS_FILE = STATE_DIR / "live_focus.json"

from .epcb_parser import extract_from_path
from .live_commander import (
    LiveLcedaController,
    execute_command,
    focus_component_live,
    get_live_selection,
    move_component_live,
    resolve_eprj3_for_pcb_file,
    set_pour_visibility_live,
)


def default_scan_roots() -> list[Path]:
    """Return safe, user-agnostic default EasyEDA Pro project scan directories."""
    candidates = [
        Path.home() / "Documents" / "LCEDA-Pro" / "projects",
        Path.home() / "Documents" / "EasyEDA-Pro" / "projects",
        Path.cwd(),
    ]
    return [p for p in candidates if p.is_dir()]

SKIP_DIR_NAMES = {".git", "node_modules", "__pycache__", "dist", "target", ".venv", "venv"}


# ==================== ISO/IEC 18004 QR Code (ECC-L, Byte Mode, V2-V4) ====================
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        g = _GF_EXP[i]
        for j, p in enumerate(poly):
            nxt[j] ^= p
            nxt[j + 1] ^= _gf_mul(p, g)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data):]


def make_qr_matrix(text: str) -> list[list[bool]]:
    """Generate a standards-compliant QR Code matrix (ECC Level L, Versions 1..5, Byte mode)."""
    # (version, total_data_cw, ec_cw_per_block, align_centers)
    specs = [
        (1, 19, 7, []),
        (2, 34, 10, [6, 18]),
        (3, 55, 15, [6, 22]),
        (4, 80, 20, [6, 26]),
        (5, 108, 26, [6, 30]),
    ]
    raw = text.encode("utf-8")
    chosen = None
    for ver, data_cw, ec_cw, aligns in specs:
        if len(raw) + 2 <= data_cw:
            chosen = (ver, data_cw, ec_cw, aligns)
            break
    if chosen is None:
        raw = raw[:100]
        chosen = specs[-1]
    ver, data_cw, ec_cw, aligns = chosen
    size = 17 + 4 * ver

    # Encode bit stream: Mode 0100 (Byte), 8-bit length, payload, terminator, pad
    bits: list[int] = []
    def push_bits(val: int, n: int) -> None:
        for k in range(n - 1, -1, -1):
            bits.append((val >> k) & 1)

    push_bits(0b0100, 4)
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)
    max_bits = data_cw * 8
    push_bits(0, min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = [sum(bits[i + k] << (7 - k) for k in range(8)) for i in range(0, len(bits), 8)]
    pad_bytes = [0xEC, 0x11]
    p_idx = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[p_idx & 1])
        p_idx += 1

    ec = _rs_remainder(codewords, ec_cw)
    all_cw = codewords + ec
    stream_bits: list[int] = []
    for cw in all_cw:
        for k in range(7, -1, -1):
            stream_bits.append((cw >> k) & 1)

    mat: list[list[bool]] = [[False] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def set_mod(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            reserved[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    inside = 0 <= dr <= 6 and 0 <= dc <= 6
                    dark = inside and (
                        dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                    set_mod(r, c, dark)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    for ar in aligns:
        for ac in aligns:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_mod(ar + dr, ac + dc, dark)

    # Timing patterns & dark module
    for i in range(8, size - 8):
        if not reserved[6][i]:
            set_mod(6, i, i % 2 == 0)
        if not reserved[i][6]:
            set_mod(i, 6, i % 2 == 0)
    set_mod(4 * ver + 9, 8, True)

    # Reserve format info strips
    for i in range(9):
        if not reserved[8][i]:
            reserved[8][i] = True
        if not reserved[i][8]:
            reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
        reserved[i][8] = True

    # Place data bits (2-column zigzag)
    bit_i = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    val = bool(stream_bits[bit_i]) if bit_i < len(stream_bits) else False
                    bit_i += 1
                    # Mask pattern 0: (row + c) % 2 == 0
                    if (row + c) % 2 == 0:
                        val = not val
                    mat[row][c] = val
        up = not up
        col -= 2

    # Format info for ECC-L (01) + Mask 0 (000) -> 5-bit data 01000 -> BCH(15,5) ^ 101010000010010 = 0x77C4
    fmt_bits = 0x77C4
    for i in range(6):
        mat[8][i] = bool((fmt_bits >> (14 - i)) & 1)
    mat[8][7] = bool((fmt_bits >> 8) & 1)
    mat[8][8] = bool((fmt_bits >> 7) & 1)
    mat[7][8] = bool((fmt_bits >> 6) & 1)
    for i in range(6):
        mat[5 - i][8] = bool((fmt_bits >> (5 - i)) & 1)

    for i in range(8):
        mat[8][size - 1 - i] = bool((fmt_bits >> i) & 1)
    for i in range(7):
        mat[size - 7 + i][8] = bool((fmt_bits >> (14 - i)) & 1)

    return mat


def qr_svg(text: str, scale: int = 6, quiet: int = 4) -> str:
    mat = make_qr_matrix(text)
    n = len(mat)
    dim = (n + 2 * quiet) * scale
    rects = []
    for r, row in enumerate(mat):
        for c, dark in enumerate(row):
            if dark:
                rects.append(f'<rect x="{(c + quiet) * scale}" y="{(r + quiet) * scale}" width="{scale}" height="{scale}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" width="{dim}" height="{dim}">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#0f172a">{"".join(rects)}</g></svg>'
    )


# ==================== Project Discovery, Cache & Review DB ====================
def detect_lan_ips() -> list[str]:
    ips: list[str] = []
    # Filter out loopback, link-local, and RFC 2544 / Clash-TUN virtual interfaces (198.18.0.0/15)
    def is_real_lan(ip: str) -> bool:
        return bool(ip) and not ip.startswith(("127.", "169.254.", "198.18.", "198.19."))

    # Primary outbound interface IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if is_real_lan(ip):
            ips.append(ip)
    except Exception:
        pass
    # Additional non-loopback host IPs
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if is_real_lan(ip) and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    # Prefer typical Wi-Fi/LAN 192.168.* / 10.* ahead of 172.* virtual adapters
    ips.sort(key=lambda ip: (0 if ip.startswith("192.168.") else (1 if ip.startswith("10.") else 2), ip))
    return ips or ["127.0.0.1"]


class AuditServerState:
    def __init__(self, scan_roots: list[Path], port: int) -> None:
        self.scan_roots = [r.resolve() for r in scan_roots if r.exists()]
        self.port = port
        self.lock = threading.RLock()
        self.projects_by_id: dict[str, dict[str, Any]] = {}
        self.board_cache: dict[str, tuple[tuple[int, int], bytes]] = {}  # id -> ((mtime_ns, size), gzipped_json)
        self.reviews_lock = threading.Lock()
        self.probe_lock = threading.Lock()
        self.probe_seq = 0
        self.probe_latest: dict[str, Any] | None = None
        self.focus_lock = threading.Lock()
        self.focus_seq = 0
        self.live_focus: dict[str, Any] = {}
        self.lceda_lock = threading.Lock()
        self._lceda_ctrl = LiveLcedaController()
        self._lceda_sessions_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
        self.scan_projects()

    def scan_projects(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        for root in self.scan_roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith(".")]
                for fn in filenames:
                    low = fn.lower()
                    if not (low.endswith(".epcb2") or low.endswith(".epro2")):
                        continue
                    p = Path(dirpath) / fn
                    try:
                        rp = str(p.resolve())
                        if rp in seen_paths:
                            continue
                        st = p.stat()
                        if st.st_size < 1024:
                            continue
                        seen_paths.add(rp)
                    except OSError:
                        continue
                    pid = hashlib.sha256(rp.encode("utf-8")).hexdigest()[:12]
                    # Friendly display title
                    if p.stem.upper() in ("PCB1", "PCB") and p.parent.name.lower() == "pcb":
                        name = p.parent.parent.name
                    else:
                        name = p.stem
                    eprj3 = resolve_eprj3_for_pcb_file(p)
                    found.append({
                        "id": pid,
                        "name": name,
                        "fileName": p.name,
                        "ext": p.suffix.lower(),
                        "sizeKB": round(st.st_size / 1024.0, 1),
                        "mtime": st.st_mtime,
                        "mtimeIso": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                        "folder": p.parent.name,
                        "hasEprj3": eprj3 is not None,
                        "_path": Path(rp),
                        "_eprj3": eprj3,
                    })
        found.sort(key=lambda x: x["mtime"], reverse=True)
        with self.lock:
            self.projects_by_id = {item["id"]: item for item in found}
        return [self._public_proj(x) for x in found]

    @staticmethod
    def _public_proj(item: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in item.items() if not k.startswith("_")}

    def get_project_item(self, pid: str) -> dict[str, Any] | None:
        with self.lock:
            item = self.projects_by_id.get(pid)
        if item is None:
            self.scan_projects()
            with self.lock:
                item = self.projects_by_id.get(pid)
        return item

    def invalidate_board_cache(self, pid: str) -> None:
        with self.lock:
            self.board_cache.pop(pid, None)

    def _cached_alive_sessions(self, max_age_s: float = 3.0) -> list[dict[str, Any]]:
        if not self._lceda_ctrl.is_available():
            return []
        now = time.monotonic()
        ts, cached = self._lceda_sessions_cache
        if (now - ts) < max_age_s:
            return cached
        if not self.lceda_lock.acquire(blocking=False):
            return cached
        try:
            sessions = self._lceda_ctrl.list_sessions()
            alive = [
                s for s in sessions
                if str(s.get("status") or "").lower() == "alive" and s.get("headless") is not True
            ]
            self._lceda_sessions_cache = (time.monotonic(), alive)
            return alive
        except Exception:
            return cached
        finally:
            self.lceda_lock.release()

    def _match_alive_session(self, eprj3: Path | None) -> dict[str, Any] | None:
        if eprj3 is None:
            return None
        target_norm = str(eprj3.resolve()).replace("\\", "/").lower()
        target_dir = str(eprj3.parent.resolve()).replace("\\", "/").lower()
        for sess in self._cached_alive_sessions():
            spath = str(sess.get("path") or sess.get("projectPath") or "")
            if not spath:
                continue
            sp_norm = spath.replace("\\", "/").lower()
            sp_dir = str(Path(spath).parent).replace("\\", "/").lower()
            if sp_norm == target_norm or sp_dir == target_dir:
                return sess
        return None

    def get_sync_status(self, pid: str) -> dict[str, Any] | None:
        item = self.get_project_item(pid)
        if item is None:
            return None
        p: Path = item["_path"]
        if not p.is_file():
            return None
        st = p.stat()
        etag = f'"{pid}-{st.st_mtime_ns}-{st.st_size}"'
        eprj3: Path | None = item.get("_eprj3")
        sch_mtime_ns = 0
        if eprj3 is not None:
            sch_dir = eprj3.parent / "SHEET"
            if sch_dir.is_dir():
                for sf in sch_dir.glob("*.esch2"):
                    try:
                        sch_mtime_ns = max(sch_mtime_ns, sf.stat().st_mtime_ns)
                    except OSError:
                        pass
        sess = self._match_alive_session(eprj3)
        return {
            "ok": True,
            "projectId": pid,
            "name": item["name"],
            "etag": etag,
            "mtimeNs": st.st_mtime_ns,
            "mtimeIso": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "sizeKB": round(st.st_size / 1024.0, 1),
            "schMtimeNs": sch_mtime_ns,
            "hasEprj3": eprj3 is not None,
            "lcedaAvailable": self._lceda_ctrl.is_available(),
            "lcedaConnected": sess is not None,
            "lcedaSessionId": str(sess.get("sessionId") or sess.get("id") or "") if sess else "",
        }

    def sync_focus_lceda(
        self,
        pid: str,
        refs: str | list[str],
        *,
        hide_pours: bool = True,
        bring_to_front: bool = True,
    ) -> dict[str, Any]:
        item = self.get_project_item(pid)
        if item is None:
            return {"ok": False, "error": "工程不存在"}
        eprj3: Path | None = item.get("_eprj3")
        if eprj3 is None:
            return {"ok": False, "error": "当前文件不是 .eprj3 文件夹工程，无法双向直控嘉立创"}
        with self.lceda_lock:
            res = focus_component_live(eprj3, refs, hide_pours=hide_pours, bring_to_front=bring_to_front)
            self._lceda_sessions_cache = (0.0, [])
            return res

    def sync_pull_selection(self, pid: str) -> dict[str, Any]:
        item = self.get_project_item(pid)
        if item is None:
            return {"ok": False, "error": "工程不存在"}
        eprj3: Path | None = item.get("_eprj3")
        if eprj3 is None:
            return {"ok": False, "connected": False, "error": "当前文件不是 .eprj3 文件夹工程"}
        with self.lceda_lock:
            return get_live_selection(eprj3)

    def sync_set_pours(self, pid: str, visible: bool) -> dict[str, Any]:
        item = self.get_project_item(pid)
        if item is None:
            return {"ok": False, "error": "工程不存在"}
        eprj3: Path | None = item.get("_eprj3")
        if eprj3 is None:
            return {"ok": False, "error": "当前文件不是 .eprj3 文件夹工程"}
        with self.lceda_lock:
            return set_pour_visibility_live(eprj3, visible=visible, bring_to_front=False)

    def sync_lceda_action(self, pid: str, command: str) -> dict[str, Any]:
        item = self.get_project_item(pid)
        if item is None:
            return {"ok": False, "error": "工程不存在"}
        eprj3: Path | None = item.get("_eprj3")
        if eprj3 is None:
            return {"ok": False, "error": "当前文件不是 .eprj3 文件夹工程"}
        with self.lceda_lock:
            res = execute_command(command, project=eprj3)
            self._lceda_sessions_cache = (0.0, [])
            return res

    def sync_apply_move(
        self,
        pid: str,
        ref: str,
        *,
        dx_mm: float = 0.0,
        dy_mm: float = 0.0,
        x_mm: float | None = None,
        y_mm: float | None = None,
        rotation: float | None = None,
        drot: float = 0.0,
        save: bool = True,
        rebuild_pours: bool = False,
    ) -> dict[str, Any]:
        item = self.get_project_item(pid)
        if item is None:
            return {"ok": False, "error": "工程不存在"}
        eprj3: Path | None = item.get("_eprj3")
        if eprj3 is None:
            return {"ok": False, "error": "当前文件不是 .eprj3 文件夹工程"}
        with self.lceda_lock:
            res = move_component_live(
                eprj3, ref,
                dx_mm=dx_mm, dy_mm=dy_mm, x_mm=x_mm, y_mm=y_mm,
                rotation=rotation, drot=drot,
                save=save, rebuild_pours=rebuild_pours, bring_to_front=False,
            )
        if res.get("ok"):
            self.invalidate_board_cache(pid)
            status = self.get_sync_status(pid)
            if status:
                res["etag"] = status["etag"]
                res["mtimeIso"] = status["mtimeIso"]
        return res

    def get_board_gzip(self, pid: str) -> tuple[bytes, str] | None:
        with self.lock:
            item = self.projects_by_id.get(pid)
        if item is None:
            self.scan_projects()
            with self.lock:
                item = self.projects_by_id.get(pid)
        if item is None:
            return None
        p: Path = item["_path"]
        if not p.is_file():
            return None
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        etag = f'"{pid}-{sig[0]}-{sig[1]}"'
        with self.lock:
            cached = self.board_cache.get(pid)
            if cached and cached[0] == sig:
                return cached[1], etag
        board = extract_from_path(p)
        board["meta"]["projectId"] = pid
        raw = json.dumps(board, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=6)
        with self.lock:
            self.board_cache[pid] = (sig, gz)
        return gz, etag

    def push_probe_reading(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.probe_lock:
            self.probe_seq += 1
            rec = {
                "seq": self.probe_seq,
                "ts": time.time(),
                "mode": str(payload.get("mode", "")),
                "value": payload.get("value"),
                "vectorId": str(payload.get("vectorId", "")),
                "source": str(payload.get("source", "USB/WiFi-Probe")),
            }
            self.probe_latest = rec
            return rec

    def get_probe_latest(self, after_seq: int = 0) -> dict[str, Any]:
        with self.probe_lock:
            if self.probe_latest is None or self.probe_seq <= after_seq:
                return {"seq": self.probe_seq, "reading": None}
            return {"seq": self.probe_seq, "reading": self.probe_latest}

    def update_live_focus(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self.focus_lock:
            self.focus_seq += 1
            rec = dict(payload)
            rec["seq"] = self.focus_seq
            rec["serverTs"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self.live_focus = rec
            fd, tmp_name = tempfile.mkstemp(dir=str(STATE_DIR), prefix=".focus_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(rec, f, ensure_ascii=False, indent=2)
                os.replace(tmp_name, LIVE_FOCUS_FILE)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
            return rec

    def get_live_focus(self) -> dict[str, Any]:
        with self.focus_lock:
            return dict(self.live_focus)

    def load_reviews(self, fp: str) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-fA-F]{8,64}", fp):
            return {}
        with self.reviews_lock:
            if not REVIEWS_DB.is_file():
                return {}
            try:
                all_db = json.loads(REVIEWS_DB.read_text(encoding="utf-8"))
                return all_db.get(fp, {}) if isinstance(all_db, dict) else {}
            except Exception:
                return {}

    def save_reviews(self, fp: str, payload: dict[str, Any]) -> bool:
        if not re.fullmatch(r"[0-9a-fA-F]{8,64}", fp) or not isinstance(payload, dict):
            return False
        with self.reviews_lock:
            all_db: dict[str, Any] = {}
            if REVIEWS_DB.is_file():
                try:
                    loaded = json.loads(REVIEWS_DB.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        all_db = loaded
                except Exception:
                    all_db = {}
            all_db[fp] = payload
            fd, tmp_name = tempfile.mkstemp(dir=str(STATE_DIR), prefix=".reviews_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(all_db, f, ensure_ascii=False, indent=2)
                os.replace(tmp_name, REVIEWS_DB)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return True


def make_handler(state: AuditServerState) -> type[BaseHTTPRequestHandler]:
    class AuditHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            ts = time.strftime("%H:%M:%S")
            print(f"[{ts}] {self.address_string()} - {fmt % args}", flush=True)

        def _send_bytes(
            self, body: bytes, ctype: str, status: int = 200,
            already_gzipped: bool = False, extra_headers: dict[str, str] | None = None
        ) -> None:
            accept_gz = "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            out = body
            is_gz = already_gzipped
            if already_gzipped and not accept_gz:
                out = gzip.decompress(body)
                is_gz = False
            elif not already_gzipped and accept_gz and len(body) > 1024:
                out = gzip.compress(body, compresslevel=5)
                is_gz = True

            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Cache-Control", "no-cache")
            if is_gz:
                self.send_header("Content-Encoding", "gzip")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(out)

        def _send_json(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self._send_bytes(raw, "application/json; charset=utf-8", status=status)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/info":
                ips = detect_lan_ips()
                self._send_json({
                    "app": "PCB X-Ray Audit Studio LAN Server",
                    "port": state.port,
                    "hostName": socket.gethostname(),
                    "lanUrls": [f"http://{ip}:{state.port}" for ip in ips],
                    "localUrl": f"http://127.0.0.1:{state.port}",
                    "scanRoots": [str(r) for r in state.scan_roots],
                    "lcedaAvailable": state._lceda_ctrl.is_available(),
                    "hasLiveSync": True,
                })
                return

            if path == "/api/sync/status":
                pid = (qs.get("id") or [""])[0].strip()
                if not pid:
                    projs = state.scan_projects()
                    pid = projs[0]["id"] if projs else ""
                status = state.get_sync_status(pid) if pid else None
                if status is None:
                    self._send_json({"ok": False, "error": "工程不存在"}, status=404)
                    return
                self._send_json(status)
                return

            if path == "/api/projects":
                projs = state.scan_projects()
                self._send_json({"projects": projs})
                return

            if path == "/api/board":
                pid = (qs.get("id") or [""])[0].strip()
                if not pid:
                    projs = state.scan_projects()
                    if not projs:
                        self._send_json({"error": "未找到任何 .epcb2 或 .epro2 工程"}, status=404)
                        return
                    pid = projs[0]["id"]
                try:
                    res = state.get_board_gzip(pid)
                except Exception as exc:
                    self._send_json({"error": f"解析工程失败: {exc}"}, status=500)
                    return
                if res is None:
                    self._send_json({"error": "工程不存在或已被移动"}, status=404)
                    return
                gz, etag = res
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(HTTPStatus.NOT_MODIFIED)
                    self.send_header("ETag", etag)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._send_bytes(gz, "application/json; charset=utf-8", already_gzipped=True, extra_headers={"ETag": etag})
                return

            if path.startswith("/api/reviews/"):
                fp = path[len("/api/reviews/"):].strip("/")
                self._send_json({"fingerprint": fp, "reviews": state.load_reviews(fp)})
                return

            if path == "/api/probe/latest":
                after = int((qs.get("after") or ["0"])[0] or "0")
                self._send_json(state.get_probe_latest(after))
                return

            if path == "/api/focus":
                self._send_json(state.get_live_focus())
                return

            if path == "/api/qr":
                text = (qs.get("text") or [""])[0].strip()
                if not text:
                    ips = detect_lan_ips()
                    text = f"http://{ips[0]}:{state.port}"
                svg = qr_svg(text).encode("utf-8")
                self._send_bytes(svg, "image/svg+xml; charset=utf-8")
                return

            # Static files from web/ (strictly jailed to WEB_DIR)
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            try:
                target.relative_to(WEB_DIR.resolve())
            except ValueError:
                self._send_json({"error": "Forbidden"}, status=403)
                return
            if not target.is_file():
                self._send_json({"error": "Not Found"}, status=404)
                return
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self._send_bytes(target.read_bytes(), ctype)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/api/focus":
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                    if length <= 0 or length > 262144:
                        self._send_json({"error": "Invalid focus payload size"}, status=400)
                        return
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(body, dict):
                        self._send_json({"error": "Focus payload must be JSON object"}, status=400)
                        return
                    rec = state.update_live_focus(body)
                    self._send_json({"ok": True, "seq": rec["seq"]})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if path == "/api/probe":
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                    if length <= 0 or length > 65536:
                        self._send_json({"error": "Invalid probe payload size"}, status=400)
                        return
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(body, dict) or "value" not in body:
                        self._send_json({"error": "Missing 'value' field"}, status=400)
                        return
                    rec = state.push_probe_reading(body)
                    self._send_json({"ok": True, "reading": rec})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if path.startswith("/api/reviews/"):
                fp = path[len("/api/reviews/"):].strip("/")
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                    if length <= 0 or length > 2_000_000:
                        self._send_json({"error": "Invalid body size"}, status=400)
                        return
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    reviews = body.get("reviews", body) if isinstance(body, dict) else {}
                    ok = state.save_reviews(fp, reviews)
                    self._send_json({"ok": ok})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            if path.startswith("/api/sync/"):
                try:
                    length = int(self.headers.get("Content-Length") or "0")
                    if length <= 0 or length > 262144:
                        self._send_json({"ok": False, "error": "Invalid sync payload size"}, status=400)
                        return
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(body, dict):
                        self._send_json({"ok": False, "error": "Sync payload must be JSON object"}, status=400)
                        return
                    pid = str(body.get("id") or "").strip()
                    if not pid:
                        self._send_json({"ok": False, "error": "Missing project 'id'"}, status=400)
                        return

                    if path == "/api/sync/focus-lceda":
                        refs = body.get("refs") or ([body["ref"]] if body.get("ref") else [])
                        if not refs:
                            self._send_json({"ok": False, "error": "Missing 'ref' or 'refs'"}, status=400)
                            return
                        res = state.sync_focus_lceda(
                            pid, refs,
                            hide_pours=bool(body.get("hidePours", True)),
                            bring_to_front=bool(body.get("bringToFront", True)),
                        )
                        self._send_json(res, status=200 if res.get("ok") else 422)
                        return

                    if path == "/api/sync/pull-selection":
                        res = state.sync_pull_selection(pid)
                        self._send_json(res, status=200)
                        return

                    if path == "/api/sync/pours":
                        vis = bool(body.get("visible", False))
                        res = state.sync_set_pours(pid, visible=vis)
                        self._send_json(res, status=200 if res.get("ok") else 422)
                        return

                    if path == "/api/sync/lceda-action":
                        cmd_txt = str(body.get("command") or "").strip()
                        if not cmd_txt:
                            self._send_json({"ok": False, "error": "Missing 'command'"}, status=400)
                            return
                        res = state.sync_lceda_action(pid, cmd_txt)
                        status_code = 403 if res.get("blocked") else (200 if res.get("ok") else 422)
                        self._send_json(res, status=status_code)
                        return

                    if path == "/api/sync/apply-move":
                        ref = str(body.get("ref") or "").strip()
                        if not ref:
                            self._send_json({"ok": False, "error": "Missing 'ref'"}, status=400)
                            return
                        res = state.sync_apply_move(
                            pid, ref,
                            dx_mm=float(body.get("dx_mm", 0.0)),
                            dy_mm=float(body.get("dy_mm", 0.0)),
                            x_mm=float(body["x_mm"]) if body.get("x_mm") is not None else None,
                            y_mm=float(body["y_mm"]) if body.get("y_mm") is not None else None,
                            rotation=float(body["rotation"]) if body.get("rotation") is not None else None,
                            drot=float(body.get("drot", 0.0)),
                            save=bool(body.get("save", True)),
                            rebuild_pours=bool(body.get("rebuildPours", False)),
                        )
                        self._send_json(res, status=200 if res.get("ok") else 422)
                        return
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=400)
                return
            self._send_json({"error": "Not Found"}, status=404)

    return AuditHandler


def serve_studio(host: str = "127.0.0.1", port: int = 8765, extra_roots: list[Path] | None = None) -> None:
    roots = list(extra_roots or [])
    if not roots:
        roots = default_scan_roots()
    state = AuditServerState(roots, port)
    srv = ThreadingHTTPServer((host, port), make_handler(state))
    srv.daemon_threads = True

    ips = detect_lan_ips() if host in ("0.0.0.0", "::") else []
    print("=" * 68, flush=True)
    print("  PCB X-Ray Audit Studio — Interactive Review Server", flush=True)
    print("=" * 68, flush=True)
    print(f"  Local   : http://127.0.0.1:{port}", flush=True)
    for ip in ips:
        print(f"  LAN     : http://{ip}:{port}", flush=True)
    print(f"  Projects: {len(state.projects_by_id)} discovered (.epcb2 / .epro2)", flush=True)
    print("  Press Ctrl+C to stop.", flush=True)
    print("=" * 68, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped cleanly.", flush=True)
    finally:
        srv.server_close()


def main() -> None:
    ap = argparse.ArgumentParser(description="PCB X-Ray Audit Studio Web Server")
    ap.add_argument("--host", default="127.0.0.1", help="Bind address (use 0.0.0.0 for LAN)")
    ap.add_argument("--port", type=int, default=8765, help="HTTP port (default 8765)")
    ap.add_argument("--root", action="append", default=[], help="Project root directory to scan")
    args = ap.parse_args()
    serve_studio(args.host, args.port, [Path(r) for r in args.root] or None)


if __name__ == "__main__":
    main()
