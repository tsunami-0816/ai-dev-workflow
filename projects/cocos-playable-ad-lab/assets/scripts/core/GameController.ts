import {
    _decorator, Component, Node, Camera, Canvas, UITransform, Label, Graphics, Color, Vec3, Layers,
    view, ResolutionPolicy, MeshRenderer, Material, utils, primitives, EventTouch,
} from 'cc';
import { PlayableSim, GAME_CONFIG, simulatePath } from './gameLogic';
import { ResLoader } from './ResLoader';
import { AdBridge, AdAdapter } from './AdBridge';
import { EventTracker } from './EventTracker';
import { MetaPlayableAdapter } from '../ads/MetaPlayableAdapter';
import { AppLovinAdapter } from '../ads/AppLovinAdapter';
import { MraidAdapter } from '../ads/MraidAdapter';
import { MockAdapter } from '../ads/MockAdapter';
import { BoneParticles } from '../anim/BoneParticles';
import { Stats } from '../perf/Stats';

const { ccclass } = _decorator;

type CSSColor = [number, number, number, number];

function makeMat(rgba: CSSColor, effect = 'builtin-unlit'): Material {
    const mat = new Material();
    mat.initialize({ effectName: effect });
    mat.setProperty('mainColor', new Color(rgba[0], rgba[1], rgba[2], rgba[3]));
    return mat;
}

@ccclass('GameController')
export class GameController extends Component {
    private sim = new PlayableSim();
    private loader = new ResLoader();
    private tracker = new EventTracker();
    private bridge!: AdBridge;
    private stats = new Stats();

    private worldRoot!: Node;
    private canvasN!: Node;
    private uiRoot!: Node;
    private ballNodes = new Map<number, Node>();
    private collector!: Node;
    private progressG!: Graphics;
    private scoreLabel!: Label;
    private timeLabel!: Label;
    private hintLabel!: Label;
    private resultLabel!: Label;
    private ctaNode!: Node;
    private ctaLabel!: Label;
    private bannerLabel!: Label;
    private boneParticles: BoneParticles | null = null;
    private particleNode: Node | null = null;

    private sphereMesh: any = null;
    private boxMesh: any = null;
    private matBall: Material | null = null;
    private matCollector: Material | null = null;

    private phase: 'boot' | 'loading' | 'ready' | 'playing' | 'finished' | 'cta' = 'boot';
    private autoMode = '';
    private fastMul = 1;
    private shotMode = '';
    private query = new URLSearchParams('');
    private pointerActive = false;
    private firstTapSent = false;
    private initErrors: string[] = [];
    // UI 渲染缓存：避免每帧重设 Label 文本 / 重绘 Graphics 触发 CPU 重栅格化
    private lastScoreText = '';
    private lastTimeText = '';
    private lastPctInt = -1;
    private lastUiPhase = '';

    onLoad(): void {
        this.query = new URLSearchParams((globalThis as any).location ? (globalThis as any).location.search : '');
        this.autoMode = this.query.get('auto') || '';
        this.fastMul = Math.max(1, Math.min(6, Number(this.query.get('fast') || '1')));
        this.shotMode = this.query.get('shot') || '';
        const selftest = this.query.get('selftest');
        if (selftest) {
            this.runSelftest(selftest);
            return;
        }
        try {
            view.setDesignResolutionSize(390, 844, ResolutionPolicy.FIXED_WIDTH);
        } catch (e) {
            this.initErrors.push('view:' + String(e));
        }
        this.worldRoot = new Node('World');
        this.worldRoot.parent = this.node;
        this.setupAdapter();
        try {
            this.setupWorld();
        } catch (e) {
            this.initErrors.push('world:' + String(e));
        }
        try {
            this.setupUI();
        } catch (e) {
            this.initErrors.push('ui:' + String(e));
        }
        this.exposeDebug();
        this.boot();
    }

    private exposeDebug(): void {
        const w = globalThis as any;
        w.__PLAYABLE_DEBUG__ = {
            sim: () => this.sim.snapshot(),
            state: () => this.phase,
            events: () => this.tracker.events,
            initErrors: () => this.initErrors,
        };
    }

    private runSelftest(mode: string): void {
        const paths: Array<'success' | 'fail' | 'timeout'> = mode === 'all' ? ['success', 'fail', 'timeout'] : [mode as any];
        const out: any = { mode, results: {} as Record<string, unknown>, assertions: [] as any[] };
        for (const p of paths) {
            const r = simulatePath(p);
            out.results[p] = { state: r.snap.state, result: r.snap.result, score: r.snap.score, missed: r.snap.missed, timeLeft: r.snap.timeLeft, progressMarks: r.progressMarks };
            const ok = r.snap.result === p && r.snap.state === 'finished';
            out.assertions.push({ path: p, pass: ok });
        }
        const allPass = out.assertions.every((a: any) => a.pass);
        out.pass = allPass;
        const w = globalThis as any;
        w.__VERIFY_RESULT__ = out;
        const pre = (globalThis as any).document.createElement('pre');
        pre.id = 'verify-result';
        pre.textContent = JSON.stringify(out);
        (globalThis as any).document.body.appendChild(pre);
    }

    private setupAdapter(): void {
        const forced = this.query.get('ad');
        let adapter: AdAdapter;
        if (forced === 'meta') adapter = new MetaPlayableAdapter();
        else if (forced === 'applovin') adapter = new AppLovinAdapter();
        else if (forced === 'mraid') adapter = new MraidAdapter();
        else adapter = new MockAdapter();
        this.bridge = new AdBridge(adapter);
    }

    private setupWorld(): void {
        this.sphereMesh = utils.MeshUtils.createMesh(primitives.sphere(GAME_CONFIG.ballRadius, { segments: 12 }));
        this.boxMesh = utils.MeshUtils.createMesh(primitives.box({ width: 1.05, height: 0.26, length: 0.6 }));
        this.matBall = makeMat([56, 189, 248, 255]);
        this.matCollector = makeMat([16, 185, 129, 255]);

        this.collector = new Node('Collector');
        this.collector.parent = this.worldRoot;
        this.collector.setPosition(0, GAME_CONFIG.collectorY, 0);
        const mr = this.collector.addComponent(MeshRenderer);
        mr.mesh = this.boxMesh;
        mr.setSharedMaterial(this.matCollector, 0);

        try {
            const bp = new Node('BoneChain');
            bp.parent = this.worldRoot;
            bp.setPosition(1.72, 3.55, 0);
            bp.setScale(0.55, 0.55, 0.55);
            this.boneParticles = bp.addComponent(BoneParticles);
        } catch (e) {
            this.initErrors.push('bones:' + String(e));
        }
        try {
            const psNode = new Node('BurstParticles');
            psNode.parent = this.worldRoot;
            psNode.setPosition(0, 0, 0);
            const ps: any = psNode.addComponent('cc.ParticleSystem');
            if (ps) {
                ps.playOnAwake = false;
                ps.loop = false;
                ps.duration = 0.1;
                ps.capacity = 32;
                ps.emissionRate = 0;
                ps.startLifetime = 0.35;
                ps.startSize = 0.12;
                ps.startColor = new Color(250, 204, 21, 255);
                this.particleNode = psNode;
            }
        } catch (e) {
            this.initErrors.push('particles:' + String(e));
        }
    }

    private setupUI(): void {
        this.canvasN = new Node('Canvas');
        this.canvasN.layer = Layers.Enum.UI_2D;
        this.canvasN.parent = this.node.scene;
        const ut = this.canvasN.addComponent(UITransform);
        ut.setContentSize(390, 844);
        const canvas = this.canvasN.addComponent(Canvas);
        const camN = new Node('UICamera');
        camN.parent = this.canvasN;
        camN.layer = Layers.Enum.UI_2D;
        camN.setPosition(0, 0, 1000);
        const cam = camN.addComponent(Camera);
        cam.projection = Camera.ProjectionType.ORTHO;
        cam.orthoHeight = 422;
        cam.near = 1;
        cam.far = 2000;
        cam.visibility = Layers.Enum.UI_2D;
        cam.clearFlags = 4;
        cam.priority = 10;
        canvas.cameraComponent = cam;
        canvas.alignCanvasWithScreen = true;

        this.uiRoot = new Node('UIRoot');
        this.uiRoot.parent = this.canvasN;
        this.uiRoot.layer = Layers.Enum.UI_2D;
        const rut = this.uiRoot.addComponent(UITransform);
        rut.setContentSize(390, 844);

        // 背景标题区
        this.makeLabel(this.uiRoot, 'Title', 'ENERGY CATCH', 32, 0, 338, [56, 189, 248, 255]);
        this.makeLabel(this.uiRoot, 'SubTitle', '20 秒试玩 · 接住 8 个能量球', 15, 0, 300, [148, 163, 184, 255]);
        this.scoreLabel = this.makeLabel(this.uiRoot, 'Score', '得分 0 / 8', 22, 0, 250, [241, 245, 249, 255]);
        this.timeLabel = this.makeLabel(this.uiRoot, 'Time', '剩余 20.0s', 18, 0, 218, [250, 204, 21, 255]);

        const barN = new Node('ProgressBar');
        barN.parent = this.uiRoot;
        barN.layer = Layers.Enum.UI_2D;
        barN.setPosition(0, 188, 0);
        barN.addComponent(UITransform).setContentSize(300, 20);
        this.progressG = barN.addComponent(Graphics);

        this.hintLabel = this.makeLabel(this.uiRoot, 'Hint', '点击屏幕开始', 24, 0, -20, [226, 232, 240, 255]);
        this.resultLabel = this.makeLabel(this.uiRoot, 'Result', '', 30, 0, -10, [250, 204, 21, 255]);

        // CTA 按钮
        this.ctaNode = new Node('CTAButton');
        this.ctaNode.parent = this.uiRoot;
        this.ctaNode.layer = Layers.Enum.UI_2D;
        this.ctaNode.setPosition(0, -190, 0);
        this.ctaNode.addComponent(UITransform).setContentSize(230, 62);
        const cg = this.ctaNode.addComponent(Graphics);
        cg.fillColor = new Color(16, 185, 129, 255);
        cg.roundRect(-115, -31, 230, 62, 14);
        cg.fill();
        this.ctaLabel = this.makeLabel(this.ctaNode, 'CTALabel', '立即下载', 22, 0, 0, [255, 255, 255, 255]);
        this.ctaNode.active = false;
        this.ctaNode.on(Node.EventType.TOUCH_END, this.onCtaClick, this);

        this.bannerLabel = this.makeLabel(this.uiRoot, 'Banner', '广告试玩 · Mock SDK 容器 · Cocos Creator 3.8', 11, 0, -392, [100, 116, 139, 255]);

        // 全屏触摸输入
        this.uiRoot.on(Node.EventType.TOUCH_START, this.onTouchStart, this);
        this.uiRoot.on(Node.EventType.TOUCH_MOVE, this.onTouchMove, this);
        this.uiRoot.on(Node.EventType.TOUCH_END, this.onTouchEnd, this);
        this.uiRoot.on(Node.EventType.TOUCH_CANCEL, this.onTouchEnd, this);
    }

    private makeLabel(parent: Node, name: string, text: string, size: number, x: number, y: number, rgba: CSSColor): Label {
        const n = new Node(name);
        n.parent = parent;
        n.layer = Layers.Enum.UI_2D;
        n.setPosition(x, y, 0);
        const ut = n.addComponent(UITransform);
        ut.setContentSize(370, Math.round(size * 1.5));
        const l = n.addComponent(Label);
        l.string = text;
        l.fontSize = size;
        l.lineHeight = Math.round(size * 1.3);
        l.color = new Color(rgba[0], rgba[1], rgba[2], rgba[3]);
        l.horizontalAlign = Label.HorizontalAlign.CENTER;
        l.verticalAlign = Label.VerticalAlign.CENTER;
        return l;
    }

    private async boot(): Promise<void> {
        this.phase = 'loading';
        this.tracker.emit('ad_loaded', { platform: this.bridge.platform }, true);
        try {
            await this.loader.preload(() => {
                // loading 中：hint 显示进度
                if (this.hintLabel) this.hintLabel.string = `加载中 ${Math.round(this.loader.progress * 100)}%`;
            });
            this.sim.loaded();
            this.phase = 'ready';
            this.stats.start();
            this.stats.markInteractive();
            // 自动演示模式（?auto=success|fail|timeout）：加载完自动开始
            if (this.autoMode && !this.shotMode) {
                this.beginPlay();
            }
            // 试玩截图辅助：?shot=playing / ?shot=cta
            if (this.shotMode === 'playing') {
                this.beginPlay();
                for (let i = 0; i < 130; i++) {
                    this.autoInput();
                    this.sim.update(1 / 60);
                }
                this.syncWorld();
                this.applyShotMode('playing');
            } else if (this.shotMode === 'cta') {
                this.sim.loaded();
                this.sim.start();
                (this.sim as any).score = GAME_CONFIG.target;
                (this.sim as any).state = 'finished';
                (this.sim as any).result = 'success';
                (this.sim as any).timeLeft = 6.4;
                this.phase = 'finished';
                this.showFinishedUI();
            }
            this.renderUI();
        } catch (e) {
            this.initErrors.push('boot:' + String(e));
            this.tracker.emit('ad_error', { message: String(e) }, true);
            if (this.hintLabel) this.hintLabel.string = '加载失败：' + String(e);
        }
    }

    private applyShotMode(mode: string): void {
        // 冻结时间推进，保证截图状态稳定
        if (mode === 'playing') {
            const keep = this.sim.snapshot();
            (globalThis as any).__SHOT_FREEZE__ = keep;
        }
    }

    private onTouchStart(e: EventTouch): void {
        const loc = e.getUILocation();
        const vs = view.getVisibleSize();
        const nx = (loc.x / Math.max(1, vs.width)) * 2 - 1;
        if (!this.firstTapSent) {
            this.firstTapSent = true;
            this.tracker.emit('tap', { nx: Number(nx.toFixed(2)) }, false);
        }
        if (this.phase === 'ready') {
            this.beginPlay();
            return;
        }
        if (this.phase === 'playing') {
            this.pointerActive = true;
            this.sim.inputX = Math.max(-1, Math.min(1, nx));
            this.sim.setInput(this.sim.inputX);
        }
    }

    private onTouchMove(e: EventTouch): void {
        if (this.phase !== 'playing') return;
        const loc = e.getUILocation();
        const vs = view.getVisibleSize();
        const nx = (loc.x / Math.max(1, vs.width)) * 2 - 1;
        this.sim.inputX = Math.max(-1, Math.min(1, nx));
        this.sim.setInput(this.sim.inputX);
    }

    private onTouchEnd(): void {
        this.pointerActive = false;
    }

    private beginPlay(): void {
        this.sim.start();
        this.phase = 'playing';
        this.tracker.emit('ad_start', { platform: this.bridge.platform }, true);
        this.hintLabel.string = '左右拖动移动收集器';
        this.resultLabel.string = '';
        this.ctaNode.active = false;
    }

    private onCtaClick(e: EventTouch): void {
        if (e && (e as any).propagationStopped !== undefined) (e as any).propagationStopped = true;
        if (this.phase !== 'finished' && this.phase !== 'cta') return;
        this.performCta();
    }

    private autoInput(): void {
        if (this.autoMode === 'fail') {
            this.sim.inputX = -1.5;
            return;
        }
        if (this.autoMode === 'timeout' && this.sim.score >= 6) {
            let lowest: any = null;
            for (const b of this.sim.balls) {
                if (!b.caught && b.y > -4.2 && (!lowest || b.y < lowest.y)) lowest = b;
            }
            this.sim.inputX = lowest ? (lowest.x >= 0 ? -1.5 : 1.5) : 0;
            return;
        }
        let target: any = null;
        for (const b of this.sim.balls) {
            if (!b.caught && b.y > -4.2 && (!target || b.y < target.y)) target = b;
        }
        this.sim.setInput(target ? Math.max(-1, Math.min(1, target.x / GAME_CONFIG.fieldHalfWidth)) : 0);
    }

    update(dt: number): void {
        if (this.phase === 'boot' || this.phase === 'loading') return;
        this.stats.tick(dt);
        if ((globalThis as any).__SHOT_FREEZE__ && this.shotMode === 'playing') {
            // 截图模式保持在刚推进到的试玩帧
            this.renderUI();
            return;
        }
        if (this.phase === 'playing') {
            if (this.autoMode) this.autoInput();
            this.sim.update(dt * this.fastMul);
            // 进度事件
            const pct = Math.round((this.sim.score / GAME_CONFIG.target) * 100);
            for (const m of this.tracker.emitProgress(pct)) {
                this.bridge.trackEvent('progress', { percent: m });
            }
            this.syncWorld();
            if (this.sim.state === 'finished') {
                this.onFinished();
            }
        }
        this.renderUI();
    }

    private onFinished(): void {
        this.phase = 'finished';
        const result = this.sim.result;
        this.tracker.emit('ad_complete', { result, score: this.sim.score, timeLeft: Number(this.sim.timeLeft.toFixed(1)) }, true);
        for (const m of this.tracker.emitProgress(100)) {
            this.bridge.trackEvent('progress', { percent: m });
        }
        this.showFinishedUI();
        if (this.autoMode) {
            setTimeout(() => {
                if (this.phase === 'finished') this.performCta();
            }, 400);
        }
    }

    /** CTA 点击的公共路径：埋点 cta_click → 平台桥接 openStore → 状态 cta */
    private performCta(): void {
        if (this.phase !== 'finished' && this.phase !== 'cta') return;
        if (this.phase === 'cta') return;
        this.tracker.emit('cta_click', { platform: this.bridge.platform }, true);
        this.bridge.openStore('https://example.com/energy-catch');
        this.bridge.trackEvent('cta_click', { platform: this.bridge.platform });
        this.sim.clickCta();
        this.phase = 'cta';
        this.ctaLabel.string = '已跳转商店 ✓';
        this.hintLabel.string = '试玩完成 · 感谢体验';
    }

    private showFinishedUI(): void {
        const r = this.sim.result || 'success';
        const map: Record<string, string> = {
            success: '挑战成功！',
            fail: '差一点，再试一次？',
            timeout: '时间到！',
        };
        this.resultLabel.string = `${map[r]}  得分 ${this.sim.score}/${GAME_CONFIG.target}`;
        this.hintLabel.string = '点击下方按钮下载完整版游戏';
        this.ctaNode.active = true;
        this.ctaLabel.string = '立即下载';
    }

    private syncWorld(): void {
        try {
            if (this.collector) this.collector.setPosition(this.sim.collectorX, GAME_CONFIG.collectorY, 0);
            // 移除已消失的球
            const alive = new Set<number>();
            for (const b of this.sim.balls) {
                alive.add(b.id);
                let node = this.ballNodes.get(b.id);
                if (!node) {
                    node = new Node('Ball_' + b.id);
                    node.parent = this.worldRoot;
                    const mr = node.addComponent(MeshRenderer);
                    mr.mesh = this.sphereMesh;
                    if (this.matBall) mr.setSharedMaterial(this.matBall, 0);
                    this.ballNodes.set(b.id, node);
                }
                node.setPosition(b.x, b.y, 0);
                node.active = !b.caught;
            }
            const deadIds: number[] = [];
            this.ballNodes.forEach((_n, id) => {
                if (!alive.has(id)) deadIds.push(id);
            });
            for (const id of deadIds) {
                const n = this.ballNodes.get(id);
                if (n) n.destroy();
                this.ballNodes.delete(id);
            }
            if (this.boneParticles) {
                // 有球被接住时脉冲一下（简化：每帧小角速度由组件 update 驱动）
                void this.boneParticles;
            }
        } catch (e) {
            if (this.initErrors.length < 10) this.initErrors.push('sync:' + String(e));
        }
    }

    private renderUI(): void {
        try {
            const pct = Math.max(0, Math.min(1, this.sim.score / GAME_CONFIG.target));
            const scoreText = `得分 ${this.sim.score} / ${GAME_CONFIG.target}`;
            if (scoreText !== this.lastScoreText) {
                this.lastScoreText = scoreText;
                this.scoreLabel.string = scoreText;
            }
            const timeText = `剩余 ${this.sim.timeLeft.toFixed(1)}s`;
            if (timeText !== this.lastTimeText) {
                this.lastTimeText = timeText;
                this.timeLabel.string = timeText;
            }
            const pctInt = Math.round(pct * 100);
            if (this.progressG && pctInt !== this.lastPctInt) {
                this.lastPctInt = pctInt;
                this.progressG.clear();
                this.progressG.fillColor = new Color(51, 65, 85, 255);
                this.progressG.rect(-150, -7, 300, 14);
                this.progressG.fill();
                if (pctInt > 0) {
                    this.progressG.fillColor = new Color(250, 204, 21, 255);
                    this.progressG.rect(-150, -7, 300 * (pctInt / 100), 14);
                    this.progressG.fill();
                }
            }
            if (this.lastUiPhase !== this.phase) {
                this.lastUiPhase = this.phase;
                if (this.phase === 'ready') {
                    this.hintLabel.string = '点击屏幕开始';
                    this.resultLabel.string = '';
                    this.ctaNode.active = false;
                } else if (this.phase === 'playing') {
                    this.resultLabel.string = '';
                    this.ctaNode.active = false;
                }
            }
        } catch (e) {
            if (this.initErrors.length < 10) this.initErrors.push('ui:' + String(e));
        }
    }
}