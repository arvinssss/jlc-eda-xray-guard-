/**
 * 60 FPS Eye-Care Canvas 2D PCB Renderer for PCB X-Ray Audit Studio.
 * Renders real footprints, values, pin names, pours with evenodd holes, L6 tinning masks,
 * teardrops, M3 keepouts, waterflow step-by-step highlights, nearest-neighbor clearance radar,
 * virtual multimeter probes + current path animation, caliper ruler, and 2x2 reuse split views.
 */
(function (global) {
  'use strict';

  function getCssVar(name) {
    return getComputedStyle(document.body).getPropertyValue(name).trim();
  }

  function hexToRgba(hex, alpha) {
    if (!hex || hex[0] !== '#') return `rgba(148,163,184,${alpha})`;
    const h = hex.length === 4
      ? '#' + hex[1] + hex[1] + hex[2] + hex[2] + hex[3] + hex[3]
      : hex;
    const r = parseInt(h.slice(1, 3), 16);
    const g = parseInt(h.slice(3, 5), 16);
    const b = parseInt(h.slice(5, 7), 16);
    return `rgba(${r},${g},${b},${alpha})`;
  }

  class PCBRenderer {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d');
      this.board = null;
      this.layerMap = new Map();
      this.visibleLayers = new Set();

      // Camera in board mm coordinates
      this.camX = 52.5;
      this.camY = 52.5;
      this.zoom = 10; // px per mm
      this.mirrorX = false; // F key: flip bottom view
      this.animCam = null;

      // Display toggles (hide copper pours by default for unobstructed trace/pad inspection; press G to toggle)
      this.dimLevel = 0.08;      // 0..1 opacity for non-highlighted items when isolation active
      this.showPours = false;
      this.showMasks = true;
      this.showSilk = true;
      this.showLabels = true;
      this.showTeardrops = true;
      this.showPolarity = false;

      // Active highlight / inspection state
      this.activeNets = new Set();        // Primary highlighted nets (single or multi-pinned)
      this.activeCompIds = new Set();     // Explicitly highlighted components (e.g. IC ecosystem, BOM group, chain)
      this.activePadIdx = null;           // Currently selected pad
      this.hoverPadIdx = null;
      this.hoverCompId = null;
      this.hoverLineIdx = null;
      this.hoverViaIdx = null;
      this.netColorOverride = new Map();  // Optional per-net custom highlight color (e.g. Mode B 4-channel overlay)
      this._pourPathCache = [];           // Pre-compiled Path2D objects in world mm space for 20x faster pour rendering!

      // Step-by-step waterflow state
      this.stepTrace = null;  // { steps: [...], currentStep: k }

      // Nearest-neighbor clearance radar overlay
      this.neighborRadars = []; // [{ x1,y1,x2,y2, distMm, otherNet, layer }]

      // Virtual multimeter probe & current-flow overlay
      this.dmmState = {
        redPadIdx: null,
        blackPadIdx: null,
        currentLines: [],   // [{ x1,y1,x2,y2,layer }]
        currentCompIds: new Set(),
        beepActive: false,
      };

      // Caliper measurement tool (M key)
      this.caliper = null; // { x1, y1, x2, y2, active }

      // Animation ticker
      this._rafId = 0;
      this._animPhase = 0;
      this._dirty = true;
      this._dpr = Math.min(window.devicePixelRatio || 1, 2);
      this._startLoop();
    }

    setBoard(board) {
      this.board = board;
      this.layerMap.clear();
      this.visibleLayers.clear();
      for (const ly of board.meta.layers) {
        this.layerMap.set(ly.id, ly);
        this.visibleLayers.add(ly.id);
      }
      this.activeNets.clear();
      this.activeCompIds.clear();
      this.netColorOverride.clear();
      this.activePadIdx = null;
      this.stepTrace = null;
      this.neighborRadars = [];
      this.dmmState = { redPadIdx: null, blackPadIdx: null, currentLines: [], currentCompIds: new Set(), beepActive: false };
      this.caliper = null;
      this._buildPourPathCache();
      this.fitBoard(false);
    }

    _buildPourPathCache() {
      this._pourPathCache = [];
      if (!this.board || typeof Path2D === 'undefined') return;
      for (const pr of this.board.pours) {
        const paths = [];
        for (const group of pr.groups) {
          const p2d = new Path2D();
          for (const ring of group) {
            if (!ring || ring.length < 3) continue;
            p2d.moveTo(ring[0][0], ring[0][1]);
            for (let i = 1; i < ring.length; i++) p2d.lineTo(ring[i][0], ring[i][1]);
            p2d.closePath();
          }
          paths.push(p2d);
        }
        this._pourPathCache.push({ pr, paths });
      }
    }

    resize() {
      const rect = this.canvas.parentElement.getBoundingClientRect();
      this._dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(100, Math.floor(rect.width));
      const h = Math.max(100, Math.floor(rect.height));
      if (this.canvas.width !== Math.floor(w * this._dpr) || this.canvas.height !== Math.floor(h * this._dpr)) {
        this.canvas.width = Math.floor(w * this._dpr);
        this.canvas.height = Math.floor(h * this._dpr);
      }
      this.wCss = w;
      this.hCss = h;
      this.requestDraw();
    }

    fitBoard(animate = true) {
      if (!this.board) return;
      this.resize();
      const [x0, y0, x1, y1] = this.board.meta.bbox;
      const bw = Math.max(1, x1 - x0), bh = Math.max(1, y1 - y0);
      const pad = 0.88;
      const z = Math.min((this.wCss * pad) / bw, (this.hCss * pad) / bh);
      this.flyTo((x0 + x1) / 2, (y0 + y1) / 2, z, animate);
    }

    flyToBbox(bbox, pad = 0.72, animate = true) {
      this.resize();
      const [x0, y0, x1, y1] = bbox;
      const bw = Math.max(2.5, x1 - x0), bh = Math.max(2.5, y1 - y0);
      const z = Math.min(140, Math.max(4, Math.min((this.wCss * pad) / bw, (this.hCss * pad) / bh)));
      this.flyTo((x0 + x1) / 2, (y0 + y1) / 2, z, animate);
    }

    flyTo(tx, ty, tz = null, animate = true) {
      const targetZoom = tz == null ? this.zoom : Math.min(220, Math.max(2.5, tz));
      if (!animate) {
        this.camX = tx; this.camY = ty; this.zoom = targetZoom; this.animCam = null;
        this.requestDraw();
        return;
      }
      this.animCam = {
        sx: this.camX, sy: this.camY, sz: this.zoom,
        tx, ty, tz: targetZoom, t0: performance.now(), dur: 260,
      };
      this.requestDraw();
    }

    w2s(wx, wy) {
      const dx = (wx - this.camX) * (this.mirrorX ? -1 : 1);
      const dy = wy - this.camY;
      return [this.wCss * 0.5 + dx * this.zoom, this.hCss * 0.5 - dy * this.zoom];
    }

    s2w(sx, sy) {
      const dx = (sx - this.wCss * 0.5) / this.zoom;
      const dy = -(sy - this.hCss * 0.5) / this.zoom;
      return [this.camX + dx * (this.mirrorX ? -1 : 1), this.camY + dy];
    }

    requestDraw() { this._dirty = true; }

    _needsContinuousAnim() {
      return Boolean(
        this.animCam ||
        (this.stepTrace && this.stepTrace.steps && this.stepTrace.steps.length > 0) ||
        (this.dmmState && this.dmmState.currentLines && this.dmmState.currentLines.length > 0) ||
        (this.neighborRadars && this.neighborRadars.length > 0)
      );
    }

    _startLoop() {
      const tick = (now) => {
        if (this.animCam) {
          const u = Math.min(1, (now - this.animCam.t0) / this.animCam.dur);
          const e = 1 - Math.pow(1 - u, 3);
          this.camX = this.animCam.sx + (this.animCam.tx - this.animCam.sx) * e;
          this.camY = this.animCam.sy + (this.animCam.ty - this.animCam.sy) * e;
          this.zoom = this.animCam.sz + (this.animCam.tz - this.animCam.sz) * e;
          if (u >= 1) this.animCam = null;
          this._dirty = true;
        }
        if (this._needsContinuousAnim()) {
          this._animPhase = (now * 0.001) % 1000;
          this._dirty = true;
        }
        if (this._dirty && this.board) {
          this._dirty = false;
          this.draw();
        }
        this._rafId = requestAnimationFrame(tick);
      };
      this._rafId = requestAnimationFrame(tick);
    }

    isIsolationActive() {
      return this.activeNets.size > 0 || this.activeCompIds.size > 0;
    }

    hitTestPad(sx, sy) {
      if (!this.board) return null;
      const [wx, wy] = this.s2w(sx, sy);
      const tol = Math.max(0.18, 9 / this.zoom);
      let best = null, bestD = Infinity;
      for (const p of this.board.pads) {
        const rx = Math.max(p.w * 0.5, 0.14) + tol * 0.45;
        const ry = Math.max(p.h * 0.5, 0.14) + tol * 0.45;
        const dx = Math.abs(wx - p.x), dy = Math.abs(wy - p.y);
        if (dx <= Math.max(rx, ry) && dy <= Math.max(rx, ry)) {
          const d = Math.hypot(dx, dy);
          if (d < bestD) { bestD = d; best = p; }
        }
      }
      return best;
    }

    hitTestComponent(sx, sy) {
      if (!this.board) return null;
      const [wx, wy] = this.s2w(sx, sy);
      let best = null, bestArea = Infinity;
      for (const c of this.board.components) {
        const [x0, y0, x1, y1] = c.bbox;
        if (wx >= x0 - 0.15 && wx <= x1 + 0.15 && wy >= y0 - 0.15 && wy <= y1 + 0.15) {
          const area = (x1 - x0) * (y1 - y0);
          if (area < bestArea) { bestArea = area; best = c; }
        }
      }
      return best;
    }

    hitTestLineOrVia(sx, sy) {
      if (!this.board) return null;
      const [wx, wy] = this.s2w(sx, sy);
      const tol = Math.max(0.15, 7 / this.zoom);
      for (const v of this.board.vias) {
        if (Math.hypot(wx - v.x, wy - v.y) <= v.d * 0.5 + tol * 0.6) {
          return { kind: 'via', obj: v, net: v.net };
        }
      }
      let best = null, bestD = tol;
      for (const ln of this.board.lines) {
        if (!this.visibleLayers.has(ln.layer)) continue;
        const d = pointSegDist(wx, wy, ln.x1, ln.y1, ln.x2, ln.y2) - ln.w * 0.5;
        if (d < bestD) { bestD = d; best = { kind: 'line', obj: ln, net: ln.net }; }
      }
      return best;
    }

    draw() {
      const ctx = this.ctx;
      const b = this.board;
      if (!b || !this.wCss) return;

      ctx.save();
      ctx.scale(this._dpr, this._dpr);

      const bg = getCssVar('--canvas-bg') || '#0c1016';
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, this.wCss, this.hCss);

      const isolated = this.isIsolationActive();
      const dim = this.dimLevel;

      // Subtle engineering grid when zoomed in
      this._drawGrid(ctx);

      // Board substrate fill & outline
      this._drawBoardOutline(ctx, b);

      // 1. Pours (background planes, lowest z-order)
      if (this.showPours) {
        this._drawPours(ctx, b, isolated, dim);
      }

      // 2. Keepout Regions (M3 insulation rings)
      this._drawRegions(ctx, b, isolated ? Math.max(0.18, dim) : 0.45);

      // 3. Copper Fills + L6 Solder Mask Tinning Windows
      this._drawFills(ctx, b, isolated, dim);

      // 4. Copper Traces & Teardrops (draw dimmed layer pass first, then active highlighted pass on top!)
      this._drawTracesAndTeardrops(ctx, b, isolated, dim, false);

      // 5. Vias (dimmed pass)
      this._drawVias(ctx, b, isolated, dim, false);

      // 6. Component Bodies & Silkscreen
      this._drawComponentBodies(ctx, b, isolated, dim);

      // 7. Pads (dimmed pass)
      this._drawPads(ctx, b, isolated, dim, false);

      // 8. Active Highlighted Pass (traces, fills, vias, pads on top with crystal clarity!)
      if (isolated) {
        this._drawTracesAndTeardrops(ctx, b, true, dim, true);
        this._drawVias(ctx, b, true, dim, true);
        this._drawPads(ctx, b, true, dim, true);
      }

      // 9. Polarity audit highlight overlay
      if (this.showPolarity) {
        this._drawPolarityOverlay(ctx, b);
      }

      // 10. Step-by-step Waterflow Animation & Step Markers
      if (this.stepTrace && this.stepTrace.steps && this.stepTrace.steps.length) {
        this._drawStepWaterflow(ctx);
      }

      // 11. Nearest-Neighbor Clearance Radar
      if (this.neighborRadars && this.neighborRadars.length) {
        this._drawNeighborRadars(ctx);
      }

      // 12. Virtual Multimeter Probes & Conductive Current Path
      this._drawMultimeterOverlay(ctx, b);

      // 13. Smart Anti-Collision Labels (Designator, Value, Footprint, Pad Pin Names)
      if (this.showLabels) {
        this._drawSmartLabels(ctx, b, isolated, dim);
      }

      // 14. Electronic Caliper (M key)
      if (this.caliper) {
        this._drawCaliper(ctx);
      }

      ctx.restore();
    }

    _drawGrid(ctx) {
      const stepMm = this.zoom > 40 ? 1 : (this.zoom > 14 ? 5 : 10);
      const [wx0, wy1] = this.s2w(0, 0);
      const [wx1, wy0] = this.s2w(this.wCss, this.hCss);
      const minX = Math.min(wx0, wx1), maxX = Math.max(wx0, wx1);
      const minY = Math.min(wy0, wy1), maxY = Math.max(wy0, wy1);
      ctx.strokeStyle = 'rgba(148, 163, 184, 0.06)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = Math.floor(minX / stepMm) * stepMm; x <= maxX; x += stepMm) {
        const [sx] = this.w2s(x, 0);
        ctx.moveTo(sx, 0); ctx.lineTo(sx, this.hCss);
      }
      for (let y = Math.floor(minY / stepMm) * stepMm; y <= maxY; y += stepMm) {
        const [, sy] = this.w2s(0, y);
        ctx.moveTo(0, sy); ctx.lineTo(this.wCss, sy);
      }
      ctx.stroke();
    }

    _tracePoly(ctx, pts) {
      if (!pts || pts.length < 2) return;
      const [sx0, sy0] = this.w2s(pts[0][0], pts[0][1]);
      ctx.moveTo(sx0, sy0);
      for (let i = 1; i < pts.length; i++) {
        const [sx, sy] = this.w2s(pts[i][0], pts[i][1]);
        ctx.lineTo(sx, sy);
      }
    }

    _drawBoardOutline(ctx, b) {
      if (!b.outline || b.outline.length < 3) return;
      ctx.beginPath();
      this._tracePoly(ctx, b.outline);
      ctx.closePath();
      ctx.fillStyle = getCssVar('--board-fill') || '#131b24';
      ctx.fill();
      ctx.strokeStyle = getCssVar('--board-edge') || '#475569';
      ctx.lineWidth = 1.6;
      ctx.stroke();
    }

    _drawPours(ctx, b, isolated, dim) {
      if (this._pourPathCache.length) {
        // GPU-accelerated world-space Path2D transform (20x faster on tablet/phone pan & zoom!)
        ctx.save();
        ctx.translate(this.wCss * 0.5, this.hCss * 0.5);
        ctx.scale((this.mirrorX ? -1 : 1) * this.zoom, -this.zoom);
        ctx.translate(-this.camX, -this.camY);
        for (const { pr, paths } of this._pourPathCache) {
          if (!this.visibleLayers.has(pr.layer)) continue;
          const isAct = this.activeNets.has(pr.net);
          if (isolated && !isAct && dim <= 0.01) continue;
          const ly = this.layerMap.get(pr.layer);
          const col = (isAct && this.netColorOverride.get(pr.net)) || (ly ? ly.color : '#64748b');
          const alpha = isAct ? 0.24 : (isolated ? dim * 0.14 : 0.11);
          ctx.fillStyle = hexToRgba(col, alpha);
          ctx.strokeStyle = hexToRgba(col, isAct ? 0.55 : alpha * 1.4);
          ctx.lineWidth = (isAct ? 1.1 : 0.6) / this.zoom;
          for (const p2d of paths) {
            ctx.fill(p2d, 'evenodd');
            if (isAct) ctx.stroke(p2d);
          }
        }
        ctx.restore();
        return;
      }
      for (const pr of b.pours) {
        if (!this.visibleLayers.has(pr.layer)) continue;
        const isAct = this.activeNets.has(pr.net);
        if (isolated && !isAct && dim <= 0.01) continue;
        const ly = this.layerMap.get(pr.layer);
        const col = (isAct && this.netColorOverride.get(pr.net)) || (ly ? ly.color : '#64748b');
        const alpha = isAct ? 0.24 : (isolated ? dim * 0.14 : 0.11);
        ctx.fillStyle = hexToRgba(col, alpha);
        ctx.strokeStyle = hexToRgba(col, isAct ? 0.55 : alpha * 1.4);
        ctx.lineWidth = isAct ? 1.1 : 0.6;
        for (const group of pr.groups) {
          ctx.beginPath();
          for (const ring of group) {
            this._tracePoly(ctx, ring);
            ctx.closePath();
          }
          ctx.fill('evenodd');
          if (isAct) ctx.stroke();
        }
      }
    }

    _drawRegions(ctx, b, alpha) {
      if (!b.regions || !b.regions.length) return;
      ctx.save();
      ctx.setLineDash([4, 3]);
      ctx.strokeStyle = `rgba(248, 113, 113, ${alpha * 0.55})`;
      ctx.lineWidth = 1;
      const seen = new Set();
      for (const rg of b.regions) {
        if (!rg.poly || rg.poly.length < 3) continue;
        const key = `${Math.round(rg.poly[0][0] * 10)},${Math.round(rg.poly[0][1] * 10)}`;
        if (seen.has(key)) continue;
        seen.add(key);
        ctx.beginPath();
        this._tracePoly(ctx, rg.poly);
        ctx.closePath();
        ctx.stroke();
      }
      ctx.restore();
    }

    _drawFills(ctx, b, isolated, dim) {
      for (const fl of b.fills) {
        if (fl.isMask) {
          if (!this.showMasks || (isolated && dim <= 0.01)) continue;
          const maskAlpha = isolated ? dim * 0.3 : 0.18;
          ctx.beginPath();
          this._tracePoly(ctx, fl.poly);
          ctx.closePath();
          ctx.fillStyle = `rgba(234, 179, 8, ${maskAlpha})`;
          ctx.fill();
          ctx.strokeStyle = `rgba(234, 179, 8, ${maskAlpha * 1.8})`;
          ctx.lineWidth = 0.8;
          ctx.stroke();
          continue;
        }
        if (!this.visibleLayers.has(fl.layer)) continue;
        const isAct = this.activeNets.has(fl.net);
        if (isolated && !isAct && dim <= 0.01) continue;
        const ly = this.layerMap.get(fl.layer);
        const col = (isAct && this.netColorOverride.get(fl.net)) || (ly ? ly.color : '#94a3b8');
        const alpha = isAct ? 0.55 : (isolated ? dim * 0.25 : 0.32);
        ctx.beginPath();
        this._tracePoly(ctx, fl.poly);
        ctx.closePath();
        ctx.fillStyle = hexToRgba(col, alpha);
        ctx.fill();
        if (isAct) {
          ctx.strokeStyle = col;
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
      }
    }

    _drawTracesAndTeardrops(ctx, b, isolated, dim, activePass) {
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';

      // Teardrops
      if (this.showTeardrops && b.teardrops && b.teardrops.length) {
        for (const td of b.teardrops) {
          if (!this.visibleLayers.has(td.layer)) continue;
          const isAct = this.activeNets.has(td.net);
          if (activePass ? !isAct : (isolated && isAct)) continue;
          if (!activePass && isolated && dim <= 0.01) continue;
          const ly = this.layerMap.get(td.layer);
          const col = (isAct && this.netColorOverride.get(td.net)) || (ly ? ly.color : '#94a3b8');
          const alpha = activePass ? 0.92 : (isolated ? dim * 0.55 : 0.72);
          ctx.beginPath();
          this._tracePoly(ctx, td.poly);
          ctx.closePath();
          ctx.fillStyle = hexToRgba(col, alpha);
          ctx.fill();
        }
      }

      // Lines grouped by layer/color for speed
      for (const ln of b.lines) {
        if (!this.visibleLayers.has(ln.layer)) continue;
        const isAct = this.activeNets.has(ln.net);
        if (activePass ? !isAct : (isolated && isAct)) continue;
        if (!activePass && isolated && dim <= 0.01) continue;
        const ly = this.layerMap.get(ln.layer);
        const col = (isAct && this.netColorOverride.get(ln.net)) || (ly ? ly.color : '#94a3b8');
        const [x1, y1] = this.w2s(ln.x1, ln.y1);
        const [x2, y2] = this.w2s(ln.x2, ln.y2);
        const lw = Math.max(activePass ? 1.6 : 0.9, ln.w * this.zoom);

        const isHoverLn = ln.idx === this.hoverLineIdx;
        if (activePass || isHoverLn) {
          ctx.strokeStyle = hexToRgba(isHoverLn ? '#ffffff' : col, isHoverLn ? 0.40 : 0.20);
          ctx.lineWidth = lw + 2.2;
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
        }
        ctx.strokeStyle = hexToRgba(col, activePass ? 0.96 : (isolated ? dim * 0.65 : 0.80));
        ctx.lineWidth = lw;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      }
    }

    _drawVias(ctx, b, isolated, dim, activePass) {
      const holeCol = getCssVar('--canvas-bg') || '#0c1016';
      for (const v of b.vias) {
        const isAct = this.activeNets.has(v.net);
        if (activePass ? !isAct : (isolated && isAct)) continue;
        if (!activePass && isolated && dim <= 0.01) continue;
        const [sx, sy] = this.w2s(v.x, v.y);
        const ro = Math.max(activePass ? 3.2 : 1.5, v.d * 0.5 * this.zoom);
        const ri = Math.max(activePass ? 1.4 : 0.6, v.hole * 0.5 * this.zoom);
        const customCol = isAct && this.netColorOverride.get(v.net);
        const alpha = activePass ? 0.98 : (isolated ? dim * 0.6 : 0.85);
        if (activePass) {
          ctx.beginPath(); ctx.arc(sx, sy, ro + 3.5, 0, Math.PI * 2);
          ctx.fillStyle = hexToRgba(customCol || '#38bdf8', 0.28);
          ctx.fill();
        }
        ctx.beginPath(); ctx.arc(sx, sy, ro, 0, Math.PI * 2);
        ctx.fillStyle = customCol ? hexToRgba(customCol, alpha) : `rgba(212, 185, 130, ${alpha})`;
        ctx.fill();
        ctx.beginPath(); ctx.arc(sx, sy, ri, 0, Math.PI * 2);
        ctx.fillStyle = holeCol;
        ctx.fill();
      }
    }

    _drawComponentBodies(ctx, b, isolated, dim) {
      const bodyFill = getCssVar('--body-fill');
      const bodyStroke = getCssVar('--body-stroke');
      const silkStroke = getCssVar('--silk-stroke');

      for (const c of b.components) {
        const compTouchesActiveNet = isolated && c.padIds.some(pid => this.activeNets.has(b.pads[pid].net));
        const isActComp = this.activeCompIds.has(c.id) || compTouchesActiveNet || c.id === this.hoverCompId;
        if (isolated && !isActComp && dim <= 0.01) continue;

        const alphaScale = isActComp ? 1.0 : (isolated ? Math.max(0.14, dim * 1.1) : 0.85);
        ctx.save();
        ctx.globalAlpha = alphaScale;

        // Physical body outline (layer 48)
        const polys = c.bodyPolys.length ? c.bodyPolys : [];
        if (polys.length) {
          ctx.fillStyle = isActComp ? 'rgba(56, 189, 248, 0.12)' : bodyFill;
          ctx.strokeStyle = isActComp ? '#38bdf8' : bodyStroke;
          ctx.lineWidth = isActComp ? 1.6 : 1.0;
          for (const poly of polys) {
            ctx.beginPath();
            this._tracePoly(ctx, poly);
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
          }
        } else {
          // Fallback crisp bbox rectangle for parts without layer-48 body
          const [x0, y0, x1, y1] = c.bbox;
          const [sx0, sy0] = this.w2s(x0, y1);
          const [sx1, sy1] = this.w2s(x1, y0);
          ctx.fillStyle = isActComp ? 'rgba(56, 189, 248, 0.10)' : bodyFill;
          ctx.strokeStyle = isActComp ? '#38bdf8' : bodyStroke;
          ctx.lineWidth = isActComp ? 1.5 : 0.9;
          ctx.fillRect(Math.min(sx0, sx1), Math.min(sy0, sy1), Math.abs(sx1 - sx0), Math.abs(sy1 - sy0));
          ctx.strokeRect(Math.min(sx0, sx1), Math.min(sy0, sy1), Math.abs(sx1 - sx0), Math.abs(sy1 - sy0));
        }

        // Silkscreen outlines
        if (this.showSilk) {
          ctx.strokeStyle = isActComp ? '#e2e8f0' : silkStroke;
          ctx.lineWidth = isActComp ? 1.25 : 0.85;
          for (const poly of c.silkPolys) {
            ctx.beginPath();
            this._tracePoly(ctx, poly);
            ctx.stroke();
          }
          for (const [cx, cy, cr] of c.silkCircles) {
            const [sx, sy] = this.w2s(cx, cy);
            ctx.beginPath();
            ctx.arc(sx, sy, Math.max(1.2, cr * this.zoom), 0, Math.PI * 2);
            ctx.stroke();
          }
        }

        // Pin-1 polarity dot
        if (c.pin1Marker && (this.zoom >= 7 || isActComp)) {
          const [px, py] = this.w2s(c.pin1Marker[0], c.pin1Marker[1]);
          ctx.beginPath();
          ctx.arc(px, py, Math.max(2.2, Math.min(4.5, 0.16 * this.zoom)), 0, Math.PI * 2);
          ctx.fillStyle = c.elec.polarized ? '#f87171' : '#fbbf24';
          ctx.fill();
        }
        ctx.restore();
      }
    }

    _drawPads(ctx, b, isolated, dim, activePass) {
      const padBase = getCssVar('--pad-base') || '#c8a96e';
      const padDim = getCssVar('--pad-dim') || '#475569';
      const holeCol = getCssVar('--canvas-bg') || '#0c1016';

      for (const p of b.pads) {
        const isSelPad = p.idx === this.activePadIdx || p.idx === this.hoverPadIdx;
        const isAct = isSelPad || this.activeNets.has(p.net) || (p.compId && this.activeCompIds.has(p.compId));
        if (activePass ? !isAct : (isolated && isAct)) continue;
        if (!activePass && isolated && dim <= 0.01 && p.hole <= 0) continue;

        ctx.beginPath();
        this._tracePoly(ctx, p.poly);
        ctx.closePath();

        if (isSelPad) {
          ctx.fillStyle = '#fef08a';
          ctx.fill();
          ctx.strokeStyle = '#ef4444';
          ctx.lineWidth = 2.2;
          ctx.stroke();
        } else if (activePass) {
          const customCol = this.netColorOverride.get(p.net);
          const isNetActive = this.activeNets.has(p.net);
          ctx.fillStyle = isNetActive ? (customCol || '#fbbf24') : hexToRgba(padBase, 0.82);
          ctx.fill();
          ctx.strokeStyle = isNetActive ? '#ffffff' : 'rgba(255,255,255,0.45)';
          ctx.lineWidth = isNetActive ? 1.5 : 0.8;
          ctx.stroke();
        } else {
          ctx.fillStyle = isolated ? hexToRgba(padDim, Math.max(0.18, dim * 0.9)) : hexToRgba(padBase, 0.88);
          ctx.fill();
        }

        if (p.hole > 0.05) {
          const [sx, sy] = this.w2s(p.x, p.y);
          ctx.beginPath();
          ctx.arc(sx, sy, Math.max(1.5, p.hole * 0.5 * this.zoom), 0, Math.PI * 2);
          ctx.fillStyle = holeCol;
          ctx.fill();
          if (!p.plated) {
            ctx.strokeStyle = '#94a3b8';
            ctx.lineWidth = 1.2;
            ctx.stroke();
          }
        }
      }
    }

    _drawPolarityOverlay(ctx, b) {
      ctx.save();
      for (const c of b.components) {
        if (!c.elec.polarized) continue;
        const [cx, cy] = this.w2s(c.x, c.y);
        if (c.pin1Marker) {
          const [px, py] = this.w2s(c.pin1Marker[0], c.pin1Marker[1]);
          ctx.beginPath();
          ctx.arc(px, py, 7, 0, Math.PI * 2);
          ctx.strokeStyle = '#f87171';
          ctx.lineWidth = 2.2;
          ctx.stroke();
        }
        if (c.kind === 'D' || c.kind === 'TVS') {
          const kPad = c.padIds.map(i => b.pads[i]).find(p => p.num === c.elec.cathodePin);
          if (kPad) {
            const [kx, ky] = this.w2s(kPad.x, kPad.y);
            ctx.fillStyle = '#f87171';
            ctx.font = 'bold 11px var(--font-mono)';
            ctx.textAlign = 'center';
            ctx.fillText('K(-)', kx, ky - 8);
          }
        }
      }
      ctx.restore();
    }

    _drawStepWaterflow(ctx) {
      const { steps, currentStep } = this.stepTrace;
      const limit = Math.min(steps.length - 1, currentStep);
      ctx.save();
      ctx.lineCap = 'round';
      for (let i = 0; i <= limit; i++) {
        const st = steps[i];
        const isCurrent = i === limit;
        if (st.type === 'trace') {
          const [x1, y1] = this.w2s(st.x1, st.y1);
          const [x2, y2] = this.w2s(st.x2, st.y2);
          const tracePx = st.w * this.zoom;
          // Slim translucent guide rail so underlying copper width & nearby pads stay unobscured
          ctx.strokeStyle = isCurrent ? 'rgba(254, 240, 138, 0.72)' : 'rgba(56, 189, 248, 0.48)';
          ctx.lineWidth = isCurrent
            ? Math.min(2.6, Math.max(1.4, tracePx * 0.55))
            : Math.min(1.8, Math.max(1.0, tracePx * 0.40));
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
          // Crisp slim directional flow dash
          ctx.save();
          ctx.strokeStyle = isCurrent ? '#0f172a' : '#e0f2fe';
          ctx.lineWidth = isCurrent
            ? Math.min(1.2, Math.max(0.85, tracePx * 0.25))
            : Math.min(1.0, Math.max(0.75, tracePx * 0.20));
          ctx.setLineDash([5, 5]);
          ctx.lineDashOffset = -this._animPhase * 38;
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
          ctx.restore();
        } else if (st.type === 'via') {
          const [sx, sy] = this.w2s(st.x, st.y);
          const pulse = isCurrent ? 2.2 + Math.sin(this._animPhase * 6) * 1.4 : 1.4;
          ctx.beginPath(); ctx.arc(sx, sy, Math.max(3.5, st.d * 0.5 * this.zoom) + pulse, 0, Math.PI * 2);
          ctx.strokeStyle = isCurrent ? '#fef08a' : '#38bdf8';
          ctx.lineWidth = isCurrent ? 1.8 : 1.2;
          ctx.stroke();
          if (isCurrent) {
            this._drawCallout(ctx, sx, sy - 14, `VIA ${st.fromLayer}→${st.toLayer}`, '#fef08a', '#0f172a');
          }
        } else if (st.type === 'pad') {
          const [sx, sy] = this.w2s(st.x, st.y);
          const pulse = isCurrent ? 2.6 + Math.sin(this._animPhase * 6) * 1.4 : 1.2;
          ctx.beginPath(); ctx.arc(sx, sy, 4.5 + pulse, 0, Math.PI * 2);
          ctx.strokeStyle = isCurrent ? '#34d399' : '#38bdf8';
          ctx.lineWidth = isCurrent ? 1.8 : 1.3;
          ctx.stroke();
          if (isCurrent) {
            this._drawCallout(ctx, sx, sy - 15, `${st.ref}.${st.num} [${st.pinName}]`, '#34d399', '#0f172a');
          }
        }
      }
      ctx.restore();
    }

    _drawNeighborRadars(ctx) {
      ctx.save();
      for (let i = 0; i < this.neighborRadars.length; i++) {
        const nb = this.neighborRadars[i];
        const [x1, y1] = this.w2s(nb.x1, nb.y1);
        const [x2, y2] = this.w2s(nb.x2, nb.y2);
        const col = i === 0 ? '#f87171' : '#fbbf24';
        ctx.strokeStyle = col;
        ctx.lineWidth = 2.0;
        ctx.setLineDash([4, 3]);
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = col;
        ctx.beginPath(); ctx.arc(x1, y1, 3.5, 0, Math.PI * 2); ctx.fill();
        ctx.beginPath(); ctx.arc(x2, y2, 3.5, 0, Math.PI * 2); ctx.fill();
        const mx = (x1 + x2) * 0.5, my = (y1 + y2) * 0.5;
        this._drawCallout(ctx, mx, my - 12 - i * 16, `${nb.distMm.toFixed(3)}mm ↔ ${nb.otherNet}`, col, '#0f172a');
      }
      ctx.restore();
    }

    _drawMultimeterOverlay(ctx, b) {
      const st = this.dmmState;
      if (!st) return;
      ctx.save();
      // Conductive current flow lines
      if (st.currentLines && st.currentLines.length) {
        ctx.lineCap = 'round';
        for (const seg of st.currentLines) {
          const [x1, y1] = this.w2s(seg.x1, seg.y1);
          const [x2, y2] = this.w2s(seg.x2, seg.y2);
          ctx.strokeStyle = st.beepActive ? 'rgba(52, 211, 153, 0.28)' : 'rgba(251, 191, 36, 0.25)';
          ctx.lineWidth = 2.6;
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();

          ctx.strokeStyle = st.beepActive ? '#34d399' : '#fbbf24';
          ctx.lineWidth = 1.2;
          ctx.setLineDash([6, 5]);
          ctx.lineDashOffset = -this._animPhase * 46;
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
          ctx.setLineDash([]);
        }
      }
      // Highlight components in current path
      if (st.currentCompIds && st.currentCompIds.size) {
        for (const c of b.components) {
          if (!st.currentCompIds.has(c.id)) continue;
          const [x0, y0, x1, y1] = c.bbox;
          const [sx0, sy0] = this.w2s(x0, y1);
          const [sx1, sy1] = this.w2s(x1, y0);
          ctx.strokeStyle = '#34d399';
          ctx.lineWidth = 2.2;
          ctx.strokeRect(Math.min(sx0, sx1) - 3, Math.min(sy0, sy1) - 3, Math.abs(sx1 - sx0) + 6, Math.abs(sy1 - sy0) + 6);
        }
      }
      // Red & Black physical probe needles
      const drawProbe = (padIdx, color, label) => {
        if (padIdx == null || !b.pads[padIdx]) return;
        const p = b.pads[padIdx];
        const [sx, sy] = this.w2s(p.x, p.y);
        // Probe needle shadow & shaft
        ctx.beginPath(); ctx.arc(sx, sy, 9, 0, Math.PI * 2);
        ctx.fillStyle = hexToRgba(color, 0.25); ctx.fill();
        ctx.strokeStyle = color; ctx.lineWidth = 2.5; ctx.stroke();
        ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(sx + 18, sy - 26);
        ctx.strokeStyle = color; ctx.lineWidth = 4; ctx.lineCap = 'round'; ctx.stroke();
        ctx.beginPath(); ctx.arc(sx, sy, 3.2, 0, Math.PI * 2);
        ctx.fillStyle = '#ffffff'; ctx.fill();
        this._drawCallout(ctx, sx + 22, sy - 30, `${label} ${p.ref}.${p.num}`, color, '#ffffff');
      };
      drawProbe(st.redPadIdx, '#ef4444', '🔴');
      drawProbe(st.blackPadIdx, '#475569', '⚫');
      ctx.restore();
    }

    _drawSmartLabels(ctx, b, isolated, dim) {
      const labelBg = getCssVar('--label-bg') || 'rgba(15,20,27,0.86)';
      const labelFg = getCssVar('--label-fg') || '#e2e8f0';
      const accentCol = getCssVar('--accent') || '#38bdf8';
      const okCol = getCssVar('--ok') || '#34d399';
      const warnCol = getCssVar('--warn') || '#fbbf24';
      const mutedCol = getCssVar('--text-muted') || '#94a3b8';
      const placed = []; // [x0, y0, x1, y1] screen boxes for collision avoidance
      const canPlace = (x, y, w, h) => {
        const bx0 = x - w * 0.5 - 2, by0 = y - h * 0.5 - 2, bx1 = x + w * 0.5 + 2, by1 = y + h * 0.5 + 2;
        for (let i = 0; i < placed.length; i++) {
          const p = placed[i];
          if (!(bx1 < p[0] || bx0 > p[2] || by1 < p[1] || by0 > p[3])) return false;
        }
        placed.push([bx0, by0, bx1, by1]);
        return true;
      };

      ctx.save();
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';

      // Sort priority: active components first, then ICs/Connectors/MOSFETs, then passives
      const prio = c => {
        const isAct = this.activeCompIds.has(c.id) || (isolated && c.padIds.some(pid => this.activeNets.has(b.pads[pid].net)));
        if (isAct) return 0;
        if (c.kind === 'IC' || c.kind === 'J') return 1;
        if (c.kind === 'Q' || c.kind === 'L' || c.kind === 'TVS') return 2;
        return 3;
      };
      const sortedComps = b.components.slice().sort((a, b2) => prio(a) - prio(b2));

      for (const c of sortedComps) {
        const pRank = prio(c);
        const isAct = pRank === 0;
        if (isolated && !isAct && dim < 0.12) continue;
        if (!isAct && pRank === 3 && this.zoom < 13) continue;
        if (!isAct && pRank === 2 && this.zoom < 8) continue;

        const [x0, y0, x1, y1] = c.bbox;
        const [sx, sy] = this.w2s((x0 + x1) * 0.5, (y0 + y1) * 0.5);
        if (sx < -60 || sx > this.wCss + 60 || sy < -40 || sy > this.hCss + 40) continue;

        const showVal = isAct || this.zoom >= 11;
        const showFp = isAct && this.zoom >= 16;
        const line1 = c.ref;
        const line2 = showVal ? (showFp ? `${c.shortLabel} · ${c.fp}` : c.shortLabel) : '';

        ctx.font = isAct ? '700 11px var(--font-mono)' : '600 10px var(--font-mono)';
        const w1 = ctx.measureText(line1).width;
        ctx.font = '500 9.5px var(--font-mono)';
        const w2 = line2 ? ctx.measureText(line2).width : 0;
        const bw = Math.max(w1, w2) + 8;
        const bh = line2 ? 24 : 14;

        // Avoid cluttering even active component labels when many parts are active (e.g. IC ecosystem at overview zoom)
        if (!(isAct && this.activeCompIds.size <= 4) && !canPlace(sx, sy, bw, bh)) continue;
        if (isAct && this.activeCompIds.size <= 4) placed.push([sx - bw * 0.5, sy - bh * 0.5, sx + bw * 0.5, sy + bh * 0.5]);

        ctx.globalAlpha = isAct ? 0.98 : (isolated ? Math.max(0.3, dim * 1.4) : 0.88);
        ctx.fillStyle = labelBg;
        this._roundRect(ctx, sx - bw * 0.5, sy - bh * 0.5, bw, bh, 4);
        ctx.fill();
        ctx.strokeStyle = isAct ? accentCol : 'rgba(148,163,184,0.35)';
        ctx.lineWidth = isAct ? 1.3 : 0.7;
        ctx.stroke();

        ctx.font = isAct ? '700 11px var(--font-mono)' : '600 10px var(--font-mono)';
        ctx.fillStyle = isAct ? accentCol : labelFg;
        ctx.fillText(line1, sx, line2 ? sy - 5 : sy);
        if (line2) {
          ctx.font = '500 9.5px var(--font-mono)';
          ctx.fillStyle = isAct ? okCol : mutedCol;
          ctx.fillText(line2, sx, sy + 6);
        }
      }

      // Tier 3: Pad functional Pin Names — strict anti-collision so QFN pins never pile up at low zoom!
      const focusedFewNets = isolated && this.activeNets.size > 0 && this.activeNets.size <= 3;
      if (this.zoom >= 22 || focusedFewNets || this.activePadIdx != null) {
        ctx.font = '700 9.5px var(--font-mono)';
        for (const p of b.pads) {
          const isClicked = p.idx === this.activePadIdx;
          const onActNet = this.activeNets.has(p.net);
          const onActComp = Boolean(p.compId && this.activeCompIds.has(p.compId));
          if (!isClicked) {
            if (focusedFewNets && !onActNet) continue;
            if (!focusedFewNets && this.zoom < 24) continue;
            if (isolated && !onActNet && !onActComp) continue;
          }
          const [sx, sy] = this.w2s(p.x, p.y);
          if (sx < -40 || sx > this.wCss + 40 || sy < -30 || sy > this.hCss + 30) continue;
          const txt = p.pinName && p.pinName !== p.num ? `${p.num}·${p.pinName}` : p.num;
          const tw = ctx.measureText(txt).width + 6;
          if (!isClicked && !canPlace(sx, sy, tw, 13)) continue;
          ctx.globalAlpha = 0.96;
          ctx.fillStyle = isClicked ? '#fef08a' : labelBg;
          this._roundRect(ctx, sx - tw * 0.5, sy - 6.5, tw, 13, 3);
          ctx.fill();
          ctx.strokeStyle = onActNet ? warnCol : 'rgba(148,163,184,0.35)';
          ctx.lineWidth = 0.8;
          ctx.stroke();
          ctx.fillStyle = isClicked ? '#0f172a' : (onActNet ? warnCol : labelFg);
          ctx.fillText(txt, sx, sy);
        }
      }
      ctx.restore();
    }

    _drawCaliper(ctx) {
      const c = this.caliper;
      const [x1, y1] = this.w2s(c.x1, c.y1);
      const [x2, y2] = this.w2s(c.x2, c.y2);
      const dx = c.x2 - c.x1, dy = c.y2 - c.y1, d = Math.hypot(dx, dy);
      ctx.save();
      ctx.strokeStyle = '#38bdf8'; ctx.lineWidth = 1.8;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      ctx.strokeStyle = 'rgba(56,189,248,0.45)'; ctx.setLineDash([4, 3]); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y1); ctx.lineTo(x2, y2); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = '#38bdf8';
      ctx.beginPath(); ctx.arc(x1, y1, 4, 0, Math.PI * 2); ctx.fill();
      ctx.beginPath(); ctx.arc(x2, y2, 4, 0, Math.PI * 2); ctx.fill();
      const lbl = `D=${d.toFixed(3)}mm (${(d / 0.0254).toFixed(1)}mil) | ΔX=${Math.abs(dx).toFixed(2)} ΔY=${Math.abs(dy).toFixed(2)}`;
      this._drawCallout(ctx, (x1 + x2) * 0.5, (y1 + y2) * 0.5 - 16, lbl, '#38bdf8', '#0f172a');
      ctx.restore();
    }

    _drawCallout(ctx, x, y, text, bg, fg) {
      ctx.save();
      ctx.font = '700 10.5px var(--font-mono)';
      const w = ctx.measureText(text).width + 10, h = 18;
      ctx.fillStyle = bg;
      this._roundRect(ctx, x - w * 0.5, y - h * 0.5, w, h, 4);
      ctx.fill();
      ctx.fillStyle = fg;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(text, x, y);
      ctx.restore();
    }

    _roundRect(ctx, x, y, w, h, r) {
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.arcTo(x + w, y, x + w, y + h, r);
      ctx.arcTo(x + w, y + h, x, y + h, r);
      ctx.arcTo(x, y + h, x, y, r);
      ctx.arcTo(x, y, x + w, y, r);
      ctx.closePath();
    }

    /**
     * Render a locked-scale, optionally rotation-aligned micro-view onto a secondary canvas
     * for Mode B 2x2 Split-Zoom Reuse Circuit Comparison!
     */
    renderSubView(targetCanvas, opts) {
      const b = this.board;
      if (!b || !targetCanvas) return;
      const rect = targetCanvas.parentElement.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(120, Math.floor(rect.width)), h = Math.max(120, Math.floor(rect.height));
      targetCanvas.width = Math.floor(w * dpr);
      targetCanvas.height = Math.floor(h * dpr);
      const ctx = targetCanvas.getContext('2d');
      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.fillStyle = getCssVar('--canvas-bg') || '#0c1016';
      ctx.fillRect(0, 0, w, h);

      const { cx, cy, zoom, rotDeg = 0, highlightNets = new Set(), highlightComps = new Set() } = opts;
      const rad = rotDeg * Math.PI / 180;
      const cosR = Math.cos(rad), sinR = Math.sin(rad);
      const toS = (wx, wy) => {
        const dx = wx - cx, dy = wy - cy;
        const rx = dx * cosR - dy * sinR;
        const ry = dx * sinR + dy * cosR;
        return [w * 0.5 + rx * zoom, h * 0.5 - ry * zoom];
      };
      const traceP = (pts) => {
        if (!pts || pts.length < 2) return;
        const [x0, y0] = toS(pts[0][0], pts[0][1]);
        ctx.moveTo(x0, y0);
        for (let i = 1; i < pts.length; i++) {
          const [xi, yi] = toS(pts[i][0], pts[i][1]);
          ctx.lineTo(xi, yi);
        }
      };

      // Faint context traces
      ctx.lineCap = 'round';
      for (const ln of b.lines) {
        const isAct = highlightNets.has(ln.net);
        if (isAct) continue;
        const [x1, y1] = toS(ln.x1, ln.y1), [x2, y2] = toS(ln.x2, ln.y2);
        if ((x1 < -40 && x2 < -40) || (x1 > w + 40 && x2 > w + 40) || (y1 < -40 && y2 < -40) || (y1 > h + 40 && y2 > h + 40)) continue;
        ctx.strokeStyle = 'rgba(148,163,184,0.12)';
        ctx.lineWidth = Math.max(0.8, ln.w * zoom);
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      }

      // Context + active component bodies
      for (const c of b.components) {
        const isAct = highlightComps.has(c.id) || c.padIds.some(pid => highlightNets.has(b.pads[pid].net));
        const [sx, sy] = toS(c.x, c.y);
        if (sx < -80 || sx > w + 80 || sy < -80 || sy > h + 80) continue;
        ctx.strokeStyle = isAct ? '#38bdf8' : 'rgba(148,163,184,0.22)';
        ctx.fillStyle = isAct ? 'rgba(56,189,248,0.12)' : 'rgba(30,41,59,0.25)';
        ctx.lineWidth = isAct ? 1.4 : 0.7;
        for (const poly of (c.bodyPolys.length ? c.bodyPolys : c.silkPolys)) {
          ctx.beginPath(); traceP(poly); ctx.closePath(); ctx.fill(); ctx.stroke();
        }
      }

      // Highlighted traces on top
      for (const ln of b.lines) {
        if (!highlightNets.has(ln.net)) continue;
        const ly = this.layerMap.get(ln.layer);
        const col = ly ? ly.color : '#38bdf8';
        const [x1, y1] = toS(ln.x1, ln.y1), [x2, y2] = toS(ln.x2, ln.y2);
        ctx.strokeStyle = hexToRgba(col, 0.3);
        ctx.lineWidth = Math.max(3, ln.w * zoom) + 4;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
        ctx.strokeStyle = col;
        ctx.lineWidth = Math.max(2.2, ln.w * zoom);
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
      }

      // Highlighted vias
      for (const v of b.vias) {
        if (!highlightNets.has(v.net)) continue;
        const [sx, sy] = toS(v.x, v.y);
        const ro = Math.max(3, v.d * 0.5 * zoom);
        ctx.beginPath(); ctx.arc(sx, sy, ro, 0, Math.PI * 2);
        ctx.fillStyle = '#fbbf24'; ctx.fill();
        ctx.beginPath(); ctx.arc(sx, sy, ro * 0.48, 0, Math.PI * 2);
        ctx.fillStyle = '#0c1016'; ctx.fill();
      }

      // Highlighted pads + crisp labels
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      for (const p of b.pads) {
        const isAct = highlightNets.has(p.net);
        const [sx, sy] = toS(p.x, p.y);
        if (sx < -40 || sx > w + 40 || sy < -40 || sy > h + 40) continue;
        ctx.beginPath(); traceP(p.poly); ctx.closePath();
        ctx.fillStyle = isAct ? '#fbbf24' : 'rgba(148,163,184,0.18)';
        ctx.fill();
        if (isAct) {
          ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 1.2; ctx.stroke();
        }
      }

      // Component value labels for active parts in split view
      ctx.font = '700 10px var(--font-mono)';
      for (const c of b.components) {
        if (!(highlightComps.has(c.id) || c.padIds.some(pid => highlightNets.has(b.pads[pid].net)))) continue;
        const [sx, sy] = toS(c.x, c.y);
        if (sx < 10 || sx > w - 10 || sy < 24 || sy > h - 10) continue;
        this._drawCallout(ctx, sx, sy, `${c.ref} (${c.shortLabel})`, 'rgba(15,20,27,0.88)', '#e2e8f0');
      }

      ctx.restore();
    }
  }

  function pointSegDist(px, py, x1, y1, x2, y2) {
    const dx = x2 - x1, dy = y2 - y1;
    const len2 = dx * dx + dy * dy;
    if (len2 < 1e-12) return Math.hypot(px - x1, py - y1);
    const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / len2));
    return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
  }

  global.PCBRenderer = PCBRenderer;
  global.pcbGeom = { pointSegDist };
})(window);
