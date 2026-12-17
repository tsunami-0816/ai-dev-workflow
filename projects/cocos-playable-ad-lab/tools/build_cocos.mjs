// 调用 Cocos Creator CLI 构建 web-mobile（release）
// 用法：node tools/build_cocos.mjs   （可用环境变量 COCOS_CREATOR 指定 CocosCreator.exe 路径）
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const CANDIDATES = [
    process.env.COCOS_CREATOR,
    'C:\\Users\\25399\\AppData\\Local\\Temp\\cocos_setup\\app\\CocosCreator.exe',
    'C:\\Program Files\\Cocos\\Creator\\3.8.2\\CocosCreator.exe',
].filter(Boolean);
const exe = CANDIDATES.find((p) => fs.existsSync(p));
if (!exe) {
    console.error('[build] 未找到 CocosCreator.exe，请设置环境变量 COCOS_CREATOR 指向 Cocos Creator 3.8.2 的 CocosCreator.exe');
    process.exit(1);
}
const outDir = path.join(ROOT, 'build', 'web-mobile');
const indexPath = path.join(outDir, 'index.html');
const before = fs.existsSync(indexPath) ? fs.statSync(indexPath).mtimeMs : 0;

console.log('[build] Cocos Creator:', exe);
console.log('[build] project     :', ROOT);
const t0 = Date.now();
const ret = spawnSync(exe, ['--project', ROOT, '--build', 'platform=web-mobile;debug=false'], {
    stdio: 'inherit',
    windowsHide: true,
    timeout: 15 * 60 * 1000,
});
const sec = ((Date.now() - t0) / 1000).toFixed(1);
if (ret.error) {
    console.error('[build] spawn error:', ret.error.message);
    process.exit(1);
}
if (ret.status !== 0) {
    console.error('[build] Cocos CLI exit code =', ret.status);
    process.exit(ret.status || 1);
}
const after = fs.existsSync(indexPath) ? fs.statSync(indexPath).mtimeMs : 0;
if (!after || after <= before) {
    console.error('[build] 构建后未生成新的 build/web-mobile/index.html（可能构建失败，检查 temp/builder/log）');
    process.exit(1);
}
console.log(`[build] OK in ${sec}s -> build/web-mobile/index.html`);