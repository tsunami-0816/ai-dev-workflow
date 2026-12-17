/** 性能采样：FPS / 帧时间 / 堆大小 / 首屏可交互时间 → window.__PLAYABLE_STATS__ */
export interface PerfSnapshot {
    fpsSamples: number[];
    avgFps: number;
    p95FrameMs: number;
    heapStartMB: number;
    heapEndMB: number;
    heapGrowthPct: number;
    firstInteractiveMs: number;
    frames: number;
    seconds: number;
    running: boolean;
}

function nowMs(): number {
    return typeof performance !== 'undefined' && performance.now ? performance.now() : Date.now();
}

function heapMB(): number {
    const p = (globalThis as unknown as { performance?: { memory?: { usedJSHeapSize?: number } } }).performance;
    return p && p.memory && typeof p.memory.usedJSHeapSize === 'number' ? p.memory.usedJSHeapSize / 1048576 : 0;
}

export class Stats {
    private startMs = nowMs();
    private firstInteractiveMs = 0;
    private frameMs: number[] = [];
    private fpsSamples: number[] = [];
    private heapStart = 0;
    private heapEnd = 0;
    private frames = 0;
    private elapsed = 0;
    private sampleAcc = 0;
    private sampleFrames = 0;
    private running = false;
    private sampleTimer: ReturnType<typeof setInterval> | null = null;

    start(): void {
        if (this.running) return;
        this.running = true;
        this.startMs = nowMs();
        this.frameMs = [];
        this.fpsSamples = [];
        this.frames = 0;
        this.elapsed = 0;
        this.sampleAcc = 0;
        this.sampleFrames = 0;
        this.heapStart = heapMB();
        this.heapEnd = this.heapStart;
        this.sampleTimer = setInterval(() => {
            if (this.sampleFrames > 0) {
                this.fpsSamples.push(Number((this.sampleFrames / Math.max(0.001, this.sampleAcc)).toFixed(1)));
            }
            this.sampleFrames = 0;
            this.sampleAcc = 0;
            this.heapEnd = heapMB();
            this.publish();
        }, 1000);
        this.publish();
    }

    stop(): void {
        this.running = false;
        if (this.sampleTimer) {
            clearInterval(this.sampleTimer);
            this.sampleTimer = null;
        }
        this.publish();
    }

    markInteractive(): void {
        if (!this.firstInteractiveMs) this.firstInteractiveMs = Number((nowMs() - this.startMs).toFixed(1));
        this.publish();
    }

    /** 每帧调用：dt 为秒 */
    tick(dt: number): void {
        if (!this.running) return;
        const d = Math.min(Math.max(dt, 0), 0.5);
        this.elapsed += d;
        this.frames += 1;
        this.frameMs.push(d * 1000);
        if (this.frameMs.length > 7200) this.frameMs.shift();
        this.sampleAcc += d;
        this.sampleFrames += 1;
        this.heapEnd = heapMB();
        const w = globalThis as unknown as { __PLAYABLE_STATS__?: PerfSnapshot };
        if (w.__PLAYABLE_STATS__) {
            w.__PLAYABLE_STATS__.frames = this.frames;
            w.__PLAYABLE_STATS__.seconds = Number(this.elapsed.toFixed(1));
        }
    }

    snapshot(): PerfSnapshot {
        const sorted = [...this.frameMs].sort((a, b) => a - b);
        const p95 = sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] : 0;
        const avgFps = this.elapsed > 0.01 ? Number((this.frames / this.elapsed).toFixed(1)) : 0;
        const growth = this.heapStart > 0 ? Number((((this.heapEnd - this.heapStart) / this.heapStart) * 100).toFixed(1)) : 0;
        return {
            fpsSamples: [...this.fpsSamples],
            avgFps,
            p95FrameMs: Number(p95.toFixed(2)),
            heapStartMB: Number(this.heapStart.toFixed(2)),
            heapEndMB: Number(this.heapEnd.toFixed(2)),
            heapGrowthPct: growth,
            firstInteractiveMs: this.firstInteractiveMs,
            frames: this.frames,
            seconds: Number(this.elapsed.toFixed(1)),
            running: this.running,
        };
    }

    publish(): void {
        const w = globalThis as unknown as { __PLAYABLE_STATS__?: PerfSnapshot };
        w.__PLAYABLE_STATS__ = this.snapshot();
    }
}