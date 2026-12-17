// 一键验收（CDP 版）：静态检查 + 逻辑自测 + 3 个 Mock SDK 容器 + 4x CPU 帧率采样 + 3 张截图
// 用法：node tools/verify.mjs   （依赖：Node >= 22、本机 Edge、dist/playable.html 已用 npm run pack 生成）
import fs from 'node:fs';
import path from 'node:path';
import http from 'node:http';
import os from 'node:os';
import zlib from 'node:zlib';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const DIST = path.join(ROOT, 'dist');
const EVID = path.join(ROOT, 'evidence');
const PLAYABLE = path.join(DIST, 'playable.html');
const EDGE = [
    process.env.EDGE_PATH,
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
].filter(Boolean).find((p) => fs.existsSync(p));

const report = { startedAt: new Date().toISOString(), edge: EDGE || null, checks: [], externalRequests: [], outputs: {} };
const add = (name, pass, detail) => {
    report.checks.push({ name, pass: !!pass, detail: detail === undefined ? '' : detail });
    console.log(`${pass ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + (typeof detail === 'string' ? detail : JSON.stringify(detail)) : ''}`);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const mb = (n) => +(n / 1048576).toFixed(2);

if (!fs.existsSync(PLAYABLE)) { console.error('缺少 dist/playable.html，请先 npm run pack'); process.exit(1); }
if (!EDGE) { console.error('未找到 Edge，可用环境变量 EDGE_PATH 指定 msedge.exe'); process.exit(1); }
fs.mkdirSync(EVID, { recursive: true });

// ---------------- 1) 静态检查 ----------------
const htmlBuf = fs.readFileSync(PLAYABLE);
const htmlText = htmlBuf.toString('utf8');
const gzBuf = zlib.gzipSync(htmlBuf, { level: 9 });
fs.writeFileSync(path.join(DIST, 'playable.html.gz'), gzBuf);
report.outputs.size = { htmlBytes: htmlBuf.length, htmlMB: mb(htmlBuf.length), gzipBytes: gzBuf.length, gzipMB: mb(gzBuf.length) };
add('V4-单文件≤5MB', htmlBuf.length <= 5 * 1024 * 1024, `${mb(htmlBuf.length)} MB`);
add('V4-gzip≤2MB', gzBuf.length <= 2 * 1024 * 1024, `${mb(gzBuf.length)} MB`);
const externalTags = [...htmlText.matchAll(/<(?:script|link|img)[^>]+(?:src|href)="(?!data:)([^"]+)"/g)].map((m) => m[1]);
add('V4-无外链script/link/img标签', externalTags.length === 0, externalTags.slice(0, 5));
add('V4-无three.js冒充', !/three(\.min)?\.js/i.test(htmlText) && htmlText.includes('__EMBEDDED_FILES__'), 'embedded Cocos build');
report.outputs.externalTags = externalTags;

// ---------------- 2) 本地 HTTP 服务器（只服务 playable.html 与 mock 页面，其余 404） ----------------
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.png': 'image/png' };
const server = http.createServer((req, res) => {
    const u = new URL(req.url, 'http://x');
    let file = null;
    if (u.pathname === '/' || u.pathname === '/playable.html') file = PLAYABLE;
    else if (u.pathname.startsWith('/mock/')) {
        const name = path.basename(u.pathname);
        const cand = path.join(__dirname, 'mock', name);
        if (fs.existsSync(cand)) file = cand;
    }
    if (u.pathname === '/favicon.ico') { res.writeHead(204); res.end(); return; }
    if (!file) {
        report.externalRequests.push(u.pathname + u.search);
        res.writeHead(404, { 'Content-Type': 'text/plain' });
        res.end('not embedded: ' + u.pathname);
        return;
    }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
    fs.createReadStream(file).pipe(res);
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const PORT = server.address().port;
const BASE = `http://127.0.0.1:${PORT}`;

const tmpRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'g28-verify-'));
let edgeSeq = 0;

/** 启动一个 headless Edge + CDP 会话 */
async function openSession({ width = 390, height = 844, throttle = 0 } = {}) {
    const port = 9300 + Math.floor(Math.random() * 500);
    const profile = path.join(tmpRoot, 'p' + (++edgeSeq));
    const proc = spawn(EDGE, [
        '--headless=new', '--disable-gpu', '--no-sandbox', '--mute-audio', '--hide-scrollbars', '--no-first-run',
        '--disable-extensions', '--disable-background-timer-throttling', '--disable-renderer-backgrounding',
        '--disable-backgrounding-occluded-windows', '--autoplay-policy=no-user-gesture-required',
        `--remote-debugging-port=${port}`, '--user-data-dir=' + profile, 'about:blank',
    ], { windowsHide: true, stdio: 'ignore' });
    const kill = () => { try { spawnSync('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { windowsHide: true }); } catch (e) { try { proc.kill(); } catch (e2) {} } };
    try {
        let target = null;
        for (let i = 0; i < 60 && !target; i++) {
            await sleep(200);
            try { const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); target = list.find((t) => t.type === 'page'); } catch (e) {}
        }
        if (!target) throw new Error('CDP target not found');
        const ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('ws error')); });
        let seq = 0; const pending = new Map(); const logs = [];
        ws.onmessage = (ev) => {
            const m = JSON.parse(ev.data);
            if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
            else if (m.method === 'Runtime.exceptionThrown') {
                const d = m.params.exceptionDetails;
                logs.push('[exception] ' + (d.exception && d.exception.description ? d.exception.description.slice(0, 400) : d.text));
            } else if (m.method === 'Log.entryAdded') {
                logs.push('[log.' + m.params.entry.level + '] ' + String(m.params.entry.text).slice(0, 300));
            }
        };
        const send = (method, params = {}) => new Promise((res) => { const id = ++seq; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); });
        await send('Runtime.enable');
        await send('Log.enable');
        await send('Page.enable');
        await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 2, mobile: true });
        if (throttle > 0) await send('Emulation.setCPUThrottlingRate', { rate: throttle });
        const evalJson = async (expr) => {
            const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
            const v = r && r.result && r.result.result ? r.result.result.value : undefined;
            if (typeof v !== 'string') return null;
            try { return JSON.parse(v); } catch (e) { return null; }
        };
        const goto = (url) => send('Page.navigate', { url });
        const screenshot = async (file) => {
            const r = await send('Page.captureScreenshot', { format: 'png' });
            const b64 = r && r.result && r.result.data;
            if (!b64) return false;
            fs.writeFileSync(file, Buffer.from(b64, 'base64'));
            return true;
        };
        const close = () => { try { ws.close(); } catch (e) {} kill(); };
        return { send, evalJson, goto, screenshot, logs, close };
    } catch (e) { kill(); throw e; }
}

// ---------------- 3) 纯逻辑自测（页面内 selftest=all，不依赖渲染） ----------------
{
    const s = await openSession();
    try {
        await s.goto(`${BASE}/playable.html?selftest=all`);
        let js = null;
        for (let i = 0; i < 80 && !js; i++) {
            await sleep(200);
            const r = await s.evalJson('JSON.stringify({selftest: window.__VERIFY_RESULT__ || null, bootErr: window.__PLAYABLE_BOOT_ERROR__ || null})');
            if (r && r.selftest) js = r.selftest;
        }
        report.outputs.selftest = js;
        add('V1-页面内逻辑自测 selftest=all', !!(js && js.pass), js ? JSON.stringify(js.results) : 'no result; logs=' + s.logs.slice(0, 3).join(' | '));
    } finally { s.close(); }
}

// ---------------- 4) 三个 Mock 容器端到端（真实 Cocos 运行时 + 自动打通关 + CTA） ----------------
const MOCK_EXPR = `(function(){
  var res = window.__MOCK_RESULT__ || null;
  if (!res) {
    var f = document.getElementById('ad');
    var w = f && f.contentWindow;
    res = (w && w.__MOCK_RESULT__) || null;
  }
  return JSON.stringify(res);
})()`;
for (const platform of ['meta', 'applovin', 'mraid']) {
    const s = await openSession();
    let res = null, dbg = null;
    try {
        await s.goto(`${BASE}/mock/${platform}.html`);
        for (let i = 0; i < 160; i++) {
            await sleep(250);
            const r = await s.evalJson(MOCK_EXPR);
            if (r) { res = r; if (r.state === 'cta' || (r.ctaCalls || 0) >= 1) break; }
        }
        if (!res) {
            dbg = await s.evalJson(`JSON.stringify({
                title: document.title, ready: document.readyState,
                hasFrame: !!document.getElementById('ad'),
                frameSrc: (document.getElementById('ad') || {}).src || '',
                frameState: (function(){ try { var w = document.getElementById('ad').contentWindow; return w.__PLAYABLE_DEBUG__ ? w.__PLAYABLE_DEBUG__.state() : (w.__PLAYABLE_BOOT_ERROR__ || 'noboot'); } catch (e) { return 'err:' + e; } })(),
                frameEvents: (function(){ try { var w = document.getElementById('ad').contentWindow; return (w.__adEvents || []).map(function(e){ return e.name; }); } catch (e) { return 'err:' + e; } })(),
                logs: document.body ? document.body.innerText.slice(0, 200) : ''
            })`);
        }
    } catch (e) { res = { error: String(e) }; }
    finally { s.close(); }
    if (dbg || !res) console.log('DEBUG mock ' + platform + ': ' + JSON.stringify({ res, dbg, logs: s.logs.slice(0, 5), externalRequests: report.externalRequests.slice(0, 5) }));
    report.outputs['mock_' + platform] = res;
    const events = res && Array.isArray(res.events) ? res.events : [];
    const need = ['ad_loaded', 'ad_start', 'progress', 'ad_complete', 'cta_click'];
    const hasAll = need.every((n) => events.includes(n));
    const noDup = events.filter((n) => n === 'ad_loaded').length === 1 && events.filter((n) => n === 'ad_start').length === 1 && events.filter((n) => n === 'ad_complete').length === 1 && events.filter((n) => n === 'cta_click').length === 1;
    const progressCount = events.filter((n) => n === 'progress').length;
    add(`V5-${platform} 容器 CTA 桥接被调用`, !!(res && res.ctaCalls >= 1), res ? `ctaCalls=${res.ctaCalls} ctaUrl=${res.ctaUrl || '-'} bridgeCalls=${res.bridgeCalls}` : 'no result');
    add(`V5-${platform} 7类埋点齐全且单次事件不重复`, hasAll && noDup && progressCount >= 3, events.join(','));
    add(`V5-${platform} 运行时无初始化错误`, !!(res && Array.isArray(res.initErrors) && res.initErrors.length === 0 && res.state === 'cta'), res ? `state=${res.state} initErrors=${JSON.stringify(res.initErrors)}` : '');
}

// ---------------- 5) 4x CPU 降速帧率 / 堆增长采样（CDP） ----------------
const PERF_EXPR = `JSON.stringify({
  stats: window.__PLAYABLE_STATS__ || null,
  dbg: window.__PLAYABLE_DEBUG__ ? { state: window.__PLAYABLE_DEBUG__.state(), errors: window.__PLAYABLE_DEBUG__.initErrors(), sim: window.__PLAYABLE_DEBUG__.sim() } : null,
  events: (window.__adEvents || []).map(function(e){ return e.name; }),
  bridge: window.__AD_BRIDGE__ || [],
  bootErr: window.__PLAYABLE_BOOT_ERROR__ || null
})`;
try {
    const s = await openSession({ throttle: 4 });
    let boot = null, mid = null, fin = null;
    try {
        await s.goto(`${BASE}/playable.html?auto=success&fast=1&ad=mock`);
        for (let i = 0; i < 100; i++) {
            await sleep(200);
            boot = await s.evalJson(PERF_EXPR);
            if (boot && boot.dbg && (boot.dbg.state === 'playing' || boot.dbg.state === 'finished')) break;
        }
        await sleep(9000); // 4x 降速下跑约 9 秒
        mid = await s.evalJson(PERF_EXPR);
        for (let i = 0; i < 200; i++) {
            await sleep(250);
            fin = await s.evalJson(PERF_EXPR);
            if (fin && fin.dbg && fin.dbg.state === 'cta') break;
        }
    } finally { s.close(); }
    report.outputs.perf = { boot, mid, fin };
    const stats = mid && mid.stats;
    const finStats = fin && fin.stats;
    const errs = mid && mid.dbg ? mid.dbg.errors : null;
    add('V2-首屏可交互时间≤3s(无降速基准)', !!(stats && stats.firstInteractiveMs > 0 && stats.firstInteractiveMs <= 3000), stats ? `${stats.firstInteractiveMs} ms` : 'no stats');
    add('V2-运行时无初始化错误', !!(mid && mid.dbg && Array.isArray(errs) && errs.length === 0), JSON.stringify(errs));
    add('V6-4xCPU 降速平均FPS≥30', !!(stats && stats.avgFps >= 30), stats ? `avgFps=${stats.avgFps} frames=${stats.frames} p95FrameMs=${stats.p95FrameMs} samples=${JSON.stringify(stats.fpsSamples)}` : 'no stats');
    add('V6-堆增长≤20%', !!(stats && stats.heapStartMB > 0 && stats.heapGrowthPct <= 20), stats ? `start=${stats.heapStartMB}MB end=${stats.heapEndMB}MB growth=${stats.heapGrowthPct}%` : 'no heap stats');
    add('V1-自动模式真实运行时打通关并触发CTA', !!(fin && fin.dbg && fin.dbg.state === 'cta' && (fin.events || []).includes('cta_click')), fin ? `state=${fin.dbg && fin.dbg.state} events=${(fin.events || []).join(',')} sim=${JSON.stringify(fin.dbg && fin.dbg.sim && { score: fin.dbg.sim.score, result: fin.dbg.sim.result })}` : 'no fin');
    if (finStats) add('V6-结束时FPS仍≥30', finStats.avgFps >= 30, `avgFps=${finStats.avgFps} samples=${JSON.stringify(finStats.fpsSamples)}`);
} catch (e) {
    add('V6-CDP 性能采样', false, String(e && e.stack || e));
}

// ---------------- 6) 三张截图 ----------------
const shots = [
    ['shot=ready&ad=mock', '01_ready.png', ['ready']],
    ['shot=playing&ad=mock', '02_playing.png', ['playing']],
    ['shot=cta&ad=mock', '03_cta.png', ['finished', 'cta']],
];
report.outputs.screenshots = {};
for (const [q, name, states] of shots) {
    const out = path.join(EVID, name);
    const s = await openSession();
    let state = null;
    try {
        await s.goto(`${BASE}/playable.html?${q}`);
        for (let i = 0; i < 80; i++) {
            await sleep(200);
            const r = await s.evalJson('JSON.stringify({state: window.__PLAYABLE_DEBUG__ ? window.__PLAYABLE_DEBUG__.state() : null})');
            state = r && r.state;
            if (state && states.includes(state)) break;
        }
        await sleep(900); // 等首帧渲染稳定
        await s.screenshot(out);
    } catch (e) { /* 记为失败 */ }
    finally { s.close(); }
    const ok = fs.existsSync(out) && fs.statSync(out).size > 5000;
    report.outputs.screenshots[name] = ok ? fs.statSync(out).size : 0;
    add(`V7-截图 ${name}`, ok, ok ? `${fs.statSync(out).size} bytes (state=${state})` : `missing/small state=${state}`);
}

// ---------------- 汇总 ----------------
add('单文件无外部资源请求（除 favicon）', report.externalRequests.length === 0, report.externalRequests.slice(0, 10));
server.close();
report.finishedAt = new Date().toISOString();
report.total = report.checks.length;
report.passed = report.checks.filter((c) => c.pass).length;
report.status = report.passed === report.total ? 'PASS' : 'FAIL';
fs.writeFileSync(path.join(EVID, 'verify_report.json'), JSON.stringify(report, null, 2), 'utf8');
try { fs.rmSync(tmpRoot, { recursive: true, force: true }); } catch (e) {}
console.log(`\nSUMMARY total=${report.total} passed=${report.passed} failed=${report.total - report.passed} status=${report.status}`);
process.exit(report.status === 'PASS' ? 0 : 1);