/**
 * True Nodal-Analysis Virtual Digital Multimeter Engine for PCB X-Ray Audit Studio.
 * Performs real physical calculations from .epcb2 geometry + embedded DEVICE specs:
 *   1. Continuity Beep: Dijkstra shortest physical copper/via resistance (2oz/1oz) OR low-R bridge (<50Ω)
 *   2. Resistance (Ω): Full-board Kirchhoff nodal admittance matrix solver (G * V = I) for true
 *      series/parallel in-circuit resistance + transparent branch breakdown
 *   3. Diode Voltage Drop (⎓ Vf): Polarity-sensitive 1mA / 3.0V open-circuit iterative solver
 *      modeling Schottky (B16WS/BAT54), Silicon (1N4148), TVS (SMBJ), MOSFET body diode (S->D),
 *      plus explicit IC internal ESD clamp advisory
 *   4. Capacitance (F): Direct parallel capacitance summation + parallel-leakage advisory
 *   5. Auto Cold-Test Guide: Finds best large physical probing pads for VBAT/12V/5V/3V3/Phase vs GND
 */
(function (global) {
  'use strict';

  const RHO_CU = 1.72e-8; // Ohm * m at 25C
  const OZ_TO_M = 35e-6;  // 1 oz copper = 35 um
  const BOARD_THICK_M = 1.6e-3;
  const VIA_WALL_M = 20e-6;

  // WebAudio gentle multimeter continuity buzzer
  class BuzzerAudio {
    constructor() {
      this.ctx = null;
      this.muted = false;
    }
    beep(durationMs = 240, freq = 2680) {
      if (this.muted) return;
      try {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        if (!this.ctx) this.ctx = new AC();
        if (this.ctx.state === 'suspended') this.ctx.resume();
        const osc = this.ctx.createOscillator();
        const gain = this.ctx.createGain();
        osc.type = 'sine';
        osc.frequency.value = freq;
        const now = this.ctx.currentTime;
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime(0.08, now + 0.015);
        gain.gain.setValueAtTime(0.08, now + durationMs / 1000 - 0.03);
        gain.gain.exponentialRampToValueAtTime(0.0005, now + durationMs / 1000);
        osc.connect(gain);
        gain.connect(this.ctx.destination);
        osc.start(now);
        osc.stop(now + durationMs / 1000);
      } catch (_) {}
    }
  }

  function formatOhm(r) {
    if (r == null || !isFinite(r) || r >= 2e7) return 'OL';
    if (r < 1) return `${(r * 1000).toFixed(1)} mΩ`;
    if (r < 100) return `${r.toFixed(2)} Ω`;
    if (r < 1000) return `${r.toFixed(1)} Ω`;
    if (r < 1e5) return `${(r / 1000).toFixed(2)} kΩ`;
    if (r < 1e6) return `${(r / 1000).toFixed(1)} kΩ`;
    return `${(r / 1e6).toFixed(2)} MΩ`;
  }

  function formatCap(c) {
    if (c == null || !isFinite(c) || c <= 0) return '0.0 pF';
    if (c < 1e-9) return `${(c * 1e12).toFixed(1)} pF`;
    if (c < 1e-6) return `${(c * 1e9).toFixed(1)} nF`;
    if (c < 1e-3) return `${(c * 1e6).toFixed(2)} µF`;
    return `${(c * 1e3).toFixed(2)} mF`;
  }

  /**
   * Shortest physical copper resistance path between two pads on the SAME net (Dijkstra).
   */
  function computeSameNetCopperPath(board, padA, padB, ozScale = 1.0) {
    if (padA.idx === padB.idx) return { rOhm: 0.001, segs: [], note: '同一焊盘' };
    const ni = board.nets[padA.net];
    if (!ni) return { rOhm: 0.01, segs: [], note: '同网络' };

    const ozByLayer = new Map(board.meta.layers.map(l => [l.id, (l.oz || 1.0) * ozScale]));
    const nodes = [];
    const addNode = (x, y, layer, tol = 0.16) => {
      for (let i = 0; i < nodes.length; i++) {
        const nd = nodes[i];
        if ((nd.layer === layer || nd.layer === 12 || layer === 12) && Math.hypot(nd.x - x, nd.y - y) <= tol) return nd;
      }
      const nd = { id: nodes.length, x, y, layer, adj: [] };
      nodes.push(nd);
      return nd;
    };

    const nA = { id: nodes.length, x: padA.x, y: padA.y, layer: padA.layer, adj: [] }; nodes.push(nA);
    const nB = { id: nodes.length, x: padB.x, y: padB.y, layer: padB.layer, adj: [] }; nodes.push(nB);

    const viaHubs = [];
    for (const vi of ni.viaIds) {
      const v = board.vias[vi];
      const hub = { id: nodes.length, x: v.x, y: v.y, layer: 0, via: v, adj: [] };
      nodes.push(hub);
      viaHubs.push(hub);
      const rVia = RHO_CU * BOARD_THICK_M / (Math.PI * Math.max(0.15e-3, v.hole * 1e-3) * VIA_WALL_M);
      if (Math.hypot(v.x - padA.x, v.y - padA.y) <= Math.max(padA.w, padA.h) * 0.6 + v.d * 0.5) {
        nA.adj.push({ to: hub.id, r: rVia, seg: null });
        hub.adj.push({ to: nA.id, r: rVia, seg: null });
      }
      if (Math.hypot(v.x - padB.x, v.y - padB.y) <= Math.max(padB.w, padB.h) * 0.6 + v.d * 0.5) {
        nB.adj.push({ to: hub.id, r: rVia, seg: null });
        hub.adj.push({ to: nB.id, r: rVia, seg: null });
      }
    }

    const matchAnchor = (x, y, layer, w) => {
      let bestNd = null, bestD = Infinity;
      for (const vh of viaHubs) {
        const d = Math.hypot(x - vh.x, y - vh.y);
        if (d <= vh.via.d * 0.5 + w * 0.5 + 0.05 && d < bestD) { bestD = d; bestNd = vh; }
      }
      for (const [p, nd] of [[padA, nA], [padB, nB]]) {
        if (p.layer !== layer && p.layer !== 12) continue;
        const hit = (global.ChainEngine && global.ChainEngine.pointInsidePadPolyOrBox)
          ? global.ChainEngine.pointInsidePadPolyOrBox(p, x, y, w * 0.5 + 0.04)
          : Math.hypot(x - p.x, y - p.y) <= Math.max(p.w, p.h) * 0.5 + w * 0.5 + 0.04;
        if (hit) {
          const d = Math.hypot(x - p.x, y - p.y);
          if (d < bestD) { bestD = d; bestNd = nd; }
        }
      }
      if (bestNd) return bestNd;
      return addNode(x, y, layer, Math.max(0.12, w * 0.65));
    };

    const rawLines = ni.lineIds.map(i => board.lines[i]);
    const netPads = ni.padIds.map(i => board.pads[i]);
    const netVias = ni.viaIds.map(i => board.vias[i]);
    const splitLines = (global.ChainEngine && global.ChainEngine.splitSegmentsAtAnchors)
      ? global.ChainEngine.splitSegmentsAtAnchors(rawLines, netPads, netVias)
      : rawLines;

    for (const ln of splitLines) {
      const lenM = Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1) * 1e-3;
      const wM = Math.max(0.08e-3, ln.w * 1e-3);
      const tM = (ozByLayer.get(ln.layer) || 1.0) * OZ_TO_M;
      const rSeg = Math.max(1e-5, RHO_CU * lenM / (wM * tM));
      const u = matchAnchor(ln.x1, ln.y1, ln.layer, ln.w);
      const v = matchAnchor(ln.x2, ln.y2, ln.layer, ln.w);
      if (u.id !== v.id) {
        const seg = { x1: ln.x1, y1: ln.y1, x2: ln.x2, y2: ln.y2, layer: ln.layer };
        u.adj.push({ to: v.id, r: rSeg, seg });
        v.adj.push({ to: u.id, r: rSeg, seg });
      }
    }

    // Dijkstra from nA to nB
    const dist = new Float64Array(nodes.length).fill(Infinity);
    const prev = new Int32Array(nodes.length).fill(-1);
    const prevSeg = new Array(nodes.length).fill(null);
    const used = new Uint8Array(nodes.length);
    dist[nA.id] = 0;

    for (let it = 0; it < nodes.length; it++) {
      let u = -1, best = Infinity;
      for (let i = 0; i < nodes.length; i++) if (!used[i] && dist[i] < best) { best = dist[i]; u = i; }
      if (u < 0 || u === nB.id) break;
      used[u] = 1;
      for (const e of nodes[u].adj) {
        if (dist[u] + e.r < dist[e.to]) {
          dist[e.to] = dist[u] + e.r;
          prev[e.to] = u;
          prevSeg[e.to] = e.seg;
        }
      }
    }

    if (isFinite(dist[nB.id])) {
      const segs = [];
      let cur = nB.id;
      while (cur !== -1 && cur !== nA.id) {
        if (prevSeg[cur]) segs.push(prevSeg[cur]);
        cur = prev[cur];
      }
      segs.reverse();
      return { rOhm: dist[nB.id] + 0.002, segs, note: `实测铜皮路径 (${segs.length} 段走线)` };
    }

    // Connected via poured ground/power plane or heavy copper bar
    const straightMm = Math.hypot(padA.x - padB.x, padA.y - padB.y);
    const rPlane = Math.max(0.002, straightMm * 0.00025); // ~0.25 mΩ/mm sheet estimate on solid 2oz/1oz plane
    return {
      rOhm: rPlane,
      segs: [{ x1: padA.x, y1: padA.y, x2: padB.x, y2: padB.y, layer: padA.layer }],
      note: `经完整铜皮/铺铜平面直连 (直线 ${straightMm.toFixed(1)}mm)`,
    };
  }

  /**
   * Extract all two-terminal resistive, capacitive, diode, and MOSFET body-diode branches
   * across the entire board netlist.
   */
  function buildCircuitGraph(board) {
    const resistors = []; // { comp, netA, netB, rOhm, note }
    const caps = [];      // { comp, netA, netB, cFarad }
    const diodes = [];    // { comp, anodeNet, cathodeNet, vf, kindLabel }
    const icNets = new Map(); // net -> [comp.ref]

    for (const c of board.components) {
      const cpads = c.padIds.map(i => board.pads[i]);
      if (c.kind === 'IC') {
        for (const p of cpads) {
          if (!p.net) continue;
          if (!icNets.has(p.net)) icNets.set(p.net, new Set());
          icNets.get(p.net).add(`${c.ref}.${p.num}(${p.pinName})`);
        }
        continue;
      }
      if ((c.kind === 'R' || c.kind === 'NTC' || c.kind === 'L') && c.elec.rOhm != null && c.elec.rOhm > 0) {
        const nets = Array.from(new Set(cpads.map(p => p.net).filter(Boolean)));
        if (nets.length === 2) {
          resistors.push({
            comp: c, netA: nets[0], netB: nets[1], rOhm: c.elec.rOhm,
            note: c.kind === 'L' ? `${c.ref} 电感直流阻(DCR≈${formatOhm(c.elec.rOhm)})` : `${c.ref} (${c.value})`,
          });
        }
      } else if (c.kind === 'C' && c.elec.cFarad != null) {
        const nets = Array.from(new Set(cpads.map(p => p.net).filter(Boolean)));
        if (nets.length === 2) {
          caps.push({ comp: c, netA: nets[0], netB: nets[1], cFarad: c.elec.cFarad });
        }
      } else if ((c.kind === 'D' || c.kind === 'TVS') && c.elec.anodePin && c.elec.cathodePin) {
        const pa = cpads.find(p => p.num === c.elec.anodePin);
        const pk = cpads.find(p => p.num === c.elec.cathodePin);
        if (pa && pk && pa.net && pk.net && pa.net !== pk.net) {
          diodes.push({
            comp: c, anodeNet: pa.net, cathodeNet: pk.net, vf: c.elec.vf || 0.62,
            kindLabel: `${c.ref} (${c.value} ${c.elec.diodeType})`,
          });
        }
      } else if (c.kind === 'Q' && c.elec.mosS && c.elec.mosD) {
        const ps = cpads.find(p => c.elec.mosS.includes(p.num) && p.net);
        const pd = cpads.find(p => c.elec.mosD.includes(p.num) && p.net);
        if (ps && pd && ps.net !== pd.net) {
          diodes.push({
            comp: c, anodeNet: ps.net, cathodeNet: pd.net, vf: c.elec.vf || 0.52,
            kindLabel: `${c.ref} MOS体二极管 (S→D)`,
          });
        }
      }
    }
    return { resistors, caps, diodes, icNets };
  }

  /**
   * Dense Gaussian elimination with partial pivoting for small/medium nodal matrix G * V = rhs.
   */
  function solveLinearSystem(A, b) {
    const n = b.length;
    const M = A.map((row, i) => {
      const r = new Float64Array(n + 1);
      r.set(row);
      r[n] = b[i];
      return r;
    });
    for (let col = 0; col < n; col++) {
      let pivot = col, maxAbs = Math.abs(M[col][col]);
      for (let r = col + 1; r < n; r++) {
        const v = Math.abs(M[r][col]);
        if (v > maxAbs) { maxAbs = v; pivot = r; }
      }
      if (maxAbs < 1e-18) return null;
      if (pivot !== col) { const tmp = M[col]; M[col] = M[pivot]; M[pivot] = tmp; }
      const diag = M[col][col];
      for (let r = col + 1; r < n; r++) {
        const f = M[r][col] / diag;
        if (Math.abs(f) < 1e-18) continue;
        for (let c = col; c <= n; c++) M[r][c] -= f * M[col][c];
      }
    }
    const x = new Float64Array(n);
    for (let i = n - 1; i >= 0; i--) {
      let s = M[i][n];
      for (let c = i + 1; c < n; c++) s -= M[i][c] * x[c];
      x[i] = s / M[i][i];
    }
    return x;
  }

  /**
   * Solve full-board passive DC nodal resistance between `netRed` and `netBlk`.
   * Also optionally activates forward-biased diodes/MOS body diodes when `includeDiodes` is true!
   */
  function solveNodalNetwork(graph, netRed, netBlk, { includeDiodes = false, iTestA = 1e-3, vOpen = 3.0 } = {}) {
    if (!netRed || !netBlk) return { rOhm: Infinity, vDrop: vOpen, branches: [], compIds: new Set() };
    if (netRed === netBlk) return { rOhm: 0, vDrop: 0, branches: [], compIds: new Set() };

    // Collect connected component of nets reachable from netRed using resistors (+ diodes if enabled)
    const adj = new Map();
    const addAdj = (u, v) => { (adj.get(u) || adj.set(u, []).get(u)).push(v); (adj.get(v) || adj.set(v, []).get(v)).push(u); };
    for (const r of graph.resistors) addAdj(r.netA, r.netB);
    if (includeDiodes) for (const d of graph.diodes) addAdj(d.anodeNet, d.cathodeNet);

    const visited = new Set([netRed]);
    const q = [netRed];
    while (q.length) {
      const u = q.shift();
      for (const v of (adj.get(u) || [])) {
        if (!visited.has(v)) { visited.add(v); q.push(v); }
      }
    }
    if (!visited.has(netBlk)) {
      return { rOhm: Infinity, vDrop: vOpen, branches: [], compIds: new Set() };
    }

    // Index all nets in component EXCEPT netBlk (which is pinned to V = 0 V reference)
    const netList = Array.from(visited).filter(n => n !== netBlk);
    const idxOf = new Map(netList.map((n, i) => [n, i]));
    const N = netList.length;
    const redIdx = idxOf.get(netRed);

    const subRes = graph.resistors.filter(r => visited.has(r.netA) && visited.has(r.netB));
    const subDio = includeDiodes ? graph.diodes.filter(d => visited.has(d.anodeNet) && visited.has(d.cathodeNet)) : [];

    // Iterative piecewise-linear solver for diodes with cycle detection & well-conditioned 1 GΩ regularization
    let dioOn = new Uint8Array(subDio.length);
    let V = new Float64Array(N);
    const R_ON = 12.0; // Diode incremental resistance at ~1mA
    const seenStates = new Set();

    const maxIter = includeDiodes && subDio.length ? 12 : 1;
    for (let iter = 0; iter < maxIter; iter++) {
      const stateKey = dioOn.join('');
      seenStates.add(stateKey);
      const G = Array.from({ length: N }, () => new Float64Array(N));
      const rhs = new Float64Array(N);
      for (let i = 0; i < N; i++) G[i][i] = 1e-9; // 1 GΩ leakage keeps condition number 1000x healthier with 1mΩ shunts

      for (const r of subRes) {
        const g = 1.0 / Math.max(1e-5, r.rOhm);
        const ia = idxOf.get(r.netA), ib = idxOf.get(r.netB);
        if (ia !== undefined) G[ia][ia] += g;
        if (ib !== undefined) G[ib][ib] += g;
        if (ia !== undefined && ib !== undefined) { G[ia][ib] -= g; G[ib][ia] -= g; }
      }

      for (let k = 0; k < subDio.length; k++) {
        if (!dioOn[k]) continue;
        const d = subDio[k];
        const g = 1.0 / R_ON;
        const ia = idxOf.get(d.anodeNet), ik = idxOf.get(d.cathodeNet);
        if (ia !== undefined) { G[ia][ia] += g; rhs[ia] += g * d.vf; }
        if (ik !== undefined) { G[ik][ik] += g; rhs[ik] -= g * d.vf; }
        if (ia !== undefined && ik !== undefined) { G[ia][ik] -= g; G[ik][ia] -= g; }
      }

      rhs[redIdx] += iTestA;
      const sol = solveLinearSystem(G, rhs);
      if (!sol || !isFinite(sol[redIdx])) return { rOhm: Infinity, vDrop: vOpen, branches: [], compIds: new Set() };
      V = sol;

      if (!includeDiodes || !subDio.length) break;
      const nextOn = new Uint8Array(dioOn);
      let changed = false;
      for (let k = 0; k < subDio.length; k++) {
        const d = subDio[k];
        const va = d.anodeNet === netBlk ? 0 : V[idxOf.get(d.anodeNet)];
        const vk = d.cathodeNet === netBlk ? 0 : V[idxOf.get(d.cathodeNet)];
        const scale = V[redIdx] > vOpen ? (vOpen / Math.max(1e-9, V[redIdx])) : 1.0;
        const vFwd = (va - vk) * scale;
        const shouldBeOn = dioOn[k] ? (vFwd > d.vf - 0.025) : (vFwd > d.vf + 0.015);
        if (shouldBeOn !== Boolean(dioOn[k])) { nextOn[k] = shouldBeOn ? 1 : 0; changed = true; }
      }
      if (!changed || seenStates.has(nextOn.join(''))) break;
      dioOn = nextOn;
    }

    const vRed = Math.max(0, V[redIdx]);
    const rEq = vRed / iTestA;
    if (rEq >= 5e7) return { rOhm: Infinity, vDrop: vOpen, branches: [], compIds: new Set() };

    // Extract top current-carrying branches for transparent engineering breakdown!
    const contrib = [];
    const compIds = new Set();
    for (const r of subRes) {
      const va = r.netA === netBlk ? 0 : V[idxOf.get(r.netA)];
      const vb = r.netB === netBlk ? 0 : V[idxOf.get(r.netB)];
      const iBranch = Math.abs(va - vb) / Math.max(1e-5, r.rOhm);
      const pct = (iBranch / iTestA) * 100;
      if (pct >= 1.0) {
        contrib.push({ label: r.note, detail: `${r.netA} ↔ ${r.netB}`, pct: Math.min(100, Math.round(pct)), compId: r.comp.id });
        compIds.add(r.comp.id);
      }
    }
    for (let k = 0; k < subDio.length; k++) {
      if (!dioOn[k]) continue;
      const d = subDio[k];
      const va = d.anodeNet === netBlk ? 0 : V[idxOf.get(d.anodeNet)];
      const vb = d.cathodeNet === netBlk ? 0 : V[idxOf.get(d.cathodeNet)];
      const iBranch = Math.max(0, (va - vb - d.vf) / R_ON);
      const pct = (iBranch / iTestA) * 100;
      if (pct >= 1.0) {
        contrib.push({ label: `${d.kindLabel} [导通 Vf≈${d.vf}V]`, detail: `${d.anodeNet} → ${d.cathodeNet}`, pct: Math.min(100, Math.round(pct)), compId: d.comp.id });
        compIds.add(d.comp.id);
      }
    }
    contrib.sort((a, b) => b.pct - a.pct);

    return { rOhm: rEq, vDrop: vRed, branches: contrib.slice(0, 6), compIds };
  }

  /**
   * Build physical component-hopping visualization lines from padRed -> conducting components -> padBlk.
   */
  function buildConductingPathLines(board, padRed, padBlk, compIds) {
    if (!compIds || !compIds.size) return [{ x1: padRed.x, y1: padRed.y, x2: padBlk.x, y2: padBlk.y, layer: 1 }];
    const comps = board.components.filter(c => compIds.has(c.id)).slice(0, 4);
    if (!comps.length) return [{ x1: padRed.x, y1: padRed.y, x2: padBlk.x, y2: padBlk.y, layer: 1 }];
    const segs = [];
    for (const c of comps) {
      segs.push({ x1: padRed.x, y1: padRed.y, x2: c.x, y2: c.y, layer: 1 });
      segs.push({ x1: c.x, y1: c.y, x2: padBlk.x, y2: padBlk.y, layer: 1 });
    }
    return segs;
  }

  /**
   * Perform a complete Virtual Digital Multimeter measurement between two pads!
   * mode: 'beep' | 'ohm' | 'diode' | 'cap'
   */
  function measurePads(board, graph, padRed, padBlk, mode = 'beep', ozScale = 1.0) {
    if (!padRed || !padBlk) {
      return { display: '----', unit: '', beep: false, summary: '请在板上依次点击红/黑表笔落点', branches: [], currentLines: [], currentCompIds: new Set(), warnings: [] };
    }
    const netR = padRed.net, netB = padBlk.net;
    const warnings = [];
    if (graph.icNets.has(netR) || graph.icNets.has(netB)) {
      const sampleIc = Array.from(graph.icNets.get(netR) || graph.icNets.get(netB) || []).slice(0, 2).join(', ');
      warnings.push(`含芯片引脚 (${sampleIc})：实板可能存在 IC 内部 ESD 钳位二极管 (~0.45–0.65V) 或内部稳压泄放`);
    }

    // 1. Same net direct copper measurement
    if (netR && netR === netB) {
      const cu = computeSameNetCopperPath(board, padRed, padBlk, ozScale);
      if (mode === 'beep') {
        return {
          display: formatOhm(cu.rOhm), unit: '🔊 导通', beep: true,
          summary: `同网络 ${netR} 直通 · ${cu.note}`,
          branches: [{ label: `铜皮路径 (${netR})`, detail: formatOhm(cu.rOhm), pct: 100 }],
          currentLines: cu.segs, currentCompIds: new Set(), warnings: [],
        };
      }
      if (mode === 'ohm') {
        return {
          display: formatOhm(cu.rOhm), unit: 'Ω', beep: false,
          summary: `同网络 ${netR} 走线直流电阻 · ${cu.note}`,
          branches: [{ label: `铜皮/过孔直流阻`, detail: formatOhm(cu.rOhm), pct: 100 }],
          currentLines: cu.segs, currentCompIds: new Set(), warnings: [],
        };
      }
      if (mode === 'diode') {
        return {
          display: '0.000 V', unit: '短路/直通', beep: true,
          summary: `红黑表笔在同一网络 (${netR})`,
          branches: [{ label: `铜皮直通`, detail: formatOhm(cu.rOhm), pct: 100 }],
          currentLines: cu.segs, currentCompIds: new Set(), warnings: [],
        };
      }
      if (mode === 'cap') {
        return {
          display: 'SHORT', unit: '直通', beep: false,
          summary: `两笔在同网络 ${netR}，无法测电容`,
          branches: [], currentLines: cu.segs, currentCompIds: new Set(), warnings: [],
        };
      }
    }

    // 2. Different nets: solve circuit network!
    if (mode === 'beep') {
      const sol = solveNodalNetwork(graph, netR, netB, { includeDiodes: false, iTestA: 1e-3, vOpen: 3.0 });
      const isBeep = isFinite(sol.rOhm) && sol.rOhm < 50.0;
      const lines = isBeep ? buildConductingPathLines(board, padRed, padBlk, sol.compIds) : [];
      return {
        display: isFinite(sol.rOhm) ? formatOhm(sol.rOhm) : 'OL',
        unit: isBeep ? '🔊 蜂鸣 (<50Ω)' : '断路/高阻',
        beep: isBeep,
        summary: isBeep
          ? `${netR} ↔ ${netB} 经低阻器件直通 (${formatOhm(sol.rOhm)})`
          : `${netR} ↔ ${netB} 直流阻 ${formatOhm(sol.rOhm)}，未达蜂鸣阈值 (<50Ω)`,
        branches: isBeep ? sol.branches : [],
        currentLines: lines,
        currentCompIds: isBeep ? sol.compIds : new Set(),
        warnings,
      };
    }

    if (mode === 'ohm') {
      const sol = solveNodalNetwork(graph, netR, netB, { includeDiodes: false, iTestA: 1e-4, vOpen: 0.4 });
      const hasPath = isFinite(sol.rOhm) && sol.rOhm < 2e7;
      const lines = hasPath ? buildConductingPathLines(board, padRed, padBlk, sol.compIds) : [];
      return {
        display: hasPath ? formatOhm(sol.rOhm) : 'OL',
        unit: hasPath ? '在路等效 Ω' : '断路 (>20MΩ)',
        beep: false,
        summary: hasPath
          ? `节点矩阵实算 ${netR} ↔ ${netB} 串并联无源等效阻值`
          : `${netR} ↔ ${netB} 之间无纯无源直流回路 (OL)`,
        branches: hasPath ? sol.branches : [],
        currentLines: lines,
        currentCompIds: hasPath ? sol.compIds : new Set(),
        warnings,
      };
    }

    if (mode === 'diode') {
      const sol = solveNodalNetwork(graph, netR, netB, { includeDiodes: true, iTestA: 1e-3, vOpen: 3.0 });
      const isOL = !isFinite(sol.vDrop) || sol.vDrop >= 2.95;
      const isShort = isFinite(sol.vDrop) && sol.vDrop < 0.05;
      const lines = !isOL ? buildConductingPathLines(board, padRed, padBlk, sol.compIds) : [];
      const leakNotes = [];
      if (isOL && isFinite(sol.rOhm) && sol.rOhm < 2e7) {
        const leakUa = (3.0 / sol.rOhm) * 1e6;
        leakNotes.push({ label: `仅高阻泄放 (${formatOhm(sol.rOhm)})`, detail: `≈${leakUa.toFixed(1)}µA (未导通)` });
      }
      return {
        display: isOL ? 'OL' : `${sol.vDrop.toFixed(3)} V`,
        unit: isOL ? '反偏/开路 (>3V)' : (isShort ? '🔊 低阻短路' : '⎓ 正向导通'),
        beep: isShort,
        summary: isOL
          ? `红(+)${netR} → 黑(-)${netB} 无导通压降 (按 X 对调表笔反测)`
          : `红(+)${netR} → 黑(-)${netB} 1mA 压降 ${sol.vDrop.toFixed(3)} V`,
        branches: isOL ? leakNotes : sol.branches,
        currentLines: lines,
        currentCompIds: isOL ? new Set() : sol.compIds,
        warnings,
      };
    }

    if (mode === 'cap') {
      const directCaps = graph.caps.filter(c =>
        (c.netA === netR && c.netB === netB) || (c.netA === netB && c.netB === netR)
      );
      const totalC = directCaps.reduce((s, c) => s + c.cFarad, 0);
      const solR = solveNodalNetwork(graph, netR, netB, { includeDiodes: false, iTestA: 1e-4, vOpen: 0.4 });
      if (isFinite(solR.rOhm) && solR.rOhm < 50000) {
        warnings.unshift(`存在并联直流阻 ${formatOhm(solR.rOhm)}，实表测容可能偏大或读数跳动`);
      }
      return {
        display: totalC > 0 ? formatCap(totalC) : '0.0 pF',
        unit: `${directCaps.length} 颗并联`,
        beep: false,
        summary: totalC > 0
          ? `${netR} ↔ ${netB} 直接并联总电容 (${directCaps.length} 颗)`
          : `${netR} ↔ ${netB} 间无直接并联电容`,
        branches: directCaps.map(c => ({ label: `${c.comp.ref} (${c.comp.value})`, detail: c.comp.fp, pct: Math.round((c.cFarad / totalC) * 100), compId: c.comp.id })),
        currentLines: [],
        currentCompIds: new Set(directCaps.map(c => c.comp.id)),
        warnings,
      };
    }

    return { display: '----', unit: '', beep: false, summary: '', branches: [], currentLines: [], currentCompIds: new Set(), warnings };
  }

  /**
   * Pick the largest, easiest-to-probe physical pad on a given net (prefers connectors / large SMD / test pads).
   */
  function pickBestProbePad(board, netName) {
    const ni = board.nets[netName];
    if (!ni || !ni.padIds.length) return null;
    const compById = new Map(board.components.map(c => [c.id, c]));
    let best = null, bestScore = -1;
    for (const pid of ni.padIds) {
      const p = board.pads[pid];
      const c = p.compId ? compById.get(p.compId) : null;
      const area = Math.max(0.05, p.w * p.h);
      const kindBonus = c ? (c.kind === 'J' ? 8 : c.kind === 'Q' ? 3 : c.kind === 'C' || c.kind === 'R' ? 2 : 0.6) : 1;
      const score = area * kindBonus;
      if (score > bestScore) { bestScore = score; best = p; }
    }
    return best;
  }

  /**
   * Auto-generate the Pre-Power-On Cold-Test Guide for ANY board!
   */
  function buildColdTestGuide(board, graph) {
    const netNames = Object.keys(board.nets);
    const gndNet = netNames.find(n => /^GND$/i.test(n)) || netNames.find(n => /GND/i.test(n));
    if (!gndNet) return [];
    const gndPad = pickBestProbePad(board, gndNet);
    if (!gndPad) return [];

    const targets = [];
    const addTarget = (net, title, mode = 'diode', redIsGnd = true) => {
      if (!board.nets[net] || targets.some(t => t.net === net && t.mode === mode)) return;
      const pad = pickBestProbePad(board, net);
      if (!pad) return;
      const pRed = redIsGnd ? gndPad : pad;
      const pBlk = redIsGnd ? pad : gndPad;
      const res = measurePads(board, graph, pRed, pBlk, mode);
      targets.push({
        title, net, mode,
        redPadIdx: pRed.idx, blkPadIdx: pBlk.idx,
        probeHint: `🔴${pRed.ref}.${pRed.num} / ⚫${pBlk.ref}.${pBlk.num}`,
        expected: res.display,
      });
    };

    // Power rails (Ohm + Diode)
    const railPatterns = [
      [/^VBAT_IN$/i, '电池主输入 VBAT_IN 对地 (电阻)'],
      [/^VBAT_BUS$/i, '主母线 VBAT_BUS 对地 (电阻)'],
      [/^VBAT$/i, 'VBAT 对地 (电阻)'],
      [/^\+?12V/i, '12V 驱动电源对地 (电阻)'],
      [/^\+?5V/i, '5V 电源轨对地 (电阻)'],
      [/^\+?3V3/i, '3.3V MCU电源对地 (电阻)'],
    ];
    for (const [re, label] of railPatterns) {
      const hit = netNames.find(n => re.test(n));
      if (hit) addTarget(hit, label, 'ohm', false);
    }
    // Shunt continuity check (VBAT_IN <-> VBAT_BUS)
    if (board.nets['VBAT_IN'] && board.nets['VBAT_BUS']) {
      const p1 = pickBestProbePad(board, 'VBAT_IN');
      const p2 = pickBestProbePad(board, 'VBAT_BUS');
      if (p1 && p2) {
        const r = measurePads(board, graph, p1, p2, 'beep');
        targets.push({
          title: '分流电阻 VBAT_IN↔VBAT_BUS (通断)', net: 'VBAT_BUS', mode: 'beep',
          redPadIdx: p1.idx, blkPadIdx: p2.idx,
          probeHint: `🔴${p1.ref}.${p1.num} / ⚫${p2.ref}.${p2.num}`, expected: r.display,
        });
      }
    }
    // Motor phase body-diode checks (Red=GND, Black=PH -> ~0.52V MOS body diode!)
    const phaseNets = netNames.filter(n => /PH_[UVW]$/i.test(n)).sort().slice(0, 4);
    for (const ph of phaseNets) {
      addTarget(ph, `相线 ${ph} 下管体二极管 (红GND/黑相)`, 'diode', true);
    }

    return targets;
  }

  global.MultimeterEngine = {
    BuzzerAudio,
    buildCircuitGraph,
    measurePads,
    buildColdTestGuide,
    pickBestProbePad,
    formatOhm,
    formatCap,
  };
})(window);
