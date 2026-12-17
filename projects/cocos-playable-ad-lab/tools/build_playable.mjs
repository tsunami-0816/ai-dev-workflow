// 一键打包：把 Cocos web-mobile 多文件构建产物内联成单文件 dist/playable.html
// 用法：node tools/build_playable.mjs
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const SRC = path.join(ROOT, 'build', 'web-mobile');
const DIST = path.join(ROOT, 'dist');
const OUT = path.join(DIST, 'playable.html');
const SHIM = fs.readFileSync(path.join(__dirname, 'runtime_shim.js'), 'utf8');

const MIME = {
    '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8', '.mjs': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8', '.css': 'text/css; charset=utf-8', '.txt': 'text/plain; charset=utf-8',
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif',
    '.wasm': 'application/wasm', '.bin': 'application/octet-stream', '.cconb': 'application/octet-stream',
    '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg', '.wav': 'audio/wav', '.ttf': 'font/ttf', '.woff': 'font/woff', '.woff2': 'font/woff2',
};
const TEXT_EXT = new Set(['.html', '.js', '.mjs', '.json', '.css', '.txt']);

function walk(dir, base = dir, out = []) {
    for (const name of fs.readdirSync(dir)) {
        const p = path.join(dir, name);
        const st = fs.statSync(p);
        if (st.isDirectory()) walk(p, base, out);
        else out.push({ abs: p, rel: path.relative(base, p).split(path.sep).join('/') });
    }
    return out;
}

/** 估算某段 JSON 内联进 <script> 后的大小（避免把 </script> 提前闭合） */
function safeJson(obj) {
    return JSON.stringify(obj).replace(/</g, '\\u003c').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
}

const REQUIRED = ['index.html', 'index.js', 'application.js', 'src/settings.json', 'cocos-js/cc.js'];
if (!fs.existsSync(SRC)) {
    console.error('缺少 build/web-mobile，请先运行 npm run build');
    process.exit(1);
}
const files = walk(SRC);
const names = new Set(files.map((f) => f.rel));
for (const r of REQUIRED) {
    if (!names.has(r)) { console.error('构建产物缺少必要文件: ' + r); process.exit(1); }
}

// 1) 收集需要内嵌的文件（index.html 自身由模板重写，不内嵌）
// 引擎模块裁剪在 settings/v2/packages/engine.json 配置（已剔除 physics/spine 等重型模块）
const embedded = {};
const skipped = [];
let totalRaw = 0, totalB64 = 0;
for (const f of files) {
    if (f.rel === 'index.html') continue;
    const ext = path.extname(f.rel).toLowerCase();
    const buf = fs.readFileSync(f.abs);
    totalRaw += buf.length;
    if (TEXT_EXT.has(ext)) {
        embedded[f.rel] = { t: 'txt', d: buf.toString('utf8'), m: MIME[ext] || 'text/plain; charset=utf-8' };
    } else {
        embedded[f.rel] = { t: 'b64', d: buf.toString('base64'), m: MIME[ext] || 'application/octet-stream' };
    }
}

// 2) 读取并被内联的启动脚本
const readText = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
const polyfills = readText('src/polyfills.bundle.js');
const systemBundle = readText('src/system.bundle.js');
let importMap = readText('src/import-map.json');
// 原始 import-map 位于 src/ 下，内联到页面根后需把 ./../ 归一化为 ./
try {
    const parsed = JSON.parse(importMap);
    if (parsed.imports) {
        for (const k of Object.keys(parsed.imports)) parsed.imports[k] = parsed.imports[k].replace(/^\.\/\.\.\//, './');
    }
    importMap = JSON.stringify(parsed);
} catch (e) { /* 保底保留原文 */ }
const systemConfig = fs.existsSync(path.join(SRC, 'src', 'system.bundle.js')) ? '' : '';
const styleCss = fs.existsSync(path.join(SRC, 'style.css')) ? readText('style.css') : '';

// import-map 中路径保持不变（由 fetch 垫片拦截）
const inline = (code) => code.replace(/<\/script/gi, '<\\/script');

const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,user-scalable=no,initial-scale=1,minimum-scale=1,maximum-scale=1,minimal-ui=true">
<title>Energy Catch · Playable 试玩广告（Cocos Creator 3.8.2）</title>
<style>${styleCss}
html,body{margin:0;padding:0;background:#0a1226;overflow:hidden;height:100%;}
#GameDiv{position:fixed;inset:0;width:100vw;height:100vh;background:#0a1226;}
</style>
<script>window.__EMBEDDED_FILES__=${safeJson(embedded)};</script>
<script>${inline(SHIM)}</script>
</head>
<body>
<div id="GameDiv" cc_exact_fit_screen="true">
  <div id="Cocos3dGameContainer">
    <canvas id="GameCanvas" oncontextmenu="event.preventDefault()" tabindex="99"></canvas>
  </div>
</div>
<script>${inline(polyfills)}</script>
<script>${inline(systemBundle)}</script>
<script type="systemjs-importmap">${importMap}</script>
<script>System.shouldFetch = function () { return true; };</script>
<script>
  window.__PLAYABLE_BOOT_TS__ = Date.now();
  System.import('./index.js').catch(function (err) { console.error('playable boot error', err); window.__PLAYABLE_BOOT_ERROR__ = String(err && err.stack || err); });
</script>
${systemConfig}
</body>
</html>
`;

fs.mkdirSync(DIST, { recursive: true });
fs.writeFileSync(OUT, html, 'utf8');
const gz = zlib.gzipSync(Buffer.from(html, 'utf8'), { level: 9 });
fs.writeFileSync(path.join(DIST, 'playable.html.gz'), gz);
const sizeMB = (n) => (n / 1048576).toFixed(2);
const manifest = {
    generatedAt: new Date().toISOString(),
    sourceFiles: files.length,
    embeddedFiles: Object.keys(embedded).length,
    skippedOptionalModules: skipped,
    rawBytes: totalRaw,
    htmlBytes: Buffer.byteLength(html, 'utf8'),
    gzipBytes: gz.length,
    htmlMB: sizeMB(Buffer.byteLength(html, 'utf8')),
    gzipMB: sizeMB(gz.length),
    embedded: Object.fromEntries(Object.entries(embedded).map(([k, v]) => [k, v.d.length])),
};
fs.writeFileSync(path.join(DIST, 'pack_manifest.json'), JSON.stringify(manifest, null, 2), 'utf8');
console.log(`[pack] dist/playable.html  ${manifest.htmlMB} MB (gzip ${manifest.gzipMB} MB)  files=${manifest.embeddedFiles}  raw=${sizeMB(totalRaw)} MB`);
console.log(`[pack] dist/playable.html.gz ${gz.length} bytes`);