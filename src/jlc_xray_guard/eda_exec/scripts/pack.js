// pack.js —— 出生产包：Gerber / BOM / CPL（v4）
// 用法: python -m lceda pack --out out/pack --prefix ECG
//
// 与旧版 30-export-pack.js 的差别：
//   1. 统一用 tabId 等就绪（uuid 兜底），不再"假设 PCB 已经开着"
//   2. BOM/CPL 在 JS 侧就地解码（UTF-16LE）并数行数，Python 侧能立刻发现"文件在但是空的"
//   3. 返回里带 magic + rows，落盘后再由 Python 复核字节数与 sha256
//
// 为什么用 base64 回传而不是直接写盘：
//   eda.sys_FileSystem.* 需要「外部交互权限」，CLI 独立脚本默认没有。

const A = (typeof globalThis !== 'undefined' && globalThis.__LCEDA_BRIDGE_ARGS__) ||
    (typeof __CLI__ !== 'undefined' && __CLI__ && __CLI__.args) || {};
const PREFIX = A.prefix || 'fab';
const MAX_MB = typeof A.maxMB === 'number' ? A.maxMB : 20;
const S = (v) => String((v && v.message) || v);

const fatal = [];
const warn = [];
const unknown = [];
const files = [];

function b64(bytes) {
    let bin = '';
    const CH = 0x8000;
    for (let i = 0; i < bytes.length; i += CH) {
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CH));
    }
    return btoa(bin);
}

async function openReady(uuid, timeoutMs) {
    if (!uuid) return null;
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    if (tab !== undefined && tab !== null) {
        if (await eda.dmt_EditorControl.waitForDocumentReady(tab, timeoutMs || 90000)) return tab;
    }
    if (await eda.dmt_EditorControl.waitForDocumentReady(uuid, timeoutMs || 90000)) return uuid;
    return null;
}

function countRows(bytes, kind) {
    try {
        let text;
        if (bytes[0] === 0xff && bytes[1] === 0xfe) {
            text = new TextDecoder('utf-16le').decode(bytes);
        } else if (bytes[0] === 0xef && bytes[1] === 0xbb) {
            text = new TextDecoder('utf-8').decode(bytes.subarray(3));
        } else {
            text = new TextDecoder('utf-8').decode(bytes);
        }
        const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0);
        return { rows: Math.max(0, lines.length - 1), header: (lines[0] || '').slice(0, 120), kind };
    } catch (e) {
        warn.push(kind + ' 解码失败: ' + S(e));
        return { rows: null, header: null, kind };
    }
}

async function grab(kind, file) {
    if (!file) {
        warn.push(kind + ': 接口返回 undefined（该工程可能没有对应数据）');
        return;
    }
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (bytes.length === 0) {
        warn.push(kind + ': 文件为空');
        return;
    }
    if (bytes.length > MAX_MB * 1024 * 1024) {
        warn.push(kind + ': ' + (bytes.length / 1048576).toFixed(1) + 'MB 超过 maxMB=' + MAX_MB + '，已跳过');
        return;
    }
    const entry = {
        kind, name: file.name || kind, size: bytes.length,
        magic: Array.from(bytes.slice(0, 4)), b64: b64(bytes),
    };
    if (kind === 'bom' || kind === 'cpl') Object.assign(entry, countRows(bytes, kind));
    files.push(entry);
}

// ---------- 定位 PCB ----------
const boards = (await eda.dmt_Board.getAllBoardsInfo()) || [];
if (!boards.length) return { verdict: 'FAIL', fatal: ['F0 工程里没有 Board'], warn, unknown, files };
const board = A.board ? (boards.find((b) => (b.name || b.title) === A.board) || boards[0]) : boards[0];
if (!board.pcb) return { verdict: 'FAIL', fatal: ['F0 Board 没有绑定 PCB'], warn, unknown, files };

const tab = await openReady(board.pcb.uuid, A.readyTimeoutMs || 90000);
if (!tab) return { verdict: 'FAIL', fatal: ['F0 PCB 打开/就绪失败'], warn, unknown, files };

const comps = (await eda.pcb_PrimitiveComponent.getAll()) || [];
if (comps.length === 0) warn.push('板上 0 个器件：BOM/坐标必然为空，别当成成功');

// ---------- 三个生产文件 ----------
try { await grab('gerber', await eda.pcb_ManufactureData.getGerberFile(PREFIX + '_Gerber')); }
catch (e) { warn.push('gerber 导出失败: ' + S(e)); }

try { await grab('bom', await eda.pcb_ManufactureData.getBomFile(PREFIX + '_BOM', 'csv')); }
catch (e) { warn.push('bom 导出失败: ' + S(e)); }

try { await grab('cpl', await eda.pcb_ManufactureData.getPickAndPlaceFile(PREFIX + '_CPL', 'csv')); }
catch (e) { warn.push('cpl 导出失败: ' + S(e)); }

// ---------- 行数对账：BOM 行数应该≈器件数 ----------
const bom = files.find((f) => f.kind === 'bom');
const cpl = files.find((f) => f.kind === 'cpl');
if (bom && typeof bom.rows === 'number' && comps.length > 0) {
    if (bom.rows === 0) fatal.push('BOM 有文件头但 0 行数据');
    else if (bom.rows < comps.length * 0.5) {
        warn.push('BOM 只有 ' + bom.rows + ' 行，器件却有 ' + comps.length + ' 个 —— 可能按物料合并了，也可能是导出不全');
    }
}
if (cpl && typeof cpl.rows === 'number' && comps.length > 0) {
    if (cpl.rows === 0) fatal.push('CPL 有文件头但 0 行数据');
    else if (cpl.rows < comps.length * 0.5) {
        warn.push('CPL 只有 ' + cpl.rows + ' 行，器件却有 ' + comps.length + ' 个 —— 贴片机拿不到全部坐标');
    }
}

let verdict;
if (fatal.length) verdict = 'FAIL';
else if (files.length === 0) verdict = 'FAIL';
else if (files.length < 3) verdict = 'PARTIAL';
else if (unknown.length) verdict = 'UNKNOWN';
else verdict = 'PASS';

return {
    verdict, fatal, warn, unknown, files,
    data: { board: board.name || board.title, componentCount: comps.length,
            openedBy: tab === board.pcb.uuid ? 'uuid' : 'tabId' },
};
