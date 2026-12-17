/** 统一广告平台桥接接口（Meta / AppLovin / MRAID / Mock） */
export interface AdAdapter {
    platform: string;
    openStore(url?: string): void;
    trackEvent(name: string, payload?: Record<string, unknown>): void;
}

export interface AdBridgeLog {
    platform: string;
    action: string;
    url?: string;
    ts: number;
}

export function pushBridgeLog(entry: AdBridgeLog): void {
    const w = globalThis as unknown as { __AD_BRIDGE__?: AdBridgeLog[] };
    if (!w.__AD_BRIDGE__) w.__AD_BRIDGE__ = [];
    w.__AD_BRIDGE__.push(entry);
}

export class AdBridge {
    private adapter: AdAdapter;

    constructor(adapter: AdAdapter) {
        this.adapter = adapter;
    }

    get platform(): string {
        return this.adapter.platform;
    }

    openStore(url = 'https://example.com/app'): void {
        pushBridgeLog({ platform: this.adapter.platform, action: 'openStore', url, ts: Date.now() });
        this.adapter.openStore(url);
    }

    trackEvent(name: string, payload?: Record<string, unknown>): void {
        this.adapter.trackEvent(name, payload);
    }
}