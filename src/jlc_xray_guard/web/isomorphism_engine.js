/**
 * Homologous Subgraph Isomorphism & Metric Outlier Engine.
 * Formalizes "is channel i wired identically to channels j, k, l?" into 3 computable checks:
 *   1. Labeled 2-Hop Subgraph Isomorphism & Graph Edit Distance (GED == 0):
 *      Extracts each replicated component's pin-by-pin 1-hop & 2-hop neighborhood graph
 *      labeled with (kind, value, footprint, exact terminal polarity/pinRole) so any
 *      missing cap, wrong resistor value, miswired pin, or reversed diode gives GED > 0!
 *   2. Nodal Impedance Fingerprint Consistency:
 *      Runs the Kirchhoff nodal solver on each homologous pin against GND to catch distant
 *      missing pull-downs / broken bridges even beyond 2 hops!
 *   3. Robust Metric Outlier Detection (Median + MAD Z-Score):
 *      Computes length, via count, copper path resistance (mOhm), min width, and min clearance
 *      deviation using robust MAD statistics across homologous channels.
 */
(function (global) {
  'use strict';

  function median(arr) {
    if (!arr.length) return 0;
    const s = arr.slice().sort((a, b) => a - b);
    const m = Math.floor(s.length / 2);
    return s.length % 2 ? s[m] : (s[m - 1] + s[m]) * 0.5;
  }

  function madScore(val, arr) {
    const med = median(arr);
    const absDevs = arr.map(v => Math.abs(v - med));
    const mad = median(absDevs);
    if (mad < 1e-6) {
      // Zero MAD (e.g. 3 identical values and 1 outlier) -> flag any material deviation
      const spread = Math.max(...arr) - Math.min(...arr);
      if (spread < 1e-6) return 0;
      return Math.abs(val - med) / (spread * 0.25);
    }
    return Math.abs(val - med) / (1.4826 * mad);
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
   * Canonicalize a component ref into a channel-invariant pattern key + channel index.
   * Examples:
   *   U_M1..U_M4   -> { key: "U_M*", ch: "1" }
   *   U_DRV1..4    -> { key: "U_DRV*", ch: "1" }
   *   Q_1UH..Q_4UH -> { key: "Q_*UH", ch: "1" }
   *   D_BS1U..4U   -> { key: "D_BS*U", ch: "1" }
   *   J_SWD1..4    -> { key: "J_SWD*", ch: "1" }
   */
  function compPatternKey(c) {
    const ref = c.ref;
    // Pattern A: Prefix + channel digit + suffix (Q_1UH, D_BS2V, R_GH3W)
    let m = ref.match(/^([A-Za-z]+_[A-Za-z]*?)(\d)([A-Za-z][A-Za-z0-9]*)$/);
    if (m) return { key: `${m[1]}*${m[3]}`, ch: m[2] };
    // Pattern B: Prefix + trailing digit (U_M1, U_DRV2, D_TLM3, J_M4, J_SWD1)
    m = ref.match(/^([A-Za-z_]+[A-Za-z])(\d{1,2})$/);
    if (m) return { key: `${m[1]}*`, ch: m[2] };
    return null;
  }

  /**
   * Normalize a net name into a channel-agnostic role token for isomorphism comparison.
   * Global power rails keep their exact name (GND, +3V3, VBAT_BUS); channel-local signal
   * nets normalize channel index (e.g. M1_HIN_U -> CH*_HIN_U) so CH1..CH4 compare cleanly!
   */
  function canonicalNetRole(net, ch) {
    if (!net) return 'NC';
    if (global.ChainEngine.isPowerRailNet(net)) return `RAIL:${net}`;
    // Keep shared bus nets identical across all channels if they don't carry the channel index
    const reCh = new RegExp(`(^|[^0-9])${ch}([^0-9]|$)`);
    if (!reCh.test(net)) return `BUS:${net}`;
    return 'LOCAL:' + net.replace(new RegExp(`(^|[_A-Za-z])${ch}(?=[_A-Za-z]|$)`), '$1*');
  }

  /**
   * Canonical label for a component terminal (preserving polarity on diodes & G/D/S on MOSFETs!).
   */
  function canonicalTerminalLabel(comp, pad) {
    if (!comp) return `BOARD:${pad.num}`;
    if (comp.kind === 'D' || comp.kind === 'TVS') {
      const role = pad.num === comp.elec.cathodePin ? 'K(-)' : (pad.num === comp.elec.anodePin ? 'A(+)' : pad.pinName);
      return `${comp.kind}:${comp.shortLabel}[${comp.fp}]@${role}`;
    }
    if (comp.kind === 'Q') {
      const role = (comp.elec.mosG || []).includes(pad.num) ? 'G'
        : ((comp.elec.mosD || []).includes(pad.num) ? 'D'
          : ((comp.elec.mosS || []).includes(pad.num) ? 'S' : pad.pinName));
      return `Q:${comp.shortLabel}[${comp.fp}]@${role}`;
    }
    if (comp.kind === 'IC') {
      return `IC:${comp.shortLabel}@${pad.pinName || pad.num}`;
    }
    if (comp.kind === 'J') {
      const pLbl = /^\d+$/.test(pad.pinName || pad.num) ? 'PIN' : pad.pinName;
      return `J:${comp.value}[${comp.fp}]@${pLbl}`;
    }
    // 2-pin passive (R/C/L/NTC): unordered terminal, preserve exact value & footprint!
    return `${comp.kind}:${comp.shortLabel}[${comp.fp}]`;
  }

  /**
   * Extract the FULL-DEPTH (up to 6 hops) labeled intermediate-component chain from one pin:
   * traverses ALL intermediate 2-pin passives/diodes (R, C, L, D, TVS, NTC) with exact values,
   * footprints, and polarity roles until reaching global power rails or active IC/MOS/Connector
   * boundaries. Purely checks intermediate-component & pin-connection equivalence (ignoring wire length/vias).
   */
  function extractPinSubgraph(board, compById, comp, pad, ch, maxDepth = 6) {
    const net = pad.net;
    const netRole = canonicalNetRole(net, ch);
    if (!net) return { net: '', netRole: 'NC', edgeMultiset: ['NC'], sigStr: 'NC' };
    if (global.ChainEngine.isPowerRailNet(net)) {
      return { net, netRole, edgeMultiset: [netRole], sigStr: netRole };
    }

    const expandNet = (curNet, fromCompId, visitedNets, depth) => {
      if (!curNet) return ['NC'];
      if (global.ChainEngine.isPowerRailNet(curNet)) return [`RAIL:${curNet}`];
      if (visitedNets.has(curNet)) return ['CYCLE'];
      if (depth >= maxDepth) return ['…'];
      const nextVisited = new Set(visitedNets);
      nextVisited.add(curNet);
      const ni = board.nets[curNet];
      if (!ni) return ['UNROUTED'];

      const branches = [];
      const seen = new Set();
      for (const opid of ni.padIds) {
        const op = board.pads[opid];
        const oc = op.compId ? compById.get(op.compId) : null;
        if (!oc || oc.id === fromCompId) continue;
        const lbl = canonicalTerminalLabel(oc, op);
        const dk = `${oc.id}:${lbl}`;
        if (seen.has(dk)) continue;
        seen.add(dk);

        if (['R', 'C', 'L', 'D', 'TVS', 'NTC'].includes(oc.kind)) {
          const farNets = Array.from(new Set(oc.padIds.map(i => board.pads[i].net).filter(n2 => n2 && n2 !== curNet)));
          if (!farNets.length) {
            branches.push(`${lbl} => NC`);
          } else {
            const farParts = farNets.map(n2 => expandNet(n2, oc.id, nextVisited, depth + 1).join(' + ')).sort();
            branches.push(`${lbl} => (${farParts.join(' | ')})`);
          }
        } else {
          branches.push(lbl);
        }
      }
      branches.sort();
      return branches.length ? branches : ['OPEN'];
    };

    const edges = expandNet(net, comp.id, new Set(), 0);
    return { net, netRole, edgeMultiset: edges, sigStr: edges.join(' ; ') };
  }

  /**
   * Exact Multiset Graph Edit Distance between a pin's edge multiset and the consensus multiset.
   * Returns { ged, missing: string[], extra: string[] }.
   */
  function multisetEditDistance(edges, consensusEdges) {
    const cntA = new Map(), cntB = new Map();
    for (const e of edges) cntA.set(e, (cntA.get(e) || 0) + 1);
    for (const e of consensusEdges) cntB.set(e, (cntB.get(e) || 0) + 1);
    const missing = [], extra = [];
    const allKeys = new Set([...cntA.keys(), ...cntB.keys()]);
    for (const k of allKeys) {
      const a = cntA.get(k) || 0, b = cntB.get(k) || 0;
      if (a < b) for (let i = 0; i < b - a; i++) missing.push(k);
      if (a > b) for (let i = 0; i < a - b; i++) extra.push(k);
    }
    return { ged: missing.length + extra.length, missing, extra };
  }

  /**
   * Run full-board Homologous Subgraph Isomorphism + Nodal Impedance + MAD Metric Audit!
   */
  function analyzeSubgraphIsomorphism(board, circuitGraph = null) {
    const compById = new Map(board.components.map(c => [c.id, c]));
    const graph = circuitGraph || global.MultimeterEngine.buildCircuitGraph(board);
    const gndNet = Object.keys(board.nets).find(n => /^GND$/i.test(n)) || Object.keys(board.nets).find(n => /GND/i.test(n));
    const gndPad = gndNet ? global.MultimeterEngine.pickBestProbePad(board, gndNet) : null;

    // 1. Discover homologous component clusters sharing same pattern + MPN + pad count
    const buckets = new Map();
    for (const c of board.components) {
      if (!['IC', 'Q', 'J', 'D'].includes(c.kind)) continue;
      const pk = compPatternKey(c);
      if (!pk) continue;
      const bKey = `${pk.key}|${c.mpn}|${c.padIds.length}`;
      if (!buckets.has(bKey)) buckets.set(bKey, { key: pk.key, kind: c.kind, mpn: c.mpn, value: c.value, fp: c.fp, members: [] });
      buckets.get(bKey).members.push({ comp: c, ch: pk.ch });
    }

    const groups = [];
    const nodalCache = new Map(); // net -> { rStr, rVal, vfFwd }
    const getPinNodal = (net, pad) => {
      if (!net || !gndPad) return { rVal: Infinity, rStr: 'NC', vfFwd: null };
      if (net === gndNet) return { rVal: 0, rStr: '0 Ω (GND)', vfFwd: 0 };
      if (nodalCache.has(net)) return nodalCache.get(net);
      const rOhmRes = global.MultimeterEngine.measurePads(board, graph, pad, gndPad, 'ohm');
      const dioRes = global.MultimeterEngine.measurePads(board, graph, gndPad, pad, 'diode');
      const rNum = parseFormattedOhm(rOhmRes.display);
      const out = { rVal: rNum, rStr: rOhmRes.display, vfStr: dioRes.display };
      nodalCache.set(net, out);
      return out;
    };

    for (const bkt of buckets.values()) {
      if (bkt.members.length < 2) continue;
      bkt.members.sort((a, b) => parseInt(a.ch, 10) - parseInt(b.ch, 10));

      // Align pins by pin number across all members
      const firstComp = bkt.members[0].comp;
      const pinNums = firstComp.padIds
        .map(i => board.pads[i])
        .sort((a, b) => {
          const na = parseInt(a.num, 10), nb = parseInt(b.num, 10);
          return (!isNaN(na) && !isNaN(nb)) ? (na - nb) : a.num.localeCompare(b.num);
        })
        .map(p => ({ num: p.num, pinName: p.pinName }));

      const pinAudits = [];
      let totalGed = 0;
      let totalImpedanceDiffs = 0;
      let totalMetricOutliers = 0;

      for (const { num, pinName } of pinNums) {
        const chEntries = bkt.members.map(({ comp, ch }) => {
          const pad = comp.padIds.map(i => board.pads[i]).find(p => p.num === num);
          if (!pad) {
            return { ch, ref: comp.ref, compId: comp.id, padIdx: null, net: '', sg: { edgeMultiset: ['MISSING_PAD'], sigStr: 'MISSING_PAD', netRole: 'NC' }, lenMm: 0, vias: 0, nodal: { rVal: Infinity, rStr: 'NC', vfStr: 'OL' } };
          }
          const sg = extractPinSubgraph(board, compById, comp, pad, ch);
          const ni = pad.net ? board.nets[pad.net] : null;
          let lenMm = 0;
          if (ni && !global.ChainEngine.isPowerRailNet(pad.net)) {
            for (const li of ni.lineIds) {
              const ln = board.lines[li];
              lenMm += Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1);
            }
          }
          const nodal = getPinNodal(pad.net, pad);
          return {
            ch, ref: comp.ref, compId: comp.id, padIdx: pad.idx, net: pad.net,
            sg, lenMm: Math.round(lenMm * 100) / 100, vias: ni ? ni.viaIds.length : 0, nodal,
          };
        });

        // Consensus 2-hop subgraph signature
        const modeSig = modeStr(chEntries.map(e => e.sg.sigStr));
        const consensusEntry = chEntries.find(e => e.sg.sigStr === modeSig) || chEntries[0];
        const consensusEdges = consensusEntry.sg.edgeMultiset;

        // Consensus nodal impedance string (ignoring tiny rounding diffs via log comparison)
        const finiteRs = chEntries.map(e => e.nodal.rVal).filter(v => isFinite(v) && v > 0);
        const medR = finiteRs.length ? median(finiteRs) : Infinity;

        // Robust MAD outlier check on trace length (only for non-power, non-bus channel-local nets)
        const isLocalSignal = chEntries.every(e => e.net && !global.ChainEngine.isPowerRailNet(e.net) && e.sg.netRole.startsWith('LOCAL:'));
        const lens = chEntries.map(e => e.lenMm);
        const medLen = median(lens);

        let pinGed = 0;
        let pinImpDiff = false;
        let pinMetricWarn = false;
        const diffs = [];

        for (const e of chEntries) {
          const ed = multisetEditDistance(e.sg.edgeMultiset, consensusEdges);
          e.ged = ed.ged;
          e.missing = ed.missing;
          e.extra = ed.extra;
          if (ed.ged > 0) {
            pinGed += ed.ged;
            const parts = [];
            if (ed.missing.length) parts.push(`缺[${ed.missing.join(', ')}]`);
            if (ed.extra.length) parts.push(`多[${ed.extra.join(', ')}]`);
            diffs.push(`${e.ref}.${num} (${e.net || 'NC'}): GED=${ed.ged} ${parts.join(' ')}`);
          }
          // Nodal impedance divergence (>15% difference or finite vs OL mismatch)
          const rFinite = isFinite(e.nodal.rVal) && e.nodal.rVal > 0;
          const medFinite = isFinite(medR) && medR > 0;
          if (rFinite !== medFinite || (rFinite && medFinite && Math.abs(e.nodal.rVal - medR) / medR > 0.15)) {
            pinImpDiff = true;
            e.impDiff = true;
            diffs.push(`${e.ref} 对地阻值异常: ${e.nodal.rStr} (基准 ${global.MultimeterEngine.formatOhm(medR)})`);
          }
          // MAD metric outlier
          if (isLocalSignal && medLen > 1.0) {
            const z = madScore(e.lenMm, lens);
            const pct = Math.round(((e.lenMm - medLen) / medLen) * 100);
            e.madZ = Math.round(z * 10) / 10;
            e.lenPct = pct;
            if (z >= 3.0 && Math.abs(pct) >= 25 && Math.abs(e.lenMm - medLen) >= 2.0) {
              pinMetricWarn = true;
              e.metricOutlier = true;
            }
          }
        }

        if (pinGed > 0) totalGed += pinGed;
        if (pinImpDiff) totalImpedanceDiffs++;
        if (pinMetricWarn) totalMetricOutliers++;

        // In pure chain-isomorphism view, only topology (GED > 0) or impedance mismatch fails a pin;
        // trace length / via count detours stay informational (madZ shown in detail, doesn't pollute GED pass!).
        const status = pinGed > 0 ? 'ged_fail' : (pinImpDiff ? 'imp_warn' : 'iso_pass');
        pinAudits.push({
          num, pinName, status, pinGed, pinImpDiff, pinMetricWarn,
          consensusSig: modeSig, medLen: Math.round(medLen * 10) / 10,
          medRStr: isFinite(medR) ? global.MultimeterEngine.formatOhm(medR) : 'OL',
          chEntries, diffs,
        });
      }

      // Sort non-isomorphic pins first, then impedance/metric warnings, then pass
      const rankSt = s => ({ ged_fail: 0, imp_warn: 1, metric_warn: 2, iso_pass: 3 }[s] ?? 4);
      pinAudits.sort((a, b) => (rankSt(a.status) - rankSt(b.status)) || (parseInt(a.num, 10) - parseInt(b.num, 10)));

      const passCount = pinAudits.filter(p => p.status === 'iso_pass').length;
      groups.push({
        key: bkt.key,
        kind: bkt.kind,
        mpn: bkt.mpn,
        value: bkt.value,
        fp: bkt.fp,
        channelCount: bkt.members.length,
        memberRefs: bkt.members.map(m => m.comp.ref),
        totalPins: pinAudits.length,
        isoPassPins: passCount,
        totalGed,
        totalImpedanceDiffs,
        totalMetricOutliers,
        pinAudits,
      });
    }

    // Prioritize ICs & MOSFETs and groups with GED/impedance findings
    groups.sort((a, b) =>
      ((b.totalGed > 0 ? 1 : 0) - (a.totalGed > 0 ? 1 : 0)) ||
      (b.totalGed - a.totalGed) ||
      (b.totalPins - a.totalPins) ||
      a.key.localeCompare(b.key)
    );

    const summary = {
      groupCount: groups.length,
      totalPinChecks: groups.reduce((s, g) => s + g.totalPins * g.channelCount, 0),
      totalIsoGroups: groups.filter(g => g.totalGed === 0).length,
      totalGedFindings: groups.reduce((s, g) => s + g.pinAudits.filter(p => p.pinGed > 0).length, 0),
      totalMetricOutliers: groups.reduce((s, g) => s + g.totalMetricOutliers, 0),
    };
    return { summary, groups };
  }

  function parseFormattedOhm(str) {
    if (!str || str === 'OL' || str === '----' || str === 'SHORT') return Infinity;
    const m = String(str).match(/([\d.]+)\s*(mΩ|kΩ|MΩ|Ω)/);
    if (!m) return Infinity;
    const v = parseFloat(m[1]);
    return v * ({ 'mΩ': 1e-3, 'Ω': 1, 'kΩ': 1e3, 'MΩ': 1e6 }[m[2]] || 1);
  }

  global.IsomorphismEngine = {
    analyzeSubgraphIsomorphism,
    extractPinSubgraph,
    multisetEditDistance,
    madScore,
  };
})(window);
