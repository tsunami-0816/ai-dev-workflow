import { AdAdapter, pushBridgeLog } from '../core/AdBridge';

/** Meta Playable Ads 适配层：按公开接口约定调用 FbPlayableAd.onCTAClick() */
export class MetaPlayableAdapter implements AdAdapter {
    platform = 'meta';

    openStore(url?: string): void {
        const w = globalThis as unknown as { FbPlayableAd?: { onCTAClick?: () => void } };
        pushBridgeLog({ platform: this.platform, action: 'FbPlayableAd.onCTAClick', url, ts: Date.now() });
        if (w.FbPlayableAd && typeof w.FbPlayableAd.onCTAClick === 'function') {
            w.FbPlayableAd.onCTAClick();
        }
    }

    trackEvent(name: string, payload?: Record<string, unknown>): void {
        pushBridgeLog({ platform: this.platform, action: `track:${name}`, ts: Date.now() });
        void payload;
    }
}