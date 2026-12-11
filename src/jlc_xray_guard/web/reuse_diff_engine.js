/**
 * Mode B — Homologous Reuse-Circuit 6-Dimension Diff & Outlier Detector.
 * Automatically discovers replicated channels/circuits on ANY EasyEDA Pro board
 * (e.g. M1..M4_HIN_U, CH1..CH4_*, PHASE1..3_*, R_PWM1..4) and compares 6 metrics:
 *   1. Trace length & % deviation from cluster median
 *   2. Via count & layer transition signature
 *   3. Min/Max trace width
 *   4. Endpoint pin-name topological signature (catches miswired pins!)
 *   5. Connected passive values & footprints (catches wrong resistor/cap value or footprint!)
 *   6. Tightest alien-net clearance on same copper layer
 * Also computes locked-scale, rotation-aligned 2x2 Split-Zoom camera parameters!
 */
(function (global) {
  'use strict';

  function median(arr) {
    if (!arr.length) return 0;
    const s = arr.slice().sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) * 0.5;
  }

  function modeStr(arr) {
    const cnt = new Map();
    let best = arr[0] || '', bestN = 0;
    for (const v of arr) {
      const n = (cnt.get(v) || 0) + 1;
      cnt.set(v, n);
      if (n > bestN) { bestN = n; best = v; }
    }
    return best;
  }

  /**
   * Extract a generalized reuse pattern key + channel index from a net name.
   * Examples:
   *   M1_HIN_U      -> { key: "M*_HIN_U", ch: "1" }
   *   M2_PWM        -> { key: "M*_PWM", ch: "2" }
   *   CH3_GATE_LO   -> { key: "CH*_GATE_LO", ch: "3" }
   *   PWM_OUT1      -> { key: "PWM_OUT*", ch: "1" }
   */
  function netPatternKey(net) {
    if (!net || global.ChainEngine.isPowerRailNet(net)) return null;
    // Pattern 1: Prefix + single/double digit + _Suffix (e.g. M1_HIN_U, CH2_VSENSE)
    let m = net.match(/^([A-Za-z_]+?)(\d{1,2})(_[A-Za-z0-9_]+)$/);
    if (m) return { key: `${m[1]}*${m[3]}`, ch: m[2] };
    // Pattern 2: Prefix + trailing digit (e.g. M1_PWM handled above; handles PWM1, MOT2, IN3)
    m = net.match(/^([A-Za-z_]+[A-Za-z_])(\d{1,2})$/);
    if (m) return { key: `${m[1]}*`, ch: m[2] };
    return null;
  }

  function analyzeReuseClusters(board, lenWarnPct = 15, lenErrPct = 30) {
    const compById = new Map(board.components.map(c => [c.id, c]));
    const buckets = new Map(); // patternKey -> [{ net, ch }]

    for (const net of Object.keys(board.nets)) {
      const pk = netPatternKey(net);
      if (!pk) continue;
      if (!buckets.has(pk.key)) buckets.set(pk.key, []);
      buckets.get(pk.key).push({ net, ch: pk.ch });
    }

    const clusters = [];
    for (const [key, items] of buckets.entries()) {
      if (items.length < 2 || items.length > 16) continue;
      items.sort((a, b) => parseInt(a.ch, 10) - parseInt(b.ch, 10));

      const members = items.map(({ net, ch }) => {
        const ni = board.nets[net];
        const lines = ni.lineIds.map(i => board.lines[i]);
        const vias = ni.viaIds.map(i => board.vias[i]);
        const pads = ni.padIds.map(i => board.pads[i]);

        let lenMm = 0;
        let minW = Infinity, maxW = 0;
        const lset = new Set();
        let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
        for (const ln of lines) {
          lenMm += Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1);
          if (ln.w < minW) minW = ln.w;
          if (ln.w > maxW) maxW = ln.w;
          lset.add(global.ChainEngine.layerCodeOf(board, ln.layer));
          x0 = Math.min(x0, ln.x1, ln.x2); x1 = Math.max(x1, ln.x1, ln.x2);
          y0 = Math.min(y0, ln.y1, ln.y2); y1 = Math.max(y1, ln.y1, ln.y2);
        }
        for (const p of pads) {
          x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x);
          y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y);
        }
        if (!isFinite(minW)) minW = 0;
        if (!isFinite(x0)) { x0 = 0; y0 = 0; x1 = 10; y1 = 10; }

        // Endpoint pin signature & passive value/fp signature
        const pinTags = [];
        const passiveTags = [];
        let primaryAngle = 0;
        const seenComp = new Set();
        for (const p of pads) {
          const c = p.compId ? compById.get(p.compId) : null;
          if (!c) { pinTags.push(`BOARD:${p.num}`); continue; }
          if (c.kind === 'IC' || c.kind === 'Q') primaryAngle = c.angle || 0;
          const pTag = (c.kind === 'J' && /^\d+$/.test(p.pinName || p.num))
            ? `J:PIN`
            : `${c.kind}:${p.pinName || p.num}`;
          pinTags.push(pTag);
          if (!seenComp.has(c.id) && ['R', 'C', 'L', 'D', 'TVS', 'NTC'].includes(c.kind)) {
            seenComp.add(c.id);
            passiveTags.push(`${c.kind}:${c.shortLabel}(${c.fp})`);
          }
        }
        pinTags.sort();
        passiveTags.sort();

        // Nearest neighbor min clearance
        const nbs = global.ChainEngine.computeNearestNeighbors(board, net, 1);
        const minClrMm = nbs.length ? nbs[0].distMm : 9.99;

        return {
          net,
          ch,
          lenMm: Math.round(lenMm * 100) / 100,
          viaCount: vias.length,
          layerSig: Array.from(lset).sort().join('+') || '铜皮',
          minW: Math.round(minW * 1000) / 1000,
          maxW: Math.round(maxW * 1000) / 1000,
          pinSig: pinTags.join(' ↔ '),
          passiveSig: passiveTags.join(' + ') || '无串接无源',
          minClrMm: Math.round(minClrMm * 1000) / 1000,
          bbox: [x0, y0, x1, y1],
          cx: (x0 + x1) * 0.5,
          cy: (y0 + y1) * 0.5,
          spanMm: Math.max(x1 - x0, y1 - y0, 3.0),
          primaryAngle,
          issues: [],
          severity: 'ok', // 'ok' | 'warn' | 'err'
          lenDiffPct: 0,
        };
      });

      // Compute cluster medians / modes
      const medLen = median(members.map(m => m.lenMm));
      const medVia = median(members.map(m => m.viaCount));
      const modeLayers = modeStr(members.map(m => m.layerSig));
      const modePinSig = modeStr(members.map(m => m.pinSig));
      const modePassSig = modeStr(members.map(m => m.passiveSig));
      const medMinW = median(members.map(m => m.minW));
      const medClr = median(members.map(m => m.minClrMm));

      let clusterScore = 0;
      let clusterSev = 'ok';
      const raiseSev = (cur, next) => (next === 'err' || cur === 'err') ? 'err' : ((next === 'warn' || cur === 'warn') ? 'warn' : 'ok');

      for (const m of members) {
        // 1. Length deviation
        const diffPct = medLen > 0.5 ? ((m.lenMm - medLen) / medLen) * 100 : 0;
        m.lenDiffPct = Math.round(diffPct * 10) / 10;
        const absPct = Math.abs(diffPct);
        if (absPct >= lenErrPct && Math.abs(m.lenMm - medLen) >= 1.5) {
          m.issues.push(`线长偏差 ${diffPct > 0 ? '+' : ''}${m.lenDiffPct}% (中位 ${medLen.toFixed(1)}mm)`);
          m.severity = raiseSev(m.severity, 'err');
          clusterScore += 35 + Math.min(30, absPct * 0.5);
        } else if (absPct >= lenWarnPct && Math.abs(m.lenMm - medLen) >= 0.8) {
          m.issues.push(`线长偏离 ${diffPct > 0 ? '+' : ''}${m.lenDiffPct}%`);
          m.severity = raiseSev(m.severity, 'warn');
          clusterScore += 14 + absPct * 0.25;
        }

        // 2. Via count / layer signature
        if (Math.abs(m.viaCount - medVia) >= 2) {
          m.issues.push(`过孔数差异 (${m.viaCount} vs 中位 ${medVia})`);
          m.severity = raiseSev(m.severity, 'err');
          clusterScore += 28;
        } else if (m.layerSig !== modeLayers) {
          m.issues.push(`换层结构不同 (${m.layerSig} vs ${modeLayers})`);
          m.severity = raiseSev(m.severity, 'warn');
          clusterScore += 15;
        }

        // 3. Width mismatch
        if (medMinW > 0.05 && Math.abs(m.minW - medMinW) > 0.03) {
          m.issues.push(`最窄线宽不同 (${m.minW}mm vs ${medMinW}mm)`);
          m.severity = raiseSev(m.severity, 'err');
          clusterScore += 30;
        }

        // 4. Pin topology mismatch (CRITICAL!)
        if (m.pinSig !== modePinSig) {
          m.issues.push(`端接引脚不同!`);
          m.severity = raiseSev(m.severity, 'err');
          clusterScore += 60;
        }

        // 5. Connected passive value/footprint mismatch (CRITICAL!)
        if (m.passiveSig !== modePassSig) {
          m.issues.push(`外围阻容/封装不一致!`);
          m.severity = raiseSev(m.severity, 'err');
          clusterScore += 55;
        }

        // 6. Tightest clearance noticeably worse
        if (m.minClrMm < 0.205 && medClr > m.minClrMm + 0.04) {
          m.issues.push(`净距偏紧 (${m.minClrMm.toFixed(3)}mm)`);
          m.severity = raiseSev(m.severity, 'warn');
          clusterScore += 12;
        }

        clusterSev = raiseSev(clusterSev, m.severity);
      }

      const maxSpanMm = Math.max(...members.map(m => m.spanMm));
      const baseAngle = members[0].primaryAngle || 0;
      clusters.push({
        key,
        members,
        medLen: Math.round(medLen * 100) / 100,
        medVia,
        modeLayers,
        modePinSig,
        modePassSig,
        maxSpanMm,
        baseAngle,
        score: Math.round(clusterScore),
        severity: clusterSev,
      });
    }

    // Sort highest anomaly score first so suspicious reuse channels float to the top!
    clusters.sort((a, b) => (b.score - a.score) || a.key.localeCompare(b.key));
    return clusters;
  }

  /**
   * Build an on-demand comparison cluster from ANY 2..4 user-selected nets
   * (works on single-channel boards without numeric channel naming!).
   */
  function buildCustomCluster(board, netList, lenWarnPct = 15, lenErrPct = 30) {
    const valid = netList.filter(n => n && board.nets[n]).slice(0, 4);
    if (valid.length < 2) return null;
    const compById = new Map(board.components.map(c => [c.id, c]));
    const members = valid.map((net, idx) => {
      const ni = board.nets[net];
      const lines = ni.lineIds.map(i => board.lines[i]);
      const vias = ni.viaIds.map(i => board.vias[i]);
      const pads = ni.padIds.map(i => board.pads[i]);
      let lenMm = 0, minW = Infinity, maxW = 0;
      const lset = new Set();
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const ln of lines) {
        lenMm += Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1);
        if (ln.w < minW) minW = ln.w; if (ln.w > maxW) maxW = ln.w;
        lset.add(global.ChainEngine.layerCodeOf(board, ln.layer));
        x0 = Math.min(x0, ln.x1, ln.x2); x1 = Math.max(x1, ln.x1, ln.x2);
        y0 = Math.min(y0, ln.y1, ln.y2); y1 = Math.max(y1, ln.y1, ln.y2);
      }
      for (const p of pads) {
        x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x);
        y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y);
      }
      if (!isFinite(minW)) minW = 0;
      if (!isFinite(x0)) { x0 = 0; y0 = 0; x1 = 10; y1 = 10; }
      const pinTags = [], passiveTags = [], seenComp = new Set();
      let primaryAngle = 0;
      for (const p of pads) {
        const c = p.compId ? compById.get(p.compId) : null;
        if (!c) continue;
        if (c.kind === 'IC' || c.kind === 'Q') primaryAngle = c.angle || 0;
        pinTags.push(`${c.kind}:${p.pinName || p.num}`);
        if (!seenComp.has(c.id) && ['R', 'C', 'L', 'D', 'TVS', 'NTC'].includes(c.kind)) {
          seenComp.add(c.id);
          passiveTags.push(`${c.kind}:${c.shortLabel}(${c.fp})`);
        }
      }
      const nbs = global.ChainEngine.computeNearestNeighbors(board, net, 1);
      return {
        net, ch: String(idx + 1), lenMm: Math.round(lenMm * 100) / 100, viaCount: vias.length,
        layerSig: Array.from(lset).sort().join('+') || '铜皮',
        minW: Math.round(minW * 1000) / 1000, maxW: Math.round(maxW * 1000) / 1000,
        pinSig: pinTags.sort().join(' ↔ '), passiveSig: passiveTags.sort().join(' + ') || '无串接无源',
        minClrMm: nbs.length ? Math.round(nbs[0].distMm * 1000) / 1000 : 9.99,
        bbox: [x0, y0, x1, y1], cx: (x0 + x1) * 0.5, cy: (y0 + y1) * 0.5,
        spanMm: Math.max(x1 - x0, y1 - y0, 3.0), primaryAngle, issues: [], severity: 'ok', lenDiffPct: 0,
      };
    });
    const medLen = median(members.map(m => m.lenMm));
    const medVia = median(members.map(m => m.viaCount));
    for (const m of members) {
      m.lenDiffPct = medLen > 0.5 ? Math.round(((m.lenMm - medLen) / medLen) * 1000) / 10 : 0;
      if (Math.abs(m.lenDiffPct) >= lenErrPct) { m.severity = 'err'; m.issues.push(`线长偏差 ${m.lenDiffPct}%`); }
      else if (Math.abs(m.lenDiffPct) >= lenWarnPct) { m.severity = 'warn'; m.issues.push(`线长偏离 ${m.lenDiffPct}%`); }
    }
    return {
      key: `自定义对比 (${valid.length}网)`,
      members, medLen: Math.round(medLen * 100) / 100, medVia,
      modeLayers: modeStr(members.map(m => m.layerSig)),
      modePinSig: modeStr(members.map(m => m.pinSig)),
      modePassSig: modeStr(members.map(m => m.passiveSig)),
      maxSpanMm: Math.max(...members.map(m => m.spanMm)),
      baseAngle: members[0].primaryAngle || 0,
      score: 0, severity: 'ok',
    };
  }

  global.ReuseDiffEngine = { analyzeReuseClusters, buildCustomCluster };
})(window);
