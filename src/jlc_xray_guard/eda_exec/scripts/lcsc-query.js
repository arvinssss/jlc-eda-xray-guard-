// lcsc-query.js —— 立创商城 C 编号 / 关键字在线器件库查询（符号、封装、引脚、3D 模型与属性）
// 用法: python -m lceda lcsc C97054 C124376

const A = (typeof globalThis !== 'undefined' && globalThis.__LCEDA_BRIDGE_ARGS__) ||
    (typeof __CLI__ !== 'undefined' && __CLI__ && __CLI__.args) || {};
const S = (v) => String((v && v.message) || v);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const ids = Array.isArray(A.ids) ? A.ids.map((x) => String(x).trim().toUpperCase()).filter(Boolean) : [];
const query = A.query ? String(A.query).trim() : '';
const limit = Math.max(1, Math.min(50, Number(A.limit) || 10));

const fatal = [];
const warn = [];
const unknown = [];
const items = [];
const missing = [];

function isNotInitErr(e) {
    const msg = S(e);
    return msg.includes('尚未初始化') || msg.toLowerCase().includes('not initialized') || msg.toLowerCase().includes('initializing');
}

function normDevice(dev, fallbackId) {
    if (!dev || typeof dev !== 'object') return null;
    const attrs = (dev.attributes && typeof dev.attributes === 'object') ? dev.attributes : {};
    const lcsc = String(
        dev.supplierId || dev.lcscId || dev.productCode ||
        attrs['Supplier Part'] || attrs['LCSC Part Name'] || fallbackId || ''
    ).trim();
    const mpn = String(
        dev.manufacturerId || dev.mpn || dev.name || dev.title ||
        attrs['Manufacturer Part'] || ''
    ).trim();
    const manufacturer = String(
        dev.manufacturer || attrs['Manufacturer'] || ''
    ).trim();
    const footprintName = String(
        dev.footprintName || (dev.footprint && (dev.footprint.name || dev.footprint.title || dev.footprint.displayTitle)) ||
        attrs['Supplier Footprint'] || attrs['Footprint'] || ''
    ).trim();
    const symbolName = String(
        dev.symbolName || (dev.symbol && (dev.symbol.name || dev.symbol.title || dev.symbol.displayTitle)) || ''
    ).trim();
    return {
        lcscId: lcsc,
        mpn,
        manufacturer,
        title: String(dev.title || dev.displayName || dev.name || mpn || lcsc),
        description: String(dev.description || attrs['Description'] || '').slice(0, 200),
        footprintName,
        symbolName,
        deviceUuid: String(dev.uuid || dev.deviceUuid || ''),
        libraryUuid: String(dev.libraryUuid || ''),
        symbolUuid: String(dev.symbolUuid || (dev.symbol && dev.symbol.uuid) || ''),
        footprintUuid: String(dev.footprintUuid || (dev.footprint && dev.footprint.uuid) || ''),
        has3d: Boolean(dev.model3dUuid || dev.model3D || dev.threeDModel || attrs['3D Model']),
    };
}

if (!ids.length && !query) {
    return { verdict: 'FAIL', fatal: ['请提供至少一个立创 C 编号（如 C97054）或 --search 关键字'], warn, unknown, data: { items: [] } };
}

// 0) 无头冷启动时「库列表尚未初始化完成」（实测需 ~2~4s），先轮询等待综合库就绪
const probeKey = ids[0] || query || 'C1525';
let libReady = false;
for (let w = 0; w < 16; w++) {
    try {
        await eda.lib_Device.search(probeKey);
        libReady = true;
        break;
    } catch (e) {
        if (isNotInitErr(e)) {
            await sleep(500);
            continue;
        }
        // 其他异常不死等
        break;
    }
}
if (!libReady) {
    unknown.push('综合库在 8 秒内未完成初始化');
}

// 1) 按 C 编号精确查询（优先批量 getByLcscIds，缺失再逐个 search 兜底）
if (ids.length && libReady) {
    const foundByCode = {};
    try {
        if (eda.lib_Device && typeof eda.lib_Device.getByLcscIds === 'function') {
            const batch = await eda.lib_Device.getByLcscIds(ids);
            if (Array.isArray(batch)) {
                for (const d of batch) {
                    const n = normDevice(d, '');
                    if (n && n.lcscId) foundByCode[n.lcscId.toUpperCase()] = n;
                }
            } else if (batch && typeof batch === 'object') {
                for (const [k, d] of Object.entries(batch)) {
                    const n = normDevice(d, k);
                    if (n) foundByCode[String(k).toUpperCase()] = n;
                }
            }
        }
    } catch (e) {
        if (!isNotInitErr(e)) warn.push('getByLcscIds 批量调用异常，退化为逐个 search: ' + S(e));
    }

    for (const code of ids) {
        if (foundByCode[code] && foundByCode[code].footprintName) {
            items.push(foundByCode[code]);
            continue;
        }
        let hit = foundByCode[code] || null;
        for (let t = 0; t < 3; t++) {
            try {
                const res = (await eda.lib_Device.search(code)) || [];
                const exact = res.find((r) => String(r && (r.supplierId || r.lcscId || '')).toUpperCase() === code);
                const cand = normDevice(exact || res[0], code);
                if (cand && (!cand.lcscId || cand.lcscId.toUpperCase() === code)) {
                    hit = cand;
                    break;
                }
            } catch (e) {
                if (isNotInitErr(e)) {
                    await sleep(500);
                    continue;
                }
                if (t === 2) unknown.push('search(' + code + ') 失败: ' + S(e));
            }
            await sleep(300);
        }
        if (hit) {
            items.push(hit);
        } else {
            missing.push(code);
        }
    }
}

// 2) 按关键字模糊搜索
if (query && libReady) {
    try {
        const res = (await eda.lib_Device.search(query)) || [];
        for (const r of res.slice(0, limit)) {
            const n = normDevice(r, '');
            if (n) items.push(n);
        }
        if (!res.length) warn.push('关键字未搜到结果: ' + query);
    } catch (e) {
        unknown.push('search(' + query + ') 失败: ' + S(e));
    }
}

if (missing.length) {
    warn.push('未查到立创编号: ' + missing.join(', '));
}

let verdict = 'OK';
if (fatal.length || (ids.length > 0 && items.length === 0 && !unknown.length)) {
    if (!fatal.length) fatal.push('所有请求的立创编号均未查到: ' + missing.join(', '));
    verdict = 'FAIL';
} else if (unknown.length) {
    verdict = 'UNKNOWN';
} else if (warn.length) {
    verdict = 'PARTIAL';
}

return {
    verdict,
    fatal,
    warn,
    unknown,
    data: {
        requestedIds: ids,
        query: query || null,
        count: items.length,
        missing,
        items,
    },
};
