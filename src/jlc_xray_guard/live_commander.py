"""Live Natural-Language / Voice Intent Commander & EasyEDA Pro Direct Bridge.

Zero third-party dependencies (Python 3.10+ stdlib only). Decoupled from core
geometry/rules packages so it can be imported independently or driven via:
    jlc-xray-guard do "看看电调的 3D 视图"
    jlc-xray-guard do "审一下飞控板子并定位到 Type-C"
    jlc-xray-guard do "隐藏铺铜看看顶层"
    jlc-xray-guard do "恢复铺铜跑一遍官方 DRC"

Capabilities:
  1. Auto-discovers local EasyEDA Pro `.eprj3` projects (`~/Documents/LCEDA-Pro/projects`
     plus optional extra roots) and fuzzy-matches Chinese/English hardware aliases.
  2. Parses compound natural-language / spoken commands into ordered action pipelines:
     OPEN_PROJECT, VIEW_3D, VIEW_2D, OPEN_SCH, OPEN_PCB, FOCUS_COMP, LAYER_VIEW,
     HIDE_POURS, SHOW_POURS, REBUILD_POUR, RUN_DRC, AUDIT_BOARD, OPEN_XRAY_WEB,
     DSH_HANDOFF.
  3. Drives live visible EasyEDA Pro (`lceda-pro` v4.1.112+) directly via official
     session + `open` + per-window foreground focus + `invoke`, with:
     - Persistent local session cache (`~/.jlc_xray_guard/live_sessions.json`) +
       stale-session auto-recovery + 1x automatic transient IPC retry.
     - Default non-destructive copper-pour hiding on PCB inspection (`OPEN_PCB`,
       `FOCUS_COMP`, `LAYER_VIEW`) via official command-group `PCB_PrimitivePoured.delete`
       (never deletes `PCB_PrimitivePour` outlines, never auto-saves dirty state;
       restores in ~150 ms via `undoLastCommandGroup` or `rebuildAllCopperRegions`).
     - Live bidirectional sync helpers (`get_live_selection`, `focus_component_live`,
       `set_pour_visibility_live`, `move_component_live`, `save_pcb_live`) shared with
       `studio_server.py` so EasyEDA Pro and the 2D X-Ray Audit Studio stay in live sync.
  4. Never clicks or invokes built-in Auto-Place / Auto-Route.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .lceda_bridge import find_lceda_binary

MIL_PER_MM = 1.0 / 0.0254  # Exact EasyEDA Pro internal coordinate unit (1 mil = 0.0254 mm)

# Bilingual semantic hints for matching user speech/text to real .eprj3 folder names
PROJECT_ALIAS_GROUPS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("四合一", "黑金", "100a", "原子核", "4in1", "65x65"), ("4in1", "atomiccore", "cmdc_4in1", "65x65")),
    (("单路电调", "单路"), ("单路", "single", "40x40")),
    (("微型", "mini", "1404", "4s"), ("微型", "mini", "1404", "4s")),
    (("电调", "esc", "cmdc"), ("cmdc_4in1", "4in1", "esc", "电调", "cmdc")),
    (("长航时", "定高", "lr"), ("长航时", "lr")),
    (("飞控", "405", "f405", "fc", "双陀螺", "osd"), ("f405_v4", "f405", "飞控", "fc")),
    (("降压", "buck", "8303", "sy8303", "电源模块"), ("sy8303", "buck", "降压")),
    (("栅极", "vdrv", "稳压"), ("vdrv", "栅极", "稳压")),
    (("心电", "ecg", "1292", "胸贴"), ("心电", "ads1292", "ecg")),
    (("太阳能", "mppt", "储能"), ("mppt", "太阳能", "储能")),
    (("取暖", "恒温"), ("取暖", "恒温")),
]

# Semantic component keywords -> candidate designator / title prefixes for FOCUS_COMP
COMP_ALIAS_PATTERNS: list[tuple[tuple[str, ...], list[str]]] = [
    (("type-c", "typec", "usb-c", "usb", "c口"), ["J_USB", "USB", "TYPEC", "TYPE_C", "J_TYPEC"]),
    (("主控", "mcu", "单片机", "处理器", "405芯片", "at32"), ["U1", "U_MCU", "U_M1", "MCU", "STM32", "AT32"]),
    (("陀螺仪", "imu", "加速度"), ["U_IMU", "IMU", "ICM", "LSM"]),
    (("气压计", "baro"), ["U_BARO", "BARO", "BMP"]),
    (("osd", "图传芯片"), ["U_OSD", "OSD", "AT7456"]),
    (("栅驱", "驱动芯片", "fd6288", "drv"), ["U_DRV1", "U_DRV2", "U_DRV", "DRV"]),
    (("电感", "6r8", "buck电感"), ["L_12V", "L_5V", "L1", "L_"]),
    (("xt60", "电源口", "电池口", "电池焊盘"), ["J_BAT", "XT60", "VBAT"]),
    (("sh1.0", "排座", "图传座", "vtx", "gps", "飞控座"), ["J_FC", "J_VTX", "J_GPS", "J_CAM", "J_RC"]),
    (("晶振", "xtal", "时钟"), ["Y1", "X1", "XTAL"]),
    (("mos", "功率管", "半桥"), ["Q_1UH", "Q_2UH", "Q1", "Q_"]),
    (("检流", "分流", "r001"), ["R_SHUNT", "R001"]),
]

# Explicit designator regex (e.g. R_GH2U, U_DRV1, U1, J_USB, C12, Q_1UH, L_12V)
_REF_RE = re.compile(
    r"\b([RUCLQDJYFM][A-Z0-9_]{0,10}\d[A-Z0-9_]{0,6})\b",
    re.IGNORECASE,
)

_NON_REF_TOKENS = {
    "3D", "2D", "4S", "6S", "6L", "4L", "2L", "12V", "5V", "3V3", "24V",
    "100A", "F405", "V4", "V3", "V2", "V1", "4IN1", "SH1", "M3", "M2",
    "CH1", "CH2", "CH3", "CH4",
}

_TRANSIENT_IPC_MARKERS = (
    "session_not_found",
    "session closed",
    "connection refused",
    "econnreset",
    "epipe",
    "timed out",
    "timeout",
    "ipc",
    "not found",
    "window closed",
)


@dataclass
class ProjectCandidate:
    name: str
    folder: Path
    eprj3: Path
    mtime: float = 0.0


@dataclass
class ParsedIntent:
    raw_text: str
    actions: list[str] = field(default_factory=list)
    project_hint: str = ""
    focus_target: str = ""
    focus_prefixes: list[str] = field(default_factory=list)
    layer_mode: str = ""          # "top" | "bottom" | "all"
    xray_layer: int | None = None  # None=normal, 0=exit xray, 1=Top, 2=Bottom, 15..18=Inner1..4
    camera_preset: str = ""       # "top" | "bottom" | "iso"
    sch_page_hint: str = ""
    web_tool: str = "bundle"      # "bundle" | "view3d" | "sim" | "report" | "studio"
    hide_pours: bool | None = None  # True=hide, False=show/rebuild, None=default (hide on PCB view)
    silk_mode: str = "all"        # "all" | "dense_minimal"
    art_side: str = "bottom"      # "bottom" | "top"
    needs_dsh: bool = False
    forbidden_autoroute: bool = False


def discover_projects(extra_roots: list[Path] | None = None) -> list[ProjectCandidate]:
    """Scan local EasyEDA Pro project folders & optional extra directories (sorted newest first)."""
    roots: list[Path] = []
    if extra_roots:
        roots.extend(Path(r) for r in extra_roots)
    default_lceda = Path.home() / "Documents" / "LCEDA-Pro" / "projects"
    if default_lceda.exists():
        roots.append(default_lceda)
    repo_examples = Path(__file__).resolve().parent.parent.parent / "examples"
    if repo_examples.exists():
        roots.append(repo_examples)

    seen: set[str] = set()
    found: list[ProjectCandidate] = []
    for root in roots:
        if not root.exists():
            continue
        if root.is_file() and root.suffix.lower() == ".eprj3":
            key = str(root.resolve()).lower()
            if key not in seen:
                seen.add(key)
                found.append(ProjectCandidate(root.stem, root.parent, root, root.stat().st_mtime))
            continue
        for child in root.iterdir():
            if not child.is_dir():
                continue
            eprjs = sorted(child.glob("*.eprj3"))
            if not eprjs:
                continue
            eprj = eprjs[0]
            key = str(eprj.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            found.append(ProjectCandidate(child.name, child, eprj, child.stat().st_mtime))

    found.sort(key=lambda c: c.mtime, reverse=True)
    return found


def resolve_eprj3_for_pcb_file(pcb_path: Path) -> Path | None:
    """Locate the owning `.eprj3` file for a given `.epcb2` inside an EasyEDA Pro folder project."""
    p = pcb_path.resolve()
    if p.suffix.lower() == ".eprj3" and p.is_file():
        return p
    for anc in (p.parent, p.parent.parent, p.parent.parent.parent):
        if not anc.exists() or not anc.is_dir():
            continue
        eprjs = sorted(anc.glob("*.eprj3"))
        if eprjs:
            return eprjs[0]
    return None


def resolve_project_from_text(
    text: str,
    explicit_project: str | Path | None = None,
    candidates: list[ProjectCandidate] | None = None,
) -> ProjectCandidate | None:
    """Resolve the best matching EasyEDA Pro project from natural Chinese/English speech/text."""
    if explicit_project:
        p = Path(explicit_project)
        if p.is_file() and p.suffix.lower() == ".eprj3":
            return ProjectCandidate(p.parent.name, p.parent, p, p.stat().st_mtime)
        if p.is_file():
            owner = resolve_eprj3_for_pcb_file(p)
            if owner:
                return ProjectCandidate(owner.parent.name, owner.parent, owner, owner.stat().st_mtime)
        if p.is_dir():
            eprjs = sorted(p.glob("*.eprj3"))
            if eprjs:
                return ProjectCandidate(p.name, p, eprjs[0], p.stat().st_mtime)

    cands = candidates if candidates is not None else discover_projects()
    if not cands:
        return None

    low = text.lower()
    best_cand: ProjectCandidate | None = None
    best_score = 0.0

    for idx, c in enumerate(cands):
        cname = c.name.lower()
        score = 0.0

        # 1. Exact folder name or stem mention
        if cname in low or c.eprj3.stem.lower() in low:
            score += 100.0

        # 2. Token overlap (alphanumeric / Chinese words >= 2 chars)
        for tok in re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", cname):
            if tok in low:
                score += 18.0 + len(tok)

        # 3. Bilingual semantic alias groups
        for user_kws, folder_kws in PROJECT_ALIAS_GROUPS:
            if any(uk in low for uk in user_kws):
                for fk in folder_kws:
                    if fk in cname:
                        score += 32.0
                        break

        # 4. Slight tie-breaker favoring newer user projects over repo examples
        is_example = "examples" in [pt.lower() for pt in c.folder.parts]
        if score > 0:
            score += (0.5 if not is_example else -5.0) + max(0.0, 0.25 - idx * 0.01)

        if score > best_score:
            best_score = score
            best_cand = c

    if best_cand is None:
        return cands[0]
    return best_cand


def parse_intent(text: str) -> ParsedIntent:
    """Parse Chinese/English natural-language or spoken command into an ordered execution plan."""
    raw = text.strip()
    low = raw.lower()
    intent = ParsedIntent(raw_text=raw)

    # Hard red-line guard: block any auto-place / auto-route request!
    if any(k in low for k in ("自动布线", "自动布局", "freerouting", "autoroute", "一键布线", "一键生成")):
        intent.forbidden_autoroute = True
        return intent

    actions: list[str] = []

    def _add(act: str) -> None:
        if act not in actions:
            actions.append(act)

    # 0. High-level Pre-Tapeout Master Gate, Layout/Routing Excellence Gate & Official Live Automations
    if any(k in low for k in ("投板体检", "投板总闸", "总闸门", "打板前检查", "放行检查", "tapeout", "preflight")):
        _add("PRE_TAPEOUT_GATE")

    if any(k in low for k in ("布局布线质量", "布局布线评分", "布局评分", "布线评分", "卓越度", "烂不烂", "重头来", "quality")):
        _add("QUALITY_GATE")

    if any(k in low for k in ("清除标记", "清标记", "清除红圈", "清红圈", "取消标红", "clear marker")):
        _add("CLEAR_MARKERS")
    elif any(k in low for k in ("画布标红", "标红", "画红圈", "打红圈", "批注错件", "标记错件", "annotate")):
        _add("ANNOTATE_ERRORS")

    if any(k in low for k in ("合并分屏", "取消分屏", "退出分屏", "单屏模式", "merge split")):
        _add("MERGE_SPLIT")
    elif any(k in low for k in ("分屏", "对照查", "左右对照", "原理图和pcb对照", "split screen")):
        _add("SPLIT_SCH_PCB")
        m_ch = re.search(r"(ch[1-4]|power|电源|主控|p[1-5])", low)
        if m_ch:
            intent.sch_page_hint = m_ch.group(1)

    if any(k in low for k in ("极简丝印", "隐藏0402丝印", "隐藏阻容丝印", "dense minimal silk")):
        _add("TIDY_SILKSCREEN")
        intent.silk_mode = "dense_minimal"
    elif any(k in low for k in ("整理丝印", "排丝印", "重排丝印", "丝印整理", "tidy silk")):
        _add("TIDY_SILKSCREEN")
        intent.silk_mode = "all"

    if any(k in low for k in ("排针贴标", "接插件贴标", "接插件标脚", "引脚丝印", "标注引脚", "pin label", "label pin")):
        _add("LABEL_CONNECTOR_PINS")

    if any(k in low for k in ("地过孔阵", "屏蔽过孔", "缝合过孔", "打地孔", "stitch via", "gnd via")):
        _add("STITCH_GND_VIAS")

    if any(k in low for k in ("二次元", "痛板", "贴图", "萌宠", "徽章", "anime art", "art stamp")):
        _add("ANIME_ART_STAMP")
        intent.art_side = "top" if any(k in low for k in ("正面", "顶层", "top")) else "bottom"

    if any(k in low for k in ("退出单层", "退出x光", "取消置灰", "恢复全亮", "exit xray")):
        _add("XRAY_LAYER")
        intent.xray_layer = 0
    elif any(k in low for k in ("x光", "置灰", "单层聚焦", "聚焦内层", "聚焦电源层", "聚焦地层", "xray layer")):
        _add("XRAY_LAYER")
        if any(k in low for k in ("内层1", "inner1", "gnd1", "地层1")):
            intent.xray_layer = 15
        elif any(k in low for k in ("内层2", "inner2", "电源层", "vbat")):
            intent.xray_layer = 16
        elif any(k in low for k in ("内层3", "inner3", "桥接层")):
            intent.xray_layer = 17
        elif any(k in low for k in ("内层4", "inner4", "gnd2", "地层2")):
            intent.xray_layer = 18
        elif any(k in low for k in ("底层", "背面", "bottom")):
            intent.xray_layer = 2
        else:
            intent.xray_layer = 1

    # 1. Audit / Offline Review (exclude "审板台" which means opening the interactive Studio UI)
    audit_low = low.replace("审板台", "")
    if any(k in audit_low for k in (
        "审板", "审查", "审核", "审一下", "审一审", "体检", "查错", "检查板", "检查一下",
        "查撞件", "碰撞", "漏同步", "对账", "同构", "6-hop", "45关", "audit", "schdiff",
    )):
        _add("AUDIT_BOARD")

    # 2. Interactive X-Ray / Virtual DMM / Multi-Physics Web Tools / Live Sync Studio
    if any(k in low for k in ("审板台", "透视台", "双向联动", "联动审板")):
        _add("OPEN_XRAY_WEB")
        intent.web_tool = "studio"
    elif any(k in low for k in ("万用表", "冷态", "通断", "二极管档", "同链路", "透视", "热仿真", "热力图", "热成像", "电磁", "fdtd", "压降", "仿真")):
        _add("OPEN_XRAY_WEB")
        if any(k in low for k in ("热仿真", "热力图", "热成像", "电磁", "fdtd", "压降", "仿真")):
            intent.web_tool = "sim"
        elif any(k in low for k in ("电流动画", "3d电流", "炸开")):
            intent.web_tool = "view3d"
        else:
            intent.web_tool = "bundle"

    # 3. Schematic view (skip standalone OPEN_SCH when SPLIT_SCH_PCB already opens schematic + PCB side-by-side)
    if "SPLIT_SCH_PCB" not in actions and any(k in low for k in ("原理图", "电路图", "schematic", "sch")):
        if not ("漏同步" in low or "对账" in low) or any(k in low for k in ("打开原理图", "看原理图", "切到原理图", "看看原理图")):
            _add("OPEN_SCH")
            m_ch = re.search(r"(ch[1-4]|power|电源|主控|p[1-5])", low)
            if m_ch:
                intent.sch_page_hint = m_ch.group(1)

    # 4. Component Focus / Locate & Zoom inside EasyEDA Pro
    explicit_ref = ""
    for m in _REF_RE.finditer(raw):
        cand = m.group(1)
        if cand.upper() in _NON_REF_TOKENS:
            continue
        if re.match(r"^[RULCQDJY][A-Z0-9_]*\d", cand, re.IGNORECASE):
            explicit_ref = cand.upper()
            break

    alias_prefixes: list[str] = []
    for kws, prefs in COMP_ALIAS_PATTERNS:
        if any(k in low for k in kws):
            alias_prefixes.extend(prefs)

    if explicit_ref or (alias_prefixes and any(k in low for k in ("看", "找", "定位", "放大", "选中", "跳到", "聚焦", "zoom", "focus", "locate"))):
        _add("FOCUS_COMP")
        intent.focus_target = explicit_ref or alias_prefixes[0]
        intent.focus_prefixes = ([explicit_ref] if explicit_ref else []) + alias_prefixes

    # 5. Layer Switching inside EasyEDA Pro (skip if XRAY_LAYER already handles greyscale single-layer focus)
    has_view_verb = any(v in low for v in ("看", "切", "只显示", "显示", "layer", "view"))
    if "XRAY_LAYER" in actions:
        pass
    elif any(k in low for k in ("只看底层", "看底层", "切到底层", "看背面层")) or ("底层" in low and has_view_verb):
        _add("LAYER_VIEW")
        intent.layer_mode = "bottom"
    elif any(k in low for k in ("只看顶层", "看顶层", "切到顶层", "看正面层")) or ("顶层" in low and has_view_verb):
        _add("LAYER_VIEW")
        intent.layer_mode = "top"
    elif any(k in low for k in ("显示所有层", "全部层", "全层显示")):
        _add("LAYER_VIEW")
        intent.layer_mode = "all"

    # 6. Copper Pour Visibility & Rebuild (explicitly separated so "隐藏铺铜" never rebuilds!)
    wants_hide_pour = any(k in low for k in ("隐藏铺铜", "隐藏覆铜", "不看铺铜", "不看覆铜", "关掉铺铜", "关闭铺铜", "关铺铜", "清铺铜", "hide pour"))
    wants_show_pour = any(k in low for k in ("显示铺铜", "显示覆铜", "恢复铺铜", "恢复覆铜", "打开铺铜", "开铺铜", "带铺铜", "show pour"))
    wants_rebuild_pour = any(k in low for k in ("重铺", "重建铺铜", "重新铺铜", "重建覆铜", "灌铜", "rebuild pour"))
    if not (wants_hide_pour or wants_show_pour) and any(k in low for k in ("铺铜", "覆铜")):
        wants_rebuild_pour = True

    if wants_hide_pour:
        _add("HIDE_POURS")
        intent.hide_pours = True
    if wants_show_pour:
        _add("SHOW_POURS")
        intent.hide_pours = False
    if wants_rebuild_pour:
        _add("REBUILD_POUR")
        intent.hide_pours = False

    # 7. Live Official EasyEDA Pro Native DRC
    if any(k in low for k in ("drc", "官方检查", "原生检查", "规则检查")):
        _add("RUN_DRC")

    # 8. Live EasyEDA Pro 3D Preview (with optional camera view preset!)
    if any(k in low for k in ("3d", "三维", "立体", "立体图")):
        _add("VIEW_3D")
        if any(k in low for k in ("背面", "底面", "翻过来", "反面", "bottom")):
            intent.camera_preset = "bottom"
        elif any(k in low for k in ("正面", "俯视", "顶面", "top")):
            intent.camera_preset = "top"
        else:
            intent.camera_preset = "iso"

    # 9. Live EasyEDA Pro 2D Realistic Preview
    if any(k in low for k in ("2d预览", "2d视图", "成品图", "渲染图", "黑金预览", "2d preview")):
        _add("VIEW_2D")

    # 10. Open PCB / Fit Outline
    if any(k in low for k in ("打开", "切到", "看看板子", "看pcb", "pcb画布", "全图", "复位视角", "open")):
        if not any(a in actions for a in (
            "VIEW_3D", "VIEW_2D", "OPEN_SCH", "FOCUS_COMP", "REBUILD_POUR",
            "HIDE_POURS", "SHOW_POURS", "RUN_DRC", "LAYER_VIEW", "OPEN_XRAY_WEB",
            "ANNOTATE_ERRORS", "CLEAR_MARKERS", "SPLIT_SCH_PCB", "MERGE_SPLIT",
            "XRAY_LAYER", "TIDY_SILKSCREEN", "PRE_TAPEOUT_GATE",
        )):
            _add("OPEN_PCB")

    # 11. Complex Open-Ended Modification -> hand off to dsh Computer Use
    if any(k in low for k in ("修改", "改一下", "挪一下", "移动", "布线", "改朝外", "旋转", "替换", "加一个", "删掉", "优化布局", "帮我改")):
        intent.needs_dsh = True
        _add("DSH_HANDOFF")

    if not actions:
        _add("OPEN_PCB")
        intent.needs_dsh = True
        _add("DSH_HANDOFF")

    # Default policy: when inspecting PCB, hide pours unless user asked to show/rebuild/tapeout
    if intent.hide_pours is None and any(a in actions for a in (
        "OPEN_PCB", "FOCUS_COMP", "LAYER_VIEW", "ANNOTATE_ERRORS", "SPLIT_SCH_PCB", "XRAY_LAYER",
    )):
        intent.hide_pours = True

    intent.actions = actions
    return intent


def _parse_json_output(raw: str) -> dict[str, Any]:
    raw = (raw or "").strip()
    if not raw:
        return {}
    for start in (raw.find("{"), raw.rfind("\n{")):
        if start >= 0:
            try:
                return json.loads(raw[start:].strip())
            except json.JSONDecodeError:
                pass
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def _is_invoke_ok(res: dict[str, Any]) -> bool:
    if not isinstance(res, dict):
        return False
    if res.get("_rc", 0) != 0:
        return False
    if res.get("ok") is False:
        return False
    val = res.get("value")
    if isinstance(val, dict) and val.get("ok") is False:
        return False
    return True


def _is_transient_ipc_error(res: dict[str, Any]) -> bool:
    blob = json.dumps(res, ensure_ascii=False).lower()
    return any(tok in blob for tok in _TRANSIENT_IPC_MARKERS)


def _focus_windows_by_title(title_substr: str) -> bool:
    """Bring the exact visible EasyEDA Pro window matching `title_substr` to foreground (Windows)."""
    if sys.platform != "win32" or not title_substr:
        return False
    try:
        user32 = ctypes.windll.user32
        hits: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        needle = title_substr.lower()

        def _cb(hwnd: int, _lparam: int) -> bool:
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n > 0:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if needle in buf.value.lower():
                        hits.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if not hits:
            return False
        hwnd = hits[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg = user32.GetForegroundWindow()
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, True)
        if tgt_tid and tgt_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, tgt_tid, True)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
        if tgt_tid and tgt_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, tgt_tid, False)
        return True
    except Exception:
        return False


class LiveLcedaController:
    """Official live visible-window EasyEDA Pro (`lceda-pro` 4.1.112+) controller with session resilience."""

    def __init__(
        self,
        lceda_bin: str | Path | None = None,
        timeout: int = 40,
        cache_file: Path | None = None,
    ):
        self.lceda_bin = str(lceda_bin) if lceda_bin else (find_lceda_binary() or "")
        self.timeout = timeout
        self.cache_file = cache_file or (Path.home() / ".jlc_xray_guard" / "live_sessions.json")

    def is_available(self) -> bool:
        return bool(self.lceda_bin and Path(self.lceda_bin).exists())

    def _load_session_cache(self) -> dict[str, dict[str, Any]]:
        try:
            if self.cache_file.is_file():
                data = json.loads(self.cache_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def _save_session_cache(self, cache: dict[str, dict[str, Any]]) -> None:
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.cache_file.parent), prefix=".sess_", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(cache, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self.cache_file)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        except Exception:
            pass

    @staticmethod
    def _norm_key(p: Path) -> str:
        return str(p.resolve()).replace("\\", "/").lower()

    def _run_cli(self, args: list[str], timeout: int | None = None) -> tuple[int, dict[str, Any]]:
        if not self.is_available():
            raise RuntimeError("未检测到官方 lceda-pro 客户端，请确认已安装嘉立创 EDA 专业版 v4.1+")
        try:
            p = subprocess.run(
                [self.lceda_bin, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout or self.timeout,
            )
            data = _parse_json_output(p.stdout or p.stderr)
            return p.returncode, data
        except subprocess.TimeoutExpired as exc:
            return 124, {"ok": False, "error": {"code": "TIMEOUT", "message": f"lceda-pro timeout ({exc.timeout}s)"}}

    def list_sessions(self) -> list[dict[str, Any]]:
        rc, data = self._run_cli(["session", "list"], timeout=15)
        if rc != 0:
            return []
        val = data.get("value")
        if isinstance(val, list):
            return val
        if isinstance(val, dict) and isinstance(val.get("sessions"), list):
            return val["sessions"]
        return []

    def find_alive_session(self, eprj3_path: Path) -> dict[str, Any] | None:
        """Find an already-open visible (`alive` & `headless=false`) session matching `eprj3_path`."""
        target_norm = self._norm_key(eprj3_path)
        target_dir_norm = self._norm_key(eprj3_path.parent)
        sessions = self.list_sessions()
        alive_by_id: dict[str, dict[str, Any]] = {}
        for sess in sessions:
            if str(sess.get("status") or "").lower() != "alive" or sess.get("headless") is True:
                continue
            sid = str(sess.get("sessionId") or sess.get("id") or "")
            if not sid:
                continue
            alive_by_id[sid] = sess
            spath = str(sess.get("path") or sess.get("projectPath") or "")
            if spath:
                sp_norm = spath.replace("\\", "/").lower()
                sp_dir = str(Path(spath).parent).replace("\\", "/").lower()
                if sp_norm == target_norm or sp_dir == target_dir_norm:
                    return sess

        # Fallback: check cache entry if still in alive_by_id
        cache = self._load_session_cache()
        entry = cache.get(target_norm)
        if isinstance(entry, dict) and entry.get("sessionId") in alive_by_id:
            return alive_by_id[entry["sessionId"]]
        return None

    def invalidate_cache(self, eprj3_path: Path) -> None:
        cache = self._load_session_cache()
        key = self._norm_key(eprj3_path)
        if key in cache:
            cache.pop(key, None)
            self._save_session_cache(cache)

    def ensure_open_session(self, eprj3_path: Path, *, bring_to_front: bool = True) -> tuple[str, bool]:
        """Reuse an already-open EasyEDA Pro session for this project, or launch a visible window."""
        sess = self.find_alive_session(eprj3_path)
        if sess is not None:
            sid = str(sess.get("sessionId") or sess.get("id") or "")
            cache = self._load_session_cache()
            cache[self._norm_key(eprj3_path)] = {
                "sessionId": sid,
                "title": sess.get("title") or eprj3_path.stem,
                "ts": time.time(),
            }
            self._save_session_cache(cache)
            if bring_to_front:
                self.focus_project_window(eprj3_path.stem)
            return sid, True

        last_err: Any = None
        sid = ""
        for attempt in range(2):
            rc, data = self._run_cli(["open", "--path", str(eprj3_path)], timeout=45)
            if rc == 0 and data.get("ok") is not False:
                val = data.get("value")
                if isinstance(val, dict):
                    sid = str(val.get("sessionId") or val.get("id") or "")
                elif isinstance(val, (str, int)):
                    sid = str(val)
                if not sid:
                    found = self.find_alive_session(eprj3_path)
                    if found:
                        sid = str(found.get("sessionId") or found.get("id") or "")
                if sid:
                    break
            last_err = (rc, data)
            time.sleep(0.8)

        if not sid:
            raise RuntimeError(f"打开嘉立创工程失败: {last_err}")

        cache = self._load_session_cache()
        cache[self._norm_key(eprj3_path)] = {
            "sessionId": sid,
            "title": eprj3_path.stem,
            "ts": time.time(),
        }
        self._save_session_cache(cache)
        if bring_to_front:
            self.focus_project_window(eprj3_path.stem)
        time.sleep(0.5)
        return sid, False

    def activate(self) -> None:
        try:
            self._run_cli(["activate"], timeout=10)
        except Exception:
            pass

    def focus_project_window(self, title_hint: str = "") -> bool:
        """Focus the specific EasyEDA Pro window by title (fallback to `lceda-pro activate`)."""
        if title_hint and _focus_windows_by_title(title_hint):
            return True
        self.activate()
        return True

    def invoke_js(
        self,
        session_id: str,
        js_body: str,
        args_obj: dict[str, Any] | None = None,
        timeout: int = 45,
    ) -> dict[str, Any]:
        with tempfile.TemporaryDirectory(prefix="jlc_live_") as td:
            js_path = Path(td) / "live_cmd.js"
            cmd = [
                "invoke",
                "--session", str(session_id),
                "--code-file", str(js_path),
                "--timeout", str(timeout * 1000),
            ]
            body_to_write = js_body
            if args_obj is not None:
                args_json = json.dumps(args_obj, ensure_ascii=False, separators=(",", ":"))
                if len(args_json) > 4000:
                    # Bypass Windows CreateProcess 32KB cmdline limit by embedding JSON inside temp .js
                    marker = "const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};"
                    if marker in body_to_write:
                        body_to_write = body_to_write.replace(marker, f"const args = {args_json};", 1)
                    else:
                        body_to_write = f"const args = {args_json};\n" + body_to_write
                else:
                    cmd.extend(["--args", args_json])
            js_path.write_text(body_to_write, encoding="utf-8")
            rc, data = self._run_cli(cmd, timeout=timeout + 10)
            data["_rc"] = rc
            return data

    def invoke_project_js(
        self,
        eprj3_path: Path,
        js_body: str,
        args_obj: dict[str, Any] | None = None,
        *,
        session_id: str = "",
        timeout: int = 45,
        bring_to_front: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """Invoke JS against `eprj3_path` with automatic stale-session recovery and 1x transient retry."""
        sid = session_id
        if not sid:
            sid, _ = self.ensure_open_session(eprj3_path, bring_to_front=bring_to_front)
        res = self.invoke_js(sid, js_body, args_obj=args_obj, timeout=timeout)
        if _is_invoke_ok(res):
            return sid, res
        if _is_transient_ipc_error(res):
            self.invalidate_cache(eprj3_path)
            time.sleep(0.35)
            sid, _ = self.ensure_open_session(eprj3_path, bring_to_front=bring_to_front)
            res = self.invoke_js(sid, js_body, args_obj=args_obj, timeout=timeout)
            res["_retried"] = True
        return sid, res


# Reusable JS preamble:
# 1. Async project-tree ready polling (cold `open` populates project tree asynchronously!)
# 2. Safe idempotent copper-pour hide helper (official command group, zero disk save, 100% reversible!)
_JS_ENSURE_PCB = r"""
async function ensurePcbTab() {
  let pcbs = [];
  for (let attempt = 0; attempt < 24; attempt++) {
    if (eda.dmt_Project && eda.dmt_Project.waitForReady) {
      try { await eda.dmt_Project.waitForReady(); } catch (_) {}
    }
    try {
      const list = await eda.dmt_Pcb.getAllPcbsInfo();
      if (list && list.length) { pcbs = list; break; }
    } catch (_) {}
    await new Promise(r => setTimeout(r, 350));
  }
  if (!pcbs.length) throw new Error('等待工程树就绪超时：未找到 PCB 文档');
  const tabId = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  if (!tabId) throw new Error('打开 PCB 文档失败');
  if (eda.dmt_EditorControl.waitForDocumentReady) {
    try { await eda.dmt_EditorControl.waitForDocumentReady(tabId); } catch (_) {}
  }
  return { tabId, pcbName: pcbs[0].name || 'PCB1' };
}

async function hideCopperPoursNonDestructive() {
  const outlines = await eda.pcb_PrimitivePour.getAll();
  const poured = await eda.pcb_PrimitivePoured.getAll();
  if (!poured || !poured.length) {
    return { poursHidden: true, alreadyHidden: true, clearedCount: 0, pourOutlines: outlines ? outlines.length : 0 };
  }
  const ids = poured.map(p => p.getState_PrimitiveId()).filter(Boolean);
  let gid = '';
  try {
    const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_hide_pours');
    gid = grp && grp.groupId ? grp.groupId : '';
    const delOk = await eda.pcb_PrimitivePoured.delete(ids);
    if (gid) await eda.pcb_Document.commitCommandGroup(gid);
    return { poursHidden: Boolean(delOk), alreadyHidden: false, clearedCount: ids.length, pourOutlines: outlines ? outlines.length : 0 };
  } catch (e) {
    if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
    return { poursHidden: false, error: String(e && e.message ? e.message : e), pourOutlines: outlines ? outlines.length : 0 };
  }
}

async function showCopperPoursRestore() {
  const outlines = await eda.pcb_PrimitivePour.getAll();
  const outlineCount = outlines ? outlines.length : 0;
  const before = await eda.pcb_PrimitivePoured.getAll();
  if (outlineCount === 0) {
    return { poursVisible: true, method: 'none', pouredCount: 0, pourOutlines: 0 };
  }
  if (before && before.length >= outlineCount) {
    return { poursVisible: true, method: 'already_visible', pouredCount: before.length, pourOutlines: outlineCount };
  }
  // Fast lossless path (~150ms): undo the hide command group if nothing else was edited in between
  try {
    await eda.pcb_Document.undoLastCommandGroup();
  } catch (_) {}
  const afterUndo = await eda.pcb_PrimitivePoured.getAll();
  if (afterUndo && afterUndo.length >= outlineCount) {
    return { poursVisible: true, method: 'instant_undo', pouredCount: afterUndo.length, pourOutlines: outlineCount };
  }
  // Authoritative fallback: rebuild copper regions from intact pour outlines
  const rebuilt = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
  return {
    poursVisible: true,
    method: 'rebuild',
    pouredCount: Array.isArray(rebuilt) ? rebuilt.length : 0,
    pourOutlines: outlineCount,
  };
}
"""

JS_OPEN_PCB = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
let pourState = null;
if (args.hide_pours !== false) {
  pourState = await hideCopperPoursNonDestructive();
}
try { await eda.pcb_Document.zoomToBoardOutline(); } catch (_) {}
return { ok: true, action: 'OPEN_PCB', tabId, pcbName, pourState };
"""

JS_HIDE_POURS = _JS_ENSURE_PCB + r"""
const { tabId, pcbName } = await ensurePcbTab();
const pourState = await hideCopperPoursNonDestructive();
return { ok: Boolean(pourState && pourState.poursHidden), action: 'HIDE_POURS', tabId, pcbName, pourState };
"""

JS_SHOW_POURS = _JS_ENSURE_PCB + r"""
const { tabId, pcbName } = await ensurePcbTab();
const pourState = await showCopperPoursRestore();
return { ok: Boolean(pourState && pourState.poursVisible), action: 'SHOW_POURS', tabId, pcbName, pourState };
"""

JS_VIEW_3D = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const tab3d = await eda.dmt_EditorControl.openPcb3DPreview(tabId);
if (!tab3d) throw new Error('打开 3D 预览页失败');
if (eda.dmt_EditorControl.waitForDocumentReady) {
  try { await eda.dmt_EditorControl.waitForDocumentReady(tab3d); } catch (_) {}
}
let cameraApplied = 'default';
if (args.camera_preset && eda.pcb_3DPreview && eda.pcb_3DPreview.getCamera && eda.pcb_3DPreview.setCamera) {
  try {
    let pose = null;
    for (let i = 0; i < 12; i++) {
      const raw = await eda.pcb_3DPreview.getCamera();
      const cand = (raw && raw.message) ? raw.message : raw;
      if (cand && cand.target && cand.position) { pose = cand; break; }
      await new Promise(r => setTimeout(r, 250));
    }
    if (pose) {
      const tx = Number(pose.target.x || 0), ty = Number(pose.target.y || 0), tz = Number(pose.target.z || 0);
      const dx = Number(pose.position.x || 0) - tx;
      const dy = Number(pose.position.y || 0) - ty;
      const dz = Number(pose.position.z || 0) - tz;
      const dist = Math.max(2000, Math.hypot(dx, dy, dz));
      let nextPose = null;
      if (args.camera_preset === 'top') {
        nextPose = { position: { x: tx, y: ty - 1, z: tz + dist }, target: { x: tx, y: ty, z: tz }, up: { x: 0, y: 1, z: 0 } };
      } else if (args.camera_preset === 'bottom') {
        nextPose = { position: { x: tx, y: ty - 1, z: tz - dist }, target: { x: tx, y: ty, z: tz }, up: { x: 0, y: 1, z: 0 } };
      } else if (args.camera_preset === 'iso') {
        nextPose = { position: { x: tx + dist * 0.34, y: ty - dist * 0.60, z: tz + dist * 0.72 }, target: { x: tx, y: ty, z: tz }, up: { x: 0, y: 0.707, z: 0.707 } };
      }
      if (nextPose) {
        await eda.pcb_3DPreview.setCamera(nextPose);
        cameraApplied = args.camera_preset;
      }
    }
  } catch (e) {
    cameraApplied = 'fallback:' + String(e && e.message ? e.message : e);
  }
}
return { ok: true, action: 'VIEW_3D', tab3d, pcbName, cameraApplied };
"""

JS_VIEW_2D = _JS_ENSURE_PCB + r"""
const { tabId, pcbName } = await ensurePcbTab();
const tab2d = await eda.dmt_EditorControl.openPcb2DPreview(tabId);
if (!tab2d) throw new Error('打开 2D 预览页失败');
if (eda.dmt_EditorControl.waitForDocumentReady) {
  try { await eda.dmt_EditorControl.waitForDocumentReady(tab2d); } catch (_) {}
}
return { ok: true, action: 'VIEW_2D', tab2d, pcbName };
"""

JS_OPEN_SCH = r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
let pages = [];
for (let attempt = 0; attempt < 24; attempt++) {
  if (eda.dmt_Project && eda.dmt_Project.waitForReady) {
    try { await eda.dmt_Project.waitForReady(); } catch (_) {}
  }
  try {
    const list = await eda.dmt_Schematic.getAllSchematicPagesInfo();
    if (list && list.length) { pages = list; break; }
  } catch (_) {}
  await new Promise(r => setTimeout(r, 350));
}
if (!pages.length) throw new Error('等待工程树就绪超时：未找到原理图页');
const hint = String(args.sch_page_hint || '').toLowerCase();
let target = pages[0];
if (hint) {
  const hit = pages.find(p => String(p.name || '').toLowerCase().includes(hint));
  if (hit) target = hit;
}
const tabId = await eda.dmt_EditorControl.openDocument(target.uuid);
if (!tabId) throw new Error('打开原理图页失败');
if (eda.dmt_EditorControl.waitForDocumentReady) {
  try { await eda.dmt_EditorControl.waitForDocumentReady(tabId); } catch (_) {}
}
try { await eda.dmt_EditorControl.zoomToAllPrimitives(tabId); } catch (_) {}
return { ok: true, action: 'OPEN_SCH', tabId, pageName: target.name, totalPages: pages.length };
"""

JS_FOCUS_COMP = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId } = await ensurePcbTab();
let pourState = null;
if (args.hide_pours !== false) {
  pourState = await hideCopperPoursNonDestructive();
}
const comps = await eda.pcb_PrimitiveComponent.getAll();
const prefixes = (args.prefixes || []).map(s => String(s).toUpperCase()).filter(Boolean);
const exactList = (args.refs || []).map(s => String(s).toUpperCase()).filter(Boolean);
const targetUpper = String(args.target || '').toUpperCase();

function getRef(c) {
  try { return String(c.getState_Designator ? c.getState_Designator() : (c.designator || '')).toUpperCase(); }
  catch (_) { return ''; }
}
function getPid(c) {
  try { return String(c.getState_PrimitiveId ? c.getState_PrimitiveId() : (c.primitiveId || '')); }
  catch (_) { return ''; }
}

let matches = [];
if (exactList.length) {
  const setExact = new Set(exactList);
  matches = comps.filter(c => setExact.has(getRef(c)));
}
if (!matches.length && targetUpper) {
  matches = comps.filter(c => getRef(c) === targetUpper);
}
if (!matches.length && prefixes.length) {
  for (const pf of prefixes) {
    matches = comps.filter(c => getRef(c).startsWith(pf) || getRef(c).includes(pf));
    if (matches.length) break;
  }
}
if (!matches.length) {
  return { ok: false, action: 'FOCUS_COMP', error: '未在 PCB 中匹配到器件: ' + (targetUpper || exactList.join(',') || prefixes.join(',')), totalComps: comps.length, pourState };
}
const picked = matches.slice(0, 8);
const ids = picked.map(getPid).filter(Boolean);
await eda.pcb_SelectControl.clearSelected();
const selOk = await eda.pcb_SelectControl.doSelectPrimitives(ids);
const bounds = await eda.dmt_EditorControl.zoomToSelectedPrimitives(tabId);
return { ok: Boolean(selOk), action: 'FOCUS_COMP', matchedRefs: picked.map(getRef), selectedCount: ids.length, bounds: bounds || null, pourState };
"""

JS_LAYER_VIEW = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId } = await ensurePcbTab();
let pourState = null;
if (args.hide_pours !== false) {
  pourState = await hideCopperPoursNonDestructive();
}
const mode = String(args.layer_mode || 'all');
if (mode === 'top') {
  await eda.pcb_Layer.selectLayer(1);
  try { await eda.pcb_Layer.setLayerVisible(1); await eda.pcb_Layer.setLayerInvisible(2); } catch (_) {}
} else if (mode === 'bottom') {
  await eda.pcb_Layer.selectLayer(2);
  try { await eda.pcb_Layer.setLayerVisible(2); await eda.pcb_Layer.setLayerInvisible(1); } catch (_) {}
} else {
  try { await eda.pcb_Layer.setLayerVisible(1); await eda.pcb_Layer.setLayerVisible(2); await eda.pcb_Layer.selectLayer(1); } catch (_) {}
}
return { ok: true, action: 'LAYER_VIEW', mode, tabId, pourState };
"""

JS_REBUILD_POUR = _JS_ENSURE_PCB + r"""
const { tabId } = await ensurePcbTab();
const poured = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
return { ok: true, action: 'REBUILD_POUR', tabId, pouredCount: Array.isArray(poured) ? poured.length : 0 };
"""

JS_RUN_DRC = _JS_ENSURE_PCB + r"""
const { tabId } = await ensurePcbTab();
const details = await eda.pcb_Drc.check(true, true, true);
const count = Array.isArray(details) ? details.length : (details ? 0 : 1);
return { ok: count === 0, action: 'RUN_DRC', tabId, violationCategories: count };
"""

JS_GET_SELECTION = _JS_ENSURE_PCB + r"""
const { tabId, pcbName } = await ensurePcbTab();
const sel = await eda.pcb_SelectControl.getAllSelectedPrimitives();
const refs = [];
const nets = [];
const items = [];
for (const p of (sel || [])) {
  let ptype = '';
  let ref = '';
  let net = '';
  let pid = '';
  try { ptype = String(p.getState_PrimitiveType ? p.getState_PrimitiveType() : ''); } catch (_) {}
  try { pid = String(p.getState_PrimitiveId ? p.getState_PrimitiveId() : ''); } catch (_) {}
  try { ref = String(p.getState_Designator ? p.getState_Designator() : ''); } catch (_) {}
  try { net = String(p.getState_Net ? p.getState_Net() : ''); } catch (_) {}
  if (ref && !refs.includes(ref)) refs.push(ref);
  if (net && !nets.includes(net)) nets.push(net);
  items.push({ id: pid, type: ptype, ref, net });
}
const outlines = await eda.pcb_PrimitivePour.getAll();
const poured = await eda.pcb_PrimitivePoured.getAll();
return {
  ok: true,
  action: 'GET_SELECTION',
  tabId,
  pcbName,
  selectedRefs: refs,
  selectedNets: nets,
  selectedCount: items.length,
  items: items.slice(0, 12),
  poursHidden: (outlines && outlines.length > 0) && (!poured || poured.length === 0),
  pourOutlines: outlines ? outlines.length : 0,
  pouredCount: poured ? poured.length : 0,
};
"""

JS_MOVE_COMP = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const refTarget = String(args.ref || '').toUpperCase();
if (!refTarget) return { ok: false, error: '缺少器件位号 ref' };

const comps = await eda.pcb_PrimitiveComponent.getAll();
const comp = comps.find(c => {
  try { return String(c.getState_Designator()).toUpperCase() === refTarget; }
  catch (_) { return false; }
});
if (!comp) return { ok: false, error: '未找到器件: ' + refTarget };

const pid = comp.getState_PrimitiveId();
const oldX = Number(comp.getState_X());
const oldY = Number(comp.getState_Y());
const oldRot = Number(comp.getState_Rotation());
const MIL_PER_MM = 1.0 / 0.0254;

const newX = (args.x_mm !== null && args.x_mm !== undefined)
  ? Math.round(Number(args.x_mm) * MIL_PER_MM * 100) / 100
  : Math.round((oldX + Number(args.dx_mm || 0) * MIL_PER_MM) * 100) / 100;
const newY = (args.y_mm !== null && args.y_mm !== undefined)
  ? Math.round(Number(args.y_mm) * MIL_PER_MM * 100) / 100
  : Math.round((oldY + Number(args.dy_mm || 0) * MIL_PER_MM) * 100) / 100;
const newRot = (args.rotation !== null && args.rotation !== undefined)
  ? Number(args.rotation)
  : (oldRot + Number(args.drot || 0)) % 360;

let gid = '';
try {
  const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_move_' + refTarget);
  gid = grp && grp.groupId ? grp.groupId : '';
  await eda.pcb_PrimitiveComponent.modify(pid, { x: newX, y: newY, rotation: newRot });
  if (gid) await eda.pcb_Document.commitCommandGroup(gid);
} catch (e) {
  if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
  throw e;
}

let pouredCount = null;
if (args.rebuild_pours) {
  const rebuilt = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
  pouredCount = Array.isArray(rebuilt) ? rebuilt.length : 0;
}

await eda.pcb_SelectControl.clearSelected();
await eda.pcb_SelectControl.doSelectPrimitives([pid]);
await eda.dmt_EditorControl.zoomToSelectedPrimitives(tabId);

let saved = false;
if (args.save !== false) {
  saved = Boolean(await eda.pcb_Document.save());
}
const refreshed = await eda.pcb_PrimitiveComponent.get(pid);
const finalX = refreshed ? Number(refreshed.getState_X()) : newX;
const finalY = refreshed ? Number(refreshed.getState_Y()) : newY;
const finalRot = refreshed ? Number(refreshed.getState_Rotation()) : newRot;
return {
  ok: true,
  action: 'MOVE_COMP',
  tabId,
  pcbName,
  ref: refTarget,
  before: { x_mm: +(oldX * 0.0254).toFixed(3), y_mm: +(oldY * 0.0254).toFixed(3), rotation: oldRot },
  after: { x_mm: +(finalX * 0.0254).toFixed(3), y_mm: +(finalY * 0.0254).toFixed(3), rotation: finalRot },
  saved,
  pouredCount,
};
"""

JS_SAVE_PCB = _JS_ENSURE_PCB + r"""
const { tabId, pcbName } = await ensurePcbTab();
const saved = Boolean(await eda.pcb_Document.save());
return { ok: saved, action: 'SAVE_PCB', tabId, pcbName, saved };
"""

JS_ANNOTATE_MARKERS = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
let pourState = null;
if (args.hide_pours !== false) {
  pourState = await hideCopperPoursNonDestructive();
}
try { await eda.dmt_EditorControl.removeIndicatorMarkers(tabId); } catch (_) {}

const pts = Array.isArray(args.points_mm) ? args.points_mm : [];
const MIL_PER_MM = 1.0 / 0.0254;
const shapes = [];
for (const pt of pts.slice(0, 40)) {
  const x = Math.round(Number(pt.x_mm || 0) * MIL_PER_MM * 10) / 10;
  const y = Math.round(Number(pt.y_mm || 0) * MIL_PER_MM * 10) / 10;
  const r = Math.round(Number(pt.r_mm || 1.5) * MIL_PER_MM * 10) / 10;
  shapes.push({ type: 'circle', x, y, r });
  shapes.push({ type: 'circle', x, y, r: Math.round(r * 0.45 * 10) / 10 });
  shapes.push({ type: 'line', startX: x - r * 1.35, startY: y, endX: x + r * 1.35, endY: y });
  shapes.push({ type: 'line', startX: x, startY: y - r * 1.35, endX: x, endY: y + r * 1.35 });
}
let marked = true;
if (shapes.length) {
  const color = args.color || { r: 255, g: 24, b: 140, alpha: 1.0 };
  marked = Boolean(await eda.dmt_EditorControl.generateIndicatorMarkers(
    shapes,
    color,
    Number(args.line_width || 5),
    Boolean(args.zoom),
    tabId,
  ));
}
return {
  ok: marked,
  action: 'ANNOTATE_ERRORS',
  tabId,
  pcbName,
  defectCount: pts.length,
  shapeCount: shapes.length,
  pourState,
};
"""

JS_CLEAR_MARKERS = _JS_ENSURE_PCB + r"""
const { tabId, pcbName } = await ensurePcbTab();
const removed = Boolean(await eda.dmt_EditorControl.removeIndicatorMarkers(tabId));
return { ok: removed, action: 'CLEAR_MARKERS', tabId, pcbName };
"""

JS_SPLIT_SCH_PCB = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
// 1. Normalize layout so both documents start in the same split container
try { await eda.dmt_EditorControl.mergeAllDocumentFromSplitScreen(); } catch (_) {}

// 2. Open target schematic page (left pane)
let pages = [];
for (let attempt = 0; attempt < 16; attempt++) {
  try {
    const list = await eda.dmt_Schematic.getAllSchematicPagesInfo();
    if (list && list.length) { pages = list; break; }
  } catch (_) {}
  await new Promise(r => setTimeout(r, 250));
}
if (!pages.length) throw new Error('工程中未找到原理图页，无法执行分屏对照');
const hint = String(args.sch_page_hint || '').toLowerCase();
let targetPage = pages[0];
if (hint) {
  const hit = pages.find(p => String(p.name || '').toLowerCase().includes(hint));
  if (hit) targetPage = hit;
}
const tabSch = await eda.dmt_EditorControl.openDocument(targetPage.uuid);
if (eda.dmt_EditorControl.waitForDocumentReady) {
  try { await eda.dmt_EditorControl.waitForDocumentReady(tabSch); } catch (_) {}
}
try { await eda.dmt_EditorControl.zoomToAllPrimitives(tabSch); } catch (_) {}

// 3. Open PCB tab and split vertically (side-by-side left=SCH, right=PCB!)
const { tabId: tabPcb, pcbName } = await ensurePcbTab();
const splitRes = await eda.dmt_EditorControl.createSplitScreen('vertical', tabPcb);
let pourState = null;
if (args.hide_pours !== false) {
  pourState = await hideCopperPoursNonDestructive();
}

// 4. Optional cross-probe highlight of component(s) or net(s) across both panes!
const refs = (args.refs || []).map(s => String(s).toUpperCase()).filter(Boolean);
const nets = (args.nets || []).map(s => String(s)).filter(Boolean);
let crossProbed = false;
if (refs.length || nets.length) {
  try {
    crossProbed = Boolean(await eda.pcb_SelectControl.doCrossProbeSelect(
      refs.length ? refs : undefined,
      undefined,
      nets.length ? nets : undefined,
      true,
      true,
    ));
    await eda.dmt_EditorControl.zoomToSelectedPrimitives(tabPcb);
  } catch (_) {}
}
return {
  ok: Boolean(splitRes),
  action: 'SPLIT_SCH_PCB',
  pageName: targetPage.name,
  pcbName,
  tabSch,
  tabPcb,
  split: splitRes || null,
  crossProbed,
  pourState,
};
"""

JS_MERGE_SPLIT = r"""
const merged = Boolean(await eda.dmt_EditorControl.mergeAllDocumentFromSplitScreen());
return { ok: true, action: 'MERGE_SPLIT', merged };
"""

JS_XRAY_LAYER = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const layerId = Number(args.layer_id || 0);
let pourState = null;
if (layerId === 0) {
  // Restore normal brightness & full opacity on all layers
  try { await eda.pcb_Layer.setInactiveLayerDisplayMode(0); } catch (_) {}
  try { await eda.pcb_Layer.setInactiveLayerTransparency(0); } catch (_) {}
  try { await eda.pcb_Layer.setLayerVisible(1); await eda.pcb_Layer.setLayerVisible(2); } catch (_) {}
  return { ok: true, action: 'XRAY_LAYER', mode: 'off', tabId, pcbName };
}
if (args.hide_pours !== false) {
  pourState = await hideCopperPoursNonDestructive();
}
try { await eda.pcb_Layer.setLayerVisible(layerId); } catch (_) {}
await eda.pcb_Layer.selectLayer(layerId);
const modeOk = await eda.pcb_Layer.setInactiveLayerDisplayMode(1); // TURN_GRAY
const transOk = await eda.pcb_Layer.setInactiveLayerTransparency(Number(args.transparency || 75));
return {
  ok: Boolean(modeOk || transOk),
  action: 'XRAY_LAYER',
  mode: 'focus',
  layerId,
  transparency: Number(args.transparency || 75),
  tabId,
  pcbName,
  pourState,
};
"""

JS_TIDY_SILKSCREEN = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const attrs = await eda.pcb_PrimitiveAttribute.getAll();
const comps = await eda.pcb_PrimitiveComponent.getAll();
const pads = await eda.pcb_PrimitivePad.getAll();
const vias = await eda.pcb_PrimitiveVia.getAll();

const compById = new Map();
for (const c of (comps || [])) {
  try {
    compById.set(c.getState_PrimitiveId(), {
      id: c.getState_PrimitiveId(),
      x: Number(c.getState_X()),
      y: Number(c.getState_Y()),
      layer: Number(c.getState_Layer()),
      ref: String(c.getState_Designator ? c.getState_Designator() : ''),
    });
  } catch (_) {}
}

// Build pad/via obstacle boxes per side (Top=1/12 for Top Silk L3; Bottom=2/12 for Bottom Silk L4) in mil
const obsTop = [];
const obsBot = [];
for (const p of (pads || [])) {
  try {
    const px = Number(p.getState_X());
    const py = Number(p.getState_Y());
    const pl = Number(p.getState_Layer());
    const sz = p.getState_Pad ? p.getState_Pad() : null;
    let hw = 25, hh = 25;
    if (Array.isArray(sz) && sz.length >= 3) {
      hw = Math.max(15, Number(sz[1] || 40) * 0.5 + 8);
      hh = Math.max(15, Number(sz[2] || 40) * 0.5 + 8);
    }
    const box = [px - hw, py - hh, px + hw, py + hh];
    if (pl === 1 || pl === 12) obsTop.push(box);
    if (pl === 2 || pl === 12) obsBot.push(box);
  } catch (_) {}
}
for (const v of (vias || [])) {
  try {
    const vx = Number(v.getState_X());
    const vy = Number(v.getState_Y());
    const vr = Math.max(12, Number(v.getState_Diameter ? v.getState_Diameter() : 20) * 0.5 + 6);
    const box = [vx - vr, vy - vr, vx + vr, vy + vr];
    obsTop.push(box);
    obsBot.push(box);
  } catch (_) {}
}

function overlapsAny(box, list) {
  const [x0, y0, x1, y1] = box;
  for (let i = 0; i < list.length; i++) {
    const b = list[i];
    if (x0 < b[2] && x1 > b[0] && y0 < b[3] && y1 > b[1]) return true;
  }
  return false;
}

function textBox(cx, cy, textLen, fontMil, rotDeg) {
  const w = Math.max(24, textLen * fontMil * 0.62);
  const h = Math.max(18, fontMil * 1.15);
  const vertical = Math.abs((rotDeg % 180) - 90) < 25;
  const hw = (vertical ? h : w) * 0.5 + 4;
  const hh = (vertical ? w : h) * 0.5 + 4;
  return [cx - hw, cy - hh, cx + hw, cy + hh];
}

function normReadableAngle(rot) {
  let a = ((Math.round(Number(rot || 0) / 90) * 90) % 360 + 360) % 360;
  if (a === 180) a = 0;
  if (a === 270) a = 90;
  return a;
}

const placedTop = [];
const placedBot = [];
const updates = [];
let scanned = 0;
let hiddenDesignators = 0;
let alreadyClean = 0;

for (const a of (attrs || [])) {
  let key = '', vis = false, locked = false, layer = 0, pid = '', parentId = '', val = '';
  let ax = 0, ay = 0, rot = 0, fontSize = 35;
  try {
    key = String(a.getState_Key ? a.getState_Key() : '');
    vis = Boolean(a.getState_ValueVisible ? a.getState_ValueVisible() : false);
    locked = Boolean(a.getState_PrimitiveLock ? a.getState_PrimitiveLock() : false);
    layer = Number(a.getState_Layer ? a.getState_Layer() : 0);
    pid = String(a.getState_PrimitiveId ? a.getState_PrimitiveId() : '');
    parentId = String(a.getState_ParentPrimitiveId ? a.getState_ParentPrimitiveId() : '');
    val = String(a.getState_Value ? a.getState_Value() : '');
    ax = Number(a.getState_X());
    ay = Number(a.getState_Y());
    rot = Number(a.getState_Rotation ? a.getState_Rotation() : 0);
    fontSize = Number(a.getState_FontSize ? a.getState_FontSize() : 35);
  } catch (_) { continue; }
  if (key !== 'Designator') continue;
  if (!vis) { hiddenDesignators++; continue; }
  if (locked || (layer !== 3 && layer !== 4)) continue;
  scanned++;
  const obs = layer === 3 ? obsTop : obsBot;
  const placed = layer === 3 ? placedTop : placedBot;
  const cleanRot = normReadableAngle(rot);
  const curBox = textBox(ax, ay, val.length || 3, fontSize, cleanRot);

  if (!overlapsAny(curBox, obs) && !overlapsAny(curBox, placed)) {
    placed.push(curBox);
    if (Math.abs(cleanRot - rot) > 1) {
      updates.push({ pid, x: ax, y: ay, rotation: cleanRot });
    } else {
      alreadyClean++;
    }
    continue;
  }

  // Search 20 candidate positions around parent component anchor (N/S/E/W + diagonals at 3 radii)
  const par = compById.get(parentId) || { x: ax, y: ay };
  const radii = [55, 85, 120, 160];
  const dirs = [[0, 1], [0, -1], [1, 0], [-1, 0], [0.7, 0.7], [-0.7, 0.7], [0.7, -0.7], [-0.7, -0.7]];
  let chosen = null;
  for (const r of radii) {
    for (const [dx, dy] of dirs) {
      const cx = Math.round((par.x + dx * r) * 10) / 10;
      const cy = Math.round((par.y + dy * r) * 10) / 10;
      const candRot = Math.abs(dx) > Math.abs(dy) ? 90 : 0;
      const tb = textBox(cx, cy, val.length || 3, fontSize, candRot);
      if (!overlapsAny(tb, obs) && !overlapsAny(tb, placed)) {
        chosen = { pid, x: cx, y: cy, rotation: candRot, tb };
        break;
      }
    }
    if (chosen) break;
  }
  if (chosen) {
    placed.push(chosen.tb);
    updates.push({ pid: chosen.pid, x: chosen.x, y: chosen.y, rotation: chosen.rotation });
  } else {
    placed.push(curBox);
    if (Math.abs(cleanRot - rot) > 1) {
      updates.push({ pid, x: ax, y: ay, rotation: cleanRot });
    }
  }
}

let applied = 0;
if (updates.length && !args.dry_run) {
  let gid = '';
  try {
    const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_tidy_silk');
    gid = grp && grp.groupId ? grp.groupId : '';
    for (const u of updates) {
      try {
        await eda.pcb_PrimitiveAttribute.modify(u.pid, { x: u.x, y: u.y, rotation: u.rotation });
        applied++;
      } catch (_) {}
    }
    if (gid) await eda.pcb_Document.commitCommandGroup(gid);
  } catch (e) {
    if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
    throw e;
  }
}
if (args.save && applied > 0) {
  try { await eda.pcb_Document.save(); } catch (_) {}
}
return {
  ok: true,
  action: 'TIDY_SILKSCREEN',
  tabId,
  pcbName,
  scannedVisibleDesignators: scanned,
  hiddenDesignators,
  alreadyClean,
  plannedMoves: updates.length,
  appliedMoves: applied,
  undoableWithCtrlZ: applied > 0,
};
"""

JS_APPLY_SILK_V2 = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const moves = Array.isArray(args.moves) ? args.moves : [];
if (!moves.length) {
  return { ok: true, action: 'TIDY_SILKSCREEN_V2', tabId, pcbName, appliedMoves: 0, undoableWithCtrlZ: false };
}
const attrs = await eda.pcb_PrimitiveAttribute.getAll();
const byRef = new Map();
for (const a of (attrs || [])) {
  try {
    if (String(a.getState_Key ? a.getState_Key() : '') !== 'Designator') continue;
    if (Boolean(a.getState_PrimitiveLock ? a.getState_PrimitiveLock() : false)) continue;
    const val = String(a.getState_Value ? a.getState_Value() : '').trim().toUpperCase();
    const pid = String(a.getState_PrimitiveId ? a.getState_PrimitiveId() : '');
    if (val && pid && !byRef.has(val)) byRef.set(val, pid);
  } catch (_) {}
}
let applied = 0;
let hiddenApplied = 0;
let skipped = 0;
if (!args.dry_run) {
  let gid = '';
  try {
    const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_tidy_silk_v2');
    gid = grp && grp.groupId ? grp.groupId : '';
    for (const m of moves) {
      const pid = byRef.get(String(m.ref || '').trim().toUpperCase());
      if (!pid) { skipped++; continue; }
      try {
        if (m.visible === false) {
          await eda.pcb_PrimitiveAttribute.modify(pid, { valueVisible: false });
          hiddenApplied++;
        } else {
          const patch = {
            x: Number(m.x_mil),
            y: Number(m.y_mil),
            rotation: Number(m.rotation || 0),
            valueVisible: true,
            fontFamily: 'default',
            fontSize: Number(m.font_mil || 32),
            lineWidth: Number(m.line_w_mil || 6),
            alignMode: Number(m.align_mode !== undefined ? m.align_mode : 4),
          };
          await eda.pcb_PrimitiveAttribute.modify(pid, patch);
          applied++;
        }
      } catch (_) { skipped++; }
    }
    if (gid) await eda.pcb_Document.commitCommandGroup(gid);
  } catch (e) {
    if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
    throw e;
  }
}
if (args.save && (applied + hiddenApplied) > 0) {
  try { await eda.pcb_Document.save(); } catch (_) {}
}
return {
  ok: true,
  action: 'TIDY_SILKSCREEN_V2',
  mode: String(args.mode || 'all'),
  tabId,
  pcbName,
  appliedMoves: applied,
  hiddenApplied,
  skipped,
  undoableWithCtrlZ: (applied + hiddenApplied) > 0,
};
"""

JS_CREATE_PIN_LABELS = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const labels = Array.isArray(args.labels) ? args.labels : [];
let created = 0;
let failed = 0;
if (labels.length && !args.dry_run) {
  let gid = '';
  try {
    const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_pin_labels');
    gid = grp && grp.groupId ? grp.groupId : '';
    for (const lb of labels) {
      try {
        const res = await eda.pcb_PrimitiveString.create(
          Number(lb.layer || 3),
          Number(lb.x_mil),
          Number(lb.y_mil),
          String(lb.text || ''),
          'default',
          Number(lb.font_mil || 28),
          Number(lb.line_w_mil || 5.5),
          Number(lb.align_mode !== undefined ? lb.align_mode : 4),
          Number(lb.rotation || 0),
        );
        if (res) created++; else failed++;
      } catch (_) { failed++; }
    }
    if (gid) await eda.pcb_Document.commitCommandGroup(gid);
  } catch (e) {
    if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
    throw e;
  }
}
if (args.save && created > 0) {
  try { await eda.pcb_Document.save(); } catch (_) {}
}
return {
  ok: true,
  action: 'LABEL_CONNECTOR_PINS',
  tabId,
  pcbName,
  plannedLabels: labels.length,
  createdLabels: created,
  failed,
  undoableWithCtrlZ: created > 0,
};
"""

JS_CREATE_STITCH_VIAS = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const vias = Array.isArray(args.vias) ? args.vias : [];
let created = 0;
let failed = 0;
if (vias.length && !args.dry_run) {
  let gid = '';
  try {
    const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_stitch_vias');
    gid = grp && grp.groupId ? grp.groupId : '';
    for (const v of vias) {
      try {
        const res = await eda.pcb_PrimitiveVia.create(
          String(v.net || 'GND'),
          Number(v.x_mil),
          Number(v.y_mil),
          Number(v.hole_mil || 11.81),
          Number(v.dia_mil || 19.69),
        );
        if (res) created++; else failed++;
      } catch (_) { failed++; }
    }
    if (gid) await eda.pcb_Document.commitCommandGroup(gid);
  } catch (e) {
    if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
    throw e;
  }
}
if (args.save && created > 0) {
  try { await eda.pcb_Document.save(); } catch (_) {}
}
return {
  ok: true,
  action: 'STITCH_GND_VIAS',
  tabId,
  pcbName,
  plannedVias: vias.length,
  createdVias: created,
  failed,
  undoableWithCtrlZ: created > 0,
};
"""

JS_STAMP_ANIME_ART = _JS_ENSURE_PCB + r"""
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) ? __CLI__.args : {};
const { tabId, pcbName } = await ensurePcbTab();
const origin = Array.isArray(args.origin_mil) ? args.origin_mil : [1000, 1000];
const sz = Array.isArray(args.size_mil) ? args.size_mil : [400, 400];
const silkLayer = Number((args.layers && args.layers.silk) || 4);
const maskLayer = Number((args.layers && args.layers.gold_mask) || 6);
const silkPolys = Array.isArray(args.silk_polygons) ? args.silk_polygons : [];
const goldPolys = Array.isArray(args.gold_mask_polygons) ? args.gold_mask_polygons : [];

let silkId = null;
let goldId = null;
if (!args.dry_run && (silkPolys.length || goldPolys.length)) {
  let gid = '';
  try {
    const grp = await eda.pcb_Document.beginCommandGroup('jlc_xray_anime_art');
    gid = grp && grp.groupId ? grp.groupId : '';
    if (silkPolys.length) {
      const cpSilk = eda.pcb_MathPolygon.createComplexPolygon(silkPolys);
      const imSilk = await eda.pcb_PrimitiveImage.create(
        Number(origin[0]), Number(origin[1]), cpSilk, silkLayer, Number(sz[0]), Number(sz[1]), 0, false, false,
      );
      silkId = imSilk && imSilk.getState_PrimitiveId ? imSilk.getState_PrimitiveId() : 'created';
    }
    if (goldPolys.length) {
      const cpGold = eda.pcb_MathPolygon.createComplexPolygon(goldPolys);
      const imGold = await eda.pcb_PrimitiveImage.create(
        Number(origin[0]), Number(origin[1]), cpGold, maskLayer, Number(sz[0]), Number(sz[1]), 0, false, false,
      );
      goldId = imGold && imGold.getState_PrimitiveId ? imGold.getState_PrimitiveId() : 'created';
    }
    if (gid) await eda.pcb_Document.commitCommandGroup(gid);
  } catch (e) {
    if (gid) { try { await eda.pcb_Document.rollbackCommandGroup(gid); } catch (_) {} }
    throw e;
  }
}
if (args.save && (silkId || goldId)) {
  try { await eda.pcb_Document.save(); } catch (_) {}
}
return {
  ok: Boolean(silkId || goldId || args.dry_run),
  action: 'ANIME_ART_STAMP',
  tabId,
  pcbName,
  side: String(args.side || 'bottom'),
  silkLayer,
  maskLayer,
  silkPrimitiveId: silkId,
  goldMaskPrimitiveId: goldId,
  silkMergedRects: silkPolys.length,
  goldMergedRects: goldPolys.length,
  undoableWithCtrlZ: Boolean(silkId || goldId),
};
"""


# ==================== Bidirectional Sync Helpers (shared with studio_server.py) ====================

def get_live_selection(
    eprj3_path: Path,
    *,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Read currently selected refs/nets & pour state from a live EasyEDA Pro window (EasyEDA Pro -> Tool)."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "connected": False, "error": "未检测到本机 lceda-pro 客户端"}
    sess = ctrl.find_alive_session(eprj3_path)
    if sess is None:
        return {"ok": False, "connected": False, "error": "该工程尚未在嘉立创 EDA 中打开"}
    sid = str(sess.get("sessionId") or sess.get("id") or "")
    _, res = ctrl.invoke_project_js(eprj3_path, JS_GET_SELECTION, session_id=sid, timeout=20, bring_to_front=False)
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "connected": True, "sessionId": sid, **val}


def focus_component_live(
    eprj3_path: Path,
    refs: str | list[str],
    *,
    hide_pours: bool = True,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Focus & zoom one or more components in live EasyEDA Pro (Tool -> EasyEDA Pro)."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    ref_list = [refs] if isinstance(refs, str) else [str(r) for r in refs if r]
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_FOCUS_COMP,
        {"target": ref_list[0] if ref_list else "", "refs": ref_list, "prefixes": ref_list, "hide_pours": hide_pours},
        timeout=35,
        bring_to_front=bring_to_front,
    )
    if bring_to_front:
        ctrl.focus_project_window(eprj3_path.stem)
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def set_pour_visibility_live(
    eprj3_path: Path,
    visible: bool,
    *,
    bring_to_front: bool = False,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Non-destructively hide (104ms) or restore (~150ms) copper pours in live EasyEDA Pro."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    js = JS_SHOW_POURS if visible else JS_HIDE_POURS
    sid, res = ctrl.invoke_project_js(eprj3_path, js, timeout=35, bring_to_front=bring_to_front)
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def move_component_live(
    eprj3_path: Path,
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
    bring_to_front: bool = False,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Move/rotate a component in live EasyEDA Pro & save to disk for full two-way sync."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    payload = {
        "ref": ref,
        "dx_mm": float(dx_mm),
        "dy_mm": float(dy_mm),
        "x_mm": x_mm,
        "y_mm": y_mm,
        "rotation": rotation,
        "drot": float(drot),
        "save": bool(save),
        "rebuild_pours": bool(rebuild_pours),
    }
    sid, res = ctrl.invoke_project_js(eprj3_path, JS_MOVE_COMP, payload, timeout=40, bring_to_front=bring_to_front)
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def annotate_errors_live(
    eprj3_path: Path,
    points_mm: list[dict[str, Any]] | None = None,
    *,
    hide_pours: bool = True,
    zoom: bool = False,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Draw native EasyEDA Pro red indicator markers onto defect coordinates (auto-runs offline audit if points omitted)."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    audit_info = None
    pts = list(points_mm or [])
    if points_mm is None:
        audit_info = _run_offline_audit_bundle(eprj3_path.parent)
        pts = audit_info.get("error_points") or []
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_ANNOTATE_MARKERS,
        {"points_mm": pts, "hide_pours": hide_pours, "zoom": zoom},
        timeout=35,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, "audit": audit_info, **val}


def clear_markers_live(
    eprj3_path: Path,
    *,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Remove all canvas indicator markers from the live EasyEDA Pro PCB tab."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    sid, res = ctrl.invoke_project_js(eprj3_path, JS_CLEAR_MARKERS, timeout=20, bring_to_front=False)
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def split_sch_pcb_live(
    eprj3_path: Path,
    *,
    sch_page_hint: str = "",
    refs: list[str] | None = None,
    nets: list[str] | None = None,
    hide_pours: bool = True,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Open Schematic (left) and PCB (right) side-by-side in EasyEDA Pro with optional cross-probe highlight."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_SPLIT_SCH_PCB,
        {
            "sch_page_hint": sch_page_hint,
            "refs": refs or [],
            "nets": nets or [],
            "hide_pours": hide_pours,
        },
        timeout=40,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def merge_split_live(
    eprj3_path: Path,
    *,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Merge all EasyEDA Pro split panes back into a single pane."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    sid, res = ctrl.invoke_project_js(eprj3_path, JS_MERGE_SPLIT, timeout=20, bring_to_front=False)
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def xray_layer_focus_live(
    eprj3_path: Path,
    layer_id: int = 1,
    *,
    transparency: int = 75,
    hide_pours: bool = True,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Dim inactive layers to greyscale transparency (75%) so the active layer pops out like an X-ray (`layer_id=0` exits)."""
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端"}
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_XRAY_LAYER,
        {"layer_id": int(layer_id), "transparency": int(transparency), "hide_pours": hide_pours},
        timeout=30,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, **val}


def tidy_silkscreen_live(
    eprj3_path: Path,
    *,
    mode: str = "all",
    dry_run: bool = False,
    save: bool = False,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """V2 Factory-Grade Silkscreen Tidy: unified typography, 4-way obstacle guard, array baseline snapping & 1-tap Ctrl+Z."""
    from .finishing import plan_tidy_silkscreen_v2

    plan = plan_tidy_silkscreen_v2(eprj3_path.parent if eprj3_path.is_file() else eprj3_path, mode=mode)
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端", "plan": plan["summary"]}
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_APPLY_SILK_V2,
        {"moves": plan["moves"], "mode": mode, "dry_run": bool(dry_run), "save": bool(save)},
        timeout=45,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, "planSummary": plan["summary"], **val}


def label_connector_pins_live(
    eprj3_path: Path,
    *,
    dry_run: bool = False,
    save: bool = False,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Auto-label connector/header pins (`5V/G/TX1/RX1/DIO/CLK/...`) in one Ctrl+Z-undoable command group."""
    from .finishing import plan_connector_pin_labels

    plan = plan_connector_pin_labels(eprj3_path.parent if eprj3_path.is_file() else eprj3_path)
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端", "plan": plan["summary"]}
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_CREATE_PIN_LABELS,
        {"labels": plan["labels"], "dry_run": bool(dry_run), "save": bool(save)},
        timeout=45,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, "planSummary": plan["summary"], **val}


def stitch_gnd_vias_live(
    eprj3_path: Path,
    *,
    gnd_net: str = "GND",
    pitch_mm: float = 3.5,
    dry_run: bool = False,
    save: bool = False,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Place collision-free perimeter Faraday shield + open-GND stitching vias in one Ctrl+Z-undoable command group."""
    from .finishing import plan_gnd_stitching_vias

    plan = plan_gnd_stitching_vias(
        eprj3_path.parent if eprj3_path.is_file() else eprj3_path,
        gnd_net=gnd_net,
        pitch_mm=pitch_mm,
    )
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端", "plan": plan["summary"]}
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_CREATE_STITCH_VIAS,
        {"vias": plan["vias"], "dry_run": bool(dry_run), "save": bool(save)},
        timeout=45,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {"ok": _is_invoke_ok(res), "sessionId": sid, "planSummary": plan["summary"], **val}


def stamp_anime_art_live(
    eprj3_path: Path,
    *,
    image_path: str | Path | None = None,
    side: str = "bottom",
    include_gold_highlights: bool = True,
    preview_png: str | Path | None = None,
    dry_run: bool = False,
    save: bool = False,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """Stamp DRC-safe 4-tone ENIG anime/emblem silkscreen + 24K gold mask highlights in one Ctrl+Z-undoable group."""
    from .finishing import plan_anime_art_stamp

    plan = plan_anime_art_stamp(
        eprj3_path.parent if eprj3_path.is_file() else eprj3_path,
        image_path=image_path,
        side=side,
        include_gold_highlights=include_gold_highlights,
        preview_png=preview_png,
    )
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    if not ctrl.is_available():
        return {"ok": False, "error": "未检测到本机 lceda-pro 客户端", "plan": plan["summary"], "preview_png": plan.get("preview_png")}
    sid, res = ctrl.invoke_project_js(
        eprj3_path,
        JS_STAMP_ANIME_ART,
        {
            "side": plan["side"],
            "layers": plan["layers"],
            "origin_mil": plan["origin_mil"],
            "size_mil": plan["size_mil"],
            "silk_polygons": plan["silk_polygons"],
            "gold_mask_polygons": plan["gold_mask_polygons"],
            "dry_run": bool(dry_run),
            "save": bool(save),
        },
        timeout=60,
        bring_to_front=bring_to_front,
    )
    val = res.get("value") if isinstance(res.get("value"), dict) else {}
    return {
        "ok": _is_invoke_ok(res),
        "sessionId": sid,
        "artSource": plan["art_source"],
        "canvasMm": plan["canvas_mm"],
        "previewPng": plan.get("preview_png"),
        "planSummary": plan["summary"],
        **val,
    }


def run_pre_tapeout_gate_live(
    eprj3_path: Path,
    *,
    annotate_on_fail: bool = True,
    bring_to_front: bool = True,
    lceda_bin: str | Path | None = None,
) -> dict[str, Any]:
    """10-second Pre-Tapeout GO/NO-GO Master Gate: Rebuild Pours -> Native DRC -> Offline P0/SCH/Layout -> Auto-Annotate."""
    t0 = time.perf_counter()
    offline = _run_offline_audit_bundle(eprj3_path.parent)
    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    live_info: dict[str, Any] = {"available": ctrl.is_available(), "poursRebuilt": 0, "nativeDrcCategories": None}
    annotated: dict[str, Any] | None = None

    if ctrl.is_available():
        sid, _ = ctrl.ensure_open_session(eprj3_path, bring_to_front=bring_to_front)
        sid, r_pour = ctrl.invoke_project_js(eprj3_path, JS_REBUILD_POUR, session_id=sid, timeout=45)
        vp = r_pour.get("value") if isinstance(r_pour.get("value"), dict) else {}
        live_info["poursRebuilt"] = vp.get("pouredCount", 0)

        sid, r_drc = ctrl.invoke_project_js(eprj3_path, JS_RUN_DRC, session_id=sid, timeout=45)
        vd = r_drc.get("value") if isinstance(r_drc.get("value"), dict) else {}
        live_info["nativeDrcCategories"] = vd.get("violationCategories")
        live_info["nativeDrcPass"] = vd.get("violationCategories") == 0

        err_pts = offline.get("error_points") or []
        if annotate_on_fail and err_pts:
            sid, r_ann = ctrl.invoke_project_js(
                eprj3_path,
                JS_ANNOTATE_MARKERS,
                {"points_mm": err_pts, "hide_pours": False, "zoom": False},
                session_id=sid,
                timeout=30,
            )
            annotated = r_ann.get("value") if isinstance(r_ann.get("value"), dict) else {}
        elif not err_pts and live_info.get("nativeDrcPass"):
            ctrl.invoke_project_js(eprj3_path, JS_CLEAR_MARKERS, session_id=sid, timeout=20)

    offline_audit_ok = bool(offline.get("audit", {}).get("pass"))
    offline_sch_ok = bool(offline.get("schdiff", {}).get("pass"))
    offline_layout_ok = bool(offline.get("layout-check", {}).get("pass"))
    qual_blk = offline.get("quality") or {}
    qual_pass = bool(qual_blk.get("pass", True))
    qual_verdict = str(qual_blk.get("verdict") or "")
    qual_score = qual_blk.get("score")
    qual_grade = qual_blk.get("grade")
    native_ok = live_info.get("nativeDrcPass") is True
    # Note: shared-NTC ISO-6HOP waiver only affects esc_4in1 if unwaived; count fatal electrical errors cleanly
    aud_s = (offline.get("audit") or {}).get("summary") or {}
    fatal_elec_errors = (
        int(aud_s.get("unconnected_nets", 0))
        + int(aud_s.get("clearance_shorts", 0))
        + int(aud_s.get("clearance_errors", 0))
        + int(aud_s.get("drill_collisions", 0))
        + int(aud_s.get("ortho_90_errors", 0))
    )
    rebuild_required = (not qual_pass) or (qual_verdict == "REBUILD_FROM_ZERO")
    if rebuild_required:
        verdict = "NO-GO_REBUILD_FROM_ZERO"
    elif native_ok and fatal_elec_errors == 0 and offline_sch_ok:
        verdict = "GO" if offline_layout_ok else "GO_WITH_LAYOUT_ADVISORIES"
    else:
        verdict = "NO-GO"
    return {
        "ok": True,
        "action": "PRE_TAPEOUT_GATE",
        "verdict": verdict,
        "readyForTapeout": verdict in ("GO", "GO_WITH_LAYOUT_ADVISORIES"),
        "rebuildFromZeroRequired": rebuild_required,
        "allowLocalPatch": not rebuild_required,
        "elapsedSec": round(time.perf_counter() - t0, 2),
        "checks": {
            "nativeDrc": live_info,
            "offlineAuditPass": offline_audit_ok,
            "offlineFatalElectricalErrors": fatal_elec_errors,
            "offlineSchDiffPass": offline_sch_ok,
            "offlineLayoutCheckPass": offline_layout_ok,
            "qualityExcellencePass": qual_pass,
            "qualityScore": qual_score,
            "qualityGrade": qual_grade,
            "qualityVerdict": qual_verdict,
        },
        "errorPointsCount": len(offline.get("error_points") or []),
        "annotated": annotated,
        "offline": offline,
    }


def _run_offline_audit_bundle(project_dir: Path) -> dict[str, Any]:
    """Run decoupled offline jlc-xray-guard audit/schdiff/layout-check via CLI subprocess."""
    repo_src = str(Path(__file__).resolve().parent.parent)
    env = os.environ.copy()
    env["PYTHONPATH"] = repo_src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    summary: dict[str, Any] = {"project": str(project_dir), "top_error_ref": "", "error_points": []}
    seen_pts: set[tuple[int, int]] = set()

    def _add_pt(xy: Any, rule_id: str, reason: str, r_mm: float = 1.1) -> None:
        if isinstance(xy, (list, tuple)) and len(xy) >= 2:
            x, y = float(xy[0]), float(xy[1])
            if abs(x) < 1e-6 and abs(y) < 1e-6:
                return
            key = (round(x * 2), round(y * 2))
            if key in seen_pts:
                return
            seen_pts.add(key)
            summary["error_points"].append({"x_mm": round(x, 3), "y_mm": round(y, 3), "r_mm": r_mm, "rule_id": rule_id, "reason": reason})

    for cmd_name in ("audit", "schdiff", "layout-check", "quality"):
        try:
            p = subprocess.run(
                [sys.executable, "-X", "utf8", "-m", "jlc_xray_guard", cmd_name, str(project_dir), "--json"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=30,
            )
            parsed = _parse_json_output(p.stdout)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            parsed = {"error": f"{cmd_name} timed out"}
            rc = 124
        if cmd_name == "quality":
            summary["quality"] = {
                "rc": rc,
                "pass": rc == 0,
                "score": parsed.get("score"),
                "grade": parsed.get("grade"),
                "verdict": parsed.get("verdict"),
                "policy": parsed.get("policy"),
                "summary": parsed.get("summary"),
            }
            for f in parsed.get("findings") or []:
                if f.get("structural_fail"):
                    _add_pt(f.get("xy_mm"), str(f.get("rule_id") or "quality"), str(f.get("reason") or ""), r_mm=1.6)
            continue
        summary[cmd_name] = {"rc": rc, "pass": rc == 0, "summary": parsed.get("summary") or parsed.get("data")}
        for diag in parsed.get("diagnostics") or []:
            if diag.get("severity", "ERROR") == "ERROR":
                _add_pt(diag.get("xy_mm"), str(diag.get("rule_id") or cmd_name), str(diag.get("reason") or ""))
                refs = diag.get("refs") or ([diag["ref"]] if diag.get("ref") else [])
                if refs and not summary["top_error_ref"]:
                    summary["top_error_ref"] = str(refs[0])
        if isinstance(parsed.get("data"), dict):
            for key in ("silkBoxViolations", "bodyCollisions", "padUnderBodyViolations"):
                viols = parsed["data"].get(key) or []
                for v in viols[:10]:
                    if isinstance(v, dict):
                        ref = v.get("refA") or v.get("ref") or ""
                        if ref and not summary["top_error_ref"]:
                            summary["top_error_ref"] = str(ref)
                        if "xy_mm" in v:
                            _add_pt(v["xy_mm"], key, str(v.get("reason") or ref))
    return summary


def _open_xray_web_tool(project_dir: Path, web_tool: str) -> dict[str, Any]:
    if web_tool == "studio":
        url = "http://127.0.0.1:8765/"
        opened = webbrowser.open(url)
        return {
            "ok": True,
            "tool": "studio",
            "url": url,
            "browser_opened": opened,
            "hint": "请确保已启动双向联动审板服务: py -X utf8 -m jlc_xray_guard serve",
        }
    out_dir = Path.home() / ".jlc_xray_guard" / "live_views"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", project_dir.name)
    out_html = out_dir / f"{safe_name}_{web_tool}.html"
    repo_src = str(Path(__file__).resolve().parent.parent)
    env = os.environ.copy()
    env["PYTHONPATH"] = repo_src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    p = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "jlc_xray_guard", web_tool, str(project_dir), "-o", str(out_html)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=60,
    )
    opened = False
    if p.returncode == 0 and out_html.exists():
        opened = webbrowser.open(out_html.as_uri())
    return {"ok": p.returncode == 0, "tool": web_tool, "html": str(out_html), "browser_opened": opened}


def execute_command(
    text: str,
    project: str | Path | None = None,
    *,
    dry_run: bool = False,
    lceda_bin: str | Path | None = None,
    extra_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """End-to-end execution: Natural-Language / Voice -> Intent -> Project -> Live EasyEDA Pro + Tools."""
    intent = parse_intent(text)
    if intent.forbidden_autoroute:
        return {
            "ok": False,
            "blocked": True,
            "reason": "触发工程红线：严禁传统自动布局/自动布线及任何一键黑盒生成！请改为先电气分级、分区布局核查或精准定位修改。",
            "intent": intent.__dict__,
            "steps": [],
        }

    cand = resolve_project_from_text(text, explicit_project=project, candidates=discover_projects(extra_roots))
    if cand is None:
        return {
            "ok": False,
            "error": "未找到任何嘉立创 .eprj3 工程，请通过 --project 指定工程路径。",
            "intent": intent.__dict__,
            "steps": [],
        }

    report: dict[str, Any] = {
        "ok": True,
        "command": text,
        "project": {"name": cand.name, "folder": str(cand.folder), "eprj3": str(cand.eprj3)},
        "intent": intent.__dict__,
        "dry_run": dry_run,
        "steps": [],
    }

    if dry_run:
        for act in intent.actions:
            report["steps"].append({"action": act, "status": "PLANNED"})
        return report

    ctrl = LiveLcedaController(lceda_bin=lceda_bin)
    gui_actions = {
        "OPEN_PCB", "VIEW_3D", "VIEW_2D", "OPEN_SCH", "FOCUS_COMP",
        "LAYER_VIEW", "HIDE_POURS", "SHOW_POURS", "REBUILD_POUR", "RUN_DRC",
        "ANNOTATE_ERRORS", "CLEAR_MARKERS", "SPLIT_SCH_PCB", "MERGE_SPLIT",
        "XRAY_LAYER", "TIDY_SILKSCREEN", "LABEL_CONNECTOR_PINS",
        "STITCH_GND_VIAS", "ANIME_ART_STAMP", "PRE_TAPEOUT_GATE",
    }
    need_gui = any(a in gui_actions for a in intent.actions)
    session_id = ""
    top_audit_ref = ""
    audit_error_points: list[dict[str, Any]] = []
    hide_pours_flag = intent.hide_pours is not False

    # Step A: Execute offline audit / quality / web tools first if requested
    if "QUALITY_GATE" in intent.actions:
        from .quality import run_quality_audit
        q_res = run_quality_audit(cand.folder)
        report["steps"].append({"action": "QUALITY_GATE", "status": "DONE" if q_res["pass"] else "REBUILD_FROM_ZERO", "result": q_res})
        if not q_res["pass"]:
            report["ok"] = False

    if "AUDIT_BOARD" in intent.actions or "ANNOTATE_ERRORS" in intent.actions:
        aud = _run_offline_audit_bundle(cand.folder)
        top_audit_ref = aud.get("top_error_ref", "")
        audit_error_points = aud.get("error_points") or []
        report["steps"].append({"action": "AUDIT_BOARD", "status": "DONE", "result": aud})
        if top_audit_ref and ctrl.is_available() and "FOCUS_COMP" not in intent.actions:
            need_gui = True

    if "OPEN_XRAY_WEB" in intent.actions:
        web_res = _open_xray_web_tool(cand.folder, intent.web_tool)
        report["steps"].append({"action": "OPEN_XRAY_WEB", "status": "DONE" if web_res["ok"] else "WARN", "result": web_res})

    # Step B: Auto-open & focus live EasyEDA Pro desktop client and run official GUI actions!
    if need_gui:
        if not ctrl.is_available():
            report["steps"].append({
                "action": "LCEDA_OPEN",
                "status": "UNKNOWN",
                "error": "未找到本机 lceda-pro.exe（请确认已安装嘉立创 EDA 专业版 v4.1+）",
            })
            report["ok"] = False
        else:
            session_id, reused = ctrl.ensure_open_session(cand.eprj3, bring_to_front=True)
            report["steps"].append({
                "action": "LCEDA_OPEN",
                "status": "DONE",
                "session_id": session_id,
                "reused_window": reused,
            })

            def _run_step(act_name: str, js: str, args_obj: dict[str, Any] | None = None) -> None:
                nonlocal session_id
                session_id, res_obj = ctrl.invoke_project_js(
                    cand.eprj3, js, args_obj=args_obj, session_id=session_id,
                )
                report["steps"].append({"action": act_name, "result": res_obj})
                if not _is_invoke_ok(res_obj):
                    report["ok"] = False

            for act in intent.actions:
                if act == "OPEN_PCB":
                    _run_step(act, JS_OPEN_PCB, {"hide_pours": hide_pours_flag})
                elif act == "HIDE_POURS":
                    _run_step(act, JS_HIDE_POURS)
                elif act == "SHOW_POURS":
                    _run_step(act, JS_SHOW_POURS)
                elif act == "OPEN_SCH":
                    _run_step(act, JS_OPEN_SCH, {"sch_page_hint": intent.sch_page_hint})
                elif act == "FOCUS_COMP":
                    _run_step(act, JS_FOCUS_COMP, {
                        "target": intent.focus_target,
                        "prefixes": intent.focus_prefixes,
                        "hide_pours": hide_pours_flag,
                    })
                elif act == "LAYER_VIEW":
                    _run_step(act, JS_LAYER_VIEW, {"layer_mode": intent.layer_mode, "hide_pours": hide_pours_flag})
                elif act == "REBUILD_POUR":
                    _run_step(act, JS_REBUILD_POUR)
                elif act == "RUN_DRC":
                    _run_step(act, JS_RUN_DRC)
                elif act == "VIEW_2D":
                    _run_step(act, JS_VIEW_2D)
                elif act == "VIEW_3D":
                    _run_step(act, JS_VIEW_3D, {"camera_preset": intent.camera_preset})
                elif act == "ANNOTATE_ERRORS":
                    _run_step(act, JS_ANNOTATE_MARKERS, {
                        "points_mm": audit_error_points,
                        "hide_pours": hide_pours_flag,
                        "zoom": False,
                    })
                elif act == "CLEAR_MARKERS":
                    _run_step(act, JS_CLEAR_MARKERS)
                elif act == "SPLIT_SCH_PCB":
                    _run_step(act, JS_SPLIT_SCH_PCB, {
                        "sch_page_hint": intent.sch_page_hint,
                        "refs": [intent.focus_target] if intent.focus_target else [],
                        "hide_pours": hide_pours_flag,
                    })
                elif act == "MERGE_SPLIT":
                    _run_step(act, JS_MERGE_SPLIT)
                elif act == "XRAY_LAYER":
                    _run_step(act, JS_XRAY_LAYER, {
                        "layer_id": intent.xray_layer if intent.xray_layer is not None else 1,
                        "hide_pours": hide_pours_flag,
                    })
                elif act == "TIDY_SILKSCREEN":
                    silk_res = tidy_silkscreen_live(
                        cand.eprj3, mode=intent.silk_mode, dry_run=False, save=False, bring_to_front=True, lceda_bin=lceda_bin,
                    )
                    report["steps"].append({"action": act, "result": silk_res})
                    if not silk_res.get("ok"):
                        report["ok"] = False
                elif act == "LABEL_CONNECTOR_PINS":
                    lbl_res = label_connector_pins_live(
                        cand.eprj3, dry_run=False, save=False, bring_to_front=True, lceda_bin=lceda_bin,
                    )
                    report["steps"].append({"action": act, "result": lbl_res})
                    if not lbl_res.get("ok"):
                        report["ok"] = False
                elif act == "STITCH_GND_VIAS":
                    via_res = stitch_gnd_vias_live(
                        cand.eprj3, dry_run=False, save=False, bring_to_front=True, lceda_bin=lceda_bin,
                    )
                    report["steps"].append({"action": act, "result": via_res})
                    if not via_res.get("ok"):
                        report["ok"] = False
                elif act == "ANIME_ART_STAMP":
                    art_res = stamp_anime_art_live(
                        cand.eprj3, side=intent.art_side, dry_run=False, save=False, bring_to_front=True, lceda_bin=lceda_bin,
                    )
                    report["steps"].append({"action": act, "result": art_res})
                    if not art_res.get("ok"):
                        report["ok"] = False
                elif act == "PRE_TAPEOUT_GATE":
                    gate_res = run_pre_tapeout_gate_live(
                        cand.eprj3, annotate_on_fail=True, bring_to_front=True, lceda_bin=lceda_bin,
                    )
                    report["steps"].append({"action": act, "result": gate_res})
                    if gate_res.get("verdict") == "NO-GO":
                        report["ok"] = False

            # Auto-focus top failing component after AUDIT_BOARD if user didn't pick another view!
            if top_audit_ref and not any(a in intent.actions for a in (
                "FOCUS_COMP", "VIEW_3D", "VIEW_2D", "OPEN_SCH", "SPLIT_SCH_PCB",
                "ANNOTATE_ERRORS", "PRE_TAPEOUT_GATE", "TIDY_SILKSCREEN",
            )):
                session_id, res = ctrl.invoke_project_js(
                    cand.eprj3,
                    JS_FOCUS_COMP,
                    {"target": top_audit_ref, "prefixes": [top_audit_ref], "hide_pours": hide_pours_flag},
                    session_id=session_id,
                )
                report["steps"].append({"action": "AUTO_FOCUS_TOP_ERROR", "ref": top_audit_ref, "result": res})

            ctrl.focus_project_window(cand.name)

    # Step C: Complex open-ended modification -> compile dsh Computer Use prompt & copy!
    if "DSH_HANDOFF" in intent.actions:
        tools_dir = Path(__file__).resolve().parent.parent.parent / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        try:
            import dsh_voice_bridge  # type: ignore
            dsh_mode = "modify" if intent.needs_dsh else "audit"
            prompt_txt = dsh_voice_bridge.build_dsh_prompt(text, cand.folder, mode=dsh_mode)
            copied = dsh_voice_bridge.copy_to_clipboard(prompt_txt)
            report["steps"].append({
                "action": "DSH_HANDOFF",
                "status": "READY_IN_CLIPBOARD" if copied else "GENERATED",
                "mode": dsh_mode,
                "prompt_preview": prompt_txt[:220] + "...",
            })
        except Exception as exc:
            report["steps"].append({"action": "DSH_HANDOFF", "status": "WARN", "error": str(exc)})

    return report
