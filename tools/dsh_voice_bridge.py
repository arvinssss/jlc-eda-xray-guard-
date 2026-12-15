#!/usr/bin/env python3
"""Zero-dependency Voice & Prompt-First Bridge for dsh (DeepSeek-V4.1-Flash-1214) + EasyEDA Pro.

Turns any spoken Chinese/English hardware command into a safety-guarded, dual-channel
`dsh` prompt packet combining:
  - Channel A (0.001 mm precision): `jlc-eda-xray-guard` offline CLI (audit/schdiff/layout-check/native-audit/lint)
  - Channel B (GUI vision & hands): `dsh` Windows Computer Use driving EasyEDA Pro (`lceda-pro`)

Supports 3 modes (zero third-party pip packages required):
  1. `--gui` (default): Obsidian-gold always-on-top desktop voice cockpit with:
       - Windows 11 Neural Voice Typing (`Win+H`) auto-trigger (best technical term accuracy)
       - 100% Offline Windows SAPI (`zh-CN`) microphone recognition fallback
       - 1-click prompt compilation & clipboard copy for immediate paste into `dsh`
  2. `--sapi`: Headless terminal offline Windows `zh-CN` speech capture
  3. `--text "..."`: Deterministic non-interactive CLI prompt compiler (also `--json`)
"""
from __future__ import annotations

import argparse
import ctypes
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
AGENTS_MD = REPO_ROOT / "AGENTS.md"
PLAYBOOK_MD = REPO_ROOT / "docs" / "DSH_COMPUTER_USE_PLAYBOOK.md"

MODE_SPECS: dict[str, dict[str, Any]] = {
    "audit": {
        "label": "只读审核 + 嘉立创定位巡检（最安全）",
        "write_policy": "严格只读！严禁修改或保存任何 .eprj3 / .epcb2 / .esch2 文件。",
        "cli_steps": [
            "jlc-xray-guard audit \"{proj}\" --json",
            "jlc-xray-guard schdiff \"{proj}\" --json",
            "jlc-xray-guard layout-check \"{proj}\" --json",
            "jlc-xray-guard native-audit \"{proj}\" --json",
        ],
        "gui_steps": [
            "切换到嘉立创 EDA 专业版窗口，对通道 A 检出的前 3 个高优问题位号依次按 Ctrl+F 居中放大核查",
            "截取清晰局部放大图，汇总「致命 ERROR + 毫米坐标 + 建议改法」等人类确认后再决定是否改动",
        ],
    },
    "modify": {
        "label": "安全精准修改 + 重铺铜 + DRC 复核",
        "write_policy": "允许修改，但动手前必须先确认已备份/保存，严禁点击自动布局/自动布线，细间距器件严禁鼠标盲拖！",
        "cli_steps": [
            "jlc-xray-guard layout-check \"{proj}\" --json   # 先取精确碰撞对与正交 push 毫米向量",
            "jlc-xray-guard audit \"{proj}\" --json          # 摸清现有几何与 6-Hop 基线",
            "jlc-xray-guard schdiff \"{proj}\" --json        # 核对原理图与 PCB 逐脚一致",
        ],
        "gui_steps": [
            "仅在嘉立创中 Ctrl+F 选中目标位号，通过右侧属性面板精确键入新 X/Y/旋转角（禁止鼠标手拖细间距件）",
            "若使用 eda.* JS 脚本批量修改，必须先跑 `jlc-xray-guard lint <script.js> --json` 确认退出码 0",
            "修改后按 Shift+B 重建全部铺铜、Ctrl+S 保存，在界面触发官方 DRC 并重跑 CLI 门禁确认清零，最后放大截图回报",
        ],
    },
    "review": {
        "label": "3D 预览 + 分区微距视觉审稿",
        "write_policy": "只读视觉巡检模式，不修改工程几何，专注核查接口朝向、丝印、焊盘与高件干涉。",
        "cli_steps": [
            "jlc-xray-guard extract \"{proj}\" -o out/board_extract.json",
            "jlc-xray-guard layout-check \"{proj}\" --json",
        ],
        "gui_steps": [
            "在嘉立创 EDA 中按 Ctrl+F 依次检查 Type-C / 板边接插件 / 功率半桥 / 晶振等关键分区并放大截图",
            "打开菜单「视图 → 3D 预览」，旋转展示正面、背面与接口侧视角度，逐项核查底层接插件朝向与封装丝印清晰度",
        ],
    },
}


def discover_lceda_projects(max_items: int = 20) -> list[Path]:
    """Dynamically locate local EasyEDA Pro projects without hardcoding any username."""
    candidates: list[Path] = []
    default_root = Path.home() / "Documents" / "LCEDA-Pro" / "projects"
    if default_root.exists():
        for d in sorted(default_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if d.is_dir() and any(d.glob("*.eprj3")):
                candidates.append(d)
                if len(candidates) >= max_items:
                    break
    examples_dir = REPO_ROOT / "examples"
    if examples_dir.exists():
        for d in sorted(examples_dir.iterdir()):
            if d.is_dir() and any(d.glob("*.eprj3")):
                candidates.append(d)
    return candidates


def build_dsh_prompt(
    user_command: str,
    project_path: str | Path,
    mode: str = "audit",
    repo_root: Path | None = None,
) -> str:
    """Compile a deterministic, safety-guarded dual-channel prompt for dsh Computer Use."""
    if mode not in MODE_SPECS:
        raise ValueError(f"Unsupported mode {mode!r}; expected one of {sorted(MODE_SPECS)}")
    cmd_clean = user_command.strip()
    if not cmd_clean:
        raise ValueError("user_command must be non-empty")

    spec = MODE_SPECS[mode]
    root = (repo_root or REPO_ROOT).resolve()
    proj_str = str(project_path).strip() or "<你的嘉立创工程路径>"
    cli_block = "\n".join(f"  - `{c.format(proj=proj_str)}`" for c in spec["cli_steps"])
    gui_block = "\n".join(f"  - {g}" for g in spec["gui_steps"])

    return (
        f"【语音/自然语言指令】\n"
        f"{cmd_clean}\n\n"
        f"【目标嘉立创工程】\n"
        f"{proj_str}\n\n"
        f"【执行模式】{spec['label']}\n"
        f"【写保护纪律】{spec['write_policy']}\n\n"
        f"【dsh (DeepSeek-V4.1-Flash-1214) 双通道执行协议】\n"
        f"请先阅读 `{root / 'AGENTS.md'}` 与 `{root / 'docs' / 'DSH_COMPUTER_USE_PLAYBOOK.md'}`，"
        f"利用 Parallel Tool Calls 并行协同以下双通道：\n"
        f"1. 通道 A（0.001 mm 精准底座，Windows 用 `$env:PYTHONPATH=\"{root / 'src'}\"; py -X utf8 -m jlc_xray_guard ...` 严格判读退出码 0=PASS / 2=FAIL / 4=UNKNOWN）：\n"
        f"{cli_block}\n"
        f"2. 通道 B（dsh Windows Computer Use 实控嘉立创 EDA 专业版桌面端）：\n"
        f"{gui_block}\n\n"
        f"【五条不可逾越安全红线】\n"
        f"1. 严禁点击嘉立创内置「自动布局 / 自动布线」或任何一键黑盒生成按钮；\n"
        f"2. 严禁擅自给 `audit` 加 `--allow-diff` 静默压制 `ISO-6HOP` 致命差异；\n"
        f"3. 严禁用虚拟鼠标手拖 0.4/0.5 mm 细间距器件——一律 Ctrl+F 选中后在右侧属性面板键入精确毫米坐标；\n"
        f"4. 写任何 `eda.*` 脚本前必须先跑 `lint` 验明退出码 0；\n"
        f"5. 严禁猜测结果——汇报必须附真实退出码、违例计数、毫米坐标与放大视觉核查结论。\n"
    )


def copy_to_clipboard(text: str) -> bool:
    """Copy UTF-16 text to Windows clipboard via PowerShell Set-Clipboard (zero third-party deps)."""
    if sys.platform != "win32":
        return False
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "$input | Set-Clipboard"],
            input=text,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:
        return False


def capture_sapi_zh_once(timeout_sec: int = 12) -> str:
    """Capture a single Chinese spoken utterance via built-in offline Windows SAPI (zh-CN)."""
    if sys.platform != "win32":
        raise RuntimeError("Offline Windows SAPI is only available on Windows.")
    ps_script = (
        "$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "Add-Type -AssemblyName System.Speech; "
        "$ci = [System.Globalization.CultureInfo]::GetCultureInfo('zh-CN'); "
        "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($ci); "
        "$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); "
        "$rec.SetInputToDefaultAudioDevice(); "
        "$res = $rec.Recognize([TimeSpan]::FromSeconds(" + str(max(3, int(timeout_sec))) + ")); "
        "$rec.Dispose(); "
        "if ($null -ne $res) { Write-Output $res.Text }"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=max(5, int(timeout_sec) + 8),
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"SAPI exited with code {proc.returncode}")
    return proc.stdout.strip()


def trigger_windows_win_h() -> bool:
    """Synthesize Win+H hotkey on Windows 11 to pop up native neural Chinese voice typing."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        VK_LWIN, VK_H, KEYEVENTF_KEYUP = 0x5B, 0x48, 0x0002
        user32.keybd_event(VK_LWIN, 0, 0, 0)
        user32.keybd_event(VK_H, 0, 0, 0)
        user32.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def launch_gui(initial_project: str = "", initial_mode: str = "audit") -> int:
    import tkinter as tk
    from tkinter import filedialog, ttk

    src_dir = str(REPO_ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from jlc_xray_guard.live_commander import execute_command

    AUTO_LABEL = "✨ 自动识别（根据你说的话自动匹配本地嘉立创工程）"
    projects = discover_lceda_projects()
    proj_choices = [AUTO_LABEL] + [str(p) for p in projects]
    if initial_project and initial_project not in proj_choices:
        proj_choices.insert(1, initial_project)

    root = tk.Tk()
    root.title("语音/文字意图直控中心 · 嘉立创 EDA × jlc-eda-xray-guard × dsh")
    root.geometry("880x730")
    root.configure(bg="#0b101b")
    root.attributes("-topmost", True)

    fg_main = "#eef4fc"
    fg_gold = "#f0c862"
    fg_cyan = "#38bdf8"
    bg_card = "#131b2c"

    hdr = tk.Frame(root, bg="#0e1524", padx=16, pady=12)
    hdr.pack(fill="x")
    tk.Label(
        hdr, text="🚀 语音 / 文字随心控嘉立创 EDA · 意图识别 → 自动打开 → 实控 3D / 审板 / 铺铜 / dsh",
        bg="#0e1524", fg=fg_gold, font=("Microsoft YaHei UI", 12, "bold"), anchor="w",
    ).pack(fill="x")
    tk.Label(
        hdr, text="直接说或打字（如「看看电调的 3D 视图」「审一下飞控并定位到 Type-C」），自动匹配工程、自动拉起嘉立创 EDA 执行！",
        bg="#0e1524", fg="#94a3b8", font=("Microsoft YaHei UI", 9), anchor="w",
    ).pack(fill="x", pady=(3, 0))

    body = tk.Frame(root, bg="#0b101b", padx=16, pady=10)
    body.pack(fill="both", expand=True)

    # Row 1: Target EasyEDA Pro Project (defaults to Smart Auto-Match!)
    r1 = tk.Frame(body, bg="#0b101b")
    r1.pack(fill="x", pady=(0, 8))
    tk.Label(r1, text="目标嘉立创工程：", bg="#0b101b", fg=fg_main, font=("Microsoft YaHei UI", 10, "bold")).pack(side="left")
    proj_var = tk.StringVar(value=initial_project or AUTO_LABEL)
    proj_combo = ttk.Combobox(r1, textvariable=proj_var, values=proj_choices, font=("Consolas", 9))
    proj_combo.pack(side="left", fill="x", expand=True, padx=8)

    def _browse():
        d = filedialog.askdirectory(title="选择嘉立创 EDA 工程目录（含 .eprj3）")
        if d:
            proj_var.set(d)

    tk.Button(r1, text="浏览...", command=_browse, bg="#1e293b", fg=fg_main, relief="flat", padx=10, pady=3).pack(side="right")

    # Row 2: Quick 1-Tap Live Action Chips
    r_chips = tk.Frame(body, bg=bg_card, padx=10, pady=8)
    r_chips.pack(fill="x", pady=(0, 8))
    tk.Label(r_chips, text="快捷直控：", bg=bg_card, fg="#94a3b8", font=("Microsoft YaHei UI", 9, "bold")).pack(side="left", padx=(0, 6))

    # Row 3: Execution Mode (for dsh handoff)
    r2 = tk.Frame(body, bg=bg_card, padx=10, pady=6)
    r2.pack(fill="x", pady=(0, 8))
    mode_var = tk.StringVar(value=initial_mode if initial_mode in MODE_SPECS else "audit")
    for mk, mspec in MODE_SPECS.items():
        tk.Radiobutton(
            r2, text=mspec["label"], variable=mode_var, value=mk,
            bg=bg_card, fg=fg_cyan if mk == "audit" else fg_gold if mk == "modify" else "#4ade80",
            selectcolor="#0b101b", activebackground=bg_card, activeforeground=fg_main,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="left", padx=(0, 12))

    # Row 4: Voice / Text Input Box
    tk.Label(body, text="说出或输入你的指令（支持复合口语：如「打开电调，审一下板子，再看 3D 视图」）：",
             bg="#0b101b", fg=fg_main, font=("Microsoft YaHei UI", 9, "bold"), anchor="w").pack(fill="x")

    txt_cmd = tk.Text(body, height=3, bg="#101829", fg="#f8fafc", insertbackground=fg_gold,
                      font=("Microsoft YaHei UI", 11), relief="flat", padx=10, pady=8, wrap="word")
    txt_cmd.pack(fill="x", pady=(4, 8))
    txt_cmd.insert("1.0", "看看电调的 3D 视图")

    btn_row = tk.Frame(body, bg="#0b101b")
    btn_row.pack(fill="x", pady=(0, 8))
    status_var = tk.StringVar(value="就绪：输入文字或点「Win+H 语音」说完后点绿色「立即直控执行」，自动识别工程并拉起嘉立创 EDA！")

    tk.Label(body, text="实时执行日志 & 双通道输出：",
             bg="#0b101b", fg="#94a3b8", font=("Microsoft YaHei UI", 9), anchor="w").pack(fill="x")
    txt_out = tk.Text(body, height=15, bg="#0a0f1a", fg="#cbd5e1", font=("Consolas", 9), relief="flat", padx=10, pady=8, wrap="word")
    txt_out.pack(fill="both", expand=True, pady=(4, 6))

    def _selected_proj() -> str | None:
        v = proj_var.get().strip()
        return None if (not v or v == AUTO_LABEL) else v

    def _run_live(override_text: str | None = None):
        cmd_s = (override_text if override_text is not None else txt_cmd.get("1.0", "end")).strip()
        if not cmd_s:
            status_var.set("⚠️ 请先说出或输入一句指令！")
            return
        if override_text is not None:
            txt_cmd.delete("1.0", "end")
            txt_cmd.insert("1.0", cmd_s)
        status_var.set(f"⚡ 正在意图识别并自动驱动嘉立创 EDA：{cmd_s} ...")
        txt_out.delete("1.0", "end")
        txt_out.insert("1.0", f"[EXEC] 指令：{cmd_s}\n正在匹配本地嘉立创工程并执行，请稍候...\n")
        root.update_idletasks()

        def _bg():
            try:
                res = execute_command(cmd_s, project=_selected_proj())
                pretty = json.dumps(res, ensure_ascii=False, indent=2)
                def _done():
                    txt_out.delete("1.0", "end")
                    txt_out.insert("1.0", pretty)
                    if res.get("blocked"):
                        status_var.set(f"🛑 已触发工程红线拦截：{res.get('reason')}")
                    elif res.get("ok"):
                        p_name = res.get("project", {}).get("name", "")
                        acts = " → ".join(res.get("intent", {}).get("actions", []))
                        status_var.set(f"✅ 执行完成！工程 [{p_name}] | 动作：{acts}")
                    else:
                        status_var.set(f"⚠️ 执行未完全通过，请查看下方详细 JSON 返回。")
                root.after(0, _done)
            except Exception as exc:
                root.after(0, lambda: (
                    txt_out.insert("end", f"\n[ERROR] {exc}\n"),
                    status_var.set(f"❌ 执行异常：{exc}"),
                ))
        threading.Thread(target=_bg, daemon=True).start()

    def _on_winh():
        txt_cmd.focus_set()
        txt_cmd.delete("1.0", "end")
        ok = trigger_windows_win_h()
        status_var.set("🎤 已唤起 Windows 11 神经网络语音听写 (Win+H) — 说完按 Ctrl+Enter 立即自动执行！" if ok else "请手动按 Win+H 说话")

    def _on_sapi():
        status_var.set("🎙️ 本地离线 SAPI 聆听中（最多 12 秒，说完自动直控执行）...")
        root.update_idletasks()
        def _bg():
            try:
                heard = capture_sapi_zh_once(12)
                def _apply():
                    if heard:
                        _run_live(heard)
                    else:
                        status_var.set("⚠️ 未听到清晰语音，请靠近麦克风重试或用 Win+H。")
                root.after(0, _apply)
            except Exception as exc:
                root.after(0, lambda: status_var.set(f"❌ 离线 SAPI 失败：{exc}"))
        threading.Thread(target=_bg, daemon=True).start()

    def _compile_dsh():
        cmd_s = txt_cmd.get("1.0", "end").strip()
        if not cmd_s:
            status_var.set("⚠️ 请先说出或输入指令！")
            return
        proj = _selected_proj() or (str(projects[0]) if projects else "<你的嘉立创工程路径>")
        prompt = build_dsh_prompt(cmd_s, proj, mode=mode_var.get())
        txt_out.delete("1.0", "end")
        txt_out.insert("1.0", prompt)
        copied = copy_to_clipboard(prompt)
        status_var.set("✅ 已编译 dsh 双通道指令并复制到剪贴板！切到 dsh Ctrl+V 即可让 DeepSeek-V4.1-Flash 接管！" if copied else "✅ 已生成 dsh 双通道指令。")

    # Populate quick 1-tap chips
    for lbl, sample_cmd in [
        ("👁 隐藏铺铜", "隐藏铺铜"),
        ("🔴 标红错件", "画布标红所有错件"),
        ("⚡ 分屏对照", "分屏对照原理图和PCB"),
        ("🔦 X光单层", "X光单层聚焦顶层"),
        ("✨ 整理丝印", "整理丝印"),
        ("🚀 投板总闸", "跑一遍投板前总闸门检查"),
        ("🧊 3D 视图", "看看 3D 视图"),
        ("🔗 双向审板台", "打开双向联动审板台"),
    ]:
        tk.Button(
            r_chips, text=lbl, command=lambda c=sample_cmd: _run_live(c),
            bg="#1e293b", fg="#e2e8f0", font=("Microsoft YaHei UI", 8, "bold"),
            relief="flat", padx=8, pady=4,
        ).pack(side="left", padx=(0, 6))

    tk.Button(btn_row, text="🎤 Win+H 语音", command=_on_winh,
              bg="#0284c7", fg="#ffffff", font=("Microsoft YaHei UI", 9, "bold"), relief="flat", padx=10, pady=6).pack(side="left", padx=(0, 6))
    tk.Button(btn_row, text="🎙️ 离线麦直录", command=_on_sapi,
              bg="#334155", fg="#f8fafc", font=("Microsoft YaHei UI", 9, "bold"), relief="flat", padx=10, pady=6).pack(side="left", padx=(0, 6))
    tk.Button(btn_row, text="🤖 打包发给 dsh", command=_compile_dsh,
              bg="#ca8a04", fg="#090d16", font=("Microsoft YaHei UI", 9, "bold"), relief="flat", padx=11, pady=6).pack(side="right", padx=(6, 0))
    tk.Button(btn_row, text="🚀 立即自动直控嘉立创 EDA (Ctrl+Enter)", command=_run_live,
              bg="#16a34a", fg="#ffffff", font=("Microsoft YaHei UI", 10, "bold"), relief="flat", padx=14, pady=6).pack(side="right")

    tk.Label(body, textvariable=status_var, bg="#0e1626", fg="#4ade80", font=("Microsoft YaHei UI", 9, "bold"),
             anchor="w", padx=10, pady=6).pack(fill="x")

    root.bind("<Control-Return>", lambda e: _run_live())
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Voice & Prompt-First Bridge for dsh (DeepSeek-V4.1-Flash-1214) + EasyEDA Pro")
    ap.add_argument("--project", default="", help="Target EasyEDA Pro project folder (.eprj3 / .epcb2)")
    ap.add_argument("--mode", choices=sorted(MODE_SPECS), default="audit", help="Dual-channel execution mode")
    ap.add_argument("--text", default="", help="Non-interactive spoken/natural-language command text")
    ap.add_argument("--sapi", action="store_true", help="Headless offline Windows zh-CN SAPI speech capture")
    ap.add_argument("--timeout", type=int, default=12, help="Voice capture timeout in seconds for --sapi")
    ap.add_argument("--copy", action="store_true", help="Copy compiled prompt to clipboard in CLI mode")
    ap.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    ap.add_argument("--gui", action="store_true", help="Launch always-on-top desktop voice cockpit")
    args = ap.parse_args(argv)

    if args.text:
        proj = args.project or (str(discover_lceda_projects(1)[0]) if discover_lceda_projects(1) else "<你的嘉立创工程路径>")
        prompt = build_dsh_prompt(args.text, proj, mode=args.mode)
        copied = copy_to_clipboard(prompt) if args.copy else False
        if args.json:
            print(json.dumps({
                "ok": True,
                "mode": args.mode,
                "project": proj,
                "command": args.text,
                "copied": copied,
                "prompt": prompt,
            }, ensure_ascii=False, indent=2))
        else:
            print(prompt)
        return 0

    if args.sapi:
        print(f"[SAPI zh-CN] 请对着麦克风说出指令（最长 {args.timeout} 秒）...", flush=True)
        heard = capture_sapi_zh_once(args.timeout)
        if not heard:
            print("[WARN] 未识别到有效语音。", file=sys.stderr)
            return 2
        proj = args.project or (str(discover_lceda_projects(1)[0]) if discover_lceda_projects(1) else "<你的嘉立创工程路径>")
        prompt = build_dsh_prompt(heard, proj, mode=args.mode)
        copied = copy_to_clipboard(prompt)
        print(f"[HEARD] {heard}")
        print(f"[CLIPBOARD] {'COPIED' if copied else 'NOT_COPIED'}\n")
        print(prompt)
        return 0

    return launch_gui(initial_project=args.project, initial_mode=args.mode)


if __name__ == "__main__":
    raise SystemExit(main())
