import { AdAdapter, pushBridgeLog } from '../core/AdBridge';

/** 通用 MRAID 适配层：mraid.open(url)（MRAID 容器注入 window.mraid） */
export class MraidAdapter implements AdAdapter {
    platform = 'mraid';

    openStore(url?: string): void {
        const w = globalThis as unknown as { mraid?: { open?: (u?: string) => void } };
        pushBridgeLog({ platform: this.platform, action: 'mraid.open', url, ts: Date.now() });
        if (w.mraid && typeof w.mraid.open === 'function') {
            w.mraid.open(url);
        }
    }

    trackEvent(name: string, payload?: Record<string, unknown>): void {
        pushBridgeLog({ platform: this.platform, action: `track:${name}`, ts: Date.now() });
        void payload;
    }
}