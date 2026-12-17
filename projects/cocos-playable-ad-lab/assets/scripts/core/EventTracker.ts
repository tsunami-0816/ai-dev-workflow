/** 7 类埋点事件 + 单次触发/去重（progress 按 25/50/75/100 合并为一类） */
export const EVENT_TYPES = [
    'ad_loaded',
    'ad_start',
    'tap',
    'progress',
    'ad_complete',
    'cta_click',
    'ad_error',
] as const;

export type EventType = (typeof EVENT_TYPES)[number];

export interface TrackedEvent {
    name: EventType;
    ts: number;
    seq: number;
    payload: Record<string, unknown>;
}

export class EventTracker {
    events: TrackedEvent[] = [];
    private seenOnce = new Set<string>();
    private milestones = new Set<number>();
    private onEvent?: (e: TrackedEvent) => void;

    constructor(onEvent?: (e: TrackedEvent) => void) {
        this.onEvent = onEvent;
    }

    emit(name: EventType, payload: Record<string, unknown> = {}, once = false): boolean {
        if (once && this.seenOnce.has(name)) return false;
        if (once) this.seenOnce.add(name);
        const e: TrackedEvent = { name, ts: Date.now(), seq: this.events.length + 1, payload };
        this.events.push(e);
        const w = globalThis as unknown as { __adEvents?: TrackedEvent[] };
        if (!w.__adEvents) w.__adEvents = [];
        w.__adEvents.push(e);
        if (this.onEvent) this.onEvent(e);
        return true;
    }

    /** progress 四档：同一档只发一次；统一事件名 progress，payload.percent 区分。返回本次新发的档位 */
    emitProgress(percent: number): number[] {
        const emitted: number[] = [];
        for (const m of [25, 50, 75, 100]) {
            if (percent >= m && !this.milestones.has(m)) {
                this.milestones.add(m);
                if (this.emit('progress', { percent: m, label: `progress_${m}` })) emitted.push(m);
            }
        }
        return emitted;
    }

    ctaCount(): number {
        return this.events.filter((e) => e.name === 'cta_click').length;
    }

    names(): string[] {
        return this.events.map((e) => e.name);
    }
}