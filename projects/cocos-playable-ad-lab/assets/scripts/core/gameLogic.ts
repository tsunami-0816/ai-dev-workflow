/**
 * Playable 试玩核心逻辑（纯 TS，不依赖 cc 引擎，便于自动化验证）
 * 规则：20 秒内接住 8 个能量球 → success；漏接 3 个 → fail；倒计时归零 → timeout。
 * 节奏：约 2.4s 落一个球，20s 内共 9 个球（第 9 个在结束前未落地）。
 *   - success：接住 8 个（第 8 个球约 19.0~19.5s 落地，必须接住）
 *   - fail：漏接 3 个（约第 6~7s 出结果）
 *   - timeout：20s 到点时接住 6~7 个、漏 2 个以内
 */
export type GameState = 'loading' | 'ready' | 'playing' | 'finished' | 'cta';
export type GameResult = 'success' | 'fail' | 'timeout' | '';

export interface Ball {
    id: number;
    x: number;
    y: number;
    vy: number;
    caught: boolean;
}

export interface SimSnapshot {
    state: GameState;
    result: GameResult;
    score: number;
    missed: number;
    timeLeft: number;
    elapsed: number;
    target: number;
    maxMiss: number;
    balls: Ball[];
    collectorX: number;
}

export const GAME_CONFIG = {
    duration: 20,
    target: 8,
    maxMiss: 3,
    collectorY: -3.55,
    catchRadius: 0.62,
    fieldHalfWidth: 1.75,
    ballRadius: 0.28,
    spawnInterval: 2.4,
    firstSpawnDelay: 0.15,
};

/** 轻量可复现随机数（LCG），保证同一 seed 结果一致 */
export function makeRng(seed: number): () => number {
    let s = seed >>> 0;
    return () => {
        s = (1664525 * s + 1013904223) >>> 0;
        return s / 4294967296;
    };
}

export class PlayableSim {
    state: GameState = 'loading';
    result: GameResult = '';
    score = 0;
    missed = 0;
    timeLeft = GAME_CONFIG.duration;
    elapsed = 0;
    collectorX = 0;
    inputX = 0;
    balls: Ball[] = [];
    private spawnTimer = 0;
    private nextId = 1;
    private rng: () => number;

    constructor(seed = 20261216) {
        this.rng = makeRng(seed);
    }

    loaded(): void {
        if (this.state === 'loading') this.state = 'ready';
    }

    start(): void {
        if (this.state !== 'ready') return;
        this.state = 'playing';
        this.result = '';
        this.score = 0;
        this.missed = 0;
        this.timeLeft = GAME_CONFIG.duration;
        this.elapsed = 0;
        this.collectorX = 0;
        this.inputX = 0;
        this.balls = [];
        this.spawnTimer = GAME_CONFIG.firstSpawnDelay;
        this.nextId = 1;
        this.rng = makeRng(20261216);
    }

    setInput(nx: number): void {
        this.inputX = nx;
        this.collectorX = Math.max(-1.85, Math.min(1.85, nx * GAME_CONFIG.fieldHalfWidth));
    }

    update(dt: number): void {
        if (this.state !== 'playing') return;
        const d = Math.min(Math.max(dt, 0), 0.1);
        this.elapsed += d;
        this.timeLeft = Math.max(0, GAME_CONFIG.duration - this.elapsed);

        // 平滑跟随输入
        const target = this.inputX * GAME_CONFIG.fieldHalfWidth;
        this.collectorX += (target - this.collectorX) * Math.min(1, d * 12);
        this.collectorX = Math.max(-1.85, Math.min(1.85, this.collectorX));

        // 生成能量球
        this.spawnTimer -= d;
        if (this.spawnTimer <= 0) {
            this.spawnTimer = GAME_CONFIG.spawnInterval;
            this.balls.push({
                id: this.nextId++,
                x: (this.rng() * 2 - 1) * GAME_CONFIG.fieldHalfWidth,
                y: 4.4,
                vy: 3.0 + this.rng() * 0.6,
                caught: false,
            });
        }

        // 移动 + 碰撞
        for (const b of this.balls) {
            if (b.caught) continue;
            b.y -= b.vy * d;
            if (b.y < GAME_CONFIG.collectorY + 0.45 && b.y > GAME_CONFIG.collectorY - 0.5) {
                if (Math.abs(b.x - this.collectorX) <= GAME_CONFIG.catchRadius) {
                    b.caught = true;
                    this.score += 1;
                }
            }
            if (!b.caught && b.y < -4.9) {
                b.caught = true;
                this.missed += 1;
            }
        }
        this.balls = this.balls.filter((b) => b.y > -5.2);

        if (this.score >= GAME_CONFIG.target) {
            this.finish('success');
        } else if (this.missed >= GAME_CONFIG.maxMiss) {
            this.finish('fail');
        } else if (this.timeLeft <= 0) {
            this.finish('timeout');
        }
    }

    private finish(r: GameResult): void {
        this.state = 'finished';
        this.result = r;
        this.timeLeft = Math.max(0, this.timeLeft);
    }

    clickCta(): boolean {
        if (this.state !== 'finished' && this.state !== 'cta') return false;
        this.state = 'cta';
        return true;
    }

    snapshot(): SimSnapshot {
        return {
            state: this.state,
            result: this.result,
            score: this.score,
            missed: this.missed,
            timeLeft: Number(this.timeLeft.toFixed(2)),
            elapsed: Number(this.elapsed.toFixed(2)),
            target: GAME_CONFIG.target,
            maxMiss: GAME_CONFIG.maxMiss,
            balls: this.balls.map((b) => ({ ...b })),
            collectorX: Number(this.collectorX.toFixed(3)),
        };
    }
}

export interface AutoContext {
    sim: PlayableSim;
    /** 当前应该躲开的最危险球（timeout 策略用） */
    dodgeBallX: number | null;
}

/** 自动策略：success 追最下方的球；fail 躲到最左；timeout 接 6 个后躲球 */
export function autoInputFor(path: 'success' | 'fail' | 'timeout', ctx: AutoContext): number {
    const sim = ctx.sim;
    if (path === 'fail') return -1.5;
    if (path === 'timeout' && sim.score >= 6) {
        // 躲开最下方的球：球在左就往右，球在右就往左
        const b = ctx.dodgeBallX;
        if (b === null) return 0;
        return b >= 0 ? -1.5 : 1.5;
    }
    let target: Ball | null = null;
    for (const b of sim.balls) {
        if (!b.caught && b.y > -4.2 && (!target || b.y < target.y)) target = b;
    }
    return target ? target.x / GAME_CONFIG.fieldHalfWidth : 0;
}

/** 无渲染确定性跑一条路径（用于 verify 自测）：返回最终快照与 progress 里程碑 */
export function simulatePath(path: 'success' | 'fail' | 'timeout', seed = 20261216): { snap: SimSnapshot; progressMarks: number[] } {
    const sim = new PlayableSim(seed);
    sim.loaded();
    sim.start();
    const progressMarks: number[] = [];
    let lastMilestone = 0;
    let guard = 0;
    while (sim.state === 'playing' && guard < 5000) {
        guard += 1;
        const dt = 1 / 60;
        const active = sim.balls.filter((b) => !b.caught && b.y > -4.2);
        let lowest: Ball | null = null;
        for (const b of active) if (!lowest || b.y < lowest.y) lowest = b;
        sim.inputX = autoInputFor(path, { sim, dodgeBallX: lowest ? lowest.x : null });
        sim.update(dt);
        const pct = sim.score / GAME_CONFIG.target;
        for (const m of [0.25, 0.5, 0.75, 1]) {
            if (pct >= m && lastMilestone < m) {
                lastMilestone = m;
                progressMarks.push(Math.round(m * 100));
            }
        }
    }
    return { snap: sim.snapshot(), progressMarks };
}