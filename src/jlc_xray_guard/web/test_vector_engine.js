/**
 * 3-State Golden Connection Test Vector & Automated Fault Diagnosis Engine.
 * Converts hardware bring-up & continuity verification into computable test vectors across:
 *   - Stage 1 (cold): Unpowered 0V checks — power-rail shorts, shunts/inductors, MOSFET body
 *     diodes, TVS/Schottky/signal diode polarity, precision divider/NTC/BEMF resistances.
 *   - Stage 2 (half): Safe-wake logic-only (+3V3 limited / VBAT=0V or 8V soft-ramp) — SWD MCU
 *     liveness, voltage-divider ADC predictions (exact Ohm's law from BOM values!), LDO/Buck wake.
 *   - Stage 3 (live): Current-limited full-power dynamic checks — 24V VBAT_SENSE divider,
 *     12V/5V/3V3 rail regulation, gate-driver bootstrap VB-VS.
 * Provides:
 *   - Exact physical probing pad coordinates (x, y mm) for future flying-probe / wireless probe
 *   - Automated natural-input measurement parser & tolerance judge (PASS / WARN / FAIL)
 *   - Computable fault-cause diagnosis referencing the exact suspect components on the board
 */
(function (global) {
  'use strict';

  function parseNumericInput(raw, mode) {
    if (raw == null) return null;
    const s = String(raw).trim();
    if (!s) return null;
    if (/^(ol|open|inf|∞|开路)$/i.test(s)) return { isOL: true, val: Infinity };
    const clean = s.replace(/[μµ]/g, 'u').replace(/Ω|ohm/gi, '').trim();
    const m = clean.match(/^(-?\d+(?:\.\d+)?)\s*([pnumkKM]?)\s*([VvAaFf]?)$/);
    if (!m) return null;
    const num = parseFloat(m[1]);
    const pref = m[2];
    const scale = { p: 1e-12, n: 1e-9, u: 1e-6, m: 1e-3, '': 1, k: 1e3, K: 1e3, M: 1e6 }[pref] ?? 1;
    // Note: in 'volt'/'diode' mode plain "0.52" means 0.52V; "520mV" -> 0.52V
    // In 'curr' mode plain "25" or "25mA" -> if no prefix and mode==='curr', assume mA
    if (mode === 'curr' && pref === '' && m[3] === '') return { isOL: false, val: num * 1e-3 };
    return { isOL: false, val: num * scale };
  }

  function formatByMode(val, mode) {
    if (!isFinite(val)) return 'OL';
    if (mode === 'ohm' || mode === 'beep') return global.MultimeterEngine.formatOhm(val);
    if (mode === 'diode' || mode === 'volt') return `${val.toFixed(3)} V`;
    if (mode === 'curr') return val < 1 ? `${(val * 1000).toFixed(1)} mA` : `${val.toFixed(2)} A`;
    if (mode === 'cap') return global.MultimeterEngine.formatCap(val);
    return String(val);
  }

  function parseFormattedOhm(str) {
    if (!str || str === 'OL' || str === '----' || str === 'SHORT') return Infinity;
    const m = String(str).match(/([\d.]+)\s*(mΩ|kΩ|MΩ|Ω)/);
    if (!m) return Infinity;
    const v = parseFloat(m[1]);
    return v * ({ 'mΩ': 1e-3, 'Ω': 1, 'kΩ': 1e3, 'MΩ': 1e6 }[m[2]] || 1);
  }

  function parseFormattedVolt(str) {
    if (!str || str === 'OL' || str === '----') return Infinity;
    const m = String(str).match(/([\d.]+)\s*V/);
    return m ? parseFloat(m[1]) : Infinity;
  }

  /**
   * Discover resistive voltage dividers (Rail --Rtop--> MidNet --Rbot--> GND) automatically
   * from the circuit graph so half-power & live ADC voltage expectations are 100% computed!
   */
  function findVoltageDividers(graph, railNets, gndNet) {
    const dividers = [];
    const byNet = new Map();
    for (const r of graph.resistors) {
      if (r.rOhm < 50) continue; // ignore shunts & inductors
      (byNet.get(r.netA) || byNet.set(r.netA, []).get(r.netA)).push({ r, other: r.netB });
      (byNet.get(r.netB) || byNet.set(r.netB, []).get(r.netB)).push({ r, other: r.netA });
    }
    const railSet = new Set(railNets);
    for (const [midNet, links] of byNet.entries()) {
      if (midNet === gndNet || railSet.has(midNet)) continue;
      const toRail = links.filter(l => railSet.has(l.other));
      const toGnd = links.filter(l => l.other === gndNet);
      if (toRail.length && toGnd.length) {
        const rTop = toRail[0].r, rBot = toGnd[0].r;
        const rail = toRail[0].other;
        const ratio = rBot.rOhm / (rTop.rOhm + rBot.rOhm);
        dividers.push({ midNet, rail, rTop, rBot, ratio });
      }
    }
    return dividers;
  }

  function inferRailVoltage(netName) {
    if (/3V3|3\.3V/i.test(netName)) return 3.3;
    if (/5V/i.test(netName)) return 5.0;
    if (/12V/i.test(netName)) return 12.0;
    if (/VBAT|VIN|VBUS/i.test(netName)) return 24.0;
    return null;
  }

  /**
   * Generate the complete 3-State Golden Connection Test Vector Table for ANY EasyEDA Pro board!
   */
  function generateGoldenVectors(board, circuitGraph = null) {
    const graph = circuitGraph || global.MultimeterEngine.buildCircuitGraph(board);
    const netNames = Object.keys(board.nets);
    const gndNet = netNames.find(n => /^GND$/i.test(n)) || netNames.find(n => /GND/i.test(n));
    const gndPad = gndNet ? global.MultimeterEngine.pickBestProbePad(board, gndNet) : null;
    const vectors = [];
    let seq = 1;

    const pushVec = (v) => {
      const pRed = v.redPadIdx != null ? board.pads[v.redPadIdx] : null;
      const pBlk = v.blkPadIdx != null ? board.pads[v.blkPadIdx] : null;
      vectors.push(Object.assign({
        id: `TV${String(seq++).padStart(2, '0')}`,
        redCoord: pRed ? [pRed.x, pRed.y] : null,
        blkCoord: pBlk ? [pBlk.x, pBlk.y] : null,
        redLabel: pRed ? `${pRed.ref}.${pRed.num} (${pRed.net || 'NC'})` : '-',
        blkLabel: pBlk ? `${pBlk.ref}.${pBlk.num} (${pBlk.net || 'NC'})` : '-',
      }, v));
    };

    // ==================== STAGE 1: COLD UNPOWERED (0V) ====================
    // 1A. All detected power rails vs GND (Ohm)
    const powerRails = [];
    const railDefs = [
      [/^VBAT_IN$/i, '电池主输入 VBAT_IN 对地冷测'],
      [/^VBAT_BUS$/i, '主母线 VBAT_BUS 对地冷测'],
      [/^VBAT$/i, 'VBAT 主电源对地冷测'],
      [/^\+?12V/i, '12V 驱动电源轨对地冷测'],
      [/^\+?5V/i, '5V 电源轨对地冷测'],
      [/^\+?3V3/i, '3.3V 逻辑电源轨对地冷测'],
    ];
    for (const [re, title] of railDefs) {
      const hit = netNames.find(n => re.test(n));
      if (!hit || !gndPad) continue;
      powerRails.push(hit);
      const pad = global.MultimeterEngine.pickBestProbePad(board, hit);
      if (!pad) continue;
      const res = global.MultimeterEngine.measurePads(board, graph, pad, gndPad, 'ohm');
      const rNom = parseFormattedOhm(res.display);
      const suspects = res.branches.map(b => b.label).slice(0, 3);
      pushVec({
        stage: 'cold', category: '电源防短路', title, mode: 'ohm',
        netA: hit, netB: gndNet, redPadIdx: pad.idx, blkPadIdx: gndPad.idx,
        nominal: rNom, expectedStr: res.display,
        minVal: isFinite(rNom) ? Math.max(20, rNom * 0.72) : 1000,
        maxVal: isFinite(rNom) ? rNom * 1.28 : Infinity,
        expectOL: !isFinite(rNom),
        shortThreshold: 20,
        suspects: suspects.length ? suspects : [hit + ' 滤波电容/稳压芯片'],
        why: `验证 ${hit} 无对地硬短路，并核对分压/泄放回路阻值`,
      });
    }

    // 1B. Low-resistance bridges: Shunt resistors & Power Inductors (Continuity Beep)
    const seenLowPair = new Set();
    for (const r of graph.resistors) {
      if (r.rOhm > 1.5) continue;
      const pk = [r.netA, r.netB].sort().join('||');
      if (seenLowPair.has(pk)) continue;
      seenLowPair.add(pk);
      const pA = global.MultimeterEngine.pickBestProbePad(board, r.netA);
      const pB = global.MultimeterEngine.pickBestProbePad(board, r.netB);
      if (!pA || !pB) continue;
      const res = global.MultimeterEngine.measurePads(board, graph, pA, pB, 'beep');
      const rNom = parseFormattedOhm(res.display);
      pushVec({
        stage: 'cold', category: '低阻通路', title: `${r.comp.kind === 'L' ? '电感直通' : '采样/低阻通路'} ${r.netA} ↔ ${r.netB}`,
        mode: 'beep', netA: r.netA, netB: r.netB, redPadIdx: pA.idx, blkPadIdx: pB.idx,
        nominal: rNom, expectedStr: res.display,
        minVal: 0, maxVal: Math.max(2.0, rNom * 3 + 0.5), expectOL: false,
        suspects: res.branches.map(b => b.label).slice(0, 3),
        why: `确认 ${r.comp.ref} 无虚焊断路（应蜂鸣导通，表笔本身接触电阻约 0.1–0.5Ω）`,
      });
    }

    // 1C. TVS & Key Diodes (Polarity Forward Check!)
    const seenDioPair = new Set();
    for (const d of graph.diodes) {
      if (d.comp.kind === 'Q') continue; // MOSFETs handled in grouped phase section
      const pk = `${d.anodeNet}->${d.cathodeNet}`;
      if (seenDioPair.has(pk)) continue;
      seenDioPair.add(pk);
      // Skip duplicating all 12 identical bootstrap diodes if >4; keep 1 per channel (U phase) + all TLM + TVS
      if (/D_BS\d[VW]/i.test(d.comp.ref)) continue;
      const pA = global.MultimeterEngine.pickBestProbePad(board, d.anodeNet);
      const pK = global.MultimeterEngine.pickBestProbePad(board, d.cathodeNet);
      if (!pA || !pK) continue;
      const res = global.MultimeterEngine.measurePads(board, graph, pA, pK, 'diode');
      const vfNom = parseFormattedVolt(res.display);
      pushVec({
        stage: 'cold', category: '极性核验', title: `${d.comp.ref} (${d.comp.value}) 正向压降`,
        mode: 'diode', netA: d.anodeNet, netB: d.cathodeNet, redPadIdx: pA.idx, blkPadIdx: pK.idx,
        nominal: vfNom, expectedStr: res.display,
        minVal: Math.max(0.12, vfNom - 0.14), maxVal: vfNom + 0.16, expectOL: false,
        suspects: [`${d.comp.ref} (${d.comp.value} ${d.comp.fp})`],
        why: `红接阳极(${d.anodeNet})、黑接阴极(${d.cathodeNet})应导通约 ${res.display}，对调表笔应为 OL（验证未焊反）`,
      });
    }

    // 1D. All Motor Phase Lower MOSFET Body Diodes (Red=GND, Black=PH -> ~0.53V)
    const phaseNets = netNames.filter(n => /PH_[UVW]$/i.test(n)).sort();
    for (const ph of phaseNets) {
      if (!gndPad) break;
      const pPh = global.MultimeterEngine.pickBestProbePad(board, ph);
      if (!pPh) continue;
      const res = global.MultimeterEngine.measurePads(board, graph, gndPad, pPh, 'diode');
      const vfNom = parseFormattedVolt(res.display);
      pushVec({
        stage: 'cold', category: 'MOS体二极管', title: `相线 ${ph} 下管体二极管 (红GND/黑相)`,
        mode: 'diode', netA: gndNet, netB: ph, redPadIdx: gndPad.idx, blkPadIdx: pPh.idx,
        nominal: vfNom, expectedStr: res.display,
        minVal: 0.35, maxVal: 0.72, expectOL: false,
        suspects: res.branches.map(b => b.label).slice(0, 2),
        why: `验证 ${ph} 下管 MOS 体二极管完整且无击穿短路；反测应接近 OL`,
      });
    }

    // 1E. Precision Divider / NTC / Sense Net Resistance Checks
    const dividers = gndNet ? findVoltageDividers(graph, powerRails, gndNet) : [];
    for (const dv of dividers) {
      const pMid = global.MultimeterEngine.pickBestProbePad(board, dv.midNet);
      if (!pMid || !gndPad) continue;
      const res = global.MultimeterEngine.measurePads(board, graph, pMid, gndPad, 'ohm');
      const rNom = parseFormattedOhm(res.display);
      pushVec({
        stage: 'cold', category: '采样网络', title: `采样点 ${dv.midNet} 对地阻值`,
        mode: 'ohm', netA: dv.midNet, netB: gndNet, redPadIdx: pMid.idx, blkPadIdx: gndPad.idx,
        nominal: rNom, expectedStr: res.display,
        minVal: rNom * 0.85, maxVal: rNom * 1.15, expectOL: false,
        suspects: [dv.rBot.note, dv.rTop.note],
        why: `核实 ${dv.rBot.comp.ref}(${dv.rBot.comp.value}) 与 ${dv.rTop.comp.ref}(${dv.rTop.comp.value}) 未贴错或虚焊`,
      });
    }

    // ==================== STAGE 2: HALF-POWERED SAFE WAKE ====================
    const net3v3 = netNames.find(n => /^\+?3V3$/i.test(n));
    const swdPads = board.components.filter(c => /SWD/i.test(c.ref));
    const mcus = board.components.filter(c => c.kind === 'IC' && /AT32|STM32|MCU|F421/i.test(c.mpn + c.desc));
    if (net3v3 && gndPad) {
      const p3v3 = global.MultimeterEngine.pickBestProbePad(board, net3v3);
      if (p3v3) {
        const expMaMin = Math.max(5, mcus.length * 4);
        const expMaMax = Math.max(25, mcus.length * 14 + 15);
        pushVec({
          stage: 'half', category: '逻辑轻唤醒', title: `VBAT=0V 单独给 +3V3 供电 (限流 50mA) 测静态电流`,
          mode: 'curr', netA: net3v3, netB: gndNet, redPadIdx: p3v3.idx, blkPadIdx: gndPad.idx,
          nominal: ((expMaMin + expMaMax) * 0.5) * 1e-3,
          expectedStr: `${expMaMin}–${expMaMax} mA`,
          minVal: expMaMin * 1e-3, maxVal: expMaMax * 1e-3, expectOL: false,
          suspects: mcus.map(m => m.ref).slice(0, 4),
          why: `主母线零电压绝对防炸管！验证 ${mcus.length} 颗 MCU 与 LDO 无逻辑域漏电${swdPads.length ? '，此时可接 DAPLink 识别全部 SWD 口' : ''}`,
        });
      }
    }

    // Half-power divider voltage predictions for 3.3V-referenced dividers (e.g. BOARD_NTC!)
    for (const dv of dividers) {
      const vRail = inferRailVoltage(dv.rail);
      if (vRail == null || vRail > 5.5 || !gndPad) continue;
      const pMid = global.MultimeterEngine.pickBestProbePad(board, dv.midNet);
      if (!pMid) continue;
      const vNom = vRail * dv.ratio;
      const adc12 = Math.round((vNom / 3.3) * 4095);
      pushVec({
        stage: 'half', category: '分压基准', title: `${dv.rail}(${vRail}V) 上电测 ${dv.midNet} 直流电压 (理论 ADC≈${adc12})`,
        mode: 'volt', netA: dv.midNet, netB: gndNet, redPadIdx: pMid.idx, blkPadIdx: gndPad.idx,
        nominal: vNom, expectedStr: `${vNom.toFixed(3)} V`,
        minVal: vNom * 0.90, maxVal: vNom * 1.10, expectOL: false,
        suspects: [dv.rTop.note, dv.rBot.note],
        why: `欧姆分压公式: ${vRail}V × ${dv.rBot.comp.value} / (${dv.rTop.comp.value} + ${dv.rBot.comp.value}) = ${vNom.toFixed(3)}V`,
      });
    }

    // Half-power soft-ramp VBAT=8V / 100mA check for 5V & 3.3V rails
    for (const [re, targetV, title] of [
      [/^\+?5V$/i, 5.0, 'VBAT=8V/100mA 软起机测 +5V Buck 输出'],
      [/^\+?3V3$/i, 3.3, 'VBAT=8V/100mA 软起机测 +3V3 LDO 输出'],
    ]) {
      const hit = netNames.find(n => re.test(n));
      if (!hit || !gndPad) continue;
      const pad = global.MultimeterEngine.pickBestProbePad(board, hit);
      if (!pad) continue;
      pushVec({
        stage: 'half', category: '软启稳压', title, mode: 'volt',
        netA: hit, netB: gndNet, redPadIdx: pad.idx, blkPadIdx: gndPad.idx,
        nominal: targetV, expectedStr: `${targetV.toFixed(2)} V`,
        minVal: targetV * 0.96, maxVal: targetV * 1.04, expectOL: false,
        suspects: [hit + ' 稳压器与反馈分压电阻'],
        why: `低压限流软起机下验证 DC-DC/LDO 正常启振且输出准确`,
      });
    }

    // ==================== STAGE 3: FULL-POWER DYNAMIC (eFuse Protected) ====================
    const net12v = netNames.find(n => /^\+?12V/i.test(n));
    if (net12v && gndPad) {
      const pad = global.MultimeterEngine.pickBestProbePad(board, net12v);
      if (pad) {
        pushVec({
          stage: 'live', category: '高压稳压', title: 'VBAT=16–24V(限流0.5A) 测 +12V_DRV 栅极驱动电源',
          mode: 'volt', netA: net12v, netB: gndNet, redPadIdx: pad.idx, blkPadIdx: gndPad.idx,
          nominal: 12.0, expectedStr: '12.00 V',
          minVal: 11.4, maxVal: 12.6, expectOL: false,
          suspects: ['U_12V (SY8303AIC)', 'R_12V_FBT/FBB'],
          why: `确保 4 颗 FD6288 栅极驱动拥有干净 12V 供电（过低会导致 MOS 未完全导通发热）`,
        });
      }
    }

    for (const dv of dividers) {
      const vRail = inferRailVoltage(dv.rail);
      if (vRail == null || vRail <= 5.5 || !gndPad) continue;
      const pMid = global.MultimeterEngine.pickBestProbePad(board, dv.midNet);
      if (!pMid) continue;
      const vNom = vRail * dv.ratio;
      const adc12 = Math.round((vNom / 3.3) * 4095);
      pushVec({
        stage: 'live', category: '母线采样', title: `VBAT=${vRail}V 时测 ${dv.midNet} 分压 (理论 ADC≈${adc12})`,
        mode: 'volt', netA: dv.midNet, netB: gndNet, redPadIdx: pMid.idx, blkPadIdx: gndPad.idx,
        nominal: vNom, expectedStr: `${vNom.toFixed(3)} V`,
        minVal: vNom * 0.96, maxVal: vNom * 1.04, expectOL: false,
        suspects: [dv.rTop.note, dv.rBot.note],
        why: `公式: ${vRail}V × ${dv.rBot.comp.value} / (${dv.rTop.comp.value} + ${dv.rBot.comp.value}) = ${vNom.toFixed(3)}V（必须 <3.3V 防烧 MCU ADC！）`,
      });
    }

    return vectors;
  }

  /**
   * Computable Pass / Warn / Fail Judge + Automatic Fault-Cause Diagnosis!
   */
  function evaluateMeasurement(vec, rawInput) {
    const parsed = parseNumericInput(rawInput, vec.mode);
    if (!parsed) return null;
    const susp = (vec.suspects || []).join('、') || vec.netA;

    if (vec.expectOL) {
      if (parsed.isOL || parsed.val >= vec.minVal) {
        return { verdict: 'pass', measuredStr: formatByMode(parsed.val, vec.mode), deltaStr: '符合预期', diagnosis: '✅ 开路/高阻正常' };
      }
      return {
        verdict: 'fail', measuredStr: formatByMode(parsed.val, vec.mode), deltaStr: '阻值过低',
        diagnosis: `❌ 异常导通/漏电！优先排查 ${susp} 是否连锡、焊反或击穿`,
      };
    }

    if (parsed.isOL) {
      const hint = vec.mode === 'diode'
        ? `❌ 实测开路 OL！疑似 ${susp} 虚焊开路，或二极管极性焊反（对调表笔反测确认）`
        : `❌ 实测开路 OL！疑似 ${susp} 虚焊、漏贴或走线断裂`;
      return { verdict: 'fail', measuredStr: 'OL', deltaStr: '开路', diagnosis: hint };
    }

    const v = parsed.val;
    const deltaPct = (isFinite(vec.nominal) && vec.nominal > 1e-9)
      ? Math.round(((v - vec.nominal) / vec.nominal) * 1000) / 10 : 0;
    const deltaStr = `${deltaPct >= 0 ? '+' : ''}${deltaPct}%`;

    // Hard short-circuit detection first!
    if ((vec.mode === 'ohm' && vec.shortThreshold && v < vec.shortThreshold) || (vec.mode === 'diode' && v < 0.08)) {
      return {
        verdict: 'fail', measuredStr: formatByMode(v, vec.mode), deltaStr: '硬短路!',
        diagnosis: `❌ 严重短路报警（禁止上电！）请优先排查 ${susp} 焊锡连桥或芯片/MOS 击穿`,
      };
    }

    if (v >= vec.minVal && v <= vec.maxVal) {
      return { verdict: 'pass', measuredStr: formatByMode(v, vec.mode), deltaStr, diagnosis: '✅ 落在理论容差窗内，连接正常' };
    }

    // Soft warning band vs hard fail
    const widenMin = vec.minVal * 0.75;
    const widenMax = vec.maxVal * 1.35;
    if (v >= widenMin && v <= widenMax) {
      return {
        verdict: 'warn', measuredStr: formatByMode(v, vec.mode), deltaStr,
        diagnosis: `⚠️ 轻度偏离理论值（可能受芯片内部 ESD/表笔接触阻或器件温漂影响），建议复核 ${susp}`,
      };
    }
    const dir = v < vec.minVal ? '偏低（疑似局部漏电/并联错值）' : '偏高（疑似虚焊/串联错值）';
    return {
      verdict: 'fail', measuredStr: formatByMode(v, vec.mode), deltaStr,
      diagnosis: `❌ 读数显著${dir}！重点核查 ${susp}`,
    };
  }

  /**
   * Build machine-readable Golden Flying-Probe / Hardware-Probe Test Vector JSON.
   */
  function exportGoldenVectorsPayload(board, vectors, measuredMap = {}) {
    return {
      schema: 'pcb-xray-golden-vectors/v1',
      board: {
        title: board.meta.title,
        fingerprint: board.meta.fingerprint,
        widthMm: board.meta.widthMm,
        heightMm: board.meta.heightMm,
      },
      generatedAt: new Date().toISOString(),
      vectors: vectors.map(v => ({
        id: v.id,
        stage: v.stage,
        category: v.category,
        title: v.title,
        mode: v.mode,
        probeRed: { pad: v.redLabel, xyMm: v.redCoord, net: v.netA },
        probeBlack: { pad: v.blkLabel, xyMm: v.blkCoord, net: v.netB },
        expected: { display: v.expectedStr, nominal: isFinite(v.nominal) ? v.nominal : null, min: isFinite(v.minVal) ? v.minVal : null, max: isFinite(v.maxVal) ? v.maxVal : null, expectOL: v.expectOL },
        suspects: v.suspects,
        measured: measuredMap[v.id] || null,
      })),
    };
  }

  global.TestVectorEngine = {
    generateGoldenVectors,
    evaluateMeasurement,
    exportGoldenVectorsPayload,
    parseNumericInput,
  };
})(window);
