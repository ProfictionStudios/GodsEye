// three.js viewport for RGB Mocap: the character (posed live by the retargeter, or playing a baked animation), the raw 3D landmarks beside it,
// a floor grid, orbit controls.
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { CONNECTIONS, Retargeter } from "../../lib/pose";

export class MocapScene {
  renderer: THREE.WebGLRenderer;
  scene = new THREE.Scene();
  camera = new THREE.PerspectiveCamera(40, 1, 0.01, 200);
  controls: OrbitControls;
  char: THREE.Object3D | null = null;
  retarget: Retargeter | null = null;
  mixer: THREE.AnimationMixer | null = null;
  clips: THREE.AnimationClip[] = [];
  action: THREE.AnimationAction | null = null;
  playing = false;
  speed = 1;
  onTime: ((t: number, dur: number) => void) | null = null;
  private skel: THREE.LineSegments;
  private dots: THREE.Points;
  private clock = new THREE.Clock();
  private raf = 0;
  private ro: ResizeObserver;

  constructor(private el: HTMLElement) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    el.appendChild(this.renderer.domElement);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x404040, 2.2));
    const d = new THREE.DirectionalLight(0xffffff, 1.6); d.position.set(2, 4, 3); this.scene.add(d);
    const grid = new THREE.GridHelper(10, 20, 0x666666, 0x333333); this.scene.add(grid);
    this.camera.position.set(0, 1.3, 4.2);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.target.set(0, 0.95, 0);
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(CONNECTIONS.length * 6), 3));
    this.skel = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0xe8b04a }));
    const pg = new THREE.BufferGeometry(); pg.setAttribute("position", new THREE.BufferAttribute(new Float32Array(33 * 3), 3));
    this.dots = new THREE.Points(pg, new THREE.PointsMaterial({ color: 0xffffff, size: 0.035 }));
    this.skel.visible = this.dots.visible = false;
    this.scene.add(this.skel, this.dots);
    this.ro = new ResizeObserver(() => this.resize()); this.ro.observe(el);
    this.resize();
    const loop = () => {
      this.raf = requestAnimationFrame(loop);
      const dt = this.clock.getDelta();
      if (this.mixer && this.action && this.playing) {
        this.mixer.update(dt * this.speed);
        this.onTime?.(this.action.time, this.action.getClip().duration);
      }
      this.stepTrack(dt);
      this.controls.update();
      this.renderer.render(this.scene, this.camera);
    };
    loop();
  }

  resize() {
    const w = this.el.clientWidth || 300, h = this.el.clientHeight || 300;
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = "100%"; this.renderer.domElement.style.height = "100%";
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix();
    this.frame();
  }

  private bounds: { minY: number; h: number; w: number } = { minY: 0, h: 1.8, w: 2.2 };   // character + the landmark figure beside it
  /** Fits the character and the landmark figure in the view for the current aspect ratio. */
  frame() {
    const { minY, h, w } = this.bounds;
    const vf = THREE.MathUtils.degToRad(this.camera.fov) / 2;
    const hf = Math.atan(Math.tan(vf) * this.camera.aspect);
    const d = Math.max((h * 0.6) / Math.tan(vf), (w * 0.6) / Math.tan(hf));
    this.controls.target.set(-0.5, minY + h * 0.5, 0);
    this.camera.position.set(-0.5 + d * 0.15, minY + h * 0.6, d);
    this.controls.update();
  }

  async loadCharacter(url: string | null) {
    if (this.char) { this.scene.remove(this.char); this.char = null; }
    this.mixer = null; this.action = null; this.clips = []; this.retarget = null;
    if (!url) return;
    const gltf = await new GLTFLoader().loadAsync(url);
    this.char = gltf.scene;
    this.scene.add(gltf.scene);
    this.clips = gltf.animations;
    this.mixer = new THREE.AnimationMixer(gltf.scene);
    this.retarget = new Retargeter(gltf.scene);
    // frame the body: the skinned meshes' own bounds (stray props far below the feet are ignored by using the skeleton's feet as the floor)
    const box = new THREE.Box3();
    gltf.scene.traverse((o) => { if ((o as THREE.SkinnedMesh).isSkinnedMesh) box.expandByObject(o); });
    if (box.isEmpty()) box.setFromObject(gltf.scene);
    const h = Math.max(0.5, box.max.y - box.min.y), w = Math.max(0.5, box.max.x - box.min.x);
    this.bounds = { minY: box.min.y, h, w: w + 2.2 };
    this.frame();
  }

  /** Raw 3D landmarks (MediaPipe world, metres) drawn beside the character. */
  showLandmarks(world: number[][] | null, offsetX = -1.1) {
    const vis = !!world;
    this.skel.visible = this.dots.visible = vis;
    if (!world) return;
    const ly = Math.max(world[27][1], world[28][1], world[29][1], world[30][1], world[31][1], world[32][1]);   // lowest foot point (y down)
    const P = (i: number) => [world[i][0] + offsetX, ly - world[i][1], -world[i][2]];
    const a = this.skel.geometry.attributes.position as THREE.BufferAttribute;
    CONNECTIONS.forEach(([i, j], k) => { a.setXYZ(k * 2, ...(P(i) as [number, number, number])); a.setXYZ(k * 2 + 1, ...(P(j) as [number, number, number])); });
    a.needsUpdate = true;
    const d = this.dots.geometry.attributes.position as THREE.BufferAttribute;
    for (let i = 0; i < 33; i++) d.setXYZ(i, ...(P(i) as [number, number, number]));
    d.needsUpdate = true;
  }

  // ---- canonical track playback (any motion before it is baked: video, webcam, cameras, text); Blender axes -> three.js
  track: { joints: string[]; fps: number; frames: (number[] | null)[][]; root?: string } | null = null;
  private tTime = 0;
  private tLines: THREE.LineSegments | null = null;
  static PAIRS = [["l_hip", "r_hip"], ["l_shoulder", "r_shoulder"], ["l_hip", "l_knee"], ["l_knee", "l_ankle"], ["l_ankle", "l_toe"], ["l_ankle", "l_heel"],
    ["r_hip", "r_knee"], ["r_knee", "r_ankle"], ["r_ankle", "r_toe"], ["r_ankle", "r_heel"], ["l_shoulder", "l_elbow"], ["l_elbow", "l_wrist"], ["l_wrist", "l_hand"],
    ["r_shoulder", "r_elbow"], ["r_elbow", "r_wrist"], ["r_wrist", "r_hand"], ["pelvis", "spine"], ["spine", "spine2"], ["spine2", "chest"], ["chest", "neck"],
    ["neck", "head"], ["neck", "l_collar"], ["neck", "r_collar"], ["l_collar", "l_shoulder"], ["r_collar", "r_shoulder"], ["nose", "l_eye"], ["nose", "r_eye"],
    ["l_eye", "l_ear"], ["r_eye", "r_ear"]];
  private tPairs: [number, number][] = [];

  playTrack(t: MocapScene["track"], offsetX = -1.1) {
    if (this.tLines) { this.scene.remove(this.tLines); this.tLines = null; }
    this.track = t;
    this.tTime = 0;
    if (!t) return;
    this.action?.stop(); this.action = null;
    this.retarget?.reset();
    const ix = new Map(t.joints.map((j, i) => [j, i]));
    const has = (j: string) => ix.has(j);
    let pairs = MocapScene.PAIRS.filter(([a, b]) => has(a) && has(b));
    if (!has("pelvis")) pairs = [...pairs, ["l_hip", "l_shoulder"], ["r_hip", "r_shoulder"]];
    this.tPairs = pairs.map(([a, b]) => [ix.get(a)!, ix.get(b)!]);
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(new Float32Array(this.tPairs.length * 6), 3));
    this.tLines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: 0x6fc3ff }));
    this.tLines.position.x = offsetX;
    this.scene.add(this.tLines);
    this.playing = true;
    this.drawTrack();
  }

  private drawTrack() {
    const t = this.track;
    if (!t || !this.tLines) return;
    const n = t.frames.length;
    const i = Math.min(n - 1, Math.max(0, Math.floor(this.tTime * t.fps)));
    const fr = t.frames[i];
    const a = this.tLines.geometry.attributes.position as THREE.BufferAttribute;
    let lift = 0;
    if (t.root !== "absolute") {   // one camera: hip-centred, stand the lowest point on the floor
      const zs = fr.filter(Boolean).map((p) => p![2]);
      lift = zs.length ? -Math.min(...zs) : 0;
    }
    this.tPairs.forEach(([p, q], k) => {
      const P = fr[p], Q = fr[q];
      if (!P || !Q) { a.setXYZ(k * 2, 0, -99, 0); a.setXYZ(k * 2 + 1, 0, -99, 0); return; }
      a.setXYZ(k * 2, P[0], P[2] + lift, -P[1]); a.setXYZ(k * 2 + 1, Q[0], Q[2] + lift, -Q[1]);
    });
    a.needsUpdate = true;
    this.onTime?.(this.tTime, (n - 1) / t.fps);
  }

  stepTrack(dt: number) {
    if (!this.track || !this.playing) return;
    const d = (this.track.frames.length - 1) / this.track.fps;
    this.tTime = d > 0 ? (this.tTime + dt * this.speed) % d : 0;
    this.drawTrack();
  }

  /** Live: poses the character from one frame; returns false (character back at rest) when there is no usable torso. */
  pose(world: number[][] | null) {
    if (this.track) this.playTrack(null);
    if (this.action) { this.action.stop(); this.action = null; this.playing = false; }
    return this.retarget ? this.retarget.apply(world) : false;
  }

  play(name: string, loop = true) {
    this.playTrack(null);
    if (!this.mixer) return false;
    const clip = this.clips.find((c) => c.name === name) ?? this.clips[this.clips.length - 1];
    if (!clip) return false;
    this.retarget?.reset();
    this.mixer.stopAllAction();
    this.action = this.mixer.clipAction(clip);
    this.action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
    this.action.clampWhenFinished = true;
    this.action.reset().play();
    this.playing = true;
    return clip.name;
  }

  setTime(t: number) {
    if (this.track) { this.tTime = t; this.drawTrack(); return; }
    if (!this.mixer || !this.action) return;
    this.action.time = t; this.mixer.update(0);
    this.onTime?.(t, this.action.getClip().duration);
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.controls.dispose();
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
