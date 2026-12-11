/**
 * Signal-Chain & Physical Topology Engine for PCB X-Ray Audit Studio.
 *  - buildStepTrace(): ordered physical copper walk (pad -> trace -> via -> trace -> pad)
 *  - buildSignalChain(): cross-passive 1D signal-chain strip (with real values & footprints)
 *  - getIcNeighborhood(): one-click single-IC peripheral ecosystem isolation
 *  - computeNearestNeighbors(): exact same-layer edge-to-edge clearance radar (top K alien nets)
 */
(function (global) {
  'use strict';

  const POWER_NET_RE = /^(GND|AGND|PGND|DGND|VSS|VBAT.*|VIN.*|VBUS.*|\+?3V3.*|\+?5V.*|\+?12V.*|\+?24V.*|VCC.*|VDD.*|AVDD.*|DVDD.*)$/i;

  function isPowerRailNet(net) {
    return !net || POWER_NET_RE.test(net.trim());
  }

  function pointInsidePadPolyOrBox(p, x, y, expand = 0.06) {
    if (p.poly && p.poly.length >= 3) {
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (let i = 0; i < p.poly.length; i++) {
        const px = p.poly[i][0], py = p.poly[i][1];
        if (px < x0) x0 = px; if (px > x1) x1 = px;
        if (py < y0) y0 = py; if (py > y1) y1 = py;
      }
      return x >= x0 - expand && x <= x1 + expand && y >= y0 - expand && y <= y1 + expand;
    }
    return Math.abs(x - p.x) <= p.w * 0.5 + expand && Math.abs(y - p.y) <= p.h * 0.5 + expand;
  }

  function layerCodeOf(board, lid) {
    const ly = board.meta.layers.find(l => l.id === lid);
    return ly ? ly.code : `L${lid}`;
  }

  /**
   * Project point (px, py) onto segment (x1, y1)-(x2, y2).
   * Returns { t, dist, cx, cy } where t in [0, 1] is normalized position along segment.
   */
  function projectPtToSeg(px, py, x1, y1, x2, y2) {
    const dx = x2 - x1, dy = y2 - y1;
    const len2 = dx * dx + dy * dy;
    if (len2 < 1e-10) return { t: 0, dist: Math.hypot(px - x1, py - y1), cx: x1, cy: y1 };
    const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / len2));
    const cx = x1 + t * dx, cy = y1 + t * dy;
    return { t, dist: Math.hypot(px - cx, py - cy), cx, cy };
  }

  /**
   * Split trace segments wherever a same-layer pad, via, or another trace endpoint
   * lands in the INTERIOR of a segment (true T-junction & mid-pass pad connectivity!).
   */
  function splitSegmentsAtAnchors(lines, pads, vias) {
    const out = [];
    // Gather all anchor points by layer
    const anchorsByLayer = new Map();
    const pushAnchor = (layer, x, y, tol) => {
      if (!anchorsByLayer.has(layer)) anchorsByLayer.set(layer, []);
      anchorsByLayer.get(layer).push({ x, y, tol });
    };
    const allLayers = new Set(lines.map(l => l.layer));
    for (const ly of allLayers) {
      for (const p of pads) {
        if (p.layer === ly || p.layer === 12) {
          pushAnchor(ly, p.x, p.y, Math.max(p.w, p.h) * 0.55 + 0.08);
        }
      }
      for (const v of vias) {
        pushAnchor(ly, v.x, v.y, v.d * 0.55 + 0.06);
      }
      for (const ln of lines) {
        if (ln.layer !== ly) continue;
        pushAnchor(ly, ln.x1, ln.y1, Math.max(0.10, ln.w * 0.65));
        pushAnchor(ly, ln.x2, ln.y2, Math.max(0.10, ln.w * 0.65));
      }
    }

    for (const ln of lines) {
      const segLen = Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1);
      if (segLen < 0.02) { out.push(ln); continue; }
      const anchors = anchorsByLayer.get(ln.layer) || [];
      const cuts = [];
      for (let i = 0; i < anchors.length; i++) {
        const a = anchors[i];
        // Fast AABB reject
        const tol = a.tol + ln.w * 0.5;
        if (a.x < Math.min(ln.x1, ln.x2) - tol || a.x > Math.max(ln.x1, ln.x2) + tol) continue;
        if (a.y < Math.min(ln.y1, ln.y2) - tol || a.y > Math.max(ln.y1, ln.y2) + tol) continue;
        const pr = projectPtToSeg(a.x, a.y, ln.x1, ln.y1, ln.x2, ln.y2);
        if (pr.t > 0.01 && pr.t < 0.99 && pr.dist <= tol) {
          cuts.push({ t: pr.t, x: pr.cx, y: pr.cy });
        }
      }
      if (!cuts.length) {
        out.push(ln);
        continue;
      }
      cuts.sort((a, b) => a.t - b.t);
      // Merge cuts closer than 0.02 mm
      const pts = [[ln.x1, ln.y1]];
      for (const c of cuts) {
        const prev = pts[pts.length - 1];
        if (Math.hypot(c.x - prev[0], c.y - prev[1]) > 0.02 && Math.hypot(c.x - ln.x2, c.y - ln.y2) > 0.02) {
          pts.push([c.x, c.y]);
        }
      }
      pts.push([ln.x2, ln.y2]);
      for (let k = 0; k < pts.length - 1; k++) {
        out.push({
          idx: ln.idx,
          subKey: `${ln.idx}_${k}`,
          net: ln.net,
          layer: ln.layer,
          x1: pts[k][0], y1: pts[k][1],
          x2: pts[k + 1][0], y2: pts[k + 1][1],
          w: ln.w,
        });
      }
    }
    return out;
  }

  /**
   * Build an ordered physical step-by-step walk along a single net's actual copper segments,
   * transition vias, and pads starting from `startPadIdx`.
   */
  function buildStepTrace(board, netName, startPadIdx = null) {
    const ni = board.nets[netName];
    if (!ni) return { net: netName, steps: [], totalLenMm: 0, viaCount: 0, layers: [], branches: 0 };

    const pads = ni.padIds.map(i => board.pads[i]);
    const rawLines = ni.lineIds.map(i => board.lines[i]);
    const vias = ni.viaIds.map(i => board.vias[i]);
    const lines = splitSegmentsAtAnchors(rawLines, pads, vias);

    // Build spatial cluster nodes: key = (layer, qx, qy) with tolerance 0.14 mm
    // Vias link all layers at (vx, vy)
    const nodes = []; // { id, x, y, layer, pad, via, adj: [{ to, type, line, via, len }] }
    const addOrFindNode = (x, y, layer, tol = 0.15) => {
      for (let i = 0; i < nodes.length; i++) {
        const nd = nodes[i];
        if ((nd.layer === layer || nd.layer === 12 || layer === 12) && Math.hypot(nd.x - x, nd.y - y) <= tol) {
          return nd;
        }
      }
      const nd = { id: nodes.length, x, y, layer, pad: null, via: null, adj: [] };
      nodes.push(nd);
      return nd;
    };

    // Add via hub nodes (layer = 0 means multi-layer hub)
    const viaNodes = new Map();
    for (const v of vias) {
      const nd = { id: nodes.length, x: v.x, y: v.y, layer: 0, pad: null, via: v, adj: [] };
      nodes.push(nd);
      viaNodes.set(v.idx, nd);
    }

    // Add pad nodes
    const padNodes = new Map();
    for (const p of pads) {
      const nd = { id: nodes.length, x: p.x, y: p.y, layer: p.layer, pad: p, via: null, adj: [] };
      nodes.push(nd);
      padNodes.set(p.idx, nd);
      // Link pad directly to any via sitting on the pad
      for (const v of vias) {
        if (Math.hypot(v.x - p.x, v.y - p.y) <= Math.max(p.w, p.h) * 0.55 + v.d * 0.5) {
          const vn = viaNodes.get(v.idx);
          nd.adj.push({ to: vn.id, type: 'via_link', via: v, len: 0 });
          vn.adj.push({ to: nd.id, type: 'via_link', via: v, len: 0 });
        }
      }
    }

    // Add trace segments and connect endpoints to pads/vias/other endpoints
    let totalLenMm = 0;
    const layerSet = new Set();
    for (const ln of lines) {
      layerSet.add(ln.layer);
      const len = Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1);
      totalLenMm += len;

      const findAnchor = (x, y, layer) => {
        // Pick the truly closest anchor (exact pad bbox vs via circle) so a skinny QFN pad
        // never steals an endpoint that actually lands on an adjacent via!
        let bestNd = null, bestD = Infinity;
        for (const v of vias) {
          const d = Math.hypot(x - v.x, y - v.y);
          if (d <= v.d * 0.5 + ln.w * 0.5 + 0.05 && d < bestD) {
            bestD = d; bestNd = viaNodes.get(v.idx);
          }
        }
        for (const p of pads) {
          if (p.layer !== layer && p.layer !== 12) continue;
          const padHit = pointInsidePadPolyOrBox(p, x, y, ln.w * 0.5 + 0.04);
          if (padHit) {
            const d = Math.hypot(x - p.x, y - p.y);
            // Prefer via if endpoint is practically on top of via center (<0.14mm) and far from pad center
            if (d < bestD) { bestD = d; bestNd = padNodes.get(p.idx); }
          }
        }
        if (bestNd) return bestNd;
        return addOrFindNode(x, y, layer, Math.max(0.12, ln.w * 0.65));
      };

      const n1 = findAnchor(ln.x1, ln.y1, ln.layer);
      const n2 = findAnchor(ln.x2, ln.y2, ln.layer);
      if (n1.id !== n2.id) {
        n1.adj.push({ to: n2.id, type: 'trace', line: ln, fromX: ln.x1, fromY: ln.y1, toX: ln.x2, toY: ln.y2, len });
        n2.adj.push({ to: n1.id, type: 'trace', line: ln, fromX: ln.x2, fromY: ln.y2, toX: ln.x1, toY: ln.y1, len });
      }
    }

    // Also link pads/vias connected via copper fills or pours on the same layer (fallback bridge for power/phase planes)
    if (ni.fillIds.length || ni.pourIds.length) {
      const anchorList = Array.from(padNodes.values()).concat(Array.from(viaNodes.values()));
      // Connect nearest unlinked components via MST-like short virtual copper bridge if graph is disconnected
      const parent = nodes.map((_, i) => i);
      const findP = x => (parent[x] === x ? x : (parent[x] = findP(parent[x])));
      const union = (a, b) => { const pa = findP(a), pb = findP(b); if (pa !== pb) parent[pa] = pb; };
      for (const nd of nodes) for (const e of nd.adj) union(nd.id, e.to);
      for (let i = 0; i < anchorList.length; i++) {
        let bestJ = -1, bestD = Infinity;
        const a = anchorList[i];
        for (let j = 0; j < anchorList.length; j++) {
          if (i === j) continue;
          const b = anchorList[j];
          if (findP(a.id) === findP(b.id)) continue;
          const d = Math.hypot(a.x - b.x, a.y - b.y);
          if (d < bestD) { bestD = d; bestJ = j; }
        }
        if (bestJ >= 0 && bestD < 35) {
          const b = anchorList[bestJ];
          union(a.id, b.id);
          a.adj.push({ to: b.id, type: 'plane_bridge', len: bestD });
          b.adj.push({ to: a.id, type: 'plane_bridge', len: bestD });
        }
      }
    }

    // Choose start pad: explicit > IC pad > connector pad > first pad
    let startNode = null;
    if (startPadIdx != null && padNodes.has(startPadIdx)) {
      startNode = padNodes.get(startPadIdx);
    } else if (pads.length) {
      const compById = new Map(board.components.map(c => [c.id, c]));
      const sorted = pads.slice().sort((a, b) => {
        const ka = (compById.get(a.compId) || {}).kind || 'Z';
        const kb = (compById.get(b.compId) || {}).kind || 'Z';
        const rank = k => (k === 'IC' ? 0 : k === 'J' ? 1 : k === 'Q' ? 2 : 3);
        return rank(ka) - rank(kb);
      });
      startNode = padNodes.get(sorted[0].idx);
    } else if (nodes.length) {
      startNode = nodes[0];
    }

    const steps = [];
    const visitedEdges = new Set();
    const visitedNodes = new Set();
    let branches = 0;

    if (startNode) {
      // Depth-first walk produces intuitive continuous trace-following order (main path first, then branches)
      const stack = [{ node: startNode, prevLayer: startNode.layer || 1 }];
      const walk = (u, prevLayer) => {
        visitedNodes.add(u.id);
        if (u.pad) {
          steps.push({
            type: 'pad',
            padIdx: u.pad.idx,
            ref: u.pad.ref,
            num: u.pad.num,
            pinName: u.pad.pinName,
            layer: u.pad.layer,
            x: u.pad.x,
            y: u.pad.y,
            label: `${steps.length === 0 ? '起点' : '到达'} ${u.pad.ref}.${u.pad.num} [${u.pad.pinName}]`,
          });
        }
        const unvisitedAdj = u.adj.filter(e => !visitedEdges.has(edgeKey(u.id, e)));
        if (unvisitedAdj.length > 1) branches += (unvisitedAdj.length - 1);
        // Prefer continuing on same layer first before branching
        unvisitedAdj.sort((a, b) => {
          const la = a.line ? a.line.layer : 0;
          const lb = b.line ? b.line.layer : 0;
          return (la === prevLayer ? 0 : 1) - (lb === prevLayer ? 0 : 1);
        });
        for (const e of unvisitedAdj) {
          const ek = edgeKey(u.id, e);
          if (visitedEdges.has(ek)) continue;
          visitedEdges.add(ek);
          const v = nodes[e.to];
          let nextLayer = prevLayer;
          if (e.type === 'trace' && e.line) {
            nextLayer = e.line.layer;
            // Detect layer transition at u if u is a via
            if (u.via && prevLayer && prevLayer !== nextLayer && prevLayer !== 12) {
              steps.push({
                type: 'via',
                viaIdx: u.via.idx,
                x: u.via.x,
                y: u.via.y,
                d: u.via.d,
                hole: u.via.hole,
                fromLayer: layerCodeOf(board, prevLayer),
                toLayer: layerCodeOf(board, nextLayer),
                label: `换层过孔 ${layerCodeOf(board, prevLayer)}→${layerCodeOf(board, nextLayer)} (${u.via.hole}/${u.via.d}mm)`,
              });
            }
            // Orient segment away from u
            const d1 = Math.hypot(e.line.x1 - u.x, e.line.y1 - u.y);
            const d2 = Math.hypot(e.line.x2 - u.x, e.line.y2 - u.y);
            const [sx1, sy1, sx2, sy2] = d1 <= d2
              ? [e.line.x1, e.line.y1, e.line.x2, e.line.y2]
              : [e.line.x2, e.line.y2, e.line.x1, e.line.y1];
            steps.push({
              type: 'trace',
              lineIdx: e.line.idx,
              layer: e.line.layer,
              layerCode: layerCodeOf(board, e.line.layer),
              x1: sx1, y1: sy1, x2: sx2, y2: sy2,
              w: e.line.w,
              len: e.len,
              label: `${layerCodeOf(board, e.line.layer)} 走线 · 宽 ${e.line.w.toFixed(2)}mm · 长 ${e.len.toFixed(2)}mm`,
            });
          } else if (e.type === 'plane_bridge') {
            steps.push({
              type: 'trace',
              lineIdx: -1,
              layer: prevLayer || 1,
              layerCode: '铜皮/铺铜',
              x1: u.x, y1: u.y, x2: v.x, y2: v.y,
              w: 0.4,
              len: e.len,
              label: `经铜皮/铺铜直连 (${e.len.toFixed(1)}mm)`,
            });
          }
          if (!visitedNodes.has(v.id)) walk(v, nextLayer);
          else if (v.pad && !steps.some(s => s.type === 'pad' && s.padIdx === v.pad.idx)) {
            steps.push({
              type: 'pad',
              padIdx: v.pad.idx, ref: v.pad.ref, num: v.pad.num, pinName: v.pad.pinName,
              layer: v.pad.layer, x: v.pad.x, y: v.pad.y,
              label: `到达 ${v.pad.ref}.${v.pad.num} [${v.pad.pinName}]`,
            });
          }
        }
      };
      walk(startNode, startNode.layer === 12 ? 1 : (startNode.layer || 1));
    }

    return {
      net: netName,
      steps,
      totalLenMm: Math.round(totalLenMm * 100) / 100,
      viaCount: vias.length,
      layers: Array.from(layerSet).map(lid => layerCodeOf(board, lid)),
      branches,
      minWidthMm: lines.length ? Math.min(...lines.map(l => l.w)) : 0,
      maxWidthMm: lines.length ? Math.max(...lines.map(l => l.w)) : 0,
    };
  }

  function edgeKey(uId, e) {
    if (e.line) return 'L:' + (e.line.subKey || e.line.idx);
    const a = Math.min(uId, e.to), b = Math.max(uId, e.to);
    return `E:${a}-${b}-${e.type}`;
  }

  /**
   * Cross-passive signal chain expansion (e.g. U_M1.PA10 --M1_HIN_U--> U_DRV1.HIN1
   * or U_DRV1.HO1 --M1_HO_U--> R_G1 (4.7Ω 0402) --M1_GH_U--> Q_1UH.G).
   * Returns a clean ordered 1D chain of { type: 'comp'|'wire', ... } plus all involved nets & compIds.
   */
  function buildSignalChain(board, seedNet, maxHops = 5) {
    if (!seedNet || !board.nets[seedNet]) return { items: [], nets: new Set(), compIds: new Set() };
    const compById = new Map(board.components.map(c => [c.id, c]));

    const netStats = (n) => {
      const ni = board.nets[n];
      if (!ni) return { len: 0, vias: 0, layers: '' };
      let len = 0;
      const lset = new Set();
      for (const li of ni.lineIds) {
        const ln = board.lines[li];
        len += Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1);
        lset.add(layerCodeOf(board, ln.layer));
      }
      return { len: Math.round(len * 10) / 10, vias: ni.viaIds.length, layers: Array.from(lset).join('→') || '铺铜' };
    };

    const isSeriesPassThrough = (comp, incomingNet) => {
      if (!comp) return null;
      if (!['R', 'L', 'D', 'TVS', 'NTC'].includes(comp.kind)) return null;
      const cPads = comp.padIds.map(i => board.pads[i]);
      const otherNets = Array.from(new Set(cPads.map(p => p.net).filter(n => n && n !== incomingNet)));
      if (otherNets.length !== 1) return null;
      const nextNet = otherNets[0];
      if (isPowerRailNet(nextNet)) return null; // Don't expand through pull-up/pull-down into global power rails
      return nextNet;
    };

    // Expand both directions from seedNet across series passives
    const visitedNets = new Set([seedNet]);
    const visitedComps = new Set();

    const expandSide = (startNet, excludeCompId, depth) => {
      if (depth >= maxHops || isPowerRailNet(startNet)) return [];
      const ni = board.nets[startNet];
      if (!ni) return [];
      const pads = ni.padIds.map(i => board.pads[i]);
      // Group pads by component
      const byComp = new Map();
      for (const p of pads) {
        if (!p.compId || p.compId === excludeCompId) continue;
        if (!byComp.has(p.compId)) byComp.set(p.compId, []);
        byComp.get(p.compId).push(p);
      }
      const endpoints = [];
      // Collect active terminals (IC/Q/J) vs series passives so high-R pull-downs (e.g. 100k Gate-Source)
      // don't hijack a clean Driver -> R_gate (4.7Ω) -> MOSFET Gate signal chain!
      const seriesCandidates = [];
      for (const [cid, cpads] of byComp.entries()) {
        const comp = compById.get(cid);
        if (!comp) continue;
        visitedComps.add(cid);
        const nextNet = isSeriesPassThrough(comp, startNet);
        if (nextNet && !visitedNets.has(nextNet)) {
          seriesCandidates.push({ comp, cpads, nextNet });
        } else {
          endpoints.push({ type: 'comp', comp, pinIn: cpads[0], pinOut: null, series: false, allPads: cpads });
        }
      }
      const hasActiveTerminal = endpoints.some(e => e.comp.kind === 'IC' || e.comp.kind === 'Q' || e.comp.kind === 'J');
      // Only hop through a series passive when no active IC/MOS/Connector already terminates here,
      // OR when the passive is a genuine low-impedance series element (R <= 2kΩ, L, D)
      seriesCandidates.sort((a, b) => (a.comp.elec.rOhm ?? 500) - (b.comp.elec.rOhm ?? 500));
      const chosenSeries = seriesCandidates.find(sc => !hasActiveTerminal || (sc.comp.elec.rOhm != null && sc.comp.elec.rOhm <= 2200) || sc.comp.kind === 'D' || sc.comp.kind === 'L');
      if (chosenSeries && !hasActiveTerminal) {
        const { comp, cpads, nextNet } = chosenSeries;
        visitedNets.add(nextNet);
        const pinIn = cpads[0];
        const pinOut = comp.padIds.map(i => board.pads[i]).find(p => p.net === nextNet);
        const rest = expandSide(nextNet, comp.id, depth + 1);
        return [
          { type: 'comp', comp, pinIn, pinOut, series: true },
          { type: 'wire', net: nextNet, stats: netStats(nextNet) },
          ...rest,
        ];
      }
      // Prefer IC / MOSFET / Connector as primary terminal node
      endpoints.sort((a, b) => {
        const rank = k => (k === 'IC' ? 0 : k === 'Q' ? 1 : k === 'J' ? 2 : 3);
        return rank(a.comp.kind) - rank(b.comp.kind);
      });
      return endpoints.slice(0, 3);
    };

    // Split pads on seedNet into two sides (e.g. source side vs sink side)
    const ni0 = board.nets[seedNet];
    const compsOnSeed = [];
    const seenSeed = new Set();
    for (const pid of ni0.padIds) {
      const p = board.pads[pid];
      if (!p.compId || seenSeed.has(p.compId)) continue;
      seenSeed.add(p.compId);
      const c = compById.get(p.compId);
      if (c) {
        visitedComps.add(c.id);
        compsOnSeed.push({ comp: c, pad: p });
      }
    }

    // Order seed endpoints: MCU/Connector on left, Driver/MOSFET on right, passives in middle
    const sideRank = c => {
      if (c.kind === 'J') return 0;
      if (c.kind === 'IC' && /MCU|AT32|STM32|F4/i.test(c.mpn + c.desc)) return 1;
      if (c.kind === 'IC') return 2;
      if (c.kind === 'R' || c.kind === 'L' || c.kind === 'D') return 3;
      if (c.kind === 'Q') return 4;
      return 5;
    };
    compsOnSeed.sort((a, b) => sideRank(a.comp) - sideRank(b.comp));

    let items = [];
    if (compsOnSeed.length >= 2) {
      const leftEntry = compsOnSeed[0];
      const leftNext = isSeriesPassThrough(leftEntry.comp, seedNet);
      let leftChain = [];
      if (leftNext && !visitedNets.has(leftNext)) {
        visitedNets.add(leftNext);
        const sub = expandSide(leftNext, leftEntry.comp.id, 1);
        const pinOut = leftEntry.comp.padIds.map(i => board.pads[i]).find(p => p.net === leftNext);
        leftChain = sub.slice().reverse().concat([
          { type: 'wire', net: leftNext, stats: netStats(leftNext) },
          { type: 'comp', comp: leftEntry.comp, pinIn: pinOut, pinOut: leftEntry.pad, series: true },
        ]);
      } else {
        leftChain = [{ type: 'comp', comp: leftEntry.comp, pinIn: leftEntry.pad, pinOut: leftEntry.pad, series: false }];
      }

      const rightChain = expandSide(seedNet, leftEntry.comp.id, 0);
      items = [...leftChain, { type: 'wire', net: seedNet, stats: netStats(seedNet), primary: true }, ...rightChain];
    } else if (compsOnSeed.length === 1) {
      items = [
        { type: 'comp', comp: compsOnSeed[0].comp, pinIn: compsOnSeed[0].pad, pinOut: null, series: false },
        { type: 'wire', net: seedNet, stats: netStats(seedNet), primary: true },
      ];
    } else {
      items = [{ type: 'wire', net: seedNet, stats: netStats(seedNet), primary: true }];
    }

    return { items, nets: visitedNets, compIds: visitedComps };
  }

  /**
   * One-click Single-IC Ecosystem Isolation: highlights this IC + every non-power net
   * connected to it + every passive/neighbor directly attached to those nets.
   */
  function getIcNeighborhood(board, compId) {
    const comp = board.components.find(c => c.id === compId);
    if (!comp) return { compIds: new Set(), nets: new Set(), bbox: board.meta.bbox };
    const compIds = new Set([comp.id]);
    const nets = new Set();
    for (const pid of comp.padIds) {
      const net = board.pads[pid].net;
      if (!net || isPowerRailNet(net)) continue;
      nets.add(net);
      const ni = board.nets[net];
      if (!ni) continue;
      for (const otherPid of ni.padIds) {
        const op = board.pads[otherPid];
        if (op.compId) compIds.add(op.compId);
      }
    }
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const c of board.components) {
      if (!compIds.has(c.id)) continue;
      if (c.bbox[0] < x0) x0 = c.bbox[0];
      if (c.bbox[1] < y0) y0 = c.bbox[1];
      if (c.bbox[2] > x1) x1 = c.bbox[2];
      if (c.bbox[3] > y1) y1 = c.bbox[3];
    }
    const bbox = isFinite(x0) ? [x0 - 2, y0 - 2, x1 + 2, y1 + 2] : comp.bbox;
    return { compIds, nets, bbox };
  }

  // Exact 2D segment-to-segment closest points
  function closestPointsSegSeg(ax, ay, bx, by, cx, cy, dx, dy) {
    const ux = bx - ax, uy = by - ay;
    const vx = dx - cx, vy = dy - cy;
    const wx = ax - cx, wy = ay - cy;
    const a = ux * ux + uy * uy;
    const b = ux * vx + uy * vy;
    const c = vx * vx + vy * vy;
    const d = ux * wx + uy * wy;
    const e = vx * wx + vy * wy;
    const D = a * c - b * b;
    let sc, sN, sD = D;
    let tc, tN, tD = D;
    if (D < 1e-10) {
      sN = 0; sD = 1; tN = e; tD = c;
    } else {
      sN = b * e - c * d;
      tN = a * e - b * d;
      if (sN < 0) { sN = 0; tN = e; tD = c; }
      else if (sN > sD) { sN = sD; tN = e + b; tD = c; }
    }
    if (tN < 0) {
      tN = 0;
      if (-d < 0) sN = 0;
      else if (-d > a) sN = sD;
      else { sN = -d; sD = a; }
    } else if (tN > tD) {
      tN = tD;
      if (-d + b < 0) sN = 0;
      else if (-d + b > a) sN = sD;
      else { sN = -d + b; sD = a; }
    }
    sc = Math.abs(sN) < 1e-10 ? 0 : sN / sD;
    tc = Math.abs(tN) < 1e-10 ? 0 : tN / tD;
    const px = ax + sc * ux, py = ay + sc * uy;
    const qx = cx + tc * vx, qy = cy + tc * vy;
    return { x1: px, y1: py, x2: qx, y2: qy, dist: Math.hypot(px - qx, py - qy) };
  }

  /**
   * Nearest-Neighbor Clearance Radar: checks ALL 4 same-layer geometry pairs
   * (lines<->lines, lines<->vias, vias<->vias, lines<->pads) for exact clearance in mm.
   */
  function computeNearestNeighbors(board, netName, topK = 3) {
    const ni = board.nets[netName];
    if (!ni) return [];
    const myLines = ni.lineIds.map(i => board.lines[i]);
    const myVias = ni.viaIds.map(i => board.vias[i]);
    const myPads = ni.padIds.map(i => board.pads[i]);
    if (!myLines.length && !myVias.length) return [];

    let bx0 = Infinity, by0 = Infinity, bx1 = -Infinity, by1 = -Infinity;
    const myLayers = new Set();
    for (const ln of myLines) {
      myLayers.add(ln.layer);
      bx0 = Math.min(bx0, ln.x1, ln.x2); bx1 = Math.max(bx1, ln.x1, ln.x2);
      by0 = Math.min(by0, ln.y1, ln.y2); by1 = Math.max(by1, ln.y1, ln.y2);
    }
    for (const v of myVias) {
      bx0 = Math.min(bx0, v.x); bx1 = Math.max(bx1, v.x);
      by0 = Math.min(by0, v.y); by1 = Math.max(by1, v.y);
    }
    const margin = 1.8;
    const bestByNet = new Map();
    const record = (otherNet, clr, x1, y1, x2, y2, layer) => {
      const prev = bestByNet.get(otherNet);
      if (!prev || clr < prev.distMm) {
        bestByNet.set(otherNet, {
          distMm: clr, x1, y1, x2, y2, otherNet, layer,
          layerCode: layerCodeOf(board, layer),
        });
      }
    };

    // 1. myLines & myVias vs otherLines
    for (const other of board.lines) {
      if (!other.net || other.net === netName) continue;
      if (Math.max(other.x1, other.x2) < bx0 - margin || Math.min(other.x1, other.x2) > bx1 + margin) continue;
      if (Math.max(other.y1, other.y2) < by0 - margin || Math.min(other.y1, other.y2) > by1 + margin) continue;

      if (myLayers.has(other.layer)) {
        for (const ln of myLines) {
          if (ln.layer !== other.layer) continue;
          if (Math.max(other.x1, other.x2) < Math.min(ln.x1, ln.x2) - margin) continue;
          if (Math.min(other.x1, other.x2) > Math.max(ln.x1, ln.x2) + margin) continue;
          if (Math.max(other.y1, other.y2) < Math.min(ln.y1, ln.y2) - margin) continue;
          if (Math.min(other.y1, other.y2) > Math.max(ln.y1, ln.y2) + margin) continue;
          const cp = closestPointsSegSeg(ln.x1, ln.y1, ln.x2, ln.y2, other.x1, other.y1, other.x2, other.y2);
          record(other.net, Math.max(0, cp.dist - (ln.w + other.w) * 0.5), cp.x1, cp.y1, cp.x2, cp.y2, ln.layer);
        }
      }
      for (const v of myVias) {
        if (v.x < Math.min(other.x1, other.x2) - margin || v.x > Math.max(other.x1, other.x2) + margin) continue;
        if (v.y < Math.min(other.y1, other.y2) - margin || v.y > Math.max(other.y1, other.y2) + margin) continue;
        const cp = closestPointsSegSeg(v.x, v.y, v.x, v.y, other.x1, other.y1, other.x2, other.y2);
        record(other.net, Math.max(0, cp.dist - v.d * 0.5 - other.w * 0.5), cp.x1, cp.y1, cp.x2, cp.y2, other.layer);
      }
    }

    // 2. myLines & myVias vs otherVias
    for (const v of board.vias) {
      if (!v.net || v.net === netName) continue;
      if (v.x < bx0 - margin || v.x > bx1 + margin || v.y < by0 - margin || v.y > by1 + margin) continue;
      for (const ln of myLines) {
        const cp = closestPointsSegSeg(ln.x1, ln.y1, ln.x2, ln.y2, v.x, v.y, v.x, v.y);
        record(v.net, Math.max(0, cp.dist - ln.w * 0.5 - v.d * 0.5), cp.x1, cp.y1, cp.x2, cp.y2, ln.layer);
      }
      for (const mv of myVias) {
        const d = Math.hypot(mv.x - v.x, mv.y - v.y);
        if (d < margin) {
          record(v.net, Math.max(0, d - (mv.d + v.d) * 0.5), mv.x, mv.y, v.x, v.y, 1);
        }
      }
    }

    // 3. myLines vs otherPads (catches tight trace-to-pad clearances on L1/L6!)
    for (const p of board.pads) {
      if (!p.net || p.net === netName) continue;
      if (p.x < bx0 - margin || p.x > bx1 + margin || p.y < by0 - margin || p.y > by1 + margin) continue;
      const pr = Math.min(p.w, p.h) * 0.5;
      for (const ln of myLines) {
        if (p.layer !== 12 && p.layer !== ln.layer) continue;
        const cp = closestPointsSegSeg(ln.x1, ln.y1, ln.x2, ln.y2, p.x, p.y, p.x, p.y);
        if (cp.dist < margin + pr) {
          // Exact point-to-pad-polygon distance when within close range
          let minPolyD = Math.max(0, cp.dist - pr);
          let bestPx = p.x, bestPy = p.y;
          if (p.poly && p.poly.length >= 3) {
            minPolyD = Infinity;
            for (let k = 0; k < p.poly.length; k++) {
              const a = p.poly[k], b2 = p.poly[(k + 1) % p.poly.length];
              const ep = closestPointsSegSeg(ln.x1, ln.y1, ln.x2, ln.y2, a[0], a[1], b2[0], b2[1]);
              if (ep.dist < minPolyD) { minPolyD = ep.dist; bestPx = ep.x2; bestPy = ep.y2; }
            }
          }
          record(p.net, Math.max(0, minPolyD - ln.w * 0.5), cp.x1, cp.y1, bestPx, bestPy, ln.layer);
        }
      }
    }

    return Array.from(bestByNet.values()).sort((a, b) => a.distMm - b.distMm).slice(0, topK);
  }

  global.ChainEngine = {
    isPowerRailNet,
    layerCodeOf,
    pointInsidePadPolyOrBox,
    splitSegmentsAtAnchors,
    buildStepTrace,
    buildSignalChain,
    getIcNeighborhood,
    computeNearestNeighbors,
  };
})(window);
