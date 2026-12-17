/** 资源预加载器：真实异步调度 + 进度回调（当前资源均为程序化生成，保留阶段清单与可观测进度） */
export interface ResManifestItem {
    name: string;
    costMs: number;
}

export const DEFAULT_MANIFEST: ResManifestItem[] = [
    { name: 'scene:Main', costMs: 120 },
    { name: 'material:unlit', costMs: 60 },
    { name: 'mesh:sphere', costMs: 80 },
    { name: 'mesh:box', costMs: 50 },
    { name: 'ui:theme', costMs: 70 },
    { name: 'sdk:mock', costMs: 40 },
];

export class ResLoader {
    loaded = 0;
    total = 0;
    progress = 0;

    async preload(onProgress: (p: number) => void, manifest: ResManifestItem[] = DEFAULT_MANIFEST): Promise<void> {
        this.total = manifest.length;
        this.loaded = 0;
        for (const item of manifest) {
            await new Promise<void>((resolve) => setTimeout(resolve, item.costMs / 10));
            this.loaded += 1;
            this.progress = this.loaded / this.total;
            onProgress(this.progress);
        }
        this.progress = 1;
    }
}