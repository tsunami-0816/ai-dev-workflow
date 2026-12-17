import { AdAdapter, pushBridgeLog } from '../core/AdBridge';

/** AppLovin 适配层：优先 AppLovin.openStore，其次退回 mraid.open */
export class AppLovinAdapter implements AdAdapter {
    platform = 'applovin';

    openStore(url?: string): void {
        const w = globalThis as unknown as {
            AppLovin?: { openStore?: (u?: string) => void };
            mraid?: { open?: (u?: string) => void };
        };
        pushBridgeLog({ platform: this.platform, action: 'AppLovin.openStore', url, ts: Date.now() });
        if (w.AppLovin && typeof w.AppLovin.openStore === 'function') {
            w.AppLovin.openStore(url);
        } else if (w.mraid && typeof w.mraid.open === 'function' && url) {
            w.mraid.open(url);
        }
    }

    trackEvent(name: string, payload?: Record<string, unknown>): void {
        pushBridgeLog({ platform: this.platform, action: `track:${name}`, ts: Date.now() });
        void payload;
    }
}