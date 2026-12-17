import { AdAdapter, pushBridgeLog } from '../core/AdBridge';

/** 本地兜底适配器：无任何广告 SDK 容器时使用，只记录调用日志 */
export class MockAdapter implements AdAdapter {
    platform = 'mock';

    openStore(url?: string): void {
        pushBridgeLog({ platform: this.platform, action: 'mock.openStore', url, ts: Date.now() });
    }

    trackEvent(name: string, payload?: Record<string, unknown>): void {
        pushBridgeLog({ platform: this.platform, action: `track:${name}`, ts: Date.now() });
        void payload;
    }
}