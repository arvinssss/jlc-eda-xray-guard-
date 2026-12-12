"""Universal 3D Floating Stackup & Net-Highlight PCB Viewer generator (`view3d`).

Works on ANY EasyEDA Pro project (`.eprj3` folder/file, `.epcb2`, `.epro2`) of
any dimensions and any layer count (1L, 2L, 4L, 6L, 8L+). Zero external CDNs.
Features:
  - True extracted board outline, 3D component boxes (Top & Bottom), real copper
    traces on every layer, and through-hole vias
  - Interactive Z-axis stackup explode slider (1x to 14x) to inspect inner
    layers and via transitions in mid-air
  - Dynamic per-layer visibility toggles built from the board's real stackup
  - Interactive net selector & animated 3D pulse-flow along any selected net
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from .epcb_parser import extract_from_path

_LAYER_PALETTE: dict[int, tuple[str, str]] = {
    1: ("L1 Top", "#ef4444"),
    15: ("L2 Inner1", "#14b8a6"),
    16: ("L3 Inner2", "#f59e0b"),
    17: ("L4 Inner3", "#a855f7"),
    18: ("L5 Inner4", "#38bdf8"),
    19: ("L6 Inner5", "#ec4899"),
    20: ("L7 Inner6", "#84cc16"),
    2: ("Bottom", "#3b82f6"),
}


def _estimate_part_height(ref: str, fp: str, w: float, h: float) -> float:
    r = ref.upper()
    f = fp.upper()
    if r.startswith("J") or "CONN" in f or "USB" in f or "HDR" in f or "XT" in f:
        return 3.2
    if r.startswith("L") or "IND" in f:
        return 2.6
    if "TVS" in r or "SMA" in f or "SMB" in f or "SMC" in f:
        return 2.1
    if r.startswith("Q") or "MOS" in f or "DFN" in f or "SOP" in f:
        return 1.15
    if r.startswith("U") or "QFN" in f or "LQFP" in f or "TSSOP" in f or "SOT" in f:
        return 1.05
    if "1206" in f or "2512" in f:
        return 1.45
    if "0805" in f:
        return 1.1
    if "0603" in f:
        return 0.85
    if "0402" in f or "0201" in f:
        return 0.45
    area = max(0.1, w * h)
    return 1.8 if area > 20.0 else (1.1 if area > 4.0 else 0.65)


def extract_3d_scene(board: dict[str, Any], *, title: str | None = None) -> dict[str, Any]:
    """Convert any parsed EasyEDA Pro board dict into a compact 3D scene payload."""
    outline_raw = board.get("outline") or []
    all_xs: list[float] = []
    all_ys: list[float] = []
    if len(outline_raw) >= 3:
        for p in outline_raw:
            all_xs.append(float(p[0]))
            all_ys.append(float(p[1]))
    else:
        for p in board.get("pads") or []:
            all_xs.append(float(p["x"]))
            all_ys.append(float(p["y"]))
        for ln in board.get("lines") or []:
            all_xs.extend([float(ln["x1"]), float(ln["x2"])])
            all_ys.extend([float(ln["y1"]), float(ln["y2"])])
    if not all_xs:
        all_xs, all_ys = [0.0, 50.0], [0.0, 50.0]

    cx = 0.5 * (min(all_xs) + max(all_xs))
    cy = 0.5 * (min(all_ys) + max(all_ys))
    bw = max(5.0, max(all_xs) - min(all_xs))
    bh = max(5.0, max(all_ys) - min(all_ys))

    if len(outline_raw) >= 3:
        outline = [[round(float(p[0]) - cx, 2), round(float(p[1]) - cy, 2)] for p in outline_raw]
    else:
        hx, hy = round(bw * 0.5, 2), round(bh * 0.5, 2)
        outline = [[-hx, -hy], [hx, -hy], [hx, hy], [-hx, hy], [-hx, -hy]]

    # Use exact physical stackup already parsed by epcb_parser (includes solid pour planes!)
    meta_layers = (board.get("meta") or {}).get("layers") or []
    layer_z: dict[int, float] = {}
    layers_meta: list[dict[str, Any]] = []
    if meta_layers:
        n_ly = len(meta_layers)
        for idx, ml in enumerate(meta_layers):
            lid = int(ml["id"])
            z = 0.8 if n_ly == 1 else round(0.8 - 1.6 * (idx / (n_ly - 1)), 3)
            layer_z[lid] = z
            code = str(ml.get("code") or f"L{idx + 1}")
            lname = str(ml.get("name") or "")
            default_name, def_col = _LAYER_PALETTE.get(lid, (code, "#94a3b8"))
            col = str(ml.get("color") or def_col)
            layers_meta.append({"id": lid, "name": f"{code} {lname}".strip() or default_name, "z": z, "color": col})
    else:
        seen_layers: set[int] = {1}
        for ln in board.get("lines") or []:
            seen_layers.add(int(ln.get("layer", 1)))
        for p in board.get("pads") or []:
            ly = int(p.get("layer", 1))
            if ly in (1, 2):
                seen_layers.add(ly)
        if any(int(c.get("layer", 1)) == 2 for c in (board.get("components") or [])) or (board.get("vias") or []):
            seen_layers.add(2)
        inner = sorted(ly for ly in seen_layers if ly >= 15)
        stack_ids = [1] + inner + ([2] if 2 in seen_layers else [])
        n_ly = len(stack_ids)
        for idx, lid in enumerate(stack_ids):
            z = 0.8 if n_ly == 1 else round(0.8 - 1.6 * (idx / (n_ly - 1)), 3)
            layer_z[lid] = z
            default_name, col = _LAYER_PALETTE.get(lid, (f"L{idx + 1}", "#94a3b8"))
            name = f"L{idx + 1} Bottom" if lid == 2 else (f"L1 Top" if lid == 1 else default_name)
            layers_meta.append({"id": lid, "name": name, "z": z, "color": col})

    # Components (derived from component bbox or pad hull)
    pads_by_ref: dict[str, list[dict[str, Any]]] = {}
    for p in board.get("pads") or []:
        ref = str(p.get("ref") or "")
        if ref:
            pads_by_ref.setdefault(ref, []).append(p)

    components: list[dict[str, Any]] = []
    for c in board.get("components") or []:
        ref = str(c.get("ref") or "")
        if not ref or ref.upper() == "BOARD":
            continue
        bb = c.get("bbox")
        if bb and len(bb) == 4:
            x0, y0, x1, y1 = float(bb[0]) - cx, float(bb[1]) - cy, float(bb[2]) - cx, float(bb[3]) - cy
        else:
            ps = pads_by_ref.get(ref) or []
            if ps:
                pxs = [float(p["x"]) - cx for p in ps]
                pys = [float(p["y"]) - cy for p in ps]
                x0, x1 = min(pxs) - 0.35, max(pxs) + 0.35
                y0, y1 = min(pys) - 0.35, max(pys) + 0.35
            else:
                px, py = float(c.get("x", cx)) - cx, float(c.get("y", cy)) - cy
                x0, y0, x1, y1 = px - 0.6, py - 0.6, px + 0.6, py + 0.6
        w_mm, h_mm = max(0.3, x1 - x0), max(0.3, y1 - y0)
        fp = str(c.get("fp") or c.get("footprint") or "")
        val = str(c.get("val") or c.get("value") or "")
        bot = int(c.get("layer", 1)) == 2
        components.append({
            "ref": ref,
            "val": val[:24],
            "fp": fp[:28],
            "x0": round(x0, 2), "y0": round(y0, 2),
            "x1": round(x1, 2), "y1": round(y1, 2),
            "h": round(_estimate_part_height(ref, fp, w_mm, h_mm), 2),
            "bot": bot,
        })

    # Traces: [x1, y1, x2, y2, layer_id, width, net_idx]
    net_counter: Counter[str] = Counter()
    for ln in board.get("lines") or []:
        n = str(ln.get("net") or "")
        if n:
            net_counter[n] += 1
    for p in board.get("pads") or []:
        n = str(p.get("net") or "")
        if n:
            net_counter[n] += 1
    net_names = [n for n, _ in net_counter.most_common()]
    net_to_idx = {n: i for i, n in enumerate(net_names)}

    traces: list[list[Any]] = []
    for ln in board.get("lines") or []:
        lid = int(ln.get("layer", 1))
        if lid not in layer_z:
            continue
        ni = net_to_idx.get(str(ln.get("net") or ""), -1)
        traces.append([
            round(float(ln["x1"]) - cx, 2),
            round(float(ln["y1"]) - cy, 2),
            round(float(ln["x2"]) - cx, 2),
            round(float(ln["y2"]) - cy, 2),
            lid,
            round(float(ln.get("w", 0.2)), 2),
            ni,
        ])

    # Vias: [x, y, dia, hole, net_idx]
    vias: list[list[Any]] = []
    for v in board.get("vias") or []:
        ni = net_to_idx.get(str(v.get("net") or ""), -1)
        vias.append([
            round(float(v["x"]) - cx, 2),
            round(float(v["y"]) - cy, 2),
            round(float(v.get("d", 0.45)), 2),
            round(float(v.get("hole", 0.2)), 2),
            ni,
        ])

    # Pads (compact): [x, y, w, h, layer_id, net_idx]
    pads: list[list[Any]] = []
    for p in board.get("pads") or []:
        ni = net_to_idx.get(str(p.get("net") or ""), -1)
        ly = int(p.get("layer", 1))
        pads.append([
            round(float(p["x"]) - cx, 2),
            round(float(p["y"]) - cy, 2),
            round(float(p.get("w", 0.5)), 2),
            round(float(p.get("h", 0.5)), 2),
            ly,
            ni,
        ])

    meta = board.get("meta") or {}
    board_title = str(title or meta.get("title") or "PCB Board")
    return {
        "title": board_title,
        "boardW": round(bw, 2),
        "boardH": round(bh, 2),
        "outline": outline,
        "layers": layers_meta,
        "nets": net_names,
        "components": components,
        "traces": traces,
        "vias": vias,
        "pads": pads,
    }


def render_view3d_html(scene: dict[str, Any]) -> str:
    """Render a zero-CDN interactive 3D floating stackup HTML viewer for any board."""
    scene_json = json.dumps(scene, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    title = scene["title"]
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <title>{title} · 3D 悬空实板栈层透视仪</title>
  <style>
    :root {{
      --bg: #070b12; --panel: rgba(13, 20, 32, 0.9); --card: rgba(20, 30, 48, 0.94);
      --border: rgba(71, 95, 130, 0.42); --hi: rgba(56, 189, 248, 0.72);
      --text: #e2e8f0; --muted: #94a3b8; --cyan: #38bdf8; --amber: #fbbf24;
      --font-sans: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
      --font-mono: "Cascadia Code", "JetBrains Mono", "Consolas", ui-monospace, monospace;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0; padding: 0; width: 100%; height: 100%; overflow: hidden;
      background: radial-gradient(circle at 50% 42%, #0d1726, var(--bg));
      color: var(--text); font-family: var(--font-sans); user-select: none;
    }}
    #stage {{ position: fixed; inset: 0; width: 100%; height: 100%; cursor: grab; touch-action: none; }}
    #stage:active {{ cursor: grabbing; }}
    .topbar {{
      position: fixed; top: 10px; left: 10px; right: 10px; z-index: 20;
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
      padding: 8px 12px; border-radius: 12px; background: var(--panel); border: 1px solid var(--border);
      backdrop-filter: blur(10px); box-shadow: 0 10px 28px rgba(0,0,0,0.48);
    }}
    .brand {{ display: flex; align-items: center; gap: 8px; font-weight: 800; font-size: 13.5px; }}
    .badge {{
      padding: 2px 7px; border-radius: 6px; font-size: 11px; font-family: var(--font-mono);
      background: rgba(56,189,248,0.15); color: var(--cyan); border: 1px solid rgba(56,189,248,0.4);
    }}
    .grp {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }}
    .btn {{
      background: var(--card); color: var(--text); border: 1px solid var(--border);
      border-radius: 7px; padding: 5px 9px; font-size: 12px; font-weight: 600; cursor: pointer;
    }}
    .btn:hover {{ border-color: var(--hi); }}
    .btn.active {{ background: rgba(56,189,248,0.22); border-color: var(--cyan); color: #7dd3fc; }}
    .slider-pill {{
      display: inline-flex; align-items: center; gap: 6px; padding: 3px 9px; border-radius: 7px;
      background: var(--card); border: 1px solid var(--border); font-size: 11.5px; color: var(--muted);
    }}
    .slider-pill input[type=range] {{ width: 84px; accent-color: var(--cyan); cursor: pointer; }}
    .side-left {{
      position: fixed; top: 68px; left: 10px; bottom: 12px; width: 224px; z-index: 18;
      display: flex; flex-direction: column; gap: 8px; pointer-events: none;
    }}
    .card {{
      pointer-events: auto; padding: 9px 10px; border-radius: 10px;
      background: var(--panel); border: 1px solid var(--border); backdrop-filter: blur(10px);
    }}
    .card-title {{ font-size: 11px; font-weight: 700; color: var(--muted); text-transform: uppercase; margin-bottom: 6px; }}
    .layer-list {{ display: flex; flex-direction: column; gap: 4px; }}
    .layer-btn {{
      display: flex; align-items: center; justify-content: space-between; padding: 4px 8px;
      border-radius: 6px; background: var(--card); border: 1px solid var(--border);
      color: var(--text); font-size: 11.5px; font-family: var(--font-mono); cursor: pointer;
    }}
    .layer-btn.off {{ opacity: 0.38; }}
    .swatch {{ width: 12px; height: 4px; border-radius: 2px; display: inline-block; margin-right: 6px; }}
    .net-box {{ flex: 1; min-height: 120px; display: flex; flex-direction: column; overflow: hidden; }}
    .net-search {{
      width: 100%; background: #070b12; color: var(--text); border: 1px solid var(--border);
      border-radius: 6px; padding: 4px 8px; font-size: 11.5px; font-family: var(--font-mono); margin-bottom: 6px;
    }}
    .net-list {{ flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 3px; }}
    .net-item {{
      text-align: left; padding: 4px 7px; border-radius: 5px; font-size: 11px; font-family: var(--font-mono);
      background: rgba(15,23,42,0.7); border: 1px solid transparent; color: #cbd5e1; cursor: pointer;
    }}
    .net-item:hover {{ border-color: var(--border); }}
    .net-item.active {{ background: rgba(56,189,248,0.22); border-color: var(--cyan); color: #fff; font-weight: 700; }}
    .hud {{
      position: fixed; right: 12px; bottom: 12px; z-index: 18; padding: 7px 11px; border-radius: 9px;
      background: var(--panel); border: 1px solid var(--border); font-size: 11.5px; color: var(--muted);
      font-family: var(--font-mono);
    }}
    @media (max-width: 760px) {{ .side-left {{ display: none; }} }}
  </style>
</head>
<body>
  <canvas id="stage"></canvas>
  <div class="topbar">
    <div class="brand">
      <span>🧊 通用 3D 悬空实板透视仪</span>
      <span id="metaBadge" class="badge"></span>
    </div>
    <div class="grp">
      <button class="btn" data-cam="iso">等轴 3D</button>
      <button class="btn" data-cam="top">俯视 Top</button>
      <button class="btn" data-cam="bot">仰视 Bot</button>
      <button class="btn" data-cam="side">侧视穿层</button>
      <button class="btn" id="btnOrbit">自动旋转</button>
      <button class="btn active" id="btnXray">透明器件</button>
      <button class="btn" id="btnHideBoard">隐藏板底</button>
    </div>
    <div class="grp">
      <label class="slider-pill">
        <span>Z轴炸开</span>
        <input id="slExplode" type="range" min="1" max="14" step="0.5" value="5.5" />
        <span id="valExplode" style="font-family:var(--font-mono);color:#fff;">5.5×</span>
      </label>
    </div>
  </div>

  <div class="side-left">
    <div class="card">
      <div class="card-title">真实叠层控制</div>
      <div id="layerList" class="layer-list"></div>
    </div>
    <div class="card net-box">
      <div class="card-title">网络 3D 高亮追踪 <button id="btnClearNet" class="btn" style="padding:1px 6px;font-size:10px;float:right;">清除</button></div>
      <input id="netSearch" class="net-search" type="text" placeholder="搜索网络 (如 GND / 3V3)..." />
      <div id="netList" class="net-list"></div>
    </div>
  </div>

  <div class="hud" id="hud">左键旋转 · 右键/Shift平移 · 滚轮缩放 · 点击左侧网络看 3D 脉冲流</div>

  <script>window.__SCENE_3D__ = {scene_json};</script>
  <script>
  (function () {{
    'use strict';
    const S = window.__SCENE_3D__;
    const canvas = document.getElementById('stage');
    const ctx = canvas.getContext('2d');
    const span = Math.max(25, Math.hypot(S.boardW, S.boardH));

    document.getElementById('metaBadge').textContent =
      `${{S.title}} · ${{S.boardW}}×${{S.boardH}}mm · ${{S.layers.length}}L · ${{S.components.length}}件 · ${{S.traces.length}}线 · ${{S.vias.length}}孔`;

    const layerMap = {{}};
    const layerVis = {{}};
    S.layers.forEach(l => {{ layerMap[l.id] = l; layerVis[l.id] = true; }});

    const cam = {{ yaw: -34, pitch: 38, dist: span * 1.18, tx: 0, ty: 0, tz: 0 }};
    const state = {{ explode: 5.5, autoOrbit: false, xrayParts: true, hideBoard: false, activeNet: -1, t: 0 }};

    const PRESETS = {{
      iso:  {{ yaw: -34, pitch: 38, dist: span * 1.18, tx: 0, ty: 0, tz: 0 }},
      top:  {{ yaw: 0,   pitch: 86, dist: span * 1.05, tx: 0, ty: 0, tz: 0 }},
      bot:  {{ yaw: 180, pitch: -80, dist: span * 1.05, tx: 0, ty: 0, tz: 0 }},
      side: {{ yaw: -88, pitch: 12, dist: span * 1.12, tx: 0, ty: 0, tz: 0 }}
    }};

    function resize() {{
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.max(1, Math.floor(window.innerWidth * dpr));
      canvas.height = Math.max(1, Math.floor(window.innerHeight * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }}
    window.addEventListener('resize', resize);
    resize();

    function project(x, y, z) {{
      const yr = cam.yaw * Math.PI / 180, pr = cam.pitch * Math.PI / 180;
      const dx = x - cam.tx, dy = y - cam.ty, dz = z - cam.tz;
      const cy = Math.cos(yr), sy = Math.sin(yr), cp = Math.cos(pr), sp = Math.sin(pr);
      const x1 = dx * cy - dy * sy;
      const y1 = dx * sy + dy * cy;
      const y2 = y1 * sp - dz * cp;
      const z2 = y1 * cp + dz * sp;
      const d = cam.dist - z2;
      if (d < 4) return null;
      const fov = Math.min(window.innerWidth, window.innerHeight) * 0.92;
      const s = fov / d;
      return {{ sx: window.innerWidth * 0.5 + x1 * s, sy: window.innerHeight * 0.5 - y2 * s, s, d }};
    }}

    function drawFrame(now) {{
      state.t = now * 0.001;
      if (state.autoOrbit) cam.yaw = (cam.yaw + 0.18) % 360;
      const W = window.innerWidth, H = window.innerHeight;
      ctx.clearRect(0, 0, W, H);
      const ex = state.explode;

      // Board substrate outline (Top & Bottom planes)
      if (!state.hideBoard && S.outline.length >= 3) {{
        const zs = S.layers.length > 1 ? [-0.8 * ex, 0.8 * ex] : [0];
        zs.forEach((z, idx) => {{
          ctx.beginPath();
          let started = false;
          for (const pt of S.outline) {{
            const p = project(pt[0], pt[1], z);
            if (!p) continue;
            if (!started) {{ ctx.moveTo(p.sx, p.sy); started = true; }} else ctx.lineTo(p.sx, p.sy);
          }}
          ctx.closePath();
          ctx.fillStyle = idx === 0 ? 'rgba(13, 38, 32, 0.34)' : 'rgba(16, 48, 38, 0.24)';
          ctx.strokeStyle = 'rgba(56, 189, 248, 0.38)';
          ctx.lineWidth = 1.1;
          ctx.fill(); ctx.stroke();
        }});
      }}

      const selNet = state.activeNet;

      // Copper traces grouped by layer
      for (let i = 0; i < S.traces.length; i++) {{
        const tr = S.traces[i];
        const lid = tr[4];
        if (!layerVis[lid]) continue;
        const lm = layerMap[lid];
        if (!lm) continue;
        const isHit = selNet >= 0 && tr[6] === selNet;
        const z = lm.z * ex;
        const p1 = project(tr[0], tr[1], z), p2 = project(tr[2], tr[3], z);
        if (!p1 || !p2) continue;
        ctx.beginPath();
        ctx.moveTo(p1.sx, p1.sy); ctx.lineTo(p2.sx, p2.sy);
        if (selNet >= 0 && !isHit) {{
          ctx.strokeStyle = 'rgba(148, 163, 184, 0.11)';
          ctx.lineWidth = Math.max(0.5, tr[5] * p1.s * 0.5);
        }} else if (isHit) {{
          ctx.strokeStyle = '#38bdf8';
          ctx.lineWidth = Math.max(2.2, tr[5] * p1.s * 1.15);
        }} else {{
          ctx.strokeStyle = lm.color;
          ctx.globalAlpha = 0.72;
          ctx.lineWidth = Math.max(0.8, tr[5] * p1.s * 0.85);
        }}
        ctx.lineCap = 'round';
        ctx.stroke();
        ctx.globalAlpha = 1.0;

        // Animated flow dot on highlighted net
        if (isHit) {{
          const ph = (state.t * 1.4 + (i % 7) * 0.14) % 1;
          const fx = p1.sx + (p2.sx - p1.sx) * ph;
          const fy = p1.sy + (p2.sy - p1.sy) * ph;
          ctx.beginPath();
          ctx.arc(fx, fy, Math.max(2.0, Math.min(4.5, p1.s * 0.22)), 0, Math.PI * 2);
          ctx.fillStyle = '#fde047';
          ctx.fill();
        }}
      }}

      // Through-hole vias
      const zTop = (S.layers[0] ? S.layers[0].z : 0.8) * ex;
      const zBot = (S.layers[S.layers.length - 1] ? S.layers[S.layers.length - 1].z : -0.8) * ex;
      for (let i = 0; i < S.vias.length; i++) {{
        const v = S.vias[i];
        const isHit = selNet >= 0 && v[4] === selNet;
        const pt = project(v[0], v[1], zTop), pb = project(v[0], v[1], zBot);
        if (!pt || !pb) continue;
        ctx.beginPath();
        ctx.moveTo(pt.sx, pt.sy); ctx.lineTo(pb.sx, pb.sy);
        ctx.strokeStyle = isHit ? '#fde047' : (selNet >= 0 ? 'rgba(148,163,184,0.12)' : 'rgba(251,191,36,0.45)');
        ctx.lineWidth = isHit ? 2.2 : Math.max(0.7, v[2] * pt.s * 0.45);
        ctx.stroke();
      }}

      // 3D Components (depth-sorted back-to-front)
      const items = [];
      for (let i = 0; i < S.components.length; i++) {{
        const c = S.components[i];
        const z0 = (c.bot ? -0.8 : 0.8) * ex;
        const z1 = c.bot ? z0 - c.h : z0 + c.h;
        const mid = project(0.5 * (c.x0 + c.x1), 0.5 * (c.y0 + c.y1), 0.5 * (z0 + z1));
        if (mid) items.push({{ c, z0, z1, d: mid.d, mid }});
      }}
      items.sort((a, b) => b.d - a.d);

      for (const it of items) {{
        const c = it.c;
        const pts0 = [project(c.x0, c.y0, it.z0), project(c.x1, c.y0, it.z0), project(c.x1, c.y1, it.z0), project(c.x0, c.y1, it.z0)];
        const pts1 = [project(c.x0, c.y0, it.z1), project(c.x1, c.y0, it.z1), project(c.x1, c.y1, it.z1), project(c.x0, c.y1, it.z1)];
        if (pts0.some(p => !p) || pts1.some(p => !p)) continue;
        const alpha = state.xrayParts ? 0.24 : 0.78;
        ctx.fillStyle = c.bot ? `rgba(59, 130, 246, ${{alpha}})` : `rgba(100, 116, 139, ${{alpha}})`;
        ctx.strokeStyle = c.bot ? 'rgba(96, 165, 250, 0.55)' : 'rgba(148, 163, 184, 0.52)';
        ctx.lineWidth = 0.8;
        ctx.beginPath();
        ctx.moveTo(pts1[0].sx, pts1[0].sy);
        for (let k = 1; k < 4; k++) ctx.lineTo(pts1[k].sx, pts1[k].sy);
        ctx.closePath(); ctx.fill(); ctx.stroke();
        // Vertical corner edges
        ctx.beginPath();
        for (let k = 0; k < 4; k++) {{ ctx.moveTo(pts0[k].sx, pts0[k].sy); ctx.lineTo(pts1[k].sx, pts1[k].sy); }}
        ctx.stroke();
        if ((c.x1 - c.x0) * it.mid.s > 26) {{
          ctx.fillStyle = 'rgba(226, 232, 240, 0.82)';
          ctx.font = '600 10px monospace';
          ctx.textAlign = 'center';
          ctx.fillText(c.ref, it.mid.sx, it.mid.sy);
        }}
      }}
      requestAnimationFrame(drawFrame);
    }}

    // Build layer buttons
    const layerEl = document.getElementById('layerList');
    layerEl.innerHTML = S.layers.map(l => `
      <button class="layer-btn" data-lid="${{l.id}}">
        <span><span class="swatch" style="background:${{l.color}}"></span>${{l.name}}</span>
        <span>ON</span>
      </button>`).join('');
    layerEl.querySelectorAll('.layer-btn').forEach(btn => btn.addEventListener('click', () => {{
      const lid = Number(btn.dataset.lid);
      layerVis[lid] = !layerVis[lid];
      btn.classList.toggle('off', !layerVis[lid]);
      btn.lastElementChild.textContent = layerVis[lid] ? 'ON' : 'OFF';
    }}));

    // Build net list
    function renderNets(filter) {{
      const q = (filter || '').trim().toLowerCase();
      const el = document.getElementById('netList');
      const items = [];
      for (let i = 0; i < S.nets.length; i++) {{
        const n = S.nets[i];
        if (q && !n.toLowerCase().includes(q)) continue;
        items.push(`<button class="net-item ${{state.activeNet === i ? 'active' : ''}}" data-ni="${{i}}">${{n.replace(/</g, '&lt;')}}</button>`);
        if (items.length >= 160) break;
      }}
      el.innerHTML = items.join('') || '<div style="font-size:11px;color:var(--muted);padding:6px;">无匹配网络</div>';
      el.querySelectorAll('.net-item').forEach(b => b.addEventListener('click', () => {{
        const ni = Number(b.dataset.ni);
        state.activeNet = state.activeNet === ni ? -1 : ni;
        document.getElementById('hud').textContent = state.activeNet >= 0
          ? `3D 高亮网络: ${{S.nets[state.activeNet]}} · 黄色脉冲示出跨层走向`
          : '左键旋转 · 右键/Shift平移 · 滚轮缩放 · 点击左侧网络看 3D 脉冲流';
        renderNets(document.getElementById('netSearch').value);
      }}));
    }}
    renderNets('');
    document.getElementById('netSearch').addEventListener('input', e => renderNets(e.target.value));
    document.getElementById('btnClearNet').addEventListener('click', () => {{ state.activeNet = -1; renderNets(document.getElementById('netSearch').value); }});

    // Pointer orbit / pan / zoom
    let drag = null;
    canvas.addEventListener('pointerdown', e => {{
      canvas.setPointerCapture(e.pointerId);
      drag = {{ x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }};
      state.autoOrbit = false; document.getElementById('btnOrbit').classList.remove('active');
    }});
    canvas.addEventListener('pointermove', e => {{
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      drag.x = e.clientX; drag.y = e.clientY;
      if (drag.pan) {{
        const k = cam.dist * 0.0014;
        const yr = cam.yaw * Math.PI / 180;
        cam.tx -= (dx * Math.cos(yr) + dy * Math.sin(yr)) * k;
        cam.ty += (dx * Math.sin(yr) - dy * Math.cos(yr)) * k;
      }} else {{
        cam.yaw += dx * 0.42;
        cam.pitch = Math.max(-88, Math.min(88, cam.pitch + dy * 0.36));
      }}
    }});
    canvas.addEventListener('pointerup', () => {{ drag = null; }});
    canvas.addEventListener('contextmenu', e => e.preventDefault());
    canvas.addEventListener('wheel', e => {{
      e.preventDefault();
      cam.dist = Math.max(12, Math.min(span * 4.5, cam.dist * (e.deltaY > 0 ? 1.1 : 0.91)));
    }}, {{ passive: false }});

    document.querySelectorAll('[data-cam]').forEach(b => b.addEventListener('click', () => {{
      const p = PRESETS[b.dataset.cam]; if (p) Object.assign(cam, p);
    }}));
    document.getElementById('slExplode').addEventListener('input', e => {{
      state.explode = parseFloat(e.target.value);
      document.getElementById('valExplode').textContent = state.explode.toFixed(1) + '×';
    }});
    [['btnOrbit','autoOrbit'],['btnXray','xrayParts'],['btnHideBoard','hideBoard']].forEach(([id, k]) => {{
      document.getElementById(id).addEventListener('click', e => {{
        state[k] = !state[k]; e.currentTarget.classList.toggle('active', state[k]);
      }});
    }});
    requestAnimationFrame(drawFrame);
  }})();
  </script>
</body>
</html>
"""


def build_view3d_html(
    project_path: str | Path,
    *,
    output_path: str | Path | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Build a standalone 3D floating stackup HTML viewer for any EasyEDA Pro board."""
    board = extract_from_path(project_path)
    scene = extract_3d_scene(board, title=title)
    html = render_view3d_html(scene)
    out_resolved: str | None = None
    if output_path is not None:
        out_p = Path(output_path).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(html, encoding="utf-8", newline="\n")
        out_resolved = str(out_p)
    return {
        "board": scene["title"],
        "board_mm": [scene["boardW"], scene["boardH"]],
        "layers": len(scene["layers"]),
        "components": len(scene["components"]),
        "traces": len(scene["traces"]),
        "vias": len(scene["vias"]),
        "nets": len(scene["nets"]),
        "bytes": len(html.encode("utf-8")),
        "output": out_resolved,
    }
