/**
 * PCB X-Ray Audit Studio — Main Interactive Controller.
 * Orchestrates:
 *  - Mode A (IC Pin-by-Pin Checklist), Mode B (Homologous Reuse 6D Diff + 2x2 Split Zoom),
 *    Net Explorer, Mode C (BOM Value/Footprint Grouping)
 *  - Step-by-step waterflow trace + Cross-passive 1D signal-chain strip
 *  - Single-IC peripheral ecosystem isolation + Multi-net Shift-pin comparison
 *  - Nearest-neighbor clearance radar + Electronic caliper + Bottom mirror flip
 *  - True Nodal-Analysis Virtual Digital Multimeter + Pre-Power-On Cold-Test Guide
 *  - LocalStorage review sign-off persistence + Markdown report export + Drag-and-drop .epcb2/.epro2
 */
(function () {
  'use strict';

  const $ = id => document.getElementById(id);
  const REUSE_COLORS = ['#38bdf8', '#34d399', '#fbbf24', '#f472b6', '#a78bfa', '#fb923c'];
  const THEMES = [
    { cls: '', label: '主题:暗岩' },
    { cls: 'theme-paper', label: '主题:暖纸' },
    { cls: 'theme-contrast', label: '主题:高对比' },
  ];

  const app = {
    board: null,
    compById: new Map(),
    renderer: null,
    circuitGraph: null,
    reuseClusters: [],
    isoReport: null,
    goldenVectors: [],
    coldGuide: [],
    buzzer: new window.MultimeterEngine.BuzzerAudio(),

    // UI State
    leftTab: 'ic',
    reuseSubTab: 'iso', // 'iso' (2-Hop GED proof) | 'net6d' (6D net diff)
    testStage: 'cold',  // 'cold' | 'half' | 'live'
    searchQuery: '',
    themeIdx: 0,
    selectedCompId: null,
    selectedNet: null,
    selectedPadIdx: null,
    selectedReuseKey: null,
    selectedIsoKey: null,
    selectedVectorId: null,
    radarEnabled: false,
    caliperMode: false,

    // Hardware probe listener (LAN /api/probe/latest)
    probeListen: false,
    probeSeq: 0,
    _probeTimer: null,

    // Step player
    stepData: null,
    stepIdx: 0,
    playTimer: null,

    // Virtual Multimeter
    dmmOpen: false,
    dmmMode: 'beep',
    dmmArmed: 'red', // 'red' | 'blk'
    dmmRedPad: null,
    dmmBlkPad: null,
    dmmLastResult: null,
    dmmOzScale: 1.0, // 1.0 = default 2oz outer; 0.5 = 1oz outer

    // LAN Web App Server & EasyEDA Pro Live Bidirectional Sync state (auto-detected)
    lanMode: false,
    lanInfo: null,
    lanProjects: [],
    activeProjectId: null,
    liveSyncEnabled: true,
    lcedaConnected: false,
    lcedaMarkersOn: false,
    lcedaSplitOn: false,
    lcedaXrayOn: false,
    lastBoardEtag: null,
    _syncPollTimer: null,
    _syncBusy: false,
    _toastTimer: null,
    _saveReviewTimer: null,
    _focusReportTimer: null,
    _lastChainSummary: '',

    // Split 2x2 state
    splitCluster: null,

    // Review checklist state (persisted per board fingerprint)
    reviewMap: {}, // key ('comp:U_M1' | 'pin:U_M1.29' | 'net:M1_HIN_U') -> { status: 'ok'|'warn'|'err', note: '' }
  };

  function escHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }

  function reviewStorageKey() {
    return app.board ? `pcb_xray_review_${app.board.meta.fingerprint}` : 'pcb_xray_review_default';
  }

  function loadReviews() {
    try {
      app.reviewMap = JSON.parse(localStorage.getItem(reviewStorageKey()) || '{}');
    } catch (_) {
      app.reviewMap = {};
    }
    if (app.lanMode && app.board && app.board.meta.fingerprint) {
      fetch(`/api/reviews/${encodeURIComponent(app.board.meta.fingerprint)}`)
        .then(r => r.ok ? r.json() : null)
        .then(data => {
          if (data && data.reviews && typeof data.reviews === 'object') {
            const mergedBench = Object.assign({}, data.reviews.__bench__ || {}, app.reviewMap.__bench__ || {});
            app.reviewMap = Object.assign({}, data.reviews, app.reviewMap);
            if (Object.keys(mergedBench).length) app.reviewMap.__bench__ = mergedBench;
            try { localStorage.setItem(reviewStorageKey(), JSON.stringify(app.reviewMap)); } catch (_) {}
            renderLeftList();
            renderRightInspector();
          }
        }).catch(() => {});
    }
  }

  function saveReviews() {
    try {
      localStorage.setItem(reviewStorageKey(), JSON.stringify(app.reviewMap));
    } catch (_) {}
    if (app.lanMode && app.board && app.board.meta.fingerprint) {
      clearTimeout(app._saveReviewTimer);
      const fp = app.board.meta.fingerprint;
      const snapshot = Object.assign({}, app.reviewMap);
      app._saveReviewTimer = setTimeout(() => {
        fetch(`/api/reviews/${encodeURIComponent(fp)}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ reviews: snapshot }),
        }).catch(() => {});
      }, 250);
    }
  }

  function statusBadge(key) {
    const r = app.reviewMap[key];
    if (!r) return '';
    if (r.status === 'ok') return '<span class="tag tag-ok">✅</span>';
    if (r.status === 'warn') return '<span class="tag tag-warn">⚠️</span>';
    if (r.status === 'err') return '<span class="tag tag-err">❌</span>';
    return '';
  }

  function loadBoard(board, opts = {}) {
    const preserveView = Boolean(opts && opts.preserveView && app.board && app.renderer);
    const savedCam = preserveView ? {
      camX: app.renderer.camX,
      camY: app.renderer.camY,
      zoom: app.renderer.zoom,
      mirrorX: app.renderer.mirrorX,
      showPours: app.renderer.showPours,
      visibleLayers: new Set(app.renderer.visibleLayers),
      selectedRef: app.selectedCompId && app.compById.get(app.selectedCompId) ? app.compById.get(app.selectedCompId).ref : null,
      selectedNet: app.selectedNet || null,
    } : null;

    stopPlay();
    app.board = board;
    app.compById = new Map(board.components.map(c => [c.id, c]));
    app.circuitGraph = window.MultimeterEngine.buildCircuitGraph(board);
    app.reuseClusters = window.ReuseDiffEngine.analyzeReuseClusters(board);
    app.isoReport = window.IsomorphismEngine.analyzeSubgraphIsomorphism(board, app.circuitGraph);
    app.goldenVectors = window.TestVectorEngine.generateGoldenVectors(board, app.circuitGraph);
    app.coldGuide = window.MultimeterEngine.buildColdTestGuide(board, app.circuitGraph);
    app.selectedCompId = null;
    app.selectedNet = null;
    app.selectedPadIdx = null;
    app.selectedReuseKey = null;
    app.selectedIsoKey = null;
    app.selectedVectorId = null;
    app.stepData = null;
    app.dmmRedPad = null;
    app.dmmBlkPad = null;
    app.dmmLastResult = null;
    loadReviews();

    app.renderer.setBoard(board);
    if (savedCam) {
      app.renderer.camX = savedCam.camX;
      app.renderer.camY = savedCam.camY;
      app.renderer.zoom = savedCam.zoom;
      app.renderer.mirrorX = savedCam.mirrorX;
      app.renderer.showPours = savedCam.showPours;
      const validIds = new Set(board.meta.layers.map(l => l.id));
      const kept = Array.from(savedCam.visibleLayers).filter(id => validIds.has(id));
      if (kept.length) app.renderer.visibleLayers = new Set(kept);
      app.renderer.animCam = null;
    }
    renderLayerBar();
    updateBoardMeta();
    renderLeftList();
    renderRightInspector();
    renderChainStrip(null);
    updateCanvasHud();
    renderDmmPanel();
    if (!preserveView) closeSplitOverlay();

    if (savedCam) {
      if (savedCam.selectedRef) {
        const nextComp = board.components.find(c => c.ref === savedCam.selectedRef);
        if (nextComp) selectComponent(nextComp.id, false, { silentLceda: true });
      } else if (savedCam.selectedNet && board.nets[savedCam.selectedNet]) {
        selectNet(savedCam.selectedNet, null, false, false);
      }
      app.renderer.requestDraw();
    }
  }

  function updateBoardMeta() {
    const m = app.board.meta;
    const s = m.stats;
    $('boardMeta').textContent = `${m.title} · ${m.widthMm}×${m.heightMm}mm · ${m.layers.length}层 · ${s.components}件 · ${s.nets}网`;
  }

  function renderLayerBar() {
    const bar = $('layerBar');
    bar.innerHTML = '';
    for (const ly of app.board.meta.layers) {
      const el = document.createElement('div');
      el.className = 'layer-pill' + (app.renderer.visibleLayers.has(ly.id) ? '' : ' off');
      el.innerHTML = `<span class="layer-dot" style="background:${ly.color}"></span><span>${ly.code}</span>`;
      el.title = `${ly.code} (${ly.name}, ${ly.oz}oz) — 点击开关`;
      el.addEventListener('click', () => {
        if (app.renderer.visibleLayers.has(ly.id)) app.renderer.visibleLayers.delete(ly.id);
        else app.renderer.visibleLayers.add(ly.id);
        el.classList.toggle('off', !app.renderer.visibleLayers.has(ly.id));
        app.renderer.requestDraw();
      });
      bar.appendChild(el);
    }
  }

  function updateCanvasHud() {
    const hud = $('canvasHudTop');
    const chips = [];
    if (app.renderer.activeNets.size) {
      const arr = Array.from(app.renderer.activeNets);
      const list = arr.slice(0, 4).join(', ');
      const more = arr.length > 4 ? ` +${arr.length - 4}` : '';
      chips.push(`<div class="hud-chip">⚡ 聚焦网络: <strong style="color:var(--accent);font-family:var(--font-mono)">${escHtml(list + more)}</strong></div>`);
      if (arr.length >= 2 && arr.length <= 4 && !app.selectedReuseKey) {
        chips.push(`<button class="btn btn-sm active" id="btnCustomSplitHud" title="把这 ${arr.length} 条选定网络送入 2×2 同比例尺并排对比">🔍 2×2 并排对比所选 (${arr.length}网)</button>`);
      }
    }
    if (app.selectedCompId) {
      const c = app.compById.get(app.selectedCompId);
      if (c) chips.push(`<div class="hud-chip">📦 ${escHtml(c.ref)} · <span style="color:var(--ok)">${escHtml(c.value)}</span> · ${escHtml(c.fp)}</div>`);
    }
    if (app.renderer.mirrorX) {
      chips.push(`<div class="hud-chip" style="border-color:var(--warn);color:var(--warn);">🔄 背面镜像视角 (F复原)</div>`);
    }
    if (app.caliperMode) {
      chips.push(`<div class="hud-chip" style="border-color:var(--accent);color:var(--accent);">📐 卡尺测距模式：拖动测量两点 (M退出)</div>`);
    }
    if (app.dmmOpen) {
      chips.push(`<div class="hud-chip" style="border-color:${app.dmmArmed === 'red' ? '#f87171' : '#94a3b8'};">📟 万用表点测中：点击焊盘落 <strong>${app.dmmArmed === 'red' ? '🔴红笔' : '⚫黑笔'}</strong></div>`);
    }
    hud.innerHTML = chips.join('');
    const btnCS = $('btnCustomSplitHud');
    if (btnCS) {
      btnCS.addEventListener('click', () => {
        const cl = window.ReuseDiffEngine.buildCustomCluster(app.board, Array.from(app.renderer.activeNets));
        if (cl) {
          renderReuseClusterInspector(cl);
          openSplitOverlay(cl);
        }
      });
    }
    reportLiveFocus();
  }

  function reportLiveFocus() {
    if (!app.lanMode || !app.board || !app.renderer) return;
    clearTimeout(app._focusReportTimer);
    app._focusReportTimer = setTimeout(() => {
      const comp = app.selectedCompId ? app.compById.get(app.selectedCompId) : null;
      const pad = app.selectedPadIdx != null ? app.board.pads[app.selectedPadIdx] : null;
      const st = (app.stepData && app.stepData.steps && app.stepData.steps.length)
        ? app.stepData.steps[app.stepIdx] : null;
      const payload = {
        boardTitle: app.board.meta.title,
        activeNets: Array.from(app.renderer.activeNets),
        selectedNet: app.selectedNet || null,
        selectedComp: comp ? { ref: comp.ref, value: comp.value, fp: comp.fp, x: +comp.x.toFixed(2), y: +comp.y.toFixed(2) } : null,
        selectedPad: pad ? { ref: pad.ref, num: pad.num, pinName: pad.pinName, net: pad.net, layer: pad.layer, x: +pad.x.toFixed(2), y: +pad.y.toFixed(2) } : null,
        step: app.stepData && st ? {
          net: app.stepData.net,
          stepNum: app.stepIdx + 1,
          stepTotal: app.stepData.steps.length,
          label: st.label,
          type: st.type,
          layer: st.layer || null,
          totalLenMm: app.stepData.totalLenMm,
          viaCount: app.stepData.viaCount,
          layers: app.stepData.layers,
          x1: st.x1 != null ? +st.x1.toFixed(2) : (st.x != null ? +st.x.toFixed(2) : null),
          y1: st.y1 != null ? +st.y1.toFixed(2) : (st.y != null ? +st.y.toFixed(2) : null),
          x2: st.x2 != null ? +st.x2.toFixed(2) : null,
          y2: st.y2 != null ? +st.y2.toFixed(2) : null,
        } : null,
        chainSummary: app._lastChainSummary || '',
        visibleLayers: Array.from(app.renderer.visibleLayers),
        camera: { x: +app.renderer.camX.toFixed(2), y: +app.renderer.camY.toFixed(2), zoom: +app.renderer.zoom.toFixed(1) },
      };
      if (app.dmmOpen && (app.dmmRedPad != null || app.dmmBlkPad != null)) {
        const rp = app.dmmRedPad != null ? app.board.pads[app.dmmRedPad] : null;
        const bp = app.dmmBlkPad != null ? app.board.pads[app.dmmBlkPad] : null;
        payload.dmm = {
          mode: app.dmmMode,
          red: rp ? `${rp.ref}.${rp.num} (${rp.net})` : null,
          black: bp ? `${bp.ref}.${bp.num} (${bp.net})` : null,
          reading: app.dmmLastResult ? app.dmmLastResult.display : null,
        };
      }
      fetch('/api/focus', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }).catch(() => {});
    }, 80);
  }

  // ===================== LEFT PANEL RENDERERS =====================
  function renderLeftList() {
    if (!app.board) return;
    const list = $('leftList');
    const sub = $('leftSubHeader');
    const pills = $('leftSubPills');
    const q = app.searchQuery.trim().toLowerCase();
    list.innerHTML = '';
    pills.style.display = 'none';
    pills.innerHTML = '';

    if (app.leftTab === 'ic') {
      // Mode A: Components (ICs & Connectors first, then Q/D/L/R/C)
      const rank = k => ({ IC: 0, J: 1, Q: 2, D: 3, TVS: 3, L: 4, NTC: 4, R: 5, C: 6 }[k] ?? 7);
      const filtered = app.board.components.filter(c => {
        if (!q) return true;
        if (c.ref.toLowerCase().includes(q) || c.value.toLowerCase().includes(q) || c.mpn.toLowerCase().includes(q) || c.fp.toLowerCase().includes(q) || c.lcsc.toLowerCase().includes(q)) return true;
        return c.padIds.some(pid => {
          const p = app.board.pads[pid];
          return p.pinName.toLowerCase().includes(q) || p.net.toLowerCase().includes(q);
        });
      }).sort((a, b) => (rank(a.kind) - rank(b.kind)));

      const reviewedCount = app.board.components.filter(c => app.reviewMap[`comp:${c.ref}`]?.status === 'ok').length;
      sub.innerHTML = `<span>显示 ${filtered.length} / ${app.board.components.length} 器件</span><span>已审 ${reviewedCount}</span>`;

      const frag = document.createDocumentFragment();
      for (const c of filtered.slice(0, 300)) {
        const div = document.createElement('div');
        div.className = 'list-item' + (app.selectedCompId === c.id ? ' selected' : '');
        const tagCls = `tag-${c.kind.toLowerCase()}`;
        div.innerHTML = `
          <div class="list-item-head">
            <span class="list-item-title">${escHtml(c.ref)} ${statusBadge('comp:' + c.ref)}</span>
            <span class="tag ${tagCls}">${escHtml(c.kind)} · ${c.padIds.length}脚</span>
          </div>
          <div class="list-item-sub">
            <span style="color:var(--ok);font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(c.value)}</span>
            <span style="flex-shrink:0;">${escHtml(c.fp)}</span>
          </div>`;
        div.addEventListener('click', () => selectComponent(c.id, true));
        frag.appendChild(div);
      }
      list.appendChild(frag);
    } else if (app.leftTab === 'reuse') {
      // Mode B: Subgraph Isomorphism Proof (GED) + 6D Net Reuse Diff
      pills.style.display = 'flex';
      pills.innerHTML = `
        <button class="sub-pill ${app.reuseSubTab === 'iso' ? 'active' : ''}" data-rsub="iso">🧬 器件子图同构(GED)</button>
        <button class="sub-pill ${app.reuseSubTab === 'net6d' ? 'active' : ''}" data-rsub="net6d">⚖️ 走线6维(2×2)</button>`;
      pills.querySelectorAll('[data-rsub]').forEach(b => b.addEventListener('click', () => {
        app.reuseSubTab = b.dataset.rsub;
        renderLeftList();
      }));

      if (app.reuseSubTab === 'iso' && app.isoReport) {
        const sm = app.isoReport.summary;
        const filtered = app.isoReport.groups.filter(g =>
          !q || g.key.toLowerCase().includes(q) || g.value.toLowerCase().includes(q) || g.memberRefs.some(r => r.toLowerCase().includes(q))
        );
        sub.innerHTML = `<span>${sm.totalIsoGroups}/${sm.groupCount}组严格同构 · ${sm.totalPinChecks}脚</span><span><span class="tag ${sm.totalGedFindings ? 'tag-warn' : 'tag-ok'}">GED异构:${sm.totalGedFindings}</span></span>`;
        const frag = document.createDocumentFragment();
        for (const g of filtered) {
          const div = document.createElement('div');
          div.className = 'list-item' + (app.selectedIsoKey === g.key ? ' selected' : '');
          const badge = g.totalGed > 0
            ? `<span class="tag tag-err">GED=${g.totalGed}</span>`
            : '<span class="tag tag-ok">全链一致 ✅</span>';
          div.innerHTML = `
            <div class="list-item-head">
              <span class="list-item-title">${escHtml(g.key)} (${g.channelCount}×)</span>
              ${badge}
            </div>
            <div class="list-item-sub">
              <span style="color:var(--ok);">${escHtml(g.value)}</span>
              <span>${g.isoPassPins}/${g.totalPins} 脚一致</span>
            </div>`;
          div.addEventListener('click', () => selectIsoGroup(g));
          frag.appendChild(div);
        }
        list.appendChild(frag);
      } else {
        const filtered = app.reuseClusters.filter(cl =>
          !q || cl.key.toLowerCase().includes(q) || cl.members.some(m => m.net.toLowerCase().includes(q))
        );
        const errCnt = app.reuseClusters.filter(c => c.severity === 'err').length;
        const warnCnt = app.reuseClusters.filter(c => c.severity === 'warn').length;
        sub.innerHTML = `<span>自动发现 ${filtered.length} 组走线复用</span><span><span class="tag tag-err">${errCnt}异常</span> <span class="tag tag-warn">${warnCnt}偏离</span></span>`;

        const frag = document.createDocumentFragment();
        for (const cl of filtered) {
          const div = document.createElement('div');
          div.className = 'list-item' + (app.selectedReuseKey === cl.key ? ' selected' : '');
          const sevBadge = cl.severity === 'err'
            ? '<span class="tag tag-err">差异大!</span>'
            : (cl.severity === 'warn' ? '<span class="tag tag-warn">微偏</span>' : '<span class="tag tag-ok">一致</span>');
          const lens = cl.members.map(m => `${m.lenMm.toFixed(1)}`).join(' / ');
          div.innerHTML = `
            <div class="list-item-head">
              <span class="list-item-title">${escHtml(cl.key)} (${cl.members.length}路)</span>
              ${sevBadge}
            </div>
            <div class="list-item-sub">
              <span style="font-family:var(--font-mono);">长: ${lens}mm</span>
              <span>${cl.medVia}孔 · ${escHtml(cl.modeLayers)}</span>
            </div>`;
          div.addEventListener('click', () => selectReuseCluster(cl));
          frag.appendChild(div);
        }
        list.appendChild(frag);
      }
    } else if (app.leftTab === 'test') {
      // Mode D: 3-State Golden Connection Test Vector Runner
      const cnt = { cold: 0, half: 0, live: 0 };
      for (const v of app.goldenVectors) cnt[v.stage]++;
      pills.style.display = 'flex';
      pills.innerHTML = `
        <button class="sub-pill ${app.testStage === 'cold' ? 'active' : ''}" data-stg="cold">❄ 断电态(${cnt.cold})</button>
        <button class="sub-pill ${app.testStage === 'half' ? 'active' : ''}" data-stg="half">⚡ 半上电(${cnt.half})</button>
        <button class="sub-pill ${app.testStage === 'live' ? 'active' : ''}" data-stg="live">🔥 全上电(${cnt.live})</button>`;
      pills.querySelectorAll('[data-stg]').forEach(b => b.addEventListener('click', () => {
        app.testStage = b.dataset.stg;
        renderLeftList();
      }));

      const bench = app.reviewMap.__bench__ || {};
      const stageVecs = app.goldenVectors.filter(v => v.stage === app.testStage && (!q || v.title.toLowerCase().includes(q) || v.netA.toLowerCase().includes(q) || v.netB.toLowerCase().includes(q) || v.id.toLowerCase().includes(q)));
      const passCnt = app.goldenVectors.filter(v => bench[v.id]?.verdict === 'pass').length;
      const failCnt = app.goldenVectors.filter(v => bench[v.id]?.verdict === 'fail').length;
      sub.innerHTML = `<span>已过 ${passCnt}/${app.goldenVectors.length}${failCnt ? ` · <b style="color:var(--err)">${failCnt}错</b>` : ''}</span><button class="btn btn-xs" id="btnExportVectors" title="导出标准飞针/探针测试向量 JSON">📥 飞针JSON</button>`;
      $('btnExportVectors').addEventListener('click', exportGoldenVectorsJson);

      const frag = document.createDocumentFragment();
      for (const v of stageVecs) {
        const b = bench[v.id];
        const vTag = b
          ? (b.verdict === 'pass' ? `<span class="tag tag-ok">✅ ${escHtml(b.measuredStr)}</span>`
            : (b.verdict === 'warn' ? `<span class="tag tag-warn">⚠️ ${escHtml(b.measuredStr)}</span>`
              : `<span class="tag tag-err">❌ ${escHtml(b.measuredStr)}</span>`))
          : `<span class="tag tag-j">${escHtml(v.expectedStr)}</span>`;
        const div = document.createElement('div');
        div.className = 'list-item' + (app.selectedVectorId === v.id ? ' selected' : '');
        div.innerHTML = `
          <div class="list-item-head">
            <span class="list-item-title">${escHtml(v.id)} · ${escHtml(v.category)}</span>
            ${vTag}
          </div>
          <div class="list-item-sub">
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(v.title)}</span>
          </div>`;
        div.addEventListener('click', () => selectTestVector(v));
        frag.appendChild(div);
      }
      list.appendChild(frag);
    } else if (app.leftTab === 'net') {
      // All Nets
      const netNames = Object.keys(app.board.nets).filter(n => !q || n.toLowerCase().includes(q)).sort();
      sub.innerHTML = `<span>显示 ${netNames.length} / ${Object.keys(app.board.nets).length} 网络</span><span>Shift+点击可多选</span>`;

      const frag = document.createDocumentFragment();
      for (const n of netNames) {
        const ni = app.board.nets[n];
        const div = document.createElement('div');
        div.className = 'list-item' + (app.renderer.activeNets.has(n) ? ' selected' : '');
        div.innerHTML = `
          <div class="list-item-head">
            <span class="list-item-title">${escHtml(n)} ${statusBadge('net:' + n)}</span>
            <span class="tag tag-j">${ni.padIds.length}脚 · ${ni.viaIds.length}孔</span>
          </div>
          <div class="list-item-sub">
            <span>${ni.lineIds.length} 段走线</span>
            <span>${ni.pourIds.length ? '含铺铜平面' : ''}</span>
          </div>`;
        div.addEventListener('click', ev => selectNet(n, null, ev.shiftKey, true));
        frag.appendChild(div);
      }
      list.appendChild(frag);
    } else if (app.leftTab === 'bom') {
      // Mode C: Group by (Value + Footprint + LCSC) to audit decoupling caps & identical values
      const groups = new Map();
      for (const c of app.board.components) {
        const key = `${c.value}||${c.fp}||${c.lcsc}`;
        if (!groups.has(key)) groups.set(key, { value: c.value, fp: c.fp, lcsc: c.lcsc, kind: c.kind, comps: [] });
        groups.get(key).comps.push(c);
      }
      const listArr = Array.from(groups.values())
        .filter(g => !q || g.value.toLowerCase().includes(q) || g.fp.toLowerCase().includes(q) || g.lcsc.toLowerCase().includes(q) || g.comps.some(c => c.ref.toLowerCase().includes(q)))
        .sort((a, b) => b.comps.length - a.comps.length);
      sub.innerHTML = `<span>共 ${listArr.length} 种物料规格</span><span>点击全板高亮同值件</span>`;

      const frag = document.createDocumentFragment();
      for (const g of listArr) {
        const div = document.createElement('div');
        div.className = 'list-item';
        div.innerHTML = `
          <div class="list-item-head">
            <span class="list-item-title" style="color:var(--ok);">${escHtml(g.value)}</span>
            <span class="tag tag-${g.kind.toLowerCase()}">×${g.comps.length}</span>
          </div>
          <div class="list-item-sub">
            <span>${escHtml(g.fp)}</span>
            <span>${escHtml(g.lcsc)}</span>
          </div>`;
        div.addEventListener('click', () => {
          clearIsolation(false);
          for (const c of g.comps) app.renderer.activeCompIds.add(c.id);
          app.renderer.fitBoard(true);
          app.renderer.requestDraw();
          updateCanvasHud();
          renderBomGroupInspector(g);
        });
        frag.appendChild(div);
      }
      list.appendChild(frag);
    }
  }

  // ===================== CORE SELECTION ACTIONS =====================
  function clearIsolation(redraw = true) {
    stopPlay();
    app.renderer.activeNets.clear();
    app.renderer.activeCompIds.clear();
    app.renderer.netColorOverride.clear();
    app.renderer.activePadIdx = null;
    app.renderer.stepTrace = null;
    app.renderer.neighborRadars = [];
    app.selectedCompId = null;
    app.selectedNet = null;
    app.selectedPadIdx = null;
    app.selectedReuseKey = null;
    app.stepData = null;
    if (redraw) {
      app.renderer.requestDraw();
      renderChainStrip(null);
      renderRightInspector();
      renderLeftList();
      updateCanvasHud();
    }
  }

  function selectComponent(compId, fly = true, opts = {}) {
    stopPlay();
    const c = app.compById.get(compId);
    if (!c) return;
    app.selectedCompId = compId;
    app.selectedReuseKey = null;
    app.renderer.activeCompIds.clear();
    app.renderer.activeCompIds.add(compId);
    app.renderer.activeNets.clear();
    app.renderer.netColorOverride.clear();
    app.renderer.stepTrace = null;
    app.renderer.neighborRadars = [];
    app.renderer.activePadIdx = null;
    if (fly) {
      const [x0, y0, x1, y1] = c.bbox;
      const m = Math.max(2.5, Math.max(x1 - x0, y1 - y0) * 1.1);
      app.renderer.flyToBbox([x0 - m, y0 - m, x1 + m, y1 + m], 0.65, true);
    }
    app.renderer.requestDraw();
    renderLeftList();
    renderRightInspector();
    updateCanvasHud();
    if (!opts.silentLceda && app.lanMode && app.liveSyncEnabled && app.lcedaConnected && app.activeProjectId) {
      pushFocusToLceda(c.ref, false);
    }
  }

  function isolateIcEcosystem(compId) {
    const eco = window.ChainEngine.getIcNeighborhood(app.board, compId);
    app.selectedCompId = compId;
    app.renderer.activeCompIds = new Set(eco.compIds);
    app.renderer.activeNets = new Set(eco.nets);
    app.renderer.netColorOverride.clear();
    app.renderer.stepTrace = null;
    app.renderer.flyToBbox(eco.bbox, 0.78, true);
    app.renderer.requestDraw();
    updateCanvasHud();
  }

  function selectNet(netName, startPadIdx = null, appendMulti = false, fly = true) {
    stopPlay();
    if (!netName || !app.board.nets[netName]) return;
    app.selectedNet = netName;
    app.selectedPadIdx = startPadIdx;
    app.selectedReuseKey = null;

    if (!appendMulti) {
      app.renderer.activeNets.clear();
      app.renderer.activeCompIds.clear();
      app.renderer.netColorOverride.clear();
    }
    app.renderer.activeNets.add(netName);
    app.renderer.activePadIdx = startPadIdx;

    if (startPadIdx != null) {
      const p = app.board.pads[startPadIdx];
      if (p && p.compId) app.selectedCompId = p.compId;
    }

    // Build step-by-step physical trace
    const trace = window.ChainEngine.buildStepTrace(app.board, netName, startPadIdx);
    app.stepData = trace;
    app.stepIdx = trace.steps.length ? trace.steps.length - 1 : 0;
    app.renderer.stepTrace = trace.steps.length ? { steps: trace.steps, currentStep: app.stepIdx } : null;

    // Build cross-passive 1D signal-chain strip
    const chain = window.ChainEngine.buildSignalChain(app.board, netName);
    renderChainStrip(chain, trace);

    // Optional nearest-neighbor clearance radar
    app.renderer.neighborRadars = app.radarEnabled
      ? window.ChainEngine.computeNearestNeighbors(app.board, netName, 3) : [];

    // Fly to net bounding box
    if (fly) {
      const ni = app.board.nets[netName];
      let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
      for (const pid of ni.padIds) { const p = app.board.pads[pid]; x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y); }
      for (const li of ni.lineIds) { const ln = app.board.lines[li]; x0 = Math.min(x0, ln.x1, ln.x2); x1 = Math.max(x1, ln.x1, ln.x2); y0 = Math.min(y0, ln.y1, ln.y2); y1 = Math.max(y1, ln.y1, ln.y2); }
      if (isFinite(x0)) {
        const span = Math.max(x1 - x0, y1 - y0);
        if (span < 52) app.renderer.flyToBbox([x0 - 2.5, y0 - 2.5, x1 + 2.5, y1 + 2.5], 0.72, true);
        else app.renderer.fitBoard(true);
      }
    }

    app.renderer.requestDraw();
    renderRightInspector();
    updateStepHud();
    updateCanvasHud();
    if (app.leftTab === 'net') renderLeftList();
  }

  function selectReuseCluster(cluster) {
    stopPlay();
    app.selectedReuseKey = cluster.key;
    app.selectedCompId = null;
    app.selectedNet = cluster.members[0]?.net || null;
    app.renderer.activeNets.clear();
    app.renderer.activeCompIds.clear();
    app.renderer.netColorOverride.clear();
    app.renderer.stepTrace = null;
    app.renderer.neighborRadars = [];

    cluster.members.forEach((m, idx) => {
      app.renderer.activeNets.add(m.net);
      app.renderer.netColorOverride.set(m.net, REUSE_COLORS[idx % REUSE_COLORS.length]);
    });
    app.renderer.fitBoard(true);
    app.renderer.requestDraw();
    renderLeftList();
    renderReuseClusterInspector(cluster);
    updateCanvasHud();
  }

  function selectIsoGroup(group) {
    stopPlay();
    app.selectedIsoKey = group.key;
    app.selectedReuseKey = null;
    app.selectedVectorId = null;
    app.selectedCompId = null;
    app.renderer.activeNets.clear();
    app.renderer.activeCompIds.clear();
    app.renderer.netColorOverride.clear();
    app.renderer.stepTrace = null;
    app.renderer.neighborRadars = [];
    for (const ref of group.memberRefs) {
      const c = app.board.components.find(x => x.ref === ref);
      if (c) app.renderer.activeCompIds.add(c.id);
    }
    app.renderer.fitBoard(true);
    app.renderer.requestDraw();
    renderLeftList();
    renderIsoGroupInspector(group);
    updateCanvasHud();
  }

  function renderIsoGroupInspector(g) {
    $('inspAudit').style.display = 'none';
    $('inspExtra').style.display = 'none';
    const statusBanner = g.totalGed === 0
      ? '<span class="tag tag-ok">✅ 6-Hop 全链路中间器件严格一致 (GED=0)</span>'
      : `<span class="tag tag-err">⚠ 检出 ${g.pinAudits.filter(p => p.pinGed > 0).length} 脚中间器件链不一致 (GED=${g.totalGed})</span>`;
    $('inspOverview').innerHTML = `
      <div class="insp-title"><span>🧬 子图同构证明 · ${escHtml(g.key)}</span></div>
      <div style="margin-bottom:6px;">${statusBanner}</div>
      <div class="kv-grid">
        <div class="kv-k">对比器件</div><div class="kv-v">${escHtml(g.memberRefs.join(' / '))}</div>
        <div class="kv-k">型号封装</div><div class="kv-v" style="color:var(--ok);">${escHtml(g.value)} · ${escHtml(g.fp)}</div>
        <div class="kv-k">同构通过</div><div class="kv-v">${g.isoPassPins} / ${g.totalPins} 脚 (对地阻值异:${g.totalImpedanceDiffs} · MAD离群:${g.totalMetricOutliers})</div>
      </div>`;

    const rows = g.pinAudits.map((pa, idx) => {
      const b = pa.status === 'ged_fail' ? `<span class="tag tag-err">GED=${pa.pinGed}</span>`
        : (pa.status === 'imp_warn' ? '<span class="tag tag-warn">阻异</span>'
          : (pa.status === 'metric_warn' ? '<span class="tag tag-warn">MAD</span>' : '<span class="tag tag-ok">同构</span>'));
      return `<tr data-iso-pin="${idx}">
        <td>${escHtml(pa.num)}</td>
        <td style="color:var(--ok);">${escHtml(pa.pinName)}</td>
        <td>${b}</td>
        <td style="color:var(--text-muted);">${escHtml(pa.medRStr)}</td>
      </tr>`;
    }).join('');
    $('inspDetail').innerHTML = `
      <div class="insp-title"><span>逐脚同构与阻抗矩阵 (点行查看四路明细)</span></div>
      <div style="max-height:320px;overflow-y:auto;">
        <table class="pin-table">
          <thead><tr><th>脚</th><th>功能名</th><th>结论</th><th>对地阻</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
    $('inspDetail').querySelectorAll('tr[data-iso-pin]').forEach(tr => {
      tr.addEventListener('click', () => {
        const pa = g.pinAudits[parseInt(tr.dataset.isoPin, 10)];
        if (!pa) return;
        app.renderer.activeNets.clear();
        app.renderer.netColorOverride.clear();
        const uniqNets = [];
        pa.chEntries.forEach((e, i) => {
          if (e.net) {
            app.renderer.activeNets.add(e.net);
            app.renderer.netColorOverride.set(e.net, REUSE_COLORS[i % REUSE_COLORS.length]);
            if (!uniqNets.includes(e.net)) uniqNets.push(e.net);
          }
        });
        app.renderer.requestDraw();
        const ex = $('inspExtra');
        ex.style.display = 'block';
        const diffHtml = pa.diffs.length
          ? `<div style="color:var(--err);font-size:11px;margin-bottom:6px;line-height:1.5;">${pa.diffs.map(d => '⚠ ' + escHtml(d)).join('<br>')}</div>`
          : '<div style="color:var(--ok);font-size:11px;margin-bottom:6px;">✅ 全部通道 2-Hop 拓扑、器件数值、封装与极性 100% 等价</div>';
        const chRows = pa.chEntries.map((e, i) => `
          <div style="display:flex;justify-content:space-between;font-family:var(--font-mono);font-size:11px;padding:2px 4px;border-left:3px solid ${REUSE_COLORS[i % REUSE_COLORS.length]};margin-bottom:3px;background:var(--bg);">
            <span>${escHtml(e.ref)} · ${escHtml(e.net || 'NC')}</span>
            <span>${e.lenMm}mm · ${escHtml(e.nodal.rStr)}${e.madZ ? ` (Z=${e.madZ})` : ''}</span>
          </div>`).join('');
        const splitBtn = uniqNets.length >= 2 && !window.ChainEngine.isPowerRailNet(uniqNets[0])
          ? `<button class="btn btn-xs active" id="btnIsoPinSplit">🔍 2×2 并排对比这 ${uniqNets.length} 路</button>` : '';
        ex.innerHTML = `
          <div class="insp-title"><span>Pin ${escHtml(pa.num)} [${escHtml(pa.pinName)}] 明细</span>${splitBtn}</div>
          ${diffHtml}
          <div style="font-size:10.5px;color:var(--text-dim);margin-bottom:6px;word-break:break-all;">基准 2-Hop 签名: ${escHtml(pa.consensusSig)}</div>
          ${chRows}`;
        const bs = $('btnIsoPinSplit');
        if (bs) {
          bs.addEventListener('click', () => {
            const cl = window.ReuseDiffEngine.buildCustomCluster(app.board, uniqNets);
            if (cl) openSplitOverlay(cl);
          });
        }
      });
    });
  }

  // ===================== MODE D: 3-STATE BENCH TEST RUNNER =====================
  function selectTestVector(vec) {
    stopPlay();
    app.selectedVectorId = vec.id;
    app.selectedIsoKey = null;
    app.selectedReuseKey = null;
    app.selectedCompId = null;

    // Position multimeter probes directly on the golden test pads & compute real conductive path!
    if (vec.redPadIdx != null && vec.blkPadIdx != null) {
      const dmmMode = ['beep', 'ohm', 'diode', 'cap'].includes(vec.mode) ? vec.mode : 'ohm';
      app.dmmMode = dmmMode;
      document.querySelectorAll('.dmm-mode-btn').forEach(b => b.classList.toggle('active', b.dataset.dmm === dmmMode));
      app.dmmRedPad = vec.redPadIdx;
      app.dmmBlkPad = vec.blkPadIdx;
      runDmmMeasurement(false);
      const p1 = app.board.pads[vec.redPadIdx], p2 = app.board.pads[vec.blkPadIdx];
      app.renderer.activeNets.clear();
      if (vec.netA && !window.ChainEngine.isPowerRailNet(vec.netA)) app.renderer.activeNets.add(vec.netA);
      if (vec.netB && !window.ChainEngine.isPowerRailNet(vec.netB)) app.renderer.activeNets.add(vec.netB);
      app.renderer.flyToBbox([Math.min(p1.x, p2.x) - 6, Math.min(p1.y, p2.y) - 6, Math.max(p1.x, p2.x) + 6, Math.max(p1.y, p2.y) + 6], 0.68, true);
    }
    renderLeftList();
    renderTestVectorInspector(vec);
    updateCanvasHud();
  }

  function applyBenchMeasurement(vec, rawInput, source = 'manual') {
    const res = window.TestVectorEngine.evaluateMeasurement(vec, rawInput);
    if (!res) return null;
    if (!app.reviewMap.__bench__) app.reviewMap.__bench__ = {};
    app.reviewMap.__bench__[vec.id] = Object.assign({ raw: String(rawInput), source, ts: new Date().toISOString() }, res);
    saveReviews();
    if (res.verdict === 'pass') app.buzzer.beep(130, 3100);
    else if (res.verdict === 'fail') app.buzzer.beep(360, 880);
    renderLeftList();
    renderTestVectorInspector(vec);
    return res;
  }

  function renderTestVectorInspector(vec) {
    $('inspAudit').style.display = 'none';
    $('inspExtra').style.display = 'none';
    const stageLbl = { cold: '❄ 断电态 (DUT 外部 0V)', half: '⚡ 半上电态 (逻辑轻唤醒/限流)', live: '🔥 全上电态 (eFuse 限流保护)' }[vec.stage] || vec.stage;
    const saved = (app.reviewMap.__bench__ || {})[vec.id];
    const tolStr = vec.expectOL
      ? 'OL (高阻开路)'
      : `${isFinite(vec.minVal) ? vec.minVal.toPrecision(3) : '0'} ~ ${isFinite(vec.maxVal) ? vec.maxVal.toPrecision(3) : '∞'} (${vec.mode})`;

    $('inspOverview').innerHTML = `
      <div class="insp-title">
        <span>🧪 ${escHtml(vec.id)} · ${escHtml(vec.category)}</span>
        <span class="tag tag-r">${escHtml(stageLbl)}</span>
      </div>
      <div style="font-weight:700;margin-bottom:6px;font-size:13px;">${escHtml(vec.title)}</div>
      <div class="kv-grid">
        <div class="kv-k">理论预期值</div><div class="kv-v" style="color:var(--ok);font-weight:700;font-size:14px;">${escHtml(vec.expectedStr)}</div>
        <div class="kv-k">红笔落点 🔴</div><div class="kv-v">${escHtml(vec.redLabel)}${vec.redCoord ? ` (${vec.redCoord[0].toFixed(1)},${vec.redCoord[1].toFixed(1)})` : ''}</div>
        <div class="kv-k">黑笔落点 ⚫</div><div class="kv-v">${escHtml(vec.blkLabel)}${vec.blkCoord ? ` (${vec.blkCoord[0].toFixed(1)},${vec.blkCoord[1].toFixed(1)})` : ''}</div>
        <div class="kv-k">测试目的</div><div class="kv-v" style="font-family:var(--font-sans);color:var(--text-muted);">${escHtml(vec.why)}</div>
        <div class="kv-k">关联嫌疑件</div><div class="kv-v" style="color:var(--warn);">${escHtml((vec.suspects || []).join('、'))}</div>
      </div>`;

    const verdictHtml = saved
      ? `<div class="verdict-box ${saved.verdict}">
          <strong>实测 ${escHtml(saved.measuredStr)} (${escHtml(saved.deltaStr)}) · 来源: ${escHtml(saved.source || '手工')}</strong><br>
          ${escHtml(saved.diagnosis)}
        </div>`
      : '<div class="verdict-box" style="color:var(--text-muted);">输入万用表实测值（如 <code>0.52</code>、<code>108k</code>、<code>0.6m</code>、<code>OL</code>）或等待局域网硬件探针自动推入...</div>';

    const lanBridgeHtml = app.lanMode
      ? `<div style="margin-top:8px;padding:7px 9px;border-radius:6px;background:var(--bg);border:1px solid var(--border);font-size:11px;display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <span>🔌 硬件探针监听 (<code>POST /api/probe</code>)</span>
          <button class="btn btn-xs ${app.probeListen ? 'btn-ok active' : ''}" id="btnToggleProbeListen">${app.probeListen ? '● 监听中' : '开启自动接收'}</button>
        </div>`
      : '';

    $('inspDetail').innerHTML = `
      <div class="insp-title"><span>🎯 实测录入 & 自动故障判据</span></div>
      <div class="bench-input-row">
        <input type="text" id="benchValInput" value="${escHtml(saved ? saved.raw : '')}" placeholder="输入实测读数按回车判定..." />
        <button class="btn btn-sm active" id="btnBenchEval">判定</button>
        <button class="btn btn-sm" id="btnBenchNext" title="跳到下一个测试向量">下项 ▶</button>
      </div>
      ${verdictHtml}
      ${lanBridgeHtml}`;

    const doEval = (advanceOnPass = false) => {
      const val = $('benchValInput').value.trim();
      if (!val) return;
      const r = applyBenchMeasurement(vec, val, '手工录入');
      if (r && r.verdict === 'pass' && advanceOnPass) {
        const stageList = app.goldenVectors.filter(v => v.stage === vec.stage);
        const idx = stageList.findIndex(v => v.id === vec.id);
        if (idx >= 0 && idx + 1 < stageList.length) {
          setTimeout(() => selectTestVector(stageList[idx + 1]), 380);
        }
      }
    };
    $('btnBenchEval').addEventListener('click', () => doEval(false));
    $('benchValInput').addEventListener('keydown', ev => { if (ev.key === 'Enter') doEval(true); });
    $('btnBenchNext').addEventListener('click', () => {
      const stageList = app.goldenVectors.filter(v => v.stage === vec.stage);
      const idx = stageList.findIndex(v => v.id === vec.id);
      if (idx >= 0 && idx + 1 < stageList.length) selectTestVector(stageList[idx + 1]);
    });
    const bpl = $('btnToggleProbeListen');
    if (bpl) {
      bpl.addEventListener('click', () => toggleProbeListener(!app.probeListen));
    }
  }

  function toggleProbeListener(enable) {
    app.probeListen = enable;
    if (app._probeTimer) { clearInterval(app._probeTimer); app._probeTimer = null; }
    if (enable && app.lanMode) {
      app._probeTimer = setInterval(async () => {
        try {
          const r = await fetch(`/api/probe/latest?after=${app.probeSeq}`);
          if (!r.ok) return;
          const data = await r.json();
          if (data.reading && data.seq > app.probeSeq) {
            app.probeSeq = data.seq;
            const rd = data.reading;
            const targetVec = (rd.vectorId && app.goldenVectors.find(v => v.id === rd.vectorId))
              || (app.selectedVectorId && app.goldenVectors.find(v => v.id === app.selectedVectorId))
              || app.goldenVectors[0];
            if (targetVec) {
              const res = applyBenchMeasurement(targetVec, rd.value, rd.source || '硬件探针');
              if (res && res.verdict === 'pass') {
                const stageList = app.goldenVectors.filter(v => v.stage === targetVec.stage);
                const idx = stageList.findIndex(v => v.id === targetVec.id);
                if (idx >= 0 && idx + 1 < stageList.length) selectTestVector(stageList[idx + 1]);
              }
            }
          }
        } catch (_) {}
      }, 750);
    }
    if (app.selectedVectorId) {
      const v = app.goldenVectors.find(x => x.id === app.selectedVectorId);
      if (v) renderTestVectorInspector(v);
    }
  }

  function exportGoldenVectorsJson() {
    if (!app.board) return;
    const payload = window.TestVectorEngine.exportGoldenVectorsPayload(app.board, app.goldenVectors, app.reviewMap.__bench__ || {});
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${app.board.meta.title}_golden_test_vectors.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  // ===================== STEP-BY-STEP WATERFLOW CONTROLS =====================
  function setStepIndex(idx) {
    if (!app.stepData || !app.stepData.steps.length) return;
    app.stepIdx = Math.max(0, Math.min(app.stepData.steps.length - 1, idx));
    app.renderer.stepTrace = { steps: app.stepData.steps, currentStep: app.stepIdx };
    const st = app.stepData.steps[app.stepIdx];
    if ($('chkAutoFollow').checked && st) {
      const tx = st.type === 'trace' ? (st.x1 + st.x2) * 0.5 : st.x;
      const ty = st.type === 'trace' ? (st.y1 + st.y2) * 0.5 : st.y;
      app.renderer.flyTo(tx, ty, Math.max(app.renderer.zoom, 24), true);
    }
    app.renderer.requestDraw();
    updateStepHud();
  }

  function updateStepHud() {
    const info = $('chainStepInfo');
    if (!app.stepData || !app.stepData.steps.length) {
      info.textContent = '点击板上任意焊盘或走线，即可单步走水路 + 展开跨器件完整信号链';
      return;
    }
    const st = app.stepData.steps[app.stepIdx];
    info.textContent = `[${app.stepData.net}] 第 ${app.stepIdx + 1}/${app.stepData.steps.length} 步: ${st.label}  (全网长 ${app.stepData.totalLenMm}mm · ${app.stepData.viaCount}过孔 · 层:${app.stepData.layers.join('→')})`;
    reportLiveFocus();
  }

  function stopPlay() {
    if (app.playTimer) { clearInterval(app.playTimer); app.playTimer = null; }
    $('btnStepPlay').textContent = '▶ 播放';
    $('btnStepPlay').classList.remove('active');
  }

  function togglePlay() {
    if (!app.stepData || !app.stepData.steps.length) return;
    if (app.playTimer) { stopPlay(); return; }
    if (app.stepIdx >= app.stepData.steps.length - 1) setStepIndex(0);
    $('btnStepPlay').textContent = '⏸ 暂停';
    $('btnStepPlay').classList.add('active');
    app.playTimer = setInterval(() => {
      if (!app.stepData || app.stepIdx >= app.stepData.steps.length - 1) { stopPlay(); return; }
      setStepIndex(app.stepIdx + 1);
    }, 650);
  }

  // ===================== BOTTOM 1D SIGNAL-CHAIN STRIP =====================
  function renderChainStrip(chain, trace = null) {
    const strip = $('chainStrip');
    if (!chain || !chain.items.length) {
      app._lastChainSummary = '';
      strip.innerHTML = '<span style="color:var(--text-dim);font-size:12px;">等待选定引脚/网络…（例如点 MCU 引脚或栅极驱动脚，下方将把 6 层铜皮拉直成带封装、带数值的一维原理链条）</span>';
      return;
    }
    app._lastChainSummary = chain.items.map(it => {
      if (it.type === 'wire') return `—[${it.net}]→`;
      if (it.type === 'comp' && it.comp) {
        const p = it.pinIn ? `.${it.pinIn.num}[${it.pinIn.pinName}]` : '';
        return `${it.comp.ref}${p}(${it.comp.value})`;
      }
      return '';
    }).filter(Boolean).join(' ');
    strip.innerHTML = '';

    // Add "highlight entire cross-passive chain" pill at front if multi-hop
    if (chain.nets.size > 1) {
      const btnAll = document.createElement('button');
      btnAll.className = 'btn btn-sm active';
      btnAll.style.marginRight = '10px';
      btnAll.textContent = `⚡ 全链亮起 (${chain.nets.size}网)`;
      btnAll.title = '一键点亮跨过串联器件后的整条物理信号链';
      btnAll.addEventListener('click', () => {
        app.renderer.activeNets = new Set(chain.nets);
        app.renderer.activeCompIds = new Set(chain.compIds);
        app.renderer.netColorOverride.clear();
        app.renderer.requestDraw();
        updateCanvasHud();
      });
      strip.appendChild(btnAll);
    }

    for (const item of chain.items) {
      if (item.type === 'comp') {
        const c = item.comp;
        const card = document.createElement('div');
        card.className = 'chain-node' + (app.selectedCompId === c.id ? ' active' : '');
        const pinText = item.series && item.pinIn && item.pinOut
          ? `${item.pinIn.num}→${item.pinOut.num} · ${c.fp}`
          : (item.pinIn ? `Pin ${item.pinIn.num} [${item.pinIn.pinName}] · ${c.fp}` : c.fp);
        card.innerHTML = `
          <div class="chain-node-ref">${escHtml(c.ref)}</div>
          <div class="chain-node-val">${escHtml(c.value)}</div>
          <div class="chain-node-pin">${escHtml(pinText)}</div>`;
        card.addEventListener('click', () => {
          app.selectedCompId = c.id;
          app.renderer.activeCompIds.add(c.id);
          const [x0, y0, x1, y1] = c.bbox;
          app.renderer.flyToBbox([x0 - 2.2, y0 - 2.2, x1 + 2.2, y1 + 2.2], 0.6, true);
          renderRightInspector();
          app.renderer.requestDraw();
          updateCanvasHud();
        });
        strip.appendChild(card);
      } else if (item.type === 'wire') {
        const w = document.createElement('div');
        w.className = 'chain-wire';
        w.innerHTML = `
          <div class="chain-wire-net" style="color:${item.primary ? 'var(--accent)' : 'var(--text)'}">${escHtml(item.net)}</div>
          <div class="chain-wire-line"></div>
          <div class="chain-wire-meta">${escHtml(item.stats.layers)} · ${item.stats.len}mm · ${item.stats.vias}孔</div>`;
        w.addEventListener('click', () => selectNet(item.net, null, false, true));
        strip.appendChild(w);
      }
    }
  }

  // ===================== RIGHT INSPECTOR RENDERERS =====================
  function renderRightInspector() {
    const ov = $('inspOverview');
    const au = $('inspAudit');
    const dt = $('inspDetail');
    const ex = $('inspExtra');
    ex.style.display = 'none';

    if (!app.board) {
      ov.innerHTML = '<div style="color:var(--text-muted)">请拖入 .epcb2 或 .epro2 文件</div>';
      au.style.display = 'none';
      dt.innerHTML = '';
      return;
    }

    // Preserve specialized inspector views when async LAN review sync triggers a re-render
    if (app.selectedVectorId) {
      const vec = app.goldenVectors.find(v => v.id === app.selectedVectorId);
      if (vec) { renderTestVectorInspector(vec); return; }
    }
    if (app.selectedIsoKey && app.isoReport) {
      const g = app.isoReport.groups.find(x => x.key === app.selectedIsoKey);
      if (g) { renderIsoGroupInspector(g); return; }
    }
    if (app.selectedReuseKey) {
      const cl = app.reuseClusters.find(x => x.key === app.selectedReuseKey);
      if (cl) { renderReuseClusterInspector(cl); return; }
    }

    const comp = app.selectedCompId ? app.compById.get(app.selectedCompId) : null;

    if (comp) {
      const dsLink = comp.datasheet
        ? `<a href="${escHtml(comp.datasheet)}" target="_blank" rel="noopener" style="color:var(--accent);text-decoration:none;font-weight:600;">📄 原厂 Datasheet ↗</a>`
        : '<span style="color:var(--text-dim)">无 Datasheet 链接</span>';
      const specsRows = Object.entries(comp.specs || {}).slice(0, 8)
        .map(([k, v]) => `<div class="kv-k">${escHtml(k)}</div><div class="kv-v">${escHtml(v)}</div>`).join('');

      const liveSyncHtml = (app.lanMode && app.lanInfo && app.lanInfo.lcedaAvailable && app.activeProjectId) ? `
        <div class="lceda-sync-card">
          <div class="lceda-sync-head">
            <span>🔗 嘉立创双向联动 · ${escHtml(comp.ref)}</span>
            <button class="btn btn-xs active" id="btnCompFocusLceda" title="在嘉立创 EDA 中立即高亮放大此器件（自动隐藏铺铜）">🎯 嘉立创定位</button>
          </div>
          <div class="nudge-row">
            <span style="font-size:10.5px;color:var(--text-muted);">双向回写(0.2mm):</span>
            <button class="btn btn-xs" data-nudge="-0.2,0,0" title="在嘉立创左移 0.2mm 并保存回刷">←</button>
            <button class="btn btn-xs" data-nudge="0.2,0,0" title="在嘉立创右移 0.2mm 并保存回刷">→</button>
            <button class="btn btn-xs" data-nudge="0,0.2,0" title="在嘉立创上移 0.2mm 并保存回刷">↑</button>
            <button class="btn btn-xs" data-nudge="0,-0.2,0" title="在嘉立创下移 0.2mm 并保存回刷">↓</button>
            <button class="btn btn-xs" data-nudge="0,0,90" title="在嘉立创逆时针旋 90° 并保存回刷">↻90°</button>
          </div>
        </div>` : '';

      ov.innerHTML = `
        <div class="insp-title">
          <span>📦 器件详情 · ${escHtml(comp.ref)}</span>
          <button class="btn btn-xs active" id="btnEcoMode" title="一键仅显示此芯片与直接相连外围阻容链路">🔍 局部小生态</button>
        </div>
        <div class="kv-grid">
          <div class="kv-k">数值/型号</div><div class="kv-v" style="color:var(--ok);font-weight:700;">${escHtml(comp.value)}</div>
          <div class="kv-k">封装</div><div class="kv-v">${escHtml(comp.fp)}</div>
          <div class="kv-k">制造商料号</div><div class="kv-v">${escHtml(comp.mpn)}</div>
          <div class="kv-k">立创编号</div><div class="kv-v">${escHtml(comp.lcsc || '-')} ${comp.partClass ? `<span class="tag tag-j">${escHtml(comp.partClass.replace(' Part',''))}</span>` : ''}</div>
          <div class="kv-k">位置/转角</div><div class="kv-v">(${comp.x}, ${comp.y}) mm · ${comp.angle}° · ${comp.layer === 2 ? '底层' : '顶层'}</div>
          <div class="kv-k">描述</div><div class="kv-v" style="font-family:var(--font-sans);color:var(--text-muted);">${escHtml(comp.desc || '-')}</div>
          <div class="kv-k">规格书</div><div class="kv-v">${dsLink}</div>
          ${specsRows}
        </div>
        ${liveSyncHtml}`;
      $('btnEcoMode').addEventListener('click', () => isolateIcEcosystem(comp.id));
      const bfl = $('btnCompFocusLceda');
      if (bfl) bfl.addEventListener('click', () => pushFocusToLceda(comp.ref, true));
      ov.querySelectorAll('[data-nudge]').forEach(btn => {
        btn.addEventListener('click', () => {
          const [dx, dy, dr] = btn.dataset.nudge.split(',').map(Number);
          applyLiveMoveToLceda(comp.ref, dx, dy, dr);
        });
      });

      renderAuditBox(`comp:${comp.ref}`, `器件 ${comp.ref} (${comp.value})`);

      // Pin-by-Pin Checklist Table (Mode A core!)
      const pads = comp.padIds.map(i => app.board.pads[i]).sort((a, b) => {
        const na = parseInt(a.num, 10), nb = parseInt(b.num, 10);
        if (!isNaN(na) && !isNaN(nb)) return na - nb;
        return a.num.localeCompare(b.num);
      });
      const rows = pads.map(p => {
        const peers = p.net && !window.ChainEngine.isPowerRailNet(p.net)
          ? (app.board.nets[p.net]?.padIds || [])
              .map(i => app.board.pads[i])
              .filter(op => op.compId && op.compId !== comp.id)
              .slice(0, 2)
              .map(op => {
                const oc = app.compById.get(op.compId);
                return oc ? `${oc.ref}(${oc.shortLabel})` : op.ref;
              }).join(', ')
          : '';
        const isAct = p.idx === app.selectedPadIdx || (p.net && p.net === app.selectedNet);
        const pk = `pin:${comp.ref}.${p.num}`;
        return `<tr data-pad="${p.idx}" class="${isAct ? 'active' : ''}">
          <td>${escHtml(p.num)}${statusBadge(pk)}</td>
          <td style="color:var(--ok);">${escHtml(p.pinName)}</td>
          <td>${escHtml(p.net || 'NC')}</td>
          <td style="color:var(--text-muted);font-family:var(--font-sans);">${escHtml(peers)}</td>
        </tr>`;
      }).join('');

      dt.innerHTML = `
        <div class="insp-title"><span>📌 引脚逐脚核对表 (${pads.length} 脚 · 点行即步进追踪)</span></div>
        <div style="max-height:340px;overflow-y:auto;">
          <table class="pin-table">
            <thead><tr><th>脚</th><th>功能名</th><th>网络</th><th>对端器件/值</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>`;
      dt.querySelectorAll('tr[data-pad]').forEach(tr => {
        tr.addEventListener('click', ev => {
          const pidx = parseInt(tr.dataset.pad, 10);
          const p = app.board.pads[pidx];
          if (app.dmmOpen) {
            placeDmmProbe(pidx);
          } else if (p.net) {
            selectNet(p.net, pidx, ev.shiftKey, true);
          } else {
            app.selectedPadIdx = pidx;
            app.renderer.activePadIdx = pidx;
            app.renderer.flyTo(p.x, p.y, 45, true);
            app.renderer.requestDraw();
          }
        });
      });
    } else if (app.selectedNet && app.board.nets[app.selectedNet]) {
      renderNetInspector(app.selectedNet);
    } else {
      const st = app.board.meta.stats;
      const revVals = Object.values(app.reviewMap);
      const nOk = revVals.filter(v => v.status === 'ok').length;
      const nWarn = revVals.filter(v => v.status === 'warn').length;
      const nErr = revVals.filter(v => v.status === 'err').length;
      ov.innerHTML = `
        <div class="insp-title"><span>📊 全板审板总览</span></div>
        <div class="kv-grid">
          <div class="kv-k">工程名</div><div class="kv-v">${escHtml(app.board.meta.title)}</div>
          <div class="kv-k">板框尺寸</div><div class="kv-v">${app.board.meta.widthMm} × ${app.board.meta.heightMm} mm</div>
          <div class="kv-k">铜层叠层</div><div class="kv-v">${app.board.meta.layers.map(l => `${l.code}(${l.oz}oz)`).join(' / ')}</div>
          <div class="kv-k">器件 / 焊盘</div><div class="kv-v">${st.components} 件 / ${st.pads} 焊盘</div>
          <div class="kv-k">网络 / 走线</div><div class="kv-v">${st.nets} 网 / ${st.lines} 段 / ${st.vias} 过孔</div>
          <div class="kv-k">复用电路组</div><div class="kv-v">${app.reuseClusters.length} 组 (可在左侧「复用找茬」核验)</div>
          <div class="kv-k">审板记录</div><div class="kv-v"><span class="tag tag-ok">✅${nOk}</span> <span class="tag tag-warn">⚠️${nWarn}</span> <span class="tag tag-err">❌${nErr}</span></div>
        </div>`;
      au.style.display = 'none';
      dt.innerHTML = `
        <div class="insp-title"><span>💡 护眼审板快捷操作</span></div>
        <div style="font-size:12px;color:var(--text-muted);line-height:1.7;">
          • <b>点任意焊盘/走线</b>：隔离该网络 + 自动开启单步走水路 + 底部一维跨器件信号链<br>
          • <b>← / → / 空格</b>：一步步沿着铜皮与过孔走通全链路<br>
          • <b>Shift + 点击</b>：同时钉住多条网络对比（如三相/差分）<br>
          • <b>左侧「复用找茬」</b>：自动比对四路/多路复用电路偏差，支持 <b>2×2 同比例尺并排找茬</b><br>
          • <b>顶部「万用表」</b>：红黑表笔直接点板上焊盘测通断、实算并联电阻、分正反测二极管/MOS体二极管压降<br>
          • <b>快捷键</b>：<code>M</code> 卡尺 · <code>F</code> 镜像翻面 · <code>G</code> 铺铜 · <code>H</code> 切换背景降噪 · <code>X</code> 对调表笔
        </div>`;
    }

    // If a net is selected alongside a component, show net health & nearest neighbors in inspExtra
    if (app.selectedNet && app.board.nets[app.selectedNet]) {
      const trace = app.stepData || window.ChainEngine.buildStepTrace(app.board, app.selectedNet, app.selectedPadIdx);
      const nbs = window.ChainEngine.computeNearestNeighbors(app.board, app.selectedNet, 3);
      const nbHtml = nbs.length
        ? nbs.map(n => `<div style="display:flex;justify-content:space-between;font-family:var(--font-mono);font-size:11px;margin-top:3px;">
            <span>${escHtml(n.layerCode)} ↔ ${escHtml(n.otherNet)}</span>
            <strong style="color:${n.distMm < 0.2 ? 'var(--err)' : 'var(--ok)'}">${n.distMm.toFixed(3)} mm</strong>
          </div>`).join('')
        : '<div style="color:var(--text-dim);font-size:11px;">同层无 1.8mm 内邻近异网</div>';
      ex.style.display = 'block';
      ex.innerHTML = `
        <div class="insp-title"><span>🔬 网络体检 · ${escHtml(app.selectedNet)}</span></div>
        <div class="kv-grid" style="margin-bottom:6px;">
          <div class="kv-k">总走线长</div><div class="kv-v">${trace.totalLenMm} mm (${trace.layers.join('→') || '铺铜'})</div>
          <div class="kv-k">线宽 / 过孔</div><div class="kv-v">${trace.minWidthMm}–${trace.maxWidthMm} mm · ${trace.viaCount} 过孔</div>
        </div>
        <div style="font-size:11px;color:var(--text-muted);font-weight:600;margin-top:4px;">最近 3 条邻近异网 (开启顶部「净距雷达」可在图上标尺定位):</div>
        ${nbHtml}`;
    }
  }

  function renderNetInspector(netName) {
    const ni = app.board.nets[netName];
    const pads = ni.padIds.map(i => app.board.pads[i]);
    $('inspOverview').innerHTML = `
      <div class="insp-title"><span>⚡ 网络详情 · ${escHtml(netName)}</span></div>
      <div class="kv-grid">
        <div class="kv-k">连接焊盘</div><div class="kv-v">${ni.padIds.length} 个</div>
        <div class="kv-k">走线段 / 孔</div><div class="kv-v">${ni.lineIds.length} 段 / ${ni.viaIds.length} 过孔</div>
        <div class="kv-k">铺铜 / 铜皮</div><div class="kv-v">${ni.pourIds.length} 铺铜 / ${ni.fillIds.length} 实铜条</div>
      </div>`;
    renderAuditBox(`net:${netName}`, `网络 ${netName}`);

    const rows = pads.map(p => {
      const c = p.compId ? app.compById.get(p.compId) : null;
      return `<tr data-pad="${p.idx}">
        <td>${escHtml(p.ref)}.${escHtml(p.num)}</td>
        <td style="color:var(--ok);">${escHtml(p.pinName)}</td>
        <td style="color:var(--text-muted);">${escHtml(c ? `${c.shortLabel} (${c.fp})` : '板级孔')}</td>
      </tr>`;
    }).join('');
    $('inspDetail').innerHTML = `
      <div class="insp-title"><span>🔗 网络连接器件清单 (${pads.length})</span></div>
      <div style="max-height:280px;overflow-y:auto;">
        <table class="pin-table">
          <thead><tr><th>器件.脚</th><th>功能名</th><th>数值 (封装)</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
    $('inspDetail').querySelectorAll('tr[data-pad]').forEach(tr => {
      tr.addEventListener('click', () => {
        const pidx = parseInt(tr.dataset.pad, 10);
        const p = app.board.pads[pidx];
        app.renderer.activePadIdx = pidx;
        app.renderer.flyTo(p.x, p.y, 40, true);
        if (p.compId) { app.selectedCompId = p.compId; renderRightInspector(); }
      });
    });
  }

  function renderReuseClusterInspector(cl) {
    $('inspAudit').style.display = 'none';
    $('inspExtra').style.display = 'none';
    $('inspOverview').innerHTML = `
      <div class="insp-title">
        <span>⚖️ 复用找茬 · ${escHtml(cl.key)}</span>
        <button class="btn btn-xs active" id="btnOpenSplit">🔍 2×2 并排找茬</button>
      </div>
      <div class="kv-grid">
        <div class="kv-k">复用路数</div><div class="kv-v">${cl.members.length} 路 (综合偏差分: <b>${cl.score}</b>)</div>
        <div class="kv-k">基准中位长</div><div class="kv-v">${cl.medLen} mm · ${cl.medVia} 孔 · ${escHtml(cl.modeLayers)}</div>
        <div class="kv-k">基准引脚</div><div class="kv-v">${escHtml(cl.modePinSig)}</div>
        <div class="kv-k">基准无源</div><div class="kv-v" style="color:var(--ok);">${escHtml(cl.modePassSig)}</div>
      </div>`;
    $('btnOpenSplit').addEventListener('click', () => openSplitOverlay(cl));

    const cards = cl.members.map((m, idx) => {
      const col = REUSE_COLORS[idx % REUSE_COLORS.length];
      const tag = m.severity === 'err' ? '<span class="tag tag-err">异常</span>' : (m.severity === 'warn' ? '<span class="tag tag-warn">偏离</span>' : '<span class="tag tag-ok">正常</span>');
      const iss = m.issues.length ? `<div style="color:var(--err);font-size:11px;margin-top:3px;">⚠ ${m.issues.map(escHtml).join('；')}</div>` : '';
      return `<div class="list-item" data-rnet="${escHtml(m.net)}" style="border-left:3px solid ${col};">
        <div class="list-item-head">
          <span class="list-item-title">${escHtml(m.net)}</span>
          ${tag}
        </div>
        <div class="list-item-sub">
          <span>长 ${m.lenMm}mm (${m.lenDiffPct >= 0 ? '+' : ''}${m.lenDiffPct}%)</span>
          <span>${m.viaCount}孔 · ${escHtml(m.layerSig)}</span>
        </div>
        <div class="list-item-sub">
          <span>宽 ${m.minW}mm</span>
          <span>净距 ${m.minClrMm.toFixed(3)}mm</span>
        </div>
        <div style="font-size:10.5px;color:var(--text-dim);margin-top:2px;">${escHtml(m.passiveSig)}</div>
        ${iss}
      </div>`;
    }).join('');
    $('inspDetail').innerHTML = `<div class="insp-title"><span>六维通道明细 (点击单路聚焦)</span></div>${cards}`;
    $('inspDetail').querySelectorAll('[data-rnet]').forEach(el => {
      el.addEventListener('click', () => selectNet(el.dataset.rnet, null, false, true));
    });
  }

  function renderBomGroupInspector(g) {
    $('inspAudit').style.display = 'none';
    $('inspExtra').style.display = 'none';
    $('inspOverview').innerHTML = `
      <div class="insp-title"><span>📦 同规格物料反查</span></div>
      <div class="kv-grid">
        <div class="kv-k">规格数值</div><div class="kv-v" style="color:var(--ok);font-weight:700;">${escHtml(g.value)}</div>
        <div class="kv-k">封装 / 料号</div><div class="kv-v">${escHtml(g.fp)} · ${escHtml(g.lcsc)}</div>
        <div class="kv-k">全板总数</div><div class="kv-v">${g.comps.length} 颗 (已在画布全部点亮)</div>
      </div>`;
    const rows = g.comps.map(c => {
      const nets = Array.from(new Set(c.padIds.map(i => app.board.pads[i].net).filter(Boolean))).join(' ↔ ');
      return `<tr data-cid="${escHtml(c.id)}"><td>${escHtml(c.ref)}</td><td style="color:var(--text-muted);">${escHtml(nets)}</td></tr>`;
    }).join('');
    $('inspDetail').innerHTML = `
      <div class="insp-title"><span>全部 ${g.comps.length} 颗位置清单</span></div>
      <div style="max-height:360px;overflow-y:auto;">
        <table class="pin-table"><thead><tr><th>位号</th><th>所连网络</th></tr></thead><tbody>${rows}</tbody></table>
      </div>`;
    $('inspDetail').querySelectorAll('tr[data-cid]').forEach(tr => {
      tr.addEventListener('click', () => selectComponent(tr.dataset.cid, true));
    });
  }

  function renderAuditBox(reviewKey, title) {
    const au = $('inspAudit');
    au.style.display = 'block';
    const cur = app.reviewMap[reviewKey] || { status: '', note: '' };
    au.innerHTML = `
      <div class="insp-title"><span>✅ 人工审板签字 · ${escHtml(title)}</span></div>
      <div class="audit-bar">
        <button class="btn btn-sm btn-ok ${cur.status === 'ok' ? 'active' : ''}" data-st="ok">✅ 通过 (1)</button>
        <button class="btn btn-sm btn-warn ${cur.status === 'warn' ? 'active' : ''}" data-st="warn">⚠️ 待查 (2)</button>
        <button class="btn btn-sm btn-err ${cur.status === 'err' ? 'active' : ''}" data-st="err">❌ 异常 (3)</button>
      </div>
      <textarea class="audit-note" id="auditNoteInput" placeholder="记下审板备注（自动本地保存，可一键导出 Markdown 报告）...">${escHtml(cur.note || '')}</textarea>`;
    const saveState = (status, note) => {
      if (!status && !note.trim()) delete app.reviewMap[reviewKey];
      else app.reviewMap[reviewKey] = { status: status || cur.status, note, ts: new Date().toISOString() };
      saveReviews();
      renderLeftList();
    };
    au.querySelectorAll('button[data-st]').forEach(btn => {
      btn.addEventListener('click', () => {
        const nextSt = cur.status === btn.dataset.st ? '' : btn.dataset.st;
        saveState(nextSt, $('auditNoteInput').value);
        renderAuditBox(reviewKey, title);
      });
    });
    $('auditNoteInput').addEventListener('input', ev => saveState(cur.status, ev.target.value));
  }

  // ===================== MODE B: 2x2 SPLIT-ZOOM OVERLAY =====================
  function openSplitOverlay(cluster) {
    app.splitCluster = cluster;
    $('splitTitle').textContent = `2×2 同比例尺复用找茬 · ${cluster.key} (基准 ${cluster.medLen}mm · ${cluster.medVia}孔)`;
    $('splitOverlay').classList.add('open');
    renderSplitGrid();
  }

  function closeSplitOverlay() {
    app.splitCluster = null;
    $('splitOverlay').classList.remove('open');
  }

  function renderSplitGrid() {
    const cl = app.splitCluster;
    if (!cl) return;
    const grid = $('splitGrid');
    grid.innerHTML = '';
    const alignRot = $('splitAlignRot').checked;
    const zoomFactor = (+$('splitZoomSlider').value || 100) / 100;
    const shown = cl.members.slice(0, 4);
    const cols = shown.length <= 2 ? shown.length : 2;
    const rows = shown.length <= 2 ? 1 : 2;
    grid.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
    grid.style.gridTemplateRows = `repeat(${rows}, 1fr)`;

    const cells = shown.map(m => {
      const cell = document.createElement('div');
      cell.className = 'split-cell';
      const cv = document.createElement('canvas');
      const badge = document.createElement('div');
      badge.className = 'split-cell-badge' + (m.severity === 'err' ? ' outlier' : '');
      const diffTxt = `${m.lenDiffPct >= 0 ? '+' : ''}${m.lenDiffPct}%`;
      badge.innerHTML = `<strong>${escHtml(m.net)}</strong> · ${m.lenMm}mm (${diffTxt}) · ${m.viaCount}孔 · ${escHtml(m.layerSig)}${m.issues.length ? `<br><span style="color:var(--err);">⚠ ${escHtml(m.issues[0])}</span>` : ''}`;
      cell.appendChild(cv);
      cell.appendChild(badge);
      cell.addEventListener('dblclick', () => { closeSplitOverlay(); selectNet(m.net, null, false, true); });
      grid.appendChild(cell);
      return { m, cv };
    });

    requestAnimationFrame(() => {
      if (!cells.length) return;
      const r0 = cells[0].cv.parentElement.getBoundingClientRect();
      const lockedZoom = (Math.min(r0.width, r0.height) * 0.72 / Math.max(4, cl.maxSpanMm)) * zoomFactor;
      for (const { m, cv } of cells) {
        const rotDeg = alignRot ? (cl.baseAngle - (m.primaryAngle || 0)) : 0;
        app.renderer.renderSubView(cv, {
          cx: m.cx, cy: m.cy, zoom: lockedZoom, rotDeg,
          highlightNets: new Set([m.net]), highlightComps: new Set(),
        });
      }
    });
  }

  // ===================== VIRTUAL DIGITAL MULTIMETER =====================
  function toggleDmm(force) {
    app.dmmOpen = force !== undefined ? force : !app.dmmOpen;
    $('dmmPanel').classList.toggle('open', app.dmmOpen);
    $('btnDmm').classList.toggle('active', app.dmmOpen);
    $('canvasWrap').classList.toggle('crosshair', app.dmmOpen || app.caliperMode);
    if (!app.dmmOpen) {
      app.renderer.dmmState = { redPadIdx: null, blackPadIdx: null, currentLines: [], currentCompIds: new Set(), beepActive: false };
      app.renderer.requestDraw();
    } else {
      runDmmMeasurement(false);
    }
    updateCanvasHud();
  }

  function placeDmmProbe(padIdx) {
    if (app.dmmArmed === 'red') {
      app.dmmRedPad = padIdx;
      app.dmmArmed = 'blk';
    } else {
      app.dmmBlkPad = padIdx;
      app.dmmArmed = 'red';
    }
    runDmmMeasurement(true);
    updateCanvasHud();
  }

  function swapDmmProbes() {
    const tmp = app.dmmRedPad;
    app.dmmRedPad = app.dmmBlkPad;
    app.dmmBlkPad = tmp;
    runDmmMeasurement(true);
  }

  function runDmmMeasurement(triggerBeep = true) {
    if (!app.board) return;
    const pRed = app.dmmRedPad != null ? app.board.pads[app.dmmRedPad] : null;
    const pBlk = app.dmmBlkPad != null ? app.board.pads[app.dmmBlkPad] : null;
    const res = window.MultimeterEngine.measurePads(app.board, app.circuitGraph, pRed, pBlk, app.dmmMode, app.dmmOzScale);
    app.dmmLastResult = res;

    app.renderer.dmmState = {
      redPadIdx: app.dmmRedPad,
      blackPadIdx: app.dmmBlkPad,
      currentLines: res.currentLines || [],
      currentCompIds: res.currentCompIds || new Set(),
      beepActive: res.beep,
    };
    app.renderer.requestDraw();
    if (triggerBeep && res.beep) app.buzzer.beep(220);
    renderDmmPanel();
  }

  function renderDmmPanel() {
    const pRed = app.dmmRedPad != null && app.board ? app.board.pads[app.dmmRedPad] : null;
    const pBlk = app.dmmBlkPad != null && app.board ? app.board.pads[app.dmmBlkPad] : null;
    $('probeRedVal').textContent = pRed ? `${pRed.ref}.${pRed.num} (${pRed.net || 'NC'})` : '点击板上焊盘...';
    $('probeBlkVal').textContent = pBlk ? `${pBlk.ref}.${pBlk.num} (${pBlk.net || 'NC'})` : '点击板上焊盘...';
    $('probeRedBox').classList.toggle('armed-red', app.dmmArmed === 'red');
    $('probeBlkBox').classList.toggle('armed-blk', app.dmmArmed === 'blk');

    const modeTitles = { beep: 'CONTINUITY 🔊', ohm: 'RESISTANCE Ω (矩阵)', diode: 'DIODE ⎓ 1mA/3V', cap: 'CAPACITANCE F' };
    $('dmmLcdMode').textContent = modeTitles[app.dmmMode] || '';
    const r = app.dmmLastResult;
    $('dmmLcdVal').textContent = r ? r.display : '----';
    $('dmmLcdUnit').textContent = r ? r.unit : '待落表笔';
    $('dmmLcdSummary').textContent = r ? r.summary : '点击板上任意两个焊盘开始测量';

    const det = $('dmmDetails');
    let html = '';
    if (r && r.branches && r.branches.length) {
      html += '<div style="font-weight:700;color:var(--text-muted);margin-bottom:4px;">🔬 电流回路 / 读数拆解:</div>';
      html += r.branches.map(br => `<div style="display:flex;justify-content:space-between;gap:6px;font-family:var(--font-mono);font-size:11px;margin-bottom:2px;">
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(br.label)}</span>
        <span style="color:var(--ok);flex-shrink:0;">${br.pct != null ? br.pct + '%' : escHtml(br.detail)}</span>
      </div>`).join('');
    }
    if (r && r.warnings && r.warnings.length) {
      html += r.warnings.map(w => `<div style="margin-top:5px;padding:4px 6px;border-radius:4px;background:rgba(251,191,36,0.12);color:var(--warn);font-size:11px;">⚠ ${escHtml(w)}</div>`).join('');
    }
    if (app.coldGuide.length) {
      html += '<div style="font-weight:700;color:var(--text-muted);margin:8px 0 4px;">⚡ 上电前关键冷测点位 (点即自动落笔):</div>';
      html += app.coldGuide.map((g, idx) => `<div class="dmm-cold-item" data-cold="${idx}">
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(g.title)}</span>
        <strong style="color:var(--ok);flex-shrink:0;">${escHtml(g.expected)}</strong>
      </div>`).join('');
    }
    det.innerHTML = html;
    det.querySelectorAll('[data-cold]').forEach(el => {
      el.addEventListener('click', () => {
        const g = app.coldGuide[parseInt(el.dataset.cold, 10)];
        if (!g) return;
        app.dmmMode = g.mode;
        document.querySelectorAll('.dmm-mode-btn').forEach(b => b.classList.toggle('active', b.dataset.dmm === g.mode));
        app.dmmRedPad = g.redPadIdx;
        app.dmmBlkPad = g.blkPadIdx;
        runDmmMeasurement(true);
        const p1 = app.board.pads[g.redPadIdx], p2 = app.board.pads[g.blkPadIdx];
        app.renderer.flyToBbox([Math.min(p1.x, p2.x) - 5, Math.min(p1.y, p2.y) - 5, Math.max(p1.x, p2.x) + 5, Math.max(p1.y, p2.y) + 5], 0.72, true);
      });
    });
  }

  // ===================== REPORT EXPORT =====================
  function exportMarkdownReport() {
    if (!app.board) return;
    const m = app.board.meta;
    const lines = [
      `# PCB 人工审板记录单 — ${m.title}`,
      ``,
      `- **生成时间**：${new Date().toLocaleString()}`,
      `- **源文件**：\`${m.sourceFile}\`（${m.widthMm} × ${m.heightMm} mm · ${m.layers.length} 层 · ${m.stats.components} 器件 · ${m.stats.nets} 网络）`,
      ``,
      `## 1. 人工核对签字记录`,
      ``,
      `| 目标 | 状态 | 备注 |`,
      `| :--- | :---: | :--- |`,
    ];
    const icons = { ok: '✅ 通过', warn: '⚠️ 待复查', err: '❌ 异常' };
    const entries = Object.entries(app.reviewMap).filter(([k]) => !k.startsWith('__'));
    if (!entries.length) {
      lines.push(`| （暂无签字记录） | - | 可在审板透视仪右侧面板标记通过/待查/异常 |`);
    } else {
      for (const [k, v] of entries) {
        lines.push(`| \`${k}\` | ${icons[v.status] || '-'} | ${(v.note || '').replace(/\n/g, ' ')} |`);
      }
    }
    if (app.isoReport) {
      const sm = app.isoReport.summary;
      lines.push(``, `## 2. 复用器件 2-Hop 子图同构证明 (${sm.totalIsoGroups}/${sm.groupCount} 组严格同构 · 共核验 ${sm.totalPinChecks} 引脚)`, ``, `| 复用器件组 | 型号 | 路数 | 结论 | 差异明细 |`, `| :--- | :--- | :---: | :---: | :--- |`);
      for (const g of app.isoReport.groups) {
        const diffTxt = g.pinAudits.filter(p => p.pinGed > 0).map(p => `Pin ${p.num}[${p.pinName}]: ${p.diffs[0] || ''}`).join('; ') || 'GED=0 全部引脚严格同构';
        lines.push(`| \`${g.key}\` | ${g.value} | ${g.channelCount} | ${g.totalGed === 0 ? '✅ ISO_PASS' : `⚠ GED=${g.totalGed}`} | ${diffTxt} |`);
      }
    }
    const bench = app.reviewMap.__bench__ || {};
    lines.push(``, `## 3. 三态黄金连接测试向量与实测记录 (${app.goldenVectors.length} 项)`, ``, `| ID | 供电态 | 测试项 | 红/黑落点 | 理论值 | 实测值 | 判定 |`, `| :--- | :---: | :--- | :--- | :---: | :---: | :---: |`);
    for (const v of app.goldenVectors) {
      const b = bench[v.id];
      const st = b ? ({ pass: '✅ PASS', warn: '⚠️ WARN', fail: '❌ FAIL' }[b.verdict] || '-') : '待测';
      lines.push(`| ${v.id} | ${v.stage} | ${v.title} | ${v.redLabel} / ${v.blkLabel} | ${v.expectedStr} | ${b ? b.measuredStr : '-'} | ${st} |`);
    }
    lines.push(``, `## 4. 模式 B 走线六维对比摘要 (Top 10)`, ``, `| 复用组 | 路数 | 基准中位长 | 过孔 | 判定 | 说明 |`, `| :--- | :---: | :---: | :---: | :---: | :--- |`);
    for (const cl of app.reuseClusters.slice(0, 10)) {
      const iss = cl.members.flatMap(mm => mm.issues.map(i => `${mm.net}: ${i}`)).join('; ') || '四路/多路一致';
      lines.push(`| \`${cl.key}\` | ${cl.members.length} | ${cl.medLen} mm | ${cl.medVia} | ${cl.severity.toUpperCase()} | ${iss} |`);
    }
    const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${m.title}_审板报告.md`;
    a.click();
    URL.revokeObjectURL(url);
  }

  // ===================== CANVAS MOUSE & KEYBOARD INTERACTION =====================
  function bindCanvasEvents() {
    const wrap = $('canvasWrap');
    const cv = $('pcbCanvas');
    let isDragging = false, dragMoved = false, startX = 0, startY = 0, camStartX = 0, camStartY = 0;

    cv.addEventListener('wheel', ev => {
      ev.preventDefault();
      if (!app.board) return;
      const rect = cv.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const [wx, wy] = app.renderer.s2w(sx, sy);
      const factor = ev.deltaY < 0 ? 1.18 : 1 / 1.18;
      app.renderer.animCam = null;
      app.renderer.zoom = Math.min(220, Math.max(2.5, app.renderer.zoom * factor));
      const [wx2, wy2] = app.renderer.s2w(sx, sy);
      app.renderer.camX += (wx - wx2);
      app.renderer.camY += (wy - wy2);
      app.renderer.requestDraw();
    }, { passive: false });

    cv.addEventListener('mousedown', ev => {
      if (ev.button !== 0 || !app.board) return;
      const rect = cv.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      if (app.caliperMode) {
        const hitP = app.renderer.hitTestPad(sx, sy);
        const [wx, wy] = hitP ? [hitP.x, hitP.y] : app.renderer.s2w(sx, sy);
        app.renderer.caliper = { x1: wx, y1: wy, x2: wx, y2: wy, active: true };
        app.renderer.requestDraw();
        return;
      }
      isDragging = true; dragMoved = false;
      startX = ev.clientX; startY = ev.clientY;
      camStartX = app.renderer.camX; camStartY = app.renderer.camY;
      app.renderer.animCam = null;
      wrap.classList.add('dragging');
    });

    window.addEventListener('mousemove', ev => {
      if (!app.board) return;
      const rect = cv.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;

      if (app.caliperMode && app.renderer.caliper && app.renderer.caliper.active) {
        const hitP = app.renderer.hitTestPad(sx, sy);
        const [wx, wy] = hitP ? [hitP.x, hitP.y] : app.renderer.s2w(sx, sy);
        app.renderer.caliper.x2 = wx; app.renderer.caliper.y2 = wy;
        app.renderer.requestDraw();
        return;
      }

      if (isDragging) {
        const dx = ev.clientX - startX, dy = ev.clientY - startY;
        if (Math.hypot(dx, dy) > 4) dragMoved = true;
        app.renderer.camX = camStartX - (dx / app.renderer.zoom) * (app.renderer.mirrorX ? -1 : 1);
        app.renderer.camY = camStartY + (dy / app.renderer.zoom);
        app.renderer.requestDraw();
        return;
      }

      if (sx >= 0 && sy >= 0 && sx <= rect.width && sy <= rect.height) {
        const [wx, wy] = app.renderer.s2w(sx, sy);
        $('canvasHudCoord').textContent = `X: ${wx.toFixed(2)} mm · Y: ${wy.toFixed(2)} mm · ${app.renderer.zoom.toFixed(1)} px/mm · Shift+点击多网对比`;
        const hitP = app.renderer.hitTestPad(sx, sy);
        const hitC = hitP ? (hitP.compId ? app.compById.get(hitP.compId) : null) : app.renderer.hitTestComponent(sx, sy);
        const tip = $('hoverTip');
        if (hitP) {
          app.renderer.hoverPadIdx = hitP.idx;
          app.renderer.hoverCompId = hitP.compId;
          app.renderer.hoverLineIdx = null;
          app.renderer.hoverViaIdx = null;
          tip.style.display = 'block';
          tip.style.left = Math.min(rect.width - 260, sx + 14) + 'px';
          tip.style.top = Math.min(rect.height - 80, sy + 14) + 'px';
          tip.innerHTML = `<div class="hover-tip-title">${escHtml(hitP.ref)}.${escHtml(hitP.num)} [${escHtml(hitP.pinName)}]</div>
            <div class="hover-tip-meta">网络: <b style="color:var(--text)">${escHtml(hitP.net || 'NC')}</b>${hitC ? `<br>${escHtml(hitC.value)} · ${escHtml(hitC.fp)}` : ''}</div>`;
          app.renderer.requestDraw();
        } else if (hitC) {
          app.renderer.hoverPadIdx = null;
          app.renderer.hoverCompId = hitC.id;
          app.renderer.hoverLineIdx = null;
          app.renderer.hoverViaIdx = null;
          tip.style.display = 'block';
          tip.style.left = Math.min(rect.width - 260, sx + 14) + 'px';
          tip.style.top = Math.min(rect.height - 80, sy + 14) + 'px';
          tip.innerHTML = `<div class="hover-tip-title">${escHtml(hitC.ref)} · ${escHtml(hitC.fp)}</div>
            <div class="hover-tip-meta"><b style="color:var(--ok)">${escHtml(hitC.value)}</b> · ${escHtml(hitC.lcsc)}<br>${escHtml(hitC.desc.slice(0, 48))}</div>`;
          app.renderer.requestDraw();
        } else {
          const hitLv = app.renderer.hitTestLineOrVia(sx, sy);
          if (hitLv && hitLv.net) {
            app.renderer.hoverPadIdx = null;
            app.renderer.hoverCompId = null;
            app.renderer.hoverLineIdx = hitLv.kind === 'line' ? hitLv.obj.idx : null;
            app.renderer.hoverViaIdx = hitLv.kind === 'via' ? hitLv.obj.idx : null;
            tip.style.display = 'block';
            tip.style.left = Math.min(rect.width - 260, sx + 14) + 'px';
            tip.style.top = Math.min(rect.height - 80, sy + 14) + 'px';
            if (hitLv.kind === 'via') {
              tip.innerHTML = `<div class="hover-tip-title">过孔 VIA · ${escHtml(hitLv.net)}</div>
                <div class="hover-tip-meta">孔径 Ø${hitLv.obj.hole} / 外径 Ø${hitLv.obj.d} mm · 点击隔离此网</div>`;
            } else {
              const ln = hitLv.obj;
              const segLen = Math.hypot(ln.x2 - ln.x1, ln.y2 - ln.y1).toFixed(2);
              const lCode = window.ChainEngine.layerCodeOf(app.board, ln.layer);
              tip.innerHTML = `<div class="hover-tip-title">${escHtml(lCode)} 走线 · ${escHtml(hitLv.net)}</div>
                <div class="hover-tip-meta">线宽 ${ln.w.toFixed(2)} mm · 本段长 ${segLen} mm · 点击单步追踪</div>`;
            }
            app.renderer.requestDraw();
          } else {
            if (app.renderer.hoverPadIdx != null || app.renderer.hoverCompId != null || app.renderer.hoverLineIdx != null || app.renderer.hoverViaIdx != null) {
              app.renderer.hoverPadIdx = null; app.renderer.hoverCompId = null; app.renderer.hoverLineIdx = null; app.renderer.hoverViaIdx = null;
              app.renderer.requestDraw();
            }
            tip.style.display = 'none';
          }
        }
      }
    });

    window.addEventListener('mouseup', ev => {
      if (app.caliperMode && app.renderer.caliper && app.renderer.caliper.active) {
        app.renderer.caliper.active = false;
        return;
      }
      if (!isDragging) return;
      isDragging = false;
      wrap.classList.remove('dragging');
      if (dragMoved || !app.board) return;

      const rect = cv.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      const hitP = app.renderer.hitTestPad(sx, sy);

      // Virtual Multimeter probe placement mode!
      if (app.dmmOpen) {
        if (hitP) {
          placeDmmProbe(hitP.idx);
        } else {
          const hitLv = app.renderer.hitTestLineOrVia(sx, sy);
          if (hitLv && hitLv.net) {
            const pad = window.MultimeterEngine.pickBestProbePad(app.board, hitLv.net);
            if (pad) placeDmmProbe(pad.idx);
          }
        }
        return;
      }

      // Normal X-Ray Audit inspection click
      if (hitP) {
        if (hitP.net) selectNet(hitP.net, hitP.idx, ev.shiftKey, false);
        else if (hitP.compId) selectComponent(hitP.compId, false);
        return;
      }
      const hitLv = app.renderer.hitTestLineOrVia(sx, sy);
      if (hitLv && hitLv.net) {
        selectNet(hitLv.net, null, ev.shiftKey, false);
        return;
      }
      const hitC = app.renderer.hitTestComponent(sx, sy);
      if (hitC) {
        selectComponent(hitC.id, false);
      }
    });

    // Touch Gestures for iPad / Phone LAN Viewing (1-finger pan, 2-finger pinch zoom, tap to inspect)
    let touchMode = null, tStartX = 0, tStartY = 0, tCamX = 0, tCamY = 0, tMoved = false;
    let pinchDist0 = 0, pinchZoom0 = 10, pinchWorldMid = [0, 0];

    cv.addEventListener('touchstart', ev => {
      if (!app.board) return;
      ev.preventDefault();
      app.renderer.animCam = null;
      const rect = cv.getBoundingClientRect();
      if (ev.touches.length === 1) {
        touchMode = 'pan'; tMoved = false;
        tStartX = ev.touches[0].clientX; tStartY = ev.touches[0].clientY;
        tCamX = app.renderer.camX; tCamY = app.renderer.camY;
      } else if (ev.touches.length >= 2) {
        touchMode = 'pinch'; tMoved = true;
        const a = ev.touches[0], b = ev.touches[1];
        pinchDist0 = Math.max(10, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY));
        pinchZoom0 = app.renderer.zoom;
        const mx = (a.clientX + b.clientX) * 0.5 - rect.left;
        const my = (a.clientY + b.clientY) * 0.5 - rect.top;
        pinchWorldMid = app.renderer.s2w(mx, my);
      }
    }, { passive: false });

    cv.addEventListener('touchmove', ev => {
      if (!app.board || !touchMode) return;
      ev.preventDefault();
      const rect = cv.getBoundingClientRect();
      if (touchMode === 'pan' && ev.touches.length === 1) {
        const dx = ev.touches[0].clientX - tStartX;
        const dy = ev.touches[0].clientY - tStartY;
        if (Math.hypot(dx, dy) > 7) tMoved = true;
        app.renderer.camX = tCamX - (dx / app.renderer.zoom) * (app.renderer.mirrorX ? -1 : 1);
        app.renderer.camY = tCamY + (dy / app.renderer.zoom);
        app.renderer.requestDraw();
      } else if (ev.touches.length >= 2) {
        touchMode = 'pinch'; tMoved = true;
        const a = ev.touches[0], b = ev.touches[1];
        const dist = Math.max(10, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY));
        app.renderer.zoom = Math.min(220, Math.max(2.5, pinchZoom0 * (dist / pinchDist0)));
        const mx = (a.clientX + b.clientX) * 0.5 - rect.left;
        const my = (a.clientY + b.clientY) * 0.5 - rect.top;
        const [wxNow, wyNow] = app.renderer.s2w(mx, my);
        app.renderer.camX += (pinchWorldMid[0] - wxNow);
        app.renderer.camY += (pinchWorldMid[1] - wyNow);
        app.renderer.requestDraw();
      }
    }, { passive: false });

    cv.addEventListener('touchend', ev => {
      if (!app.board) return;
      if (touchMode === 'pan' && !tMoved && ev.changedTouches.length === 1) {
        const rect = cv.getBoundingClientRect();
        const sx = ev.changedTouches[0].clientX - rect.left;
        const sy = ev.changedTouches[0].clientY - rect.top;
        const hitP = app.renderer.hitTestPad(sx, sy);
        if (app.dmmOpen) {
          if (hitP) placeDmmProbe(hitP.idx);
          else {
            const hitLv = app.renderer.hitTestLineOrVia(sx, sy);
            if (hitLv && hitLv.net) {
              const pad = window.MultimeterEngine.pickBestProbePad(app.board, hitLv.net);
              if (pad) placeDmmProbe(pad.idx);
            }
          }
        } else if (hitP && hitP.net) {
          selectNet(hitP.net, hitP.idx, false, false);
        } else {
          const hitLv = app.renderer.hitTestLineOrVia(sx, sy);
          if (hitLv && hitLv.net) selectNet(hitLv.net, null, false, false);
          else {
            const hitC = app.renderer.hitTestComponent(sx, sy);
            if (hitC) selectComponent(hitC.id, false);
          }
        }
      }
      if (ev.touches.length === 0) touchMode = null;
    });

    // Keyboard shortcuts (ignore when typing in input/textarea)
    window.addEventListener('keydown', ev => {
      const tag = (ev.target && ev.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;
      if (ev.key === 'ArrowRight') { ev.preventDefault(); setStepIndex(app.stepIdx + 1); }
      else if (ev.key === 'ArrowLeft') { ev.preventDefault(); setStepIndex(app.stepIdx - 1); }
      else if (ev.key === ' ') { ev.preventDefault(); togglePlay(); }
      else if (ev.key === '0') { app.renderer.fitBoard(true); }
      else if (ev.key === 'Escape') {
        if (app.splitCluster) closeSplitOverlay();
        else clearIsolation(true);
      } else if (ev.key.toLowerCase() === 'g') { $('btnPours').click(); }
      else if (ev.key.toLowerCase() === 'f') { $('btnMirror').click(); }
      else if (ev.key.toLowerCase() === 'm') { $('btnCaliper').click(); }
      else if (ev.key.toLowerCase() === 'd') { $('btnDmm').click(); }
      else if (ev.key.toLowerCase() === 'x' && app.dmmOpen) { swapDmmProbes(); }
      else if (ev.key.toLowerCase() === 'h') {
        const next = app.renderer.dimLevel < 0.05 ? 18 : (app.renderer.dimLevel < 0.2 ? 0 : 8);
        $('dimSlider').value = next; $('dimSlider').dispatchEvent(new Event('input'));
      } else if (['1', '2', '3'].includes(ev.key)) {
        const map = { '1': 'ok', '2': 'warn', '3': 'err' };
        const btn = $('inspAudit').querySelector(`button[data-st="${map[ev.key]}"]`);
        if (btn) btn.click();
      }
    });
  }

  function makeDraggable(panel, handle) {
    let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
    handle.addEventListener('mousedown', ev => {
      if (ev.target.tagName === 'BUTTON') return;
      dragging = true; sx = ev.clientX; sy = ev.clientY;
      const rect = panel.getBoundingClientRect();
      const parent = panel.parentElement.getBoundingClientRect();
      ox = rect.left - parent.left; oy = rect.top - parent.top;
      panel.style.right = 'auto';
      panel.style.left = ox + 'px'; panel.style.top = oy + 'px';
    });
    window.addEventListener('mousemove', ev => {
      if (!dragging) return;
      panel.style.left = Math.max(4, ox + ev.clientX - sx) + 'px';
      panel.style.top = Math.max(4, oy + ev.clientY - sy) + 'px';
    });
    window.addEventListener('mouseup', () => { dragging = false; });
  }

  // ===================== BOOTSTRAP =====================
  function init() {
    app.renderer = new window.PCBRenderer($('pcbCanvas'));
    window.addEventListener('resize', () => {
      app.renderer.resize();
      if (app.splitCluster) renderSplitGrid();
    });
    bindCanvasEvents();
    makeDraggable($('dmmPanel'), $('dmmDragHandle'));

    // Left tabs & search
    document.querySelectorAll('.tab-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        app.leftTab = btn.dataset.tab;
        renderLeftList();
      });
    });
    $('leftSearch').addEventListener('input', ev => {
      app.searchQuery = ev.target.value;
      renderLeftList();
    });

    // Top bar toggles
    $('dimSlider').addEventListener('input', ev => {
      const v = parseInt(ev.target.value, 10);
      $('dimVal').textContent = `${v}%`;
      app.renderer.dimLevel = v / 100;
      app.renderer.requestDraw();
    });
    $('btnPours').addEventListener('click', function () {
      app.renderer.showPours = !app.renderer.showPours;
      this.classList.toggle('active', app.renderer.showPours);
      app.renderer.requestDraw();
      if (app.lanMode && app.liveSyncEnabled && app.lcedaConnected && app.activeProjectId) {
        syncPoursToLceda(app.renderer.showPours);
      }
    });
    $('btnMasks').addEventListener('click', function () {
      app.renderer.showMasks = !app.renderer.showMasks;
      this.classList.toggle('active', app.renderer.showMasks);
      app.renderer.requestDraw();
    });
    $('btnLabels').addEventListener('click', function () {
      app.renderer.showLabels = !app.renderer.showLabels;
      this.classList.toggle('active', app.renderer.showLabels);
      app.renderer.requestDraw();
    });
    $('btnPolarity').addEventListener('click', function () {
      app.renderer.showPolarity = !app.renderer.showPolarity;
      this.classList.toggle('active', app.renderer.showPolarity);
      app.renderer.requestDraw();
    });
    $('btnRadar').addEventListener('click', function () {
      app.radarEnabled = !app.radarEnabled;
      this.classList.toggle('active', app.radarEnabled);
      app.renderer.neighborRadars = (app.radarEnabled && app.selectedNet)
        ? window.ChainEngine.computeNearestNeighbors(app.board, app.selectedNet, 3) : [];
      app.renderer.requestDraw();
    });
    $('btnCaliper').addEventListener('click', function () {
      app.caliperMode = !app.caliperMode;
      this.classList.toggle('active', app.caliperMode);
      if (!app.caliperMode) app.renderer.caliper = null;
      $('canvasWrap').classList.toggle('crosshair', app.caliperMode || app.dmmOpen);
      app.renderer.requestDraw();
      updateCanvasHud();
    });
    $('btnMirror').addEventListener('click', function () {
      app.renderer.mirrorX = !app.renderer.mirrorX;
      this.classList.toggle('active', app.renderer.mirrorX);
      app.renderer.requestDraw();
      updateCanvasHud();
    });
    $('btnDmm').addEventListener('click', () => toggleDmm());
    $('btnFit').addEventListener('click', () => app.renderer.fitBoard(true));
    $('btnClear').addEventListener('click', () => clearIsolation(true));
    $('btnTheme').addEventListener('click', function () {
      app.themeIdx = (app.themeIdx + 1) % THEMES.length;
      document.body.className = THEMES[app.themeIdx].cls;
      this.textContent = THEMES[app.themeIdx].label;
      app.renderer.requestDraw();
    });
    $('btnExportReport').addEventListener('click', exportMarkdownReport);

    // Step player controls
    $('btnStepPrev').addEventListener('click', () => { stopPlay(); setStepIndex(app.stepIdx - 1); });
    $('btnStepNext').addEventListener('click', () => { stopPlay(); setStepIndex(app.stepIdx + 1); });
    $('btnStepPlay').addEventListener('click', togglePlay);
    $('btnStepAll').addEventListener('click', () => { stopPlay(); if (app.stepData) setStepIndex(app.stepData.steps.length - 1); });
    $('btnToggleChainDock').addEventListener('click', function () {
      const dock = $('chainDock');
      dock.classList.toggle('collapsed');
      this.textContent = dock.classList.contains('collapsed') ? '展开' : '收起';
      setTimeout(() => app.renderer.resize(), 40);
    });

    // DMM controls
    $('dmmCloseBtn').addEventListener('click', () => toggleDmm(false));
    $('dmmOzBtn').addEventListener('click', function () {
      app.dmmOzScale = app.dmmOzScale === 1.0 ? 0.5 : 1.0;
      this.textContent = app.dmmOzScale === 1.0 ? '2oz' : '1oz';
      this.classList.toggle('active', app.dmmOzScale !== 1.0);
      runDmmMeasurement(false);
    });
    $('dmmMuteBtn').addEventListener('click', function () {
      app.buzzer.muted = !app.buzzer.muted;
      this.textContent = app.buzzer.muted ? '🔇' : '🔊';
    });
    $('dmmSwapBtn').addEventListener('click', swapDmmProbes);
    $('probeRedBox').addEventListener('click', () => { app.dmmArmed = 'red'; renderDmmPanel(); updateCanvasHud(); });
    $('probeBlkBox').addEventListener('click', () => { app.dmmArmed = 'blk'; renderDmmPanel(); updateCanvasHud(); });
    document.querySelectorAll('.dmm-mode-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.dmm-mode-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        app.dmmMode = btn.dataset.dmm;
        runDmmMeasurement(true);
      });
    });

    // Split overlay controls
    $('btnCloseSplit').addEventListener('click', closeSplitOverlay);
    $('splitAlignRot').addEventListener('change', renderSplitGrid);
    $('splitZoomSlider').addEventListener('input', renderSplitGrid);

    // File open & drag-and-drop (.epcb2 / .epro2)
    $('btnOpenFile').addEventListener('click', () => $('fileInput').click());
    $('fileInput').addEventListener('change', async ev => {
      const f = ev.target.files && ev.target.files[0];
      if (!f) return;
      try {
        const board = await window.PCBParser.parseDroppedFile(f);
        loadBoard(board);
      } catch (err) {
        alert('解析失败: ' + err.message);
      }
      ev.target.value = '';
    });

    let dragDepth = 0;
    window.addEventListener('dragenter', ev => { ev.preventDefault(); dragDepth++; $('dropOverlay').classList.add('show'); });
    window.addEventListener('dragover', ev => { ev.preventDefault(); });
    window.addEventListener('dragleave', () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $('dropOverlay').classList.remove('show'); });
    window.addEventListener('drop', async ev => {
      ev.preventDefault(); dragDepth = 0; $('dropOverlay').classList.remove('show');
      const f = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
      if (!f) return;
      try {
        const board = await window.PCBParser.parseDroppedFile(f);
        loadBoard(board);
      } catch (err) {
        alert('解析失败: ' + err.message);
      }
    });

    // Mobile / Tablet Drawer toggles
    const ws = $('workspace');
    $('btnDrawerLeft').addEventListener('click', () => {
      ws.classList.toggle('drawer-left'); ws.classList.remove('drawer-right');
    });
    $('btnDrawerRight').addEventListener('click', () => {
      ws.classList.toggle('drawer-right'); ws.classList.remove('drawer-left');
    });

    // LAN Modals & API controls
    $('btnLanLib').addEventListener('click', () => openLanLibrary(false));
    $('btnRescanLib').addEventListener('click', () => openLanLibrary(true));
    $('btnCloseLanLib').addEventListener('click', () => $('lanLibModal').classList.remove('open'));
    $('lanLibModal').addEventListener('click', ev => { if (ev.target === $('lanLibModal')) $('lanLibModal').classList.remove('open'); });

    $('btnLanSync').addEventListener('click', async () => {
      if (!app.lanMode) return;
      await loadBoardFromLan(app.activeProjectId, { preserveView: true });
      showSyncToast('🔄 已从磁盘强制同步最新 PCB 几何', 'ok');
    });
    $('btnAutoSync').addEventListener('click', function () {
      app.liveSyncEnabled = !app.liveSyncEnabled;
      this.classList.toggle('active', app.liveSyncEnabled);
      updateLiveSyncBadge();
      if (app.liveSyncEnabled) {
        startLiveSyncPoller();
        showSyncToast('🔗 已开启嘉立创双向实时联动（保存自动热刷新 + 跨软件互控）', 'ok');
      } else {
        stopLiveSyncPoller();
        showSyncToast('⏸ 已暂停自动双向联动', 'warn');
      }
    });
    $('btnPullLceda').addEventListener('click', pullSelectionFromLceda);
    $('btnPushLceda').addEventListener('click', () => {
      const c = app.selectedCompId ? app.compById.get(app.selectedCompId) : null;
      if (!c) {
        showSyncToast('⚠️ 请先在审板台点击选中一个器件，再推到嘉立创定位', 'warn');
        return;
      }
      pushFocusToLceda(c.ref, true);
    });
    $('btnLcedaMark').addEventListener('click', async function () {
      const next = !app.lcedaMarkersOn;
      const ok = await runLcedaQuickAction(next ? '画布标红所有错件' : '清除红圈标记');
      if (ok) {
        app.lcedaMarkersOn = next;
        this.classList.toggle('active', next);
        this.textContent = next ? '🧹 清红圈' : '🔴 标红错件';
      }
    });
    $('btnLcedaSplit').addEventListener('click', async function () {
      const next = !app.lcedaSplitOn;
      const c = app.selectedCompId ? app.compById.get(app.selectedCompId) : null;
      const cmd = next ? (c ? `分屏对照查 ${c.ref}` : '分屏对照原理图和PCB') : '合并分屏';
      const ok = await runLcedaQuickAction(cmd);
      if (ok) {
        app.lcedaSplitOn = next;
        this.classList.toggle('active', next);
        this.textContent = next ? '📐 合并分屏' : '⚡ 分屏对照';
      }
    });
    $('btnLcedaXray').addEventListener('click', async function () {
      const next = !app.lcedaXrayOn;
      const ok = await runLcedaQuickAction(next ? 'X光单层聚焦顶层' : '退出单层聚焦');
      if (ok) {
        app.lcedaXrayOn = next;
        this.classList.toggle('active', next);
        this.textContent = next ? '☀️ 退出X光' : '🔦 X光单层';
      }
    });
    $('btnLcedaSilk').addEventListener('click', () => runLcedaQuickAction('整理丝印'));
    $('btnLcedaPinLbl').addEventListener('click', () => runLcedaQuickAction('排针贴标'));
    $('btnLcedaStitch').addEventListener('click', () => runLcedaQuickAction('铺设地过孔阵'));
    $('btnLcedaArt').addEventListener('click', () => runLcedaQuickAction('背面二次元痛板'));
    $('btnLcedaGate').addEventListener('click', () => runLcedaQuickAction('跑一遍投板前总闸门检查'));
    $('btnLceda3D').addEventListener('click', () => runLcedaQuickAction('看看 3D 视图'));
    $('btnLanQr').addEventListener('click', openLanQrModal);
    $('btnCloseLanQr').addEventListener('click', () => $('lanQrModal').classList.remove('open'));
    $('lanQrModal').addEventListener('click', ev => { if (ev.target === $('lanQrModal')) $('lanQrModal').classList.remove('open'); });

    // Expose debug handle for automated verification
    window.__PCB_AUDIT_APP__ = {
      app,
      selectComponent,
      selectNet,
      selectReuseCluster,
      openSplitOverlay,
      closeSplitOverlay,
      toggleDmm,
      placeDmmProbe,
      swapDmmProbes,
      setStepIndex,
      isolateIcEcosystem,
      loadBoard,
      openLanLibrary,
      openLanQrModal,
    };

    // Auto-load embedded board data if bundled, else probe LAN Web App Server API
    if (window.__EMBEDDED_BOARD__) {
      loadBoard(window.__EMBEDDED_BOARD__);
      applyUrlHashPreset();
    } else if (window.location.protocol === 'http:' || window.location.protocol === 'https:') {
      bootstrapLanWebApp();
    } else {
      app.renderer.resize();
    }
  }

  async function bootstrapLanWebApp() {
    try {
      const infoRes = await fetch('/api/info');
      if (!infoRes.ok) { app.renderer.resize(); return; }
      app.lanInfo = await infoRes.json();
      app.lanMode = true;
      $('btnLanLib').style.display = '';
      $('btnLanSync').style.display = '';
      $('btnLanQr').style.display = '';
      if (app.lanInfo.hasLiveSync) {
        $('btnAutoSync').style.display = '';
        if (app.lanInfo.lcedaAvailable) {
          $('btnPullLceda').style.display = '';
          $('btnPushLceda').style.display = '';
          $('btnLcedaMark').style.display = '';
          $('btnLcedaSplit').style.display = '';
          $('btnLcedaXray').style.display = '';
          $('btnLcedaSilk').style.display = '';
          $('btnLcedaPinLbl').style.display = '';
          $('btnLcedaStitch').style.display = '';
          $('btnLcedaArt').style.display = '';
          $('btnLcedaGate').style.display = '';
          $('btnLceda3D').style.display = '';
        }
      }

      const pRes = await fetch('/api/projects');
      if (pRes.ok) {
        const pd = await pRes.json();
        app.lanProjects = pd.projects || [];
      }
      const qId = new URLSearchParams(window.location.search).get('id');
      const targetId = qId || (app.lanProjects[0] && app.lanProjects[0].id) || '';
      if (targetId) {
        await loadBoardFromLan(targetId);
        applyUrlHashPreset();
        if (app.liveSyncEnabled) startLiveSyncPoller();
      } else {
        app.renderer.resize();
      }
    } catch (_) {
      app.renderer.resize();
    }
  }

  function showSyncToast(msg, level = 'ok', ms = 3200) {
    const el = $('syncToast');
    if (!el) return;
    el.textContent = msg;
    el.className = 'sync-toast ' + level;
    el.style.display = 'block';
    clearTimeout(app._toastTimer);
    app._toastTimer = setTimeout(() => { el.style.display = 'none'; }, ms);
  }

  function updateLiveSyncBadge() {
    const btn = $('btnAutoSync');
    if (!btn) return;
    if (!app.liveSyncEnabled) {
      btn.textContent = '🔗 联动已停';
      btn.classList.remove('active');
    } else if (app.lcedaConnected) {
      btn.textContent = '🔗 已连嘉立创';
      btn.classList.add('active');
    } else {
      btn.textContent = '🔗 磁盘监听中';
      btn.classList.add('active');
    }
  }

  function stopLiveSyncPoller() {
    if (app._syncPollTimer) { clearInterval(app._syncPollTimer); app._syncPollTimer = null; }
  }

  function startLiveSyncPoller() {
    stopLiveSyncPoller();
    if (!app.lanMode || !app.liveSyncEnabled) return;
    const tick = async () => {
      if (!app.liveSyncEnabled || !app.activeProjectId || app._syncBusy || document.hidden) return;
      try {
        const r = await fetch(`/api/sync/status?id=${encodeURIComponent(app.activeProjectId)}`);
        if (!r.ok) return;
        const st = await r.json();
        const prevConn = app.lcedaConnected;
        app.lcedaConnected = Boolean(st.lcedaConnected);
        if (prevConn !== app.lcedaConnected) updateLiveSyncBadge();
        if (st.etag && app.lastBoardEtag && st.etag !== app.lastBoardEtag) {
          app._syncBusy = true;
          try {
            await loadBoardFromLan(app.activeProjectId, { preserveView: true });
            showSyncToast(`🔄 检测到嘉立创已修改并保存 (${st.mtimeIso})，审板台已自动同步！`, 'ok', 4200);
          } finally {
            app._syncBusy = false;
          }
        } else if (st.etag && !app.lastBoardEtag) {
          app.lastBoardEtag = st.etag;
        }
      } catch (_) {}
    };
    tick();
    app._syncPollTimer = setInterval(tick, 1600);
  }

  async function pushFocusToLceda(ref, bringToFront = true) {
    if (!app.activeProjectId || !ref) return;
    try {
      const r = await fetch('/api/sync/focus-lceda', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: app.activeProjectId,
          ref,
          hidePours: !app.renderer.showPours,
          bringToFront,
        }),
      });
      const data = await r.json();
      if (data.ok) {
        app.lcedaConnected = true;
        updateLiveSyncBadge();
        const pourNote = data.pourState && data.pourState.poursHidden ? ' · 已隐藏铺铜' : '';
        if (bringToFront) showSyncToast(`🎯 嘉立创已定位并放大 ${(data.matchedRefs || [ref]).join(', ')}${pourNote}`, 'ok');
      } else if (bringToFront) {
        showSyncToast(`⚠️ 嘉立创定位失败: ${data.error || '请检查工程是否含 .eprj3'}`, 'warn');
      }
    } catch (e) {
      if (bringToFront) showSyncToast(`❌ 联动通信失败: ${e.message}`, 'err');
    }
  }

  async function pullSelectionFromLceda() {
    if (!app.activeProjectId) return;
    try {
      const r = await fetch('/api/sync/pull-selection', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: app.activeProjectId }),
      });
      const data = await r.json();
      app.lcedaConnected = Boolean(data.connected);
      updateLiveSyncBadge();
      if (!data.connected) {
        showSyncToast('⚠️ 嘉立创 EDA 尚未打开此工程窗口', 'warn');
        return;
      }
      const refs = data.selectedRefs || [];
      const nets = data.selectedNets || [];
      if (refs.length) {
        const hit = app.board.components.find(c => c.ref.toUpperCase() === refs[0].toUpperCase());
        if (hit) {
          selectComponent(hit.id, true, { silentLceda: true });
          showSyncToast(`📥 已同步嘉立创当前选中器件：${hit.ref} (${hit.value})`, 'ok');
          return;
        }
      }
      if (nets.length && app.board.nets[nets[0]]) {
        selectNet(nets[0], null, false, true);
        showSyncToast(`📥 已同步嘉立创当前选中网络：${nets[0]}`, 'ok');
        return;
      }
      showSyncToast('ℹ️ 嘉立创画布当前未选中器件或走线，请先在嘉立创点选目标再拉取', 'warn');
    } catch (e) {
      showSyncToast(`❌ 拉取选中失败: ${e.message}`, 'err');
    }
  }

  async function syncPoursToLceda(visible) {
    if (!app.activeProjectId) return;
    try {
      const r = await fetch('/api/sync/pours', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: app.activeProjectId, visible }),
      });
      const data = await r.json();
      if (data.ok) {
        showSyncToast(visible ? '🧱 嘉立创已同步恢复铺铜显示' : '👁 嘉立创已同步隐藏铺铜（保留边框不改盘）', 'ok');
      }
    } catch (_) {}
  }

  async function runLcedaQuickAction(command) {
    if (!app.activeProjectId) return false;
    showSyncToast(`⚡ 正在驱动嘉立创执行：${command} ...`, 'ok', 2800);
    try {
      const r = await fetch('/api/sync/lceda-action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: app.activeProjectId, command }),
      });
      const data = await r.json();
      if (data.ok) {
        app.lcedaConnected = true;
        updateLiveSyncBadge();
        const gateStep = (data.steps || []).find(s => s.action === 'PRE_TAPEOUT_GATE');
        if (gateStep && gateStep.result) {
          const v = gateStep.result.verdict;
          const msg = v === 'GO'
            ? `🟢 投板总闸门放行 GO (${gateStep.result.elapsedSec}s) · 离线与官方 DRC 全绿！`
            : (v === 'NO-GO_REBUILD_FROM_ZERO'
              ? `🛑 触发重头来熔断 NO-GO_REBUILD_FROM_ZERO · 布局/布线未达卓越门槛，严禁局部打补丁！`
              : (v === 'GO_WITH_LAYOUT_ADVISORIES'
                ? `🟡 投板电气放行 (${gateStep.result.elapsedSec}s) · 原生 DRC 与离线电气 0 错（含少量布局间距建议）`
                : `🔴 投板总闸门拦截 NO-GO · 发现 ${gateStep.result.errorPointsCount} 处错点（已在嘉立创画布标红）`));
          showSyncToast(msg, v === 'GO' ? 'ok' : (v === 'GO_WITH_LAYOUT_ADVISORIES' ? 'warn' : 'err'), 5500);
          return true;
        }
        showSyncToast(`✅ 嘉立创已完成：${command}`, 'ok');
        return true;
      } else {
        showSyncToast(`⚠️ 执行未完全通过: ${data.reason || data.error || '请检查嘉立创窗口或错点红圈'}`, 'warn', 4500);
        return false;
      }
    } catch (e) {
      showSyncToast(`❌ 指令调用失败: ${e.message}`, 'err');
      return false;
    }
  }

  async function applyLiveMoveToLceda(ref, dxMm, dyMm, drot) {
    if (!app.activeProjectId || !ref) return;
    app._syncBusy = true;
    showSyncToast(`🔧 正在向嘉立创精确回写 ${ref} (Δx=${dxMm}, Δy=${dyMm}, Δθ=${drot}°) ...`, 'ok', 2500);
    try {
      const r = await fetch('/api/sync/apply-move', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          id: app.activeProjectId,
          ref,
          dx_mm: dxMm,
          dy_mm: dyMm,
          drot,
          save: true,
        }),
      });
      const data = await r.json();
      if (data.ok) {
        await loadBoardFromLan(app.activeProjectId, { preserveView: true });
        showSyncToast(
          `✅ 双向回写完成！${ref} → (${data.after.x_mm}, ${data.after.y_mm}) mm ${data.after.rotation}°（嘉立创与审板台已同步）`,
          'ok',
          4200,
        );
      } else {
        showSyncToast(`⚠️ 嘉立创回写失败: ${data.error || '未知错误'}`, 'err');
      }
    } catch (e) {
      showSyncToast(`❌ 回写请求失败: ${e.message}`, 'err');
    } finally {
      app._syncBusy = false;
    }
  }

  async function loadBoardFromLan(projectId, opts = {}) {
    const preserveView = Boolean(opts && opts.preserveView);
    if (!preserveView) $('boardMeta').textContent = '正在从局域网服务器加载 PCB 数据...';
    const url = projectId ? `/api/board?id=${encodeURIComponent(projectId)}` : '/api/board';
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: res.statusText }));
      if (!preserveView) alert('加载工程失败: ' + (err.error || res.statusText));
      return;
    }
    const etag = res.headers.get('ETag');
    const board = await res.json();
    app.activeProjectId = board.meta.projectId || projectId;
    if (etag) app.lastBoardEtag = etag;
    loadBoard(board, { preserveView });
    updateLiveSyncBadge();
  }

  async function openLanLibrary(forceRescan = false) {
    $('lanLibModal').classList.add('open');
    const body = $('lanLibBody');
    body.innerHTML = '<div style="color:var(--text-muted);padding:12px;">正在扫描本地嘉立创工程...</div>';
    try {
      if (forceRescan || !app.lanProjects.length) {
        const r = await fetch('/api/projects');
        const d = await r.json();
        app.lanProjects = d.projects || [];
      }
      if (!app.lanProjects.length) {
        body.innerHTML = '<div style="color:var(--text-muted)">未扫描到 .epcb2 或 .epro2 文件，可直接将文件拖入窗口。</div>';
        return;
      }
      body.innerHTML = app.lanProjects.map(p => `
        <div class="list-item ${p.id === app.activeProjectId ? 'selected' : ''}" data-pid="${escHtml(p.id)}">
          <div class="list-item-head">
            <span class="list-item-title">${escHtml(p.name)}</span>
            <span class="tag tag-r">${escHtml(p.ext)} · ${p.sizeKB} KB</span>
          </div>
          <div class="list-item-sub">
            <span>${escHtml(p.folder)} / ${escHtml(p.fileName)}</span>
            <span>更新: ${escHtml(p.mtimeIso)}</span>
          </div>
        </div>`).join('');
      body.querySelectorAll('[data-pid]').forEach(el => {
        el.addEventListener('click', async () => {
          $('lanLibModal').classList.remove('open');
          await loadBoardFromLan(el.dataset.pid);
        });
      });
    } catch (e) {
      body.innerHTML = `<div style="color:var(--err)">读取工程库失败: ${escHtml(e.message)}</div>`;
    }
  }

  function openLanQrModal() {
    $('lanQrModal').classList.add('open');
    const info = app.lanInfo;
    if (!info) return;
    const primaryUrl = (info.lanUrls && info.lanUrls[0]) || info.localUrl;
    const urlRows = (info.lanUrls || []).map(u => `
      <div class="lan-url-item">
        <span style="overflow:hidden;text-overflow:ellipsis;">${escHtml(u)}</span>
        <button class="btn btn-xs" data-copy="${escHtml(u)}">复制</button>
      </div>`).join('');
    $('lanQrBody').innerHTML = `
      <div class="lan-qr-wrap">
        <div class="lan-qr-box"><img src="/api/qr?text=${encodeURIComponent(primaryUrl)}" alt="LAN QR" width="190" height="190" /></div>
        <div style="flex:1;min-width:210px;">
          <div style="font-weight:700;margin-bottom:6px;">同 Wi-Fi 下扫码或输入网址即可审板</div>
          ${urlRows}
          <div style="font-size:11.5px;color:var(--text-muted);margin-top:8px;line-height:1.6;">
            • 支持 <b>iPad / 手机双指捏合缩放、单指拖动</b> 与焊盘点测<br>
            • 审板勾选状态与备注在电脑与平板间 <b>自动实时同步</b><br>
            • 若手机无法访问，请在电脑管理员 PowerShell 放行 <code>${info.port}</code> 端口：<br>
              <code style="font-size:10.5px;user-select:all;">New-NetFirewallRule -DisplayName "PCB-XRay" -Direction Inbound -Protocol TCP -LocalPort ${info.port} -Action Allow</code>
          </div>
        </div>
      </div>`;
    $('lanQrBody').querySelectorAll('[data-copy]').forEach(btn => {
      btn.addEventListener('click', () => {
        navigator.clipboard?.writeText(btn.dataset.copy).then(() => { btn.textContent = '已复制 ✓'; });
      });
    });
  }

  function applyUrlHashPreset() {
    const h = (window.location.hash || '').replace(/^#/, '');
    if (!h) return;
    // Preserve literal '+' inside net names like +3V3 / +12V_DRV!
    const params = new Map();
    for (const part of h.split('&')) {
      const eq = part.indexOf('=');
      if (eq < 0) continue;
      params.set(decodeURIComponent(part.slice(0, eq)), decodeURIComponent(part.slice(eq + 1)));
    }
    const theme = params.get('theme');
    if (theme === 'paper') {
      app.themeIdx = 1; document.body.className = THEMES[1].cls; $('btnTheme').textContent = THEMES[1].label;
    }
    const net = params.get('net');
    if (net && app.board.nets[net]) {
      if (params.get('radar') === '1') { app.radarEnabled = true; $('btnRadar').classList.add('active'); }
      selectNet(net, null, false, true);
      const step = params.get('step');
      if (step != null && app.stepData) setStepIndex(parseInt(step, 10));
    }
    const comp = params.get('comp');
    if (comp) {
      const c = app.board.components.find(x => x.ref === comp);
      if (c) {
        selectComponent(c.id, true);
        if (params.get('eco') === '1') isolateIcEcosystem(c.id);
      }
    }
    const reuse = params.get('reuse');
    if (reuse) {
      app.leftTab = 'reuse';
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === 'reuse'));
      renderLeftList();
      const cl = app.reuseClusters.find(x => x.key === reuse) || app.reuseClusters[0];
      if (cl) {
        selectReuseCluster(cl);
        if (params.get('split') === '1') openSplitOverlay(cl);
      }
    }
    const dmm = params.get('dmm');
    if (dmm) {
      toggleDmm(true);
      const idx = parseInt(params.get('cold') || '0', 10);
      if (app.coldGuide[idx]) {
        const g = app.coldGuide[idx];
        app.dmmMode = g.mode;
        document.querySelectorAll('.dmm-mode-btn').forEach(b => b.classList.toggle('active', b.dataset.dmm === g.mode));
        app.dmmRedPad = g.redPadIdx;
        app.dmmBlkPad = g.blkPadIdx;
        runDmmMeasurement(false);
        const p1 = app.board.pads[g.redPadIdx], p2 = app.board.pads[g.blkPadIdx];
        app.renderer.flyToBbox([Math.min(p1.x, p2.x) - 6, Math.min(p1.y, p2.y) - 6, Math.max(p1.x, p2.x) + 6, Math.max(p1.y, p2.y) + 6], 0.65, false);
      }
    }
    if (params.get('iso') && app.isoReport) {
      app.leftTab = 'reuse'; app.reuseSubTab = 'iso';
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === 'reuse'));
      const g = app.isoReport.groups.find(x => x.key === params.get('iso')) || app.isoReport.groups[0];
      if (g) selectIsoGroup(g);
    }
    if (params.get('test') && app.goldenVectors.length) {
      app.leftTab = 'test';
      const v = app.goldenVectors.find(x => x.id === params.get('test')) || app.goldenVectors[0];
      app.testStage = v.stage;
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === 'test'));
      selectTestVector(v);
      const mockVal = params.get('mock');
      if (mockVal) applyBenchMeasurement(v, mockVal, '模拟探针');
    }
    if (params.get('qr') === '1' && app.lanMode) openLanQrModal();
    if (params.get('lib') === '1' && app.lanMode) openLanLibrary(false);
    app.renderer.requestDraw();
  }

  document.addEventListener('DOMContentLoaded', init);
})();
