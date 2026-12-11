/**
 * Browser-side zero-dependency EasyEDA Pro (.epcb2 & .epro2 ZIP) parser.
 * 100% parity with epcb2_extractor.py:
 *  - Bracket-balanced JSON decode (safe with literal '|' inside JSON string values)
 *  - Append-only journal replay (tombstoned `{}` records properly deleted)
 *  - Full 4-doc join: SYMBOL (pin names/types) + DEVICE (values/specs/LCSC/datasheet) + FOOTPRINT + PCB
 *  - Pure-JS ZIP reader using native DecompressionStream('deflate-raw') for .epro2 drag-and-drop
 */
(function (global) {
  'use strict';

  const MIL_TO_MM = 0.0254;
  const POURED_TO_MM = 0.254;

  const COPPER_LAYER_DEFAULTS = {
    1:  { code: 'L1',  name: 'Top Layer',    oz: 2.0, color: '#E86A6A', order: 1 },
    15: { code: 'L2',  name: 'Inner 1',      oz: 1.0, color: '#58B4E8', order: 2 },
    16: { code: 'L3',  name: 'Inner 2',      oz: 1.0, color: '#E9A94B', order: 3 },
    17: { code: 'L4',  name: 'Inner 3',      oz: 1.0, color: '#4FD1A5', order: 4 },
    18: { code: 'L5',  name: 'Inner 4',      oz: 1.0, color: '#A78BFA', order: 5 },
    19: { code: 'L6i', name: 'Inner 5',      oz: 1.0, color: '#F472B6', order: 6 },
    20: { code: 'L7i', name: 'Inner 6',      oz: 1.0, color: '#FBBF24', order: 7 },
    2:  { code: 'Bot', name: 'Bottom Layer', oz: 2.0, color: '#6495ED', order: 99 },
  };

  function r4(v) { return Math.round(v * 10000) / 10000; }
  function r3(v) { return Math.round(v * 1000) / 1000; }
  function r2(v) { return Math.round(v * 100) / 100; }

  function rotPt(x, y, deg) {
    const rad = deg * Math.PI / 180;
    const c = Math.cos(rad), s = Math.sin(rad);
    return [x * c - y * s, x * s + y * c];
  }

  function extractFirstJsonObject(str) {
    let i = 0;
    const n = str.length;
    while (i < n && str.charCodeAt(i) <= 32) i++;
    if (i >= n) return null;
    const open = str[i];
    if (open !== '{' && open !== '[') return null;
    const close = open === '{' ? '}' : ']';
    let depth = 0, inStr = false, esc = false;
    for (let j = i; j < n; j++) {
      const ch = str[j];
      if (inStr) {
        if (esc) { esc = false; }
        else if (ch === '\\') { esc = true; }
        else if (ch === '"') { inStr = false; }
      } else {
        if (ch === '"') inStr = true;
        else if (ch === open) depth++;
        else if (ch === close) {
          depth--;
          if (depth === 0) {
            return JSON.parse(str.slice(i, j + 1));
          }
        }
      }
    }
    return null;
  }

  function simpleHash16(str) {
    let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
    for (let i = 0; i < str.length; i++) {
      const ch = str.charCodeAt(i);
      h1 = Math.imul(h1 ^ ch, 2654435761);
      h2 = Math.imul(h2 ^ ch, 1597334677);
    }
    h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
    h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
    return ((h2 >>> 0).toString(16).padStart(8, '0') + (h1 >>> 0).toString(16).padStart(8, '0'));
  }

  function parseEdocSections(text) {
    const sections = [];
    let cur = null;
    const lines = text.split(/\r?\n/);
    for (let idx = 0; idx < lines.length; idx++) {
      const raw = lines[idx].trim();
      if (!raw) continue;
      const sep = raw.indexOf('||');
      if (sep < 0) continue;
      let head, body;
      try {
        head = JSON.parse(raw.slice(0, sep));
      } catch (_) {
        continue;
      }
      const rest = raw.slice(sep + 2);
      try {
        body = extractFirstJsonObject(rest) || {};
      } catch (_) {
        continue;
      }
      if (head.type === 'DOCHEAD') {
        cur = { docType: body.docType, uuid: body.uuid, records: [] };
        sections.push(cur);
      }
      if (cur) cur.records.push([head, body]);
    }
    return sections;
  }

  function replayLiveRecords(records) {
    const live = new Map();
    const anon = [];
    for (let i = 0; i < records.length; i++) {
      const [h, b] = records[i];
      const t = String(h.type || '');
      const rid = h.id;
      const hasBody = b && typeof b === 'object' && Object.keys(b).length > 0;
      if (rid === undefined || rid === null) {
        if (hasBody) anon.push([h, b]);
        continue;
      }
      const key = t + '\0' + String(rid);
      if (hasBody) live.set(key, [h, b]);
      else live.delete(key);
    }
    return anon.concat(Array.from(live.values()));
  }

  function arcPoints(p0, p1, angleDeg, maxSteps = 16) {
    const [ax, ay] = p0, [bx, by] = p1;
    const dx = bx - ax, dy = by - ay;
    const d = Math.hypot(dx, dy);
    if (d < 1e-9) return [p1];
    const th = Math.abs(angleDeg) * Math.PI / 180;
    const sign = angleDeg > 0 ? 1 : -1;
    const nSteps = Math.max(4, Math.min(maxSteps, Math.ceil(Math.abs(angleDeg) / 15) + 2));
    let cx, cy, r, a0, sweep;
    if (Math.abs(Math.abs(angleDeg) - 180) < 1e-5) {
      cx = (ax + bx) / 2; cy = (ay + by) / 2; r = d / 2;
      a0 = Math.atan2(ay - cy, ax - cx); sweep = Math.PI;
    } else {
      const sh = Math.sin(th / 2);
      if (Math.abs(sh) < 1e-9) return [p1];
      r = d / (2 * sh);
      const mx = (ax + bx) / 2, my = (ay + by) / 2;
      const nx = -dy / d, ny = dx / d;
      const h = Math.sqrt(Math.max(0, r * r - (d / 2) * (d / 2)));
      let found = null;
      for (const s of [1, -1]) {
        const tx = mx + s * h * nx, ty = my + s * h * ny;
        const ta0 = Math.atan2(ay - ty, ax - tx);
        const ta1 = Math.atan2(by - ty, bx - tx);
        let delta = ta1 - ta0;
        if (sign > 0) { while (delta < 0) delta += 2 * Math.PI; }
        else { while (delta > 0) delta -= 2 * Math.PI; }
        if (Math.abs(Math.abs(delta) - th) < 1e-2) {
          found = [tx, ty, ta0]; break;
        }
      }
      if (!found) return [p1];
      [cx, cy, a0] = found; sweep = th;
    }
    const out = [];
    for (let k = 1; k <= nSteps; k++) {
      const a = a0 + sign * sweep * k / nSteps;
      out.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]);
    }
    return out;
  }

  function decodePathFlat(items, circleSteps = 20) {
    if (!items || !items.length) return { pts: [], circ: null };
    if (items[0] === 'CIRCLE' && items.length >= 4) {
      const cx = +items[1], cy = +items[2], r = +items[3];
      const pts = [];
      for (let k = 0; k < circleSteps; k++) {
        const a = 2 * Math.PI * k / circleSteps;
        pts.push([cx + r * Math.cos(a), cy + r * Math.sin(a)]);
      }
      pts.push(pts[0]);
      return { pts, circ: [cx, cy, r] };
    }
    const pts = [];
    let cur = null, i = 0;
    const n = items.length;
    while (i < n) {
      const it = items[i];
      if (typeof it === 'string') {
        if (it === 'L' && i + 2 < n) {
          cur = [+items[i + 1], +items[i + 2]];
          pts.push(cur); i += 3;
        } else if (it === 'ARC' && i + 3 < n && cur) {
          const end = [+items[i + 2], +items[i + 3]];
          const ap = arcPoints(cur, end, +items[i + 1]);
          for (const p of ap) pts.push(p);
          cur = end; i += 4;
        } else if (it === 'R' && i + 4 < n) {
          const rx = +items[i + 1], ry = +items[i + 2], rw = +items[i + 3], rh = +items[i + 4];
          pts.push([rx, ry], [rx + rw, ry], [rx + rw, ry + rh], [rx, ry + rh], [rx, ry]);
          cur = [rx, ry]; i += 5;
        } else i++;
      } else if (typeof it === 'number' && i + 1 < n && typeof items[i + 1] === 'number') {
        cur = [it, items[i + 1]];
        pts.push(cur); i += 2;
      } else i++;
    }
    return { pts, circ: null };
  }

  function decodePathMulti(path, circleSteps = 20) {
    if (!Array.isArray(path) || !path.length) return [];
    if (Array.isArray(path[0])) {
      const out = [];
      for (const sub of path) {
        if (Array.isArray(sub) && sub.length) {
          const d = decodePathFlat(sub, circleSteps);
          if (d.pts.length) out.push(d);
        }
      }
      return out;
    }
    const d = decodePathFlat(path, circleSteps);
    return d.pts.length ? [d] : [];
  }

  function simplifyRing(pts, eps = 0.035) {
    if (pts.length <= 4) return pts.map(p => [r2(p[0]), r2(p[1])]);
    const out = [pts[0]];
    for (let i = 1; i < pts.length - 1; i++) {
      const [ax, ay] = out[out.length - 1];
      const [bx, by] = pts[i];
      const [cx, cy] = pts[i + 1];
      if (Math.hypot(bx - ax, by - ay) < eps) continue;
      const dx = cx - ax, dy = cy - ay, d = Math.hypot(dx, dy);
      if (d > 1e-9 && Math.abs((bx - ax) * dy - (by - ay) * dx) / d < eps * 0.5) continue;
      out.push(pts[i]);
    }
    out.push(pts[pts.length - 1]);
    return out.map(p => [r2(p[0]), r2(p[1])]);
  }

  function obroundPts(hw, hh, n = 6) {
    if (hw <= 0 || hh <= 0) return [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]];
    if (Math.abs(hw - hh) < 1e-9) {
      const pts = [];
      for (let k = 0; k < 16; k++) {
        const a = 2 * Math.PI * k / 16;
        pts.push([hw * Math.cos(a), hh * Math.sin(a)]);
      }
      return pts;
    }
    const pts = [];
    if (hw > hh) {
      const d = hw - hh;
      for (let k = 0; k <= n; k++) { const a = -Math.PI / 2 + Math.PI * k / n; pts.push([d + hh * Math.cos(a), hh * Math.sin(a)]); }
      for (let k = 0; k <= n; k++) { const a = Math.PI / 2 + Math.PI * k / n; pts.push([-d + hh * Math.cos(a), hh * Math.sin(a)]); }
    } else {
      const d = hh - hw;
      for (let k = 0; k <= n; k++) { const a = Math.PI * k / n; pts.push([hw * Math.cos(a), d + hw * Math.sin(a)]); }
      for (let k = 0; k <= n; k++) { const a = Math.PI + Math.PI * k / n; pts.push([hw * Math.cos(a), -d + hw * Math.sin(a)]); }
    }
    return pts;
  }

  function parseEngNumber(text, unitChars) {
    if (!text) return null;
    const s = String(text).trim().replace(/[μµ]/g, 'u').replace(/Ω|ohm|OHM/g, 'R');
    const re = new RegExp(`(?:^|[^A-Za-z0-9])(\\d+(?:\\.\\d+)?)\\s*([pnumkKMGR]?)\\s*([${unitChars}])(?![A-Za-z])`);
    const m = s.match(re);
    const scaleMap = { p: 1e-12, n: 1e-9, u: 1e-6, m: 1e-3, '': 1, R: 1, k: 1e3, K: 1e3, M: 1e6, G: 1e9 };
    if (m) return parseFloat(m[1]) * (scaleMap[m[2]] || 1);
    if (unitChars.includes('R')) {
      const m2 = s.match(/(?:^|[^A-Za-z0-9])(\d+)([mRkKM])(\d+)(?![A-Za-z0-9])/);
      if (m2) return parseFloat(`${m2[1]}.${m2[3]}`) * (scaleMap[m2[2]] || 1);
    }
    return null;
  }

  function classifyComponent(ref, devTitle, tags, attrs, pinMap) {
    const refU = ref.toUpperCase();
    const tagsS = (tags || []).join(' ');
    const lcscName = String(attrs['LCSC Part Name'] || '');
    const rawVal = String(attrs['Value'] || '').trim();
    const desc = String(attrs['Description'] || '');
    const mpn = String(attrs['Manufacturer Part'] || devTitle || '').trim();
    const joined = `${rawVal} ${lcscName} ${desc} ${mpn}`;

    const elec = {
      rOhm: null, cFarad: null, lHenry: null,
      diodeType: null, vf: null, vbr: null, polarized: false,
      anodePin: null, cathodePin: null, mosG: null, mosD: null, mosS: null,
    };

    let kind = 'OTHER';
    if (tagsS.toUpperCase().includes('NTC') || tagsS.includes('热敏电阻') || mpn.toUpperCase().includes('NTC') || refU.startsWith('NTC') || refU.startsWith('RT')) kind = 'NTC';
    else if (tagsS.toUpperCase().includes('TVS') || lcscName.toUpperCase().includes('TVS') || mpn.toUpperCase().includes('SMBJ') || refU.startsWith('TVS')) kind = 'TVS';
    else if (tagsS.includes('二极管') || refU.startsWith('D')) kind = 'D';
    else if (tagsS.toUpperCase().includes('MOS') || tagsS.includes('场效应') || lcscName.includes('N沟道') || lcscName.includes('P沟道') || refU.startsWith('Q')) kind = 'Q';
    else if (tagsS.includes('电阻') || (refU.startsWith('R') && !refU.startsWith('REF'))) kind = 'R';
    else if (tagsS.includes('电容') || (refU.startsWith('C') && !refU.startsWith('CN'))) kind = 'C';
    else if (tagsS.includes('电感') || tagsS.includes('磁珠') || refU.startsWith('L') || refU.startsWith('FB')) kind = 'L';
    else if (tagsS.includes('连接器') || tagsS.includes('针座') || tagsS.includes('插头') || /^(J|P|CN|X|TP)/.test(refU)) kind = 'J';
    else if (/(单片机|微控制器|驱动|电源|放大器|比较器|稳压|LDO|芯片)/.test(tagsS) || refU.startsWith('U')) kind = 'IC';

    let val = rawVal || mpn, short = val;
    if (kind === 'R') {
      const r = parseEngNumber(rawVal, 'R') ?? parseEngNumber(lcscName, 'R') ?? parseEngNumber(desc, 'R');
      elec.rOhm = r;
      val = rawVal || (r != null ? `${r}Ω` : mpn);
      short = val;
      const tol = String(attrs['Tolerance'] || '');
      if (tol && !val.includes(tol)) val = `${val} ${tol}`;
    } else if (kind === 'NTC') {
      let r = parseEngNumber(rawVal, 'R') ?? parseEngNumber(desc, 'R');
      if (r == null) {
        const m = mpn.match(/(\d+(?:\.\d+)?)\s*([kKM])/);
        if (m) r = parseFloat(m[1]) * (m[2].toLowerCase() === 'k' ? 1e3 : 1e6);
      }
      elec.rOhm = r || 10000;
      const bm = (mpn + ' ' + desc).match(/(3\d{3}|4\d{3})/);
      const rLbl = elec.rOhm >= 1000 ? `${Math.round(elec.rOhm / 1000)}kΩ` : `${elec.rOhm}Ω`;
      val = `${rLbl} NTC${bm ? ' B' + bm[1] : ''}`;
      short = `${rLbl} NTC`;
    } else if (kind === 'C') {
      const c = parseEngNumber(rawVal, 'F') ?? parseEngNumber(lcscName, 'F') ?? parseEngNumber(desc, 'F');
      elec.cFarad = c;
      const vm = (lcscName + ' ' + desc).match(/(\d+(?:\.\d+)?\s*V)/);
      const volt = vm ? vm[1].replace(/\s+/g, '') : '';
      val = rawVal || (lcscName.split(/\s+/)[0] || mpn);
      short = val;
      if (volt && !val.includes(volt)) val = `${val} ${volt}`;
      if (/(电解|钽|固态)/.test(joined)) elec.polarized = true;
    } else if (kind === 'L') {
      elec.lHenry = parseEngNumber(rawVal, 'H') ?? parseEngNumber(lcscName, 'H') ?? parseEngNumber(desc, 'H');
      const dcr = parseEngNumber(String(attrs['DC Resistance (DCR)'] || ''), 'R');
      elec.rOhm = dcr != null ? dcr : 0.05;
      const mu = (lcscName + ' ' + rawVal + ' ' + desc).match(/(\d+(?:\.\d+)?\s*[pnuµμm]?H)/);
      val = mu ? mu[1].replace(/\s+/g, '') : (rawVal || mpn);
      short = val;
      const cm = (lcscName + ' ' + desc).match(/(\d+(?:\.\d+)?\s*A)/);
      if (cm && !val.includes(cm[1])) val = `${val} ${cm[1].replace(/\s+/g, '')}`;
    } else if (kind === 'D' || kind === 'TVS') {
      elec.polarized = true;
      if (kind === 'TVS') {
        elec.diodeType = 'TVS'; elec.vf = 0.72;
        const vm = (lcscName + ' ' + desc).match(/(\d+(?:\.\d+)?)\s*V/);
        elec.vbr = vm ? parseFloat(vm[1]) : 26.0;
      } else if (tagsS.includes('肖特基') || joined.toUpperCase().includes('SCHOTTKY') || /^(B1|B5|SS|BAT|RB)/.test(mpn.toUpperCase())) {
        elec.diodeType = 'SCHOTTKY'; elec.vf = 0.28;
      } else {
        elec.diodeType = 'SILICON'; elec.vf = 0.62;
      }
      for (const [pnum, pinfo] of Object.entries(pinMap)) {
        const pn = String(pinfo.name || '').trim().toUpperCase();
        if (['-', 'K', 'C', 'CATHODE'].includes(pn)) elec.cathodePin = pnum;
        else if (['+', 'A', 'ANODE'].includes(pn)) elec.anodePin = pnum;
      }
      if (!elec.cathodePin && !elec.anodePin && pinMap['1'] && pinMap['2']) {
        elec.cathodePin = '1'; elec.anodePin = '2';
      }
      const md = mpn.match(/(1N\d+[A-Za-z0-9]*|BAT\d+[A-Za-z0-9]*|B\d+[A-Za-z0-9]*|SS\d+[A-Za-z0-9]*|SMBJ\d+[A-Za-z0-9]*|SMAJ\d+[A-Za-z0-9]*|ES\d+[A-Za-z0-9]*)/);
      val = md ? md[1] : mpn.split('_')[0].slice(0, 18);
      short = val;
    } else if (kind === 'Q') {
      elec.polarized = true; elec.diodeType = 'MOS_BODY'; elec.vf = 0.52;
      const g = [], d = [], s = [];
      for (const [pnum, pinfo] of Object.entries(pinMap)) {
        const pn = String(pinfo.name || '').trim().toUpperCase();
        if (pn.startsWith('G')) g.push(pnum);
        else if (pn.startsWith('D')) d.push(pnum);
        else if (pn.startsWith('S')) s.push(pnum);
      }
      elec.mosG = g; elec.mosD = d; elec.mosS = s;
      val = mpn.split(',')[0]; short = val.slice(0, 12);
    } else if (kind === 'IC') {
      elec.polarized = true;
      val = mpn.split('_')[0]; short = val.slice(0, 13);
    } else if (kind === 'J') {
      val = mpn.slice(0, 18); short = ref;
    } else {
      short = (val || ref).slice(0, 12);
    }

    return { kind, val, short, elec };
  }

  function natCompare(a, b) {
    const ax = String(a).split(/(\d+)/), bx = String(b).split(/(\d+)/);
    const len = Math.min(ax.length, bx.length);
    for (let i = 0; i < len; i++) {
      if (ax[i] === bx[i]) continue;
      const an = /^\d+$/.test(ax[i]), bn = /^\d+$/.test(bx[i]);
      if (an && bn) return parseInt(ax[i], 10) - parseInt(bx[i], 10);
      return ax[i].toLowerCase() < bx[i].toLowerCase() ? -1 : 1;
    }
    return ax.length - bx.length;
  }

  function parseEpcb2Text(text, sourceName = 'PCB1.epcb2') {
    const sections = parseEdocSections(text);
    const symbols = {}, devices = {}, footprints = {};
    let pcbSec = null;

    for (const sec of sections) {
      const live = replayLiveRecords(sec.records);
      if (sec.docType === 'SYMBOL') {
        let meta = {};
        const pinById = {};
        for (const [h, b] of live) {
          if (h.type === 'META') meta = b;
          else if (h.type === 'ATTR' && b.parentId && ['Pin Name', 'Pin Number', 'Pin Type'].includes(b.key)) {
            (pinById[b.parentId] ||= {})[b.key] = String(b.value ?? '');
          }
        }
        const pins = {};
        for (const info of Object.values(pinById)) {
          const pnum = (info['Pin Number'] || '').trim();
          if (pnum) pins[pnum] = { name: (info['Pin Name'] || pnum).trim(), type: (info['Pin Type'] || 'Undefined').trim() };
        }
        symbols[sec.uuid] = { meta, pins };
      } else if (sec.docType === 'DEVICE') {
        let meta = {};
        for (const [h, b] of live) if (h.type === 'META') meta = b;
        devices[sec.uuid] = meta;
      } else if (sec.docType === 'FOOTPRINT') {
        let meta = {};
        const fpPads = [], bodyPolys = [], silkPolys = [], silkCircles = [], pin1Candidates = [];
        for (const [h, b] of live) {
          if (h.type === 'META') meta = b;
          else if (h.type === 'PAD') fpPads.push(b);
          else if (h.type === 'POLY' || h.type === 'FILL') {
            const lid = +(b.layerId || 0);
            for (const { pts, circ } of decodePathMulti(b.path, 16)) {
              if (lid === 48) bodyPolys.push(pts);
              else if (lid === 3 || lid === 4) {
                if (circ) { silkCircles.push(circ); if (circ[2] <= 12) pin1Candidates.push(circ); }
                else silkPolys.push(pts);
              } else if ((lid === 13 || lid === 49) && circ && circ[2] <= 12) {
                pin1Candidates.push(circ);
              }
            }
          }
        }
        footprints[sec.uuid] = { meta, pads: fpPads, bodyPolys, silkPolys, silkCircles, pin1Candidates };
      } else if (sec.docType === 'PCB') {
        if (!pcbSec || sec.records.length > pcbSec.records.length) pcbSec = sec;
      }
    }

    if (!pcbSec) throw new Error('未在 .epcb2 文件中找到 PCB 文档段');
    const pcbLive = replayLiveRecords(pcbSec.records);

    const compsRaw = {}, compAttrs = {}, padNets = {};
    let outlinePts = [];
    const lines = [], vias = [], fills = [], pourMeta = {}, pouredRaw = {}, teardrops = [], regions = [], freePads = [];
    const usedLayers = new Set();
    let pcbTitle = sourceName.replace(/\.(epcb2|epro2)$/i, '');

    for (const [h, b] of pcbLive) {
      const t = h.type;
      if (t === 'META' && b.title) pcbTitle = String(b.title);
      else if (t === 'COMPONENT') compsRaw[String(h.id)] = b;
      else if (t === 'ATTR' && b.parentId) {
        (compAttrs[String(b.parentId)] ||= {})[String(b.key)] = String(b.value ?? '');
      } else if (t === 'PAD_NET') {
        const rid = String(h.id || '');
        if (rid.startsWith('[')) {
          try {
            const arr = JSON.parse(rid);
            if (arr.length >= 3) padNets[arr[1] + '\0' + arr[2]] = String(b.padNet || '');
          } catch (_) {}
        }
      } else if (t === 'POLY' && +(b.layerId || 0) === 11) {
        const dec = decodePathMulti(b.path, 24);
        if (dec.length) outlinePts = dec[0].pts.map(p => [r3(p[0] * MIL_TO_MM), r3(p[1] * MIL_TO_MM)]);
      } else if (t === 'LINE') {
        const lid = +(b.layerId || 0);
        if (COPPER_LAYER_DEFAULTS[lid]) {
          usedLayers.add(lid);
          lines.push({
            idx: lines.length, net: String(b.netName || ''), layer: lid,
            x1: r4((+b.startX || 0) * MIL_TO_MM), y1: r4((+b.startY || 0) * MIL_TO_MM),
            x2: r4((+b.endX || 0) * MIL_TO_MM), y2: r4((+b.endY || 0) * MIL_TO_MM),
            w: r4((+b.width || 6) * MIL_TO_MM),
          });
        }
      } else if (t === 'ARC') {
        const lid = +(b.layerId || 0);
        if (COPPER_LAYER_DEFAULTS[lid]) {
          usedLayers.add(lid);
          const sx = +b.startX || 0, sy = +b.startY || 0, ex = +b.endX || 0, ey = +b.endY || 0;
          const angA = +b.angle || 0, wMm = r4((+b.width || 6) * MIL_TO_MM), netA = String(b.netName || '');
          const ptsA = [[sx, sy]].concat(arcPoints([sx, sy], [ex, ey], angA, 14));
          for (let k = 0; k < ptsA.length - 1; k++) {
            lines.push({
              idx: lines.length, net: netA, layer: lid,
              x1: r4(ptsA[k][0] * MIL_TO_MM), y1: r4(ptsA[k][1] * MIL_TO_MM),
              x2: r4(ptsA[k + 1][0] * MIL_TO_MM), y2: r4(ptsA[k + 1][1] * MIL_TO_MM),
              w: wMm,
            });
          }
        }
      } else if (t === 'VIA') {
        vias.push({
          idx: vias.length, net: String(b.netName || ''),
          x: r4((+b.centerX || 0) * MIL_TO_MM), y: r4((+b.centerY || 0) * MIL_TO_MM),
          d: r4((+b.viaDiameter || 18) * MIL_TO_MM), hole: r4((+b.holeDiameter || 10) * MIL_TO_MM),
        });
      } else if (t === 'FILL') {
        const lid = +(b.layerId || 0);
        if (COPPER_LAYER_DEFAULTS[lid] || lid === 5 || lid === 6) {
          if (COPPER_LAYER_DEFAULTS[lid]) usedLayers.add(lid);
          for (const { pts } of decodePathMulti(b.path, 20)) {
            fills.push({
              idx: fills.length, net: String(b.netName || ''), layer: lid, isMask: lid === 5 || lid === 6,
              poly: pts.map(p => [r3(p[0] * MIL_TO_MM), r3(p[1] * MIL_TO_MM)]),
            });
          }
        }
      } else if (t === 'POUR') {
        const pid = String(h.id || ''), lid = +(b.layerId || 0);
        if (COPPER_LAYER_DEFAULTS[lid]) usedLayers.add(lid);
        pourMeta[pid] = {
          net: String(b.netName || ''), layer: lid, name: String(b.name || `POUR_${pid.slice(0, 6)}`),
          order: +(b.order || 0),
          outline: decodePathMulti(b.path, 16).map(d => d.pts.map(p => [r3(p[0] * MIL_TO_MM), r3(p[1] * MIL_TO_MM)])),
        };
      } else if (t === 'POURED') {
        const rid = String(h.id || '');
        if (rid.startsWith('[')) {
          try {
            const arr = JSON.parse(rid);
            if (arr.length >= 2 && Array.isArray(b.pourFill)) pouredRaw[String(arr[1])] = b.pourFill;
          } catch (_) {}
        }
      } else if (t === 'TEARDROP') {
        const lid = +(b.layerId || 0);
        if (COPPER_LAYER_DEFAULTS[lid]) {
          for (const { pts } of decodePathMulti(b.path, 12)) {
            teardrops.push({ net: String(b.netName || ''), layer: lid, poly: pts.map(p => [r3(p[0] * MIL_TO_MM), r3(p[1] * MIL_TO_MM)]) });
          }
        }
      } else if (t === 'REGION') {
        const lid = +(b.layerId || 0);
        for (const { pts } of decodePathMulti(b.path, 20)) {
          regions.push({ layer: lid, prohibit: b.prohibitType || [], poly: pts.map(p => [r3(p[0] * MIL_TO_MM), r3(p[1] * MIL_TO_MM)]) });
        }
      } else if (t === 'PAD') {
        freePads.push(b);
      }
    }

    const pours = [];
    for (const [pid, pm] of Object.entries(pourMeta).sort((a, b) => (a[1].layer - b[1].layer) || (a[1].order - b[1].order))) {
      const groups = [];
      if (pouredRaw[pid]) {
        for (const item of pouredRaw[pid]) {
          const rings = [];
          for (const { pts } of decodePathMulti(item.path, 12)) {
            const mm = pts.map(p => [p[0] * POURED_TO_MM, p[1] * POURED_TO_MM]);
            const simp = simplifyRing(mm, 0.035);
            if (simp.length >= 3) rings.push(simp);
          }
          if (rings.length) groups.push(rings);
        }
      } else if (pm.outline.length) {
        groups.push(pm.outline);
      }
      pours.push({ idx: pours.length, net: pm.net, layer: pm.layer, name: pm.name, groups });
    }

    function xformLocal(lx, ly, cx, cy, ang, isBot) {
      if (isBot) lx = -lx;
      const [rx, ry] = rotPt(lx, ly, ang);
      return [(cx + rx) * MIL_TO_MM, (cy + ry) * MIL_TO_MM];
    }

    const components = [], pads = [];
    const specKeys = [
      'Tolerance', 'Power(Watts)', 'Voltage-Supply(Max)', 'Temperature Coefficient',
      'Operating Temperature', 'Gain', 'Bandwidth', 'Vcm - Common Mode Voltage',
      'Single Supply', 'Differential Voltage', 'Common Mode Rejection Ratio (CMRR)', 'Type', 'Features',
    ];

    for (const [cid, cb] of Object.entries(compsRaw)) {
      const ca = compAttrs[cid] || {};
      const ref = (ca.Designator || cid.slice(0, 8)).trim();
      let devUuid = ca.Device || '';
      if (!devUuid && cb.attrs && cb.attrs.DeviceName) {
        try { devUuid = JSON.parse(cb.attrs.DeviceName).uuid || ''; } catch (_) {}
      }
      const devMeta = devices[devUuid] || {};
      const devAttrs = devMeta.attributes || {};
      const devTags = devMeta.tags || [];
      const devTitle = String(devMeta.title || '');
      const fpUuid = ca.Footprint || String(devAttrs.Footprint || '');
      const fp = footprints[fpUuid] || { meta: {}, pads: [], bodyPolys: [], silkPolys: [], silkCircles: [], pin1Candidates: [] };
      const sym = symbols[String(devAttrs.Symbol || '')] || { meta: {}, pins: {} };
      const pinMap = sym.pins || {};

      const cx = +cb.x || 0, cy = +cb.y || 0, ang = +cb.angle || 0;
      const compLayer = +(cb.layerId || 1);
      const isBot = compLayer === 2;
      if (COPPER_LAYER_DEFAULTS[compLayer]) usedLayers.add(compLayer);

      const { kind, val, short, elec } = classifyComponent(ref, devTitle, devTags, devAttrs, pinMap);
      const bodyPolysMm = fp.bodyPolys.map(poly => poly.map(([px, py]) => {
        const [gx, gy] = xformLocal(px, py, cx, cy, ang, isBot); return [r3(gx), r3(gy)];
      }));
      const silkPolysMm = fp.silkPolys.map(poly => poly.map(([px, py]) => {
        const [gx, gy] = xformLocal(px, py, cx, cy, ang, isBot); return [r3(gx), r3(gy)];
      }));
      const silkCirclesMm = fp.silkCircles.map(([scx, scy, sr]) => {
        const [gx, gy] = xformLocal(scx, scy, cx, cy, ang, isBot); return [r3(gx), r3(gy), r3(sr * MIL_TO_MM)];
      });

      const compPadIds = [];
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      let pad1XY = null;

      for (const pb of fp.pads) {
        const pnum = String(pb.num ?? '');
        const net = padNets[cid + '\0' + pnum] || String(pb.netName || '');
        const pinfo = pinMap[pnum] || {};
        const pname = pinfo.name || pnum;
        const ptype = pinfo.type || 'Undefined';
        const plx = +pb.centerX || 0, ply = +pb.centerY || 0;
        const [wx, wy] = xformLocal(plx, ply, cx, cy, ang, isBot);
        const rawPl = +(pb.layerId || 1);
        const padLayer = rawPl === 12 ? 12 : (isBot ? (rawPl === 1 ? 2 : 1) : rawPl);
        const dp = pb.defaultPad || {};
        const dpType = String(dp.padType || 'RECT').toUpperCase();
        const pang = +pb.padAngle || 0;

        let padPolyMm = [], pwMm = 0.5, phMm = 0.5;
        if (dpType === 'POLYGON') {
          const decP = decodePathMulti(dp.path, 16);
          const lpts = decP.length ? decP[0].pts : [];
          let px0 = Infinity, py0 = Infinity, px1 = -Infinity, py1 = -Infinity;
          for (const [px, py] of lpts) {
            let lx = px, ly = py;
            if (pang) { const [rx, ry] = rotPt(lx - plx, ly - ply, pang); lx = plx + rx; ly = ply + ry; }
            const [gx, gy] = xformLocal(lx, ly, cx, cy, ang, isBot);
            padPolyMm.push([r4(gx), r4(gy)]);
            if (gx < px0) px0 = gx; if (gx > px1) px1 = gx;
            if (gy < py0) py0 = gy; if (gy > py1) py1 = gy;
          }
          if (padPolyMm.length) { pwMm = px1 - px0; phMm = py1 - py0; }
        } else {
          const wMil = +dp.width || 0, hMil = +dp.height || 0;
          const hw = wMil * 0.5, hh = hMil * 0.5;
          const lpts = ['OVAL', 'ELLIPSE', 'ROUND', 'CIRCLE'].includes(dpType)
            ? obroundPts(hw, hh, 6) : [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]];
          for (const [px, py] of lpts) {
            const [rx, ry] = pang ? rotPt(px, py, pang) : [px, py];
            const [gx, gy] = xformLocal(plx + rx, ply + ry, cx, cy, ang, isBot);
            padPolyMm.push([r4(gx), r4(gy)]);
          }
          pwMm = wMil * MIL_TO_MM; phMm = hMil * MIL_TO_MM;
        }

        const holeMm = pb.hole && typeof pb.hole === 'object' ? (+pb.hole.width || 0) * MIL_TO_MM : 0;
        const pidx = pads.length;
        pads.push({
          idx: pidx, compId: cid, ref, num: pnum, pinName: pname, pinType: ptype, net,
          layer: padLayer, x: r4(wx), y: r4(wy), w: r3(pwMm), h: r3(phMm), hole: r3(holeMm),
          plated: pb.plated !== false, poly: padPolyMm,
        });
        compPadIds.push(pidx);
        if (pnum === '1') pad1XY = [wx, wy];
        for (const [gx, gy] of padPolyMm) {
          if (gx < minX) minX = gx; if (gx > maxX) maxX = gx;
          if (gy < minY) minY = gy; if (gy > maxY) maxY = gy;
        }
      }

      for (const poly of bodyPolysMm.concat(silkPolysMm)) {
        for (const [gx, gy] of poly) {
          if (gx < minX) minX = gx; if (gx > maxX) maxX = gx;
          if (gy < minY) minY = gy; if (gy > maxY) maxY = gy;
        }
      }
      const compBbox = isFinite(minX)
        ? [r3(minX), r3(minY), r3(maxX), r3(maxY)]
        : [r3(cx * MIL_TO_MM - 0.5), r3(cy * MIL_TO_MM - 0.5), r3(cx * MIL_TO_MM + 0.5), r3(cy * MIL_TO_MM + 0.5)];

      let pin1Marker = null;
      if (fp.pin1Candidates.length) {
        let best = fp.pin1Candidates[0];
        if (pad1XY) {
          let bestD = Infinity;
          for (const c of fp.pin1Candidates) {
            const [mx, my] = xformLocal(c[0], c[1], cx, cy, ang, isBot);
            const d = Math.hypot(mx - pad1XY[0], my - pad1XY[1]);
            if (d < bestD) { bestD = d; best = c; }
          }
        }
        const [mx, my] = xformLocal(best[0], best[1], cx, cy, ang, isBot);
        pin1Marker = [r3(mx), r3(my)];
      } else if (elec.polarized && pad1XY) {
        pin1Marker = [r3(pad1XY[0]), r3(pad1XY[1])];
      }

      const specs = {};
      for (const k of specKeys) {
        if (devAttrs[k] != null && devAttrs[k] !== '' && devAttrs[k] !== '-') specs[k] = String(devAttrs[k]);
      }
      let fpName = String(devAttrs['Supplier Footprint'] || (fp.meta && fp.meta.title) || '');
      if (fpName.length > 28 && fp.meta && Array.isArray(fp.meta.tags) && fp.meta.tags.length) fpName = String(fp.meta.tags[0]);

      components.push({
        id: cid, ref, layer: compLayer, x: r3(cx * MIL_TO_MM), y: r3(cy * MIL_TO_MM), angle: r2(ang),
        kind, value: val, shortLabel: short, mpn: String(devAttrs['Manufacturer Part'] || devTitle),
        fp: fpName, fpFull: String((fp.meta && fp.meta.title) || fpName),
        lcsc: String(devAttrs['Supplier Part'] || ''), partClass: String(devAttrs['JLCPCB Part Class'] || ''),
        manufacturer: String(devAttrs['Manufacturer'] || ''),
        desc: String(devAttrs['LCSC Part Name'] || devAttrs['Description'] || ''),
        datasheet: String(devAttrs['Datasheet'] || ''), specs, elec,
        bbox: compBbox, bodyPolys: bodyPolysMm, silkPolys: silkPolysMm, silkCircles: silkCirclesMm,
        pin1Marker, padIds: compPadIds,
      });
    }

    for (const pb of freePads) {
      const wx = (+pb.centerX || 0) * MIL_TO_MM, wy = (+pb.centerY || 0) * MIL_TO_MM;
      const dp = pb.defaultPad || {};
      const wMm = (+dp.width || 0) * MIL_TO_MM, hMm = (+dp.height || 0) * MIL_TO_MM;
      const holeMm = pb.hole && typeof pb.hole === 'object' ? (+pb.hole.width || 0) * MIL_TO_MM : 0;
      const poly = obroundPts(wMm * 0.5, hMm * 0.5, 8).map(([x, y]) => [r4(wx + x), r4(wy + y)]);
      pads.push({
        idx: pads.length, compId: null, ref: 'BOARD', num: String(pb.num || 'MH'),
        pinName: String(pb.num || 'MH'), pinType: 'MECH', net: String(pb.netName || ''),
        layer: +(pb.layerId || 12), x: r4(wx), y: r4(wy), w: r3(wMm), h: r3(hMm),
        hole: r3(holeMm), plated: Boolean(pb.plated), poly,
      });
    }

    components.sort((a, b) => natCompare(a.ref, b.ref));

    const nets = {};
    const ensureNet = n => (nets[n] ||= { padIds: [], lineIds: [], viaIds: [], fillIds: [], pourIds: [] });
    for (const p of pads) if (p.net) ensureNet(p.net).padIds.push(p.idx);
    for (const ln of lines) if (ln.net) ensureNet(ln.net).lineIds.push(ln.idx);
    for (const v of vias) if (v.net) ensureNet(v.net).viaIds.push(v.idx);
    for (const fl of fills) if (fl.net && !fl.isMask) ensureNet(fl.net).fillIds.push(fl.idx);
    for (const pr of pours) if (pr.net) ensureNet(pr.net).pourIds.push(pr.idx);

    let bbox = [0, 0, 100, 100];
    if (outlinePts.length) {
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const [x, y] of outlinePts) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
      bbox = [r3(x0), r3(y0), r3(x1), r3(y1)];
    } else if (pads.length) {
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const p of pads) { if (p.x < x0) x0 = p.x; if (p.x > x1) x1 = p.x; if (p.y < y0) y0 = p.y; if (p.y > y1) y1 = p.y; }
      bbox = [r3(x0 - 2), r3(y0 - 2), r3(x1 + 2), r3(y1 + 2)];
    }

    const orderedLids = Array.from(usedLayers).sort((a, b) => COPPER_LAYER_DEFAULTS[a].order - COPPER_LAYER_DEFAULTS[b].order);
    if (!orderedLids.length) orderedLids.push(1, 2);
    const pourNamesByLayer = {};
    for (const pr of pours) (pourNamesByLayer[pr.layer] ||= new Set()).add(pr.net || pr.name);
    const layersMeta = orderedLids.map((lid, idx) => {
      const base = COPPER_LAYER_DEFAULTS[lid];
      const pNets = Array.from(pourNamesByLayer[lid] || []).sort();
      const lname = lid === 1 ? 'Top' : (lid === 2 ? 'Bottom' : (pNets.length ? pNets.slice(0, 2).join('/') : `Inner${idx}`));
      return { id: lid, code: `L${idx + 1}`, name: lname, oz: (lid === 1 || lid === 2) && orderedLids.length >= 4 ? 2.0 : 1.0, color: base.color };
    });

    return {
      meta: {
        title: pcbTitle, sourceFile: sourceName, fingerprint: simpleHash16(text), unit: 'mm',
        bbox, widthMm: r3(bbox[2] - bbox[0]), heightMm: r3(bbox[3] - bbox[1]), layers: layersMeta,
        stats: {
          components: components.length, pads: pads.length, nets: Object.keys(nets).length,
          lines: lines.length, vias: vias.length, fills: fills.filter(f => !f.isMask).length,
          maskWins: fills.filter(f => f.isMask).length, pours: pours.length, teardrops: teardrops.length,
        },
      },
      outline: outlinePts, components, pads, lines, vias, fills, pours, teardrops, regions, nets,
    };
  }

  // Zero-dependency ZIP reader for .epro2 archives using browser native DecompressionStream
  async function extractEpcb2FromZip(arrayBuffer, fileName) {
    const view = new DataView(arrayBuffer);
    const bytes = new Uint8Array(arrayBuffer);
    // Locate End of Central Directory (EOCD: 0x06054b50)
    let eocd = -1;
    for (let i = Math.max(0, bytes.length - 65557); i <= bytes.length - 22; i++) {
      if (view.getUint32(i, true) === 0x06054b50) eocd = i;
    }
    if (eocd < 0) throw new Error('无效的 .epro2 压缩包格式');
    const cdCount = view.getUint16(eocd + 10, true);
    let offset = view.getUint32(eocd + 16, true);
    const td = new TextDecoder('utf-8');

    const candidates = [];
    for (let idx = 0; idx < cdCount; idx++) {
      if (view.getUint32(offset, true) !== 0x02014b50) break;
      const method = view.getUint16(offset + 10, true);
      const compSize = view.getUint32(offset + 20, true);
      const nameLen = view.getUint16(offset + 28, true);
      const extraLen = view.getUint16(offset + 30, true);
      const commentLen = view.getUint16(offset + 32, true);
      const localHdrOff = view.getUint32(offset + 42, true);
      const entryName = td.decode(bytes.subarray(offset + 46, offset + 46 + nameLen));
      offset += 46 + nameLen + extraLen + commentLen;
      if (/\.(epcb2|epru|epcb)$/i.test(entryName)) {
        candidates.push({ entryName, method, compSize, localHdrOff });
      }
    }
    if (!candidates.length) throw new Error('压缩包中未找到 .epcb2 / .epru 文件');
    candidates.sort((a, b) => (a.entryName.toLowerCase().endsWith('.epcb2') ? 0 : 1) - (b.entryName.toLowerCase().endsWith('.epcb2') ? 0 : 1));
    const { method, compSize, localHdrOff } = candidates[0];
    const lhNameLen = view.getUint16(localHdrOff + 26, true);
    const lhExtraLen = view.getUint16(localHdrOff + 28, true);
    const dataStart = localHdrOff + 30 + lhNameLen + lhExtraLen;
    const payload = bytes.subarray(dataStart, dataStart + compSize);
    let rawBytes;
    if (method === 0) {
      rawBytes = payload;
    } else if (method === 8) {
      if (typeof DecompressionStream === 'undefined') throw new Error('当前浏览器不支持原生 ZIP 解压，请拖入 .epcb2 文件');
      const ds = new DecompressionStream('deflate-raw');
      const w = ds.writable.getWriter();
      w.write(payload); w.close();
      const chunks = [];
      const reader = ds.readable.getReader();
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        chunks.push(value);
      }
      const total = chunks.reduce((s, c) => s + c.length, 0);
      rawBytes = new Uint8Array(total);
      let pos = 0;
      for (const c of chunks) { rawBytes.set(c, pos); pos += c.length; }
    } else {
      throw new Error(`不支持的 ZIP 压缩方式: ${method}`);
    }
    return parseEpcb2Text(td.decode(rawBytes), fileName);
  }

  async function parseDroppedFile(file) {
    const name = file.name || 'board.epcb2';
    const buf = await file.arrayBuffer();
    const u8 = new Uint8Array(buf);
    const isZip = u8.length >= 4 && u8[0] === 0x50 && u8[1] === 0x4b && u8[2] === 0x03 && u8[3] === 0x04;
    if (isZip || name.toLowerCase().endsWith('.epro2')) {
      return extractEpcb2FromZip(buf, name);
    }
    const text = new TextDecoder('utf-8').decode(u8);
    return parseEpcb2Text(text, name);
  }

  global.PCBParser = { parseEpcb2Text, parseDroppedFile };
})(window);
