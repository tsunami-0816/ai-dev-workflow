import { _decorator, Component, Node, Vec3, tween, MeshRenderer, utils, primitives, Material, Color } from 'cc';
const { ccclass } = _decorator;

/** 3 段骨架节点链（底座 → 臂 → 手）代码驱动 + 粒子节点（ParticleSystem 由 GameController 可选挂载） */
@ccclass('BoneParticles')
export class BoneParticles extends Component {
    private base!: Node;
    private arm!: Node;
    private hand!: Node;
    private t = 0;
    private swirl: Node | null = null;

    onLoad(): void {
        this.base = new Node('BoneBase');
        this.base.parent = this.node;
        this.base.setPosition(0, 0, 0);

        this.arm = new Node('BoneArm');
        this.arm.parent = this.base;
        this.arm.setPosition(0, 0.32, 0);

        this.hand = new Node('BoneHand');
        this.hand.parent = this.arm;
        this.hand.setPosition(0, 0.34, 0);

        // 用一个小的发光球作为手节点，让骨骼链可见
        try {
            const handMesh = new Node('BoneHandMesh');
            handMesh.parent = this.hand;
            const mr = handMesh.addComponent(MeshRenderer);
            mr.mesh = utils.MeshUtils.createMesh(primitives.sphere(0.14, { segments: 10 }));
            const mat = new Material();
            mat.initialize({ effectName: 'builtin-unlit' });
            mat.setProperty('mainColor', new Color(250, 204, 21, 255));
            mr.setSharedMaterial(mat, 0);
        } catch (e) {
            // 视觉附件失败不影响骨骼节点链本身
        }
        this.buildSwirl();
    }

    private buildSwirl(): void {
        try {
            const swirl = new Node('SwirlParticles');
            swirl.parent = this.node;
            swirl.setPosition(0, 0, 0);
            this.swirl = swirl;
        } catch (e) {
            this.swirl = null;
        }
    }

    /** 被收集时触发的粒子爆发（节点缩放 + 透明度脉冲；若 ParticleSystem 可用则由外部驱动） */
    burst(): void {
        if (!this.swirl) return;
        this.swirl.setScale(0.6, 0.6, 0.6);
        tween(this.swirl)
            .to(0.28, { scale: new Vec3(1.5, 1.5, 1.5) })
            .to(0.12, { scale: new Vec3(1, 1, 1) })
            .start();
    }

    update(dt: number): void {
        this.t += dt;
        // 代码驱动：底座慢转、臂摆动、手缩放（不是美术 K 帧）
        this.base.setRotationFromEuler(0, 0, Math.sin(this.t * 2.1) * 18);
        this.arm.setRotationFromEuler(0, 0, Math.sin(this.t * 3.4) * 34);
        const s = 1 + Math.sin(this.t * 5.2) * 0.12;
        this.hand.setScale(s, s, s);
        if (this.swirl) {
            this.swirl.setRotationFromEuler(0, 0, this.t * 90);
        }
    }
}