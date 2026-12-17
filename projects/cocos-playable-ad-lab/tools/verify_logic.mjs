// 逻辑层单测：纯 TS 模拟器跑 3 条路径 + 埋点去重 + 进度四档
// 运行：node tools/verify_logic.mjs（Node >= 22.18 原生支持 TS 类型擦除）
import { PlayableSim, GAME_CONFIG, simulatePath } from '../assets/scripts/core/gameLogic.ts';
import { EventTracker, EVENT_TYPES } from '../assets/scripts/core/EventTracker.ts';

const results = [];
function check(name, cond, detail = '') {
    results.push({ name, pass: !!cond, detail });
    console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + detail : ''}`);
}

// 1) 三条路径都能到达
for (const p of ['success', 'fail', 'timeout']) {
    const r = simulatePath(p);
    check(`path:${p}`, r.snap.state === 'finished' && r.snap.result === p, JSON.stringify({ state: r.snap.state, result: r.snap.result, score: r.snap.score, missed: r.snap.missed, t: r.snap.elapsed, timeLeft: r.snap.timeLeft, marks: r.progressMarks }));
    if (p === 'success') check('path:success score>=target', r.snap.score >= GAME_CONFIG.target, `score=${r.snap.score}`);
    if (p === 'fail') check('path:fail missed>=maxMiss', r.snap.missed >= GAME_CONFIG.maxMiss, `missed=${r.snap.missed}`);
    if (p === 'timeout') check('path:timeout 20s归零且未达标未漏满', r.snap.score < GAME_CONFIG.target && r.snap.missed < GAME_CONFIG.maxMiss && r.snap.timeLeft === 0, `score=${r.snap.score} missed=${r.snap.missed} timeLeft=${r.snap.timeLeft}`);
}

// 2) 同一 seed 确定性
const a = simulatePath('success');
const b = simulatePath('success');
check('deterministic', JSON.stringify(a.snap) === JSON.stringify(b.snap), '');

// 3) success / timeout 的 progress 里程碑
const rs = simulatePath('success');
check('progress:success [25,50,75,100]', JSON.stringify(rs.progressMarks) === JSON.stringify([25, 50, 75, 100]), JSON.stringify(rs.progressMarks));
const rt = simulatePath('timeout');
check('progress:timeout 恰为 [25,50,75]', JSON.stringify(rt.progressMarks) === JSON.stringify([25, 50, 75]), JSON.stringify(rt.progressMarks));

// 4) 状态机：ready 前不能 start；未结束不能 CTA
const sim = new PlayableSim();
sim.start();
check('ready 前 start 无效', sim.state === 'loading', sim.state);
sim.loaded();
sim.start();
check('loaded+start → playing', sim.state === 'playing', sim.state);
check('playing 中 clickCta 被拒', sim.clickCta() === false, '');

// 5) 埋点：once 去重、progress 四档只发一次、7 类齐全
const tr = new EventTracker();
tr.emit('ad_loaded', {}, true);
tr.emit('ad_loaded', {}, true);
tr.emit('ad_start', {}, true);
tr.emit('tap', {}, false);
tr.emit('tap', {}, false);
const m1 = tr.emitProgress(26);
const m2 = tr.emitProgress(26);
const m3 = tr.emitProgress(100);
const names = tr.names();
check('埋点 once 去重: ad_loaded 只 1 次', names.filter((n) => n === 'ad_loaded').length === 1, JSON.stringify(names));
check('埋点 tap 可多次', names.filter((n) => n === 'tap').length === 2, '');
check('progress 26 → [25] 且重复 26 不重发', JSON.stringify(m1) === JSON.stringify([25]) && JSON.stringify(m2) === JSON.stringify([]), JSON.stringify(m2));
check('progress 100 → [50,75,100] 一次补齐', JSON.stringify(m3) === JSON.stringify([50, 75, 100]), JSON.stringify(m3));
check('EVENT_TYPES 7 类', EVENT_TYPES.length === 7, EVENT_TYPES.join(','));

const failed = results.filter((r) => !r.pass);
console.log(`\nSUMMARY total=${results.length} passed=${results.length - failed.length} failed=${failed.length}`);
if (failed.length) process.exit(1);