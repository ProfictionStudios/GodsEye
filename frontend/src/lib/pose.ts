// RGB Mocap: MediaPipe Pose Landmarker (Apache-2.0) running in the browser on the GPU, served locally (WASM in /mediapipe-wasm, models from
// /api/mocap/models), plus a live retargeter that poses a character's skeleton in three.js from the landmarks (same method as the Blender
// retargeter in backend/app/anim/blender_mocap.py, which bakes the final animation).
import * as THREE from "three";
import { FilesetResolver, PoseLandmarker } from "@mediapipe/tasks-vision";

export type ModelKind = "heavy" | "full" | "lite";
export type Delegate = "GPU" | "CPU";
export type Frame = { world: number[][] | null; image: number[][] | null; t: number };   // world 33 x [x,y,z,vis]; image 33 x [u,v,vis]
export const MP_VERSION = "1.2.2";
export const CONNECTIONS: [number, number][] = [[11, 12], [11, 13], [13, 15], [12, 14], [14, 16], [11, 23], [12, 24], [23, 24], [23, 25], [25, 27],
  [27, 29], [29, 31], [27, 31], [24, 26], [26, 28], [28, 30], [30, 32], [28, 32], [15, 17], [15, 19], [17, 19], [16, 18], [16, 20], [18, 20], [0, 7], [0, 8], [9, 10]];

let fileset: Awaited<ReturnType<typeof FilesetResolver.forVisionTasks>> | null = null;

/** Creates a landmarker; falls back from GPU to CPU when WebGL is not available, and says which one it got. */
export async function createLandmarker(kind: ModelKind, delegate: Delegate, numPoses = 2, mode: "VIDEO" | "IMAGE" = "VIDEO") {
  fileset ??= await FilesetResolver.forVisionTasks("/mediapipe-wasm");
  const make = (d: Delegate) => PoseLandmarker.createFromOptions(fileset!, {
    baseOptions: { modelAssetPath: `/api/mocap/models/pose_landmarker_${kind}.task`, delegate: d },
    runningMode: mode, numPoses, minPoseDetectionConfidence: 0.5, minPosePresenceConfidence: 0.5, minTrackingConfidence: 0.5,
  });
  try { return { lm: await make(delegate), delegate, model: `MediaPipe Pose Landmarker (${kind}) ${MP_VERSION}, ${delegate} in the browser` }; }
  catch (e) {
    if (delegate === "CPU") throw e;
    return { lm: await make("CPU"), delegate: "CPU" as Delegate, model: `MediaPipe Pose Landmarker (${kind}) ${MP_VERSION}, CPU in the browser (GPU unavailable)` };
  }
}

type Res = { landmarks: { x: number; y: number; z: number; visibility?: number }[][]; worldLandmarks: { x: number; y: number; z: number; visibility?: number }[][] };

/** Picks one person: the one nearest the last chosen hip position, else the largest. */
export function pickPerson(r: Res, target: { x: number; y: number } | null): number {
  if (!r.landmarks.length) return -1;
  let best = 0, bestV = -Infinity;
  r.landmarks.forEach((lm, i) => {
    const hx = (lm[23].x + lm[24].x) / 2, hy = (lm[23].y + lm[24].y) / 2;
    const xs = lm.map((p) => p.x), ys = lm.map((p) => p.y);
    const area = (Math.max(...xs) - Math.min(...xs)) * (Math.max(...ys) - Math.min(...ys));
    const v = target ? -Math.hypot(hx - target.x, hy - target.y) : area;
    if (v > bestV) { bestV = v; best = i; }
  });
  return best;
}

export function toFrame(r: Res, i: number, t: number): Frame {
  if (i < 0 || !r.worldLandmarks[i]) return { world: null, image: null, t };
  return {
    t,
    world: r.worldLandmarks[i].map((p) => [p.x, p.y, p.z, p.visibility ?? 1]),
    image: r.landmarks[i].map((p) => [p.x, p.y, p.visibility ?? 1]),
  };
}

export function hipCenter(f: Frame) {
  return f.image ? { x: (f.image[23][0] + f.image[24][0]) / 2, y: (f.image[23][1] + f.image[24][1]) / 2 } : null;
}

/** Draws every detected person (the chosen one highlighted) over a video. */
export function draw2D(ctx: CanvasRenderingContext2D, r: Res | null, chosen: number, w: number, h: number) {
  ctx.clearRect(0, 0, w, h);
  if (!r) return;
  r.landmarks.forEach((lm, pi) => {
    const on = pi === chosen;
    ctx.lineWidth = on ? 3 : 1.5;
    for (const [a, b] of CONNECTIONS) {
      const va = lm[a].visibility ?? 1, vb = lm[b].visibility ?? 1;
      ctx.strokeStyle = on ? `rgba(${Math.round(255 * (1 - Math.min(va, vb)))},${Math.round(200 * Math.min(va, vb) + 55)},120,0.95)` : "rgba(160,160,160,0.6)";
      ctx.beginPath(); ctx.moveTo(lm[a].x * w, lm[a].y * h); ctx.lineTo(lm[b].x * w, lm[b].y * h); ctx.stroke();
    }
    if (on) for (const p of lm) { ctx.fillStyle = (p.visibility ?? 1) > 0.5 ? "#e8b04a" : "#d05050"; ctx.fillRect(p.x * w - 2.5, p.y * h - 2.5, 5, 5); }
  });
}

/** Tracks one person through a video file (frame-exact seeking) without showing it; used for several cameras. */
export async function trackVideo(src: string, o: { model: ModelKind; delegate: Delegate; persons: number; fps: number },
  onProgress: (i: number, n: number, rate: number) => void, stopped: () => boolean) {
  const v = document.createElement("video");
  v.muted = true; v.playsInline = true; v.preload = "auto"; v.src = src;
  await new Promise<void>((res, rej) => { v.onloadeddata = () => res(); v.onerror = () => rej(new Error("the browser cannot decode this video (convert it to MP4)")); });
  const lmk = await createLandmarker(o.model, o.delegate, o.persons, "VIDEO");
  const n = Math.max(1, Math.floor(v.duration * o.fps));
  const frames: Frame[] = [];
  let target: { x: number; y: number } | null = null;
  const t0 = performance.now();
  try {
    for (let i = 0; i < n && !stopped(); i++) {
      const t = i / o.fps;
      await new Promise<void>((res) => { v.addEventListener("seeked", () => res(), { once: true }); v.currentTime = Math.min(t, v.duration - 1e-3); });
      const r = lmk.lm.detectForVideo(v, Math.round(t * 1000) + 1) as any;
      const f = toFrame(r, pickPerson(r, target), t * 1000);
      if (f.world) target = hipCenter(f);
      frames.push(f);
      if (i % 3 === 0) onProgress(i + 1, n, (i + 1) / ((performance.now() - t0) / 1000));
    }
  } finally { lmk.lm.close(); }
  return { frames, size: [v.videoWidth, v.videoHeight] as [number, number], model: lmk.model };
}

/** Resamples timestamped frames (webcam) to a constant frame rate; frames without a person stay null. */
export function resample(frames: Frame[], fps: number): Frame[] {
  if (!frames.length) return [];
  const t0 = frames[0].t, t1 = frames[frames.length - 1].t;
  const out: Frame[] = [];
  let j = 0;
  for (let t = t0; t <= t1 + 1e-6; t += 1000 / fps) {
    while (j < frames.length - 2 && frames[j + 1].t < t) j++;
    const a = frames[j], b = frames[Math.min(frames.length - 1, j + 1)];
    if (!a.world || !b.world || !a.image || !b.image) { out.push({ ...(Math.abs(a.t - t) < Math.abs(b.t - t) ? a : b), t }); continue; }
    const w = b.t > a.t ? Math.min(1, Math.max(0, (t - a.t) / (b.t - a.t))) : 0;
    const mix = (p: number[][], q: number[][]) => p.map((v, k) => v.map((x, d) => (d === v.length - 1 ? Math.min(x, q[k][d]) : x * (1 - w) + q[k][d] * w)));
    out.push({ t, world: mix(a.world, b.world), image: mix(a.image, b.image) });
  }
  return out;
}

// ------------------------------------------------------------------ bone roles (same table as backend/app/anim/rig_names.py)
const SIDE: Record<string, string[]> = {
  thigh: ["{L}upleg", "thigh_{l}", "thigh.{l}", "{l}_thigh", "{L}upperleg", "upperleg.{l}", "upperleg_{l}", "{l}_upperleg", "{L}thigh", "{l}thigh"],
  shin: ["{L}leg", "calf_{l}", "shin.{l}", "{l}_calf", "{L}lowerleg", "lowerleg.{l}", "lowerleg_{l}", "{l}_shin", "{l}_lowerleg", "{L}knee", "{l}calf", "{L}calf"],
  foot: ["{L}foot", "foot_{l}", "foot.{l}", "{l}_foot", "{l}foot"],
  toe: ["{L}toebase", "ball_{l}", "toe.{l}", "{l}_toe", "toes_{l}", "{L}toe", "toe_{l}", "{l}toe0", "{L}toes", "{l}_ball"],
  clavicle: ["{L}shoulder", "clavicle_{l}", "shoulder.{l}", "{l}_clavicle", "{l}clavicle", "{L}clavicle", "{l}_shoulder"],
  upperarm: ["{L}arm", "upperarm_{l}", "upper_arm.{l}", "{l}_upperarm", "{L}upperarm", "arm_{l}", "upperarm.{l}", "{l}upperarm", "{l}_arm"],
  forearm: ["{L}forearm", "lowerarm_{l}", "forearm.{l}", "{l}_forearm", "{L}lowerarm", "lowerarm.{l}", "{l}forearm", "{l}_lowerarm", "forearm_{l}"],
  hand: ["{L}hand", "hand_{l}", "hand.{l}", "{l}_hand", "{l}hand"],
};
export const NAMES: Record<string, string[]> = {
  hips: ["hips", "pelvis", "hip", "root_pelvis", "bip01pelvis", "bip001pelvis"], spine: ["spine", "spine_01", "spine.001", "spine1", "spine01", "spine_1"],
  neck: ["neck", "neck_01", "neck.001", "neck1", "neck01", "neck_1"], head: ["head", "head_01"],
};
for (const [k, pats] of Object.entries(SIDE)) for (const [s, L, l] of [["l", "left", "l"], ["r", "right", "r"]]) NAMES[`${s}_${k}`] = pats.map((p) => p.replaceAll("{L}", L).replaceAll("{l}", l));
const PREFIXES = ["mixamorig:", "mixamorig1:", "mixamorig_", "mixamorig1_", "def-", "orig_", "bip01", "bip001", "armature|", "cc_base_"];
export function normName(n: string) {
  let x = n.toLowerCase().replaceAll(" ", "");
  for (const p of PREFIXES) if (x.startsWith(p)) x = x.slice(p.length);
  if (x.includes("|") || x.includes(":")) x = x.split(/[|:]/).pop()!;
  return x;
}
export function findRoles(bones: THREE.Bone[]): Record<string, THREE.Bone | undefined> {
  const out: Record<string, THREE.Bone | undefined> = {};
  for (const [role, want] of Object.entries(NAMES)) {
    out[role] = bones.find((b) => want.includes(normName((b.userData?.name as string) || b.name)))
      ?? bones.find((b) => want.map((w) => w.replace(/[.:]/g, "")).includes(normName(b.name)));   // three.js strips "." and ":" from node names
  }
  return out;
}

// ------------------------------------------------------------------ live retargeter
const v3 = () => new THREE.Vector3();
function frameOf(x: THREE.Vector3, up: THREE.Vector3) {
  const X = x.clone().normalize();
  const Y = up.clone().sub(X.clone().multiplyScalar(up.dot(X)));
  if (Y.lengthSq() < 1e-10) return null;
  Y.normalize();
  const Z = X.clone().cross(Y);
  return new THREE.Matrix4().makeBasis(X, Y, Z);
}
const MP = { l_shoulder: 11, r_shoulder: 12, l_elbow: 13, r_elbow: 14, l_wrist: 15, r_wrist: 16, l_hip: 23, r_hip: 24, l_knee: 25, r_knee: 26,
  l_ankle: 27, r_ankle: 28, l_toe: 31, r_toe: 32, l_eye: 2, r_eye: 5 } as const;

export class Retargeter {
  roles: Record<string, THREE.Bone | undefined>;
  missing: string[];
  private rest = new Map<THREE.Bone, THREE.Quaternion>();
  private restPos = new Map<THREE.Bone, THREE.Vector3>();
  private restHipsWorld = v3();
  private Fh!: THREE.Matrix4; private Fc!: THREE.Matrix4;
  private yaw = new THREE.Quaternion();
  private spine: THREE.Bone[] = []; private neck: THREE.Bone[] = [];
  private feet: THREE.Bone[] = [];
  private floorY = 0;

  constructor(private root: THREE.Object3D) {
    const bones: THREE.Bone[] = [];
    root.traverse((o) => { if ((o as THREE.Bone).isBone) bones.push(o as THREE.Bone); });
    this.roles = findRoles(bones);
    this.missing = ["hips", "l_thigh", "l_shin", "r_thigh", "r_shin", "l_upperarm", "l_forearm", "r_upperarm", "r_forearm"].filter((r) => !this.roles[r]);
    for (const b of bones) { this.rest.set(b, b.quaternion.clone()); this.restPos.set(b, b.position.clone()); }
    if (this.missing.length) return;
    root.updateWorldMatrix(true, true);
    const R = this.roles as Record<string, THREE.Bone>;
    const wp = (b: THREE.Bone) => b.getWorldPosition(v3());
    const lh = wp(R.l_thigh), rh = wp(R.r_thigh), ls = wp(R.l_upperarm), rs = wp(R.r_upperarm);
    const up = ls.clone().add(rs).multiplyScalar(0.5).sub(lh.clone().add(rh).multiplyScalar(0.5));
    this.Fh = frameOf(lh.clone().sub(rh), up)!; this.Fc = frameOf(ls.clone().sub(rs), up)!;
    const front = new THREE.Vector3().setFromMatrixColumn(this.Fh, 2); front.y = 0; front.normalize();
    this.yaw.setFromUnitVectors(new THREE.Vector3(0, 0, 1), front);   // the track's performer faces +Z
    const anc = (b: THREE.Object3D) => { const a: THREE.Object3D[] = []; let p = b.parent; while (p) { a.push(p); p = p.parent; } return a; };
    const la = anc(R.l_upperarm), ra = new Set(anc(R.r_upperarm));
    const chest = la.find((x) => ra.has(x) && (x as THREE.Bone).isBone) as THREE.Bone | undefined;
    if (chest) { const ch = [chest, ...anc(chest)]; const i = ch.indexOf(R.hips); this.spine = i > 0 ? (ch.slice(0, i).reverse() as THREE.Bone[]) : []; }
    if (R.head && chest) { const h = anc(R.head); const i = h.indexOf(chest); this.neck = i > 0 ? (h.slice(0, i).reverse() as THREE.Bone[]) : []; }
    this.feet = ["l_foot", "r_foot", "l_toe", "r_toe"].map((r) => this.roles[r]).filter(Boolean) as THREE.Bone[];
    this.floorY = Math.min(...(this.feet.length ? this.feet : [R.l_shin, R.r_shin]).map((b) => wp(b).y));
    this.restHipsWorld = wp(R.hips);
  }

  reset() { for (const [b, q] of this.rest) b.quaternion.copy(q); for (const [b, p] of this.restPos) b.position.copy(p); }

  private setWorldQuat(b: THREE.Bone, q: THREE.Quaternion) {
    b.parent!.updateWorldMatrix(true, false);
    const pq = b.parent!.getWorldQuaternion(new THREE.Quaternion());
    b.quaternion.copy(pq.invert().multiply(q));
    b.updateWorldMatrix(false, true);
  }

  /** Poses the skeleton from one frame of MediaPipe world landmarks (person's own left / right); false when the torso is not visible. */
  apply(world: number[][] | null, minVis = 0.3): boolean {
    this.reset();
    if (this.missing.length || !world) return false;
    const P: Record<string, THREE.Vector3 | null> = {};
    for (const [k, i] of Object.entries(MP)) {
      const p = world[i];
      P[k] = p && p[3] >= minVis ? new THREE.Vector3(p[0], -p[1], -p[2]).applyQuaternion(this.yaw) : null;   // MediaPipe -> three.js (Y up)
    }
    const R = this.roles as Record<string, THREE.Bone>;
    if (!P.l_hip || !P.r_hip || !P.l_shoulder || !P.r_shoulder) return false;
    const hm = P.l_hip.clone().add(P.r_hip).multiplyScalar(0.5), sm = P.l_shoulder.clone().add(P.r_shoulder).multiplyScalar(0.5);
    const up = sm.clone().sub(hm);
    const Fh = frameOf(P.l_hip.clone().sub(P.r_hip), up), Fc = frameOf(P.l_shoulder.clone().sub(P.r_shoulder), up);
    if (!Fh || !Fc) return false;
    const qh = new THREE.Quaternion().setFromRotationMatrix(Fh.clone().multiply(this.Fh.clone().invert()));
    const qc = new THREE.Quaternion().setFromRotationMatrix(Fc.clone().multiply(this.Fc.clone().invert()));
    this.root.updateWorldMatrix(true, true);
    const restWorld = (b: THREE.Bone) => { const q = new THREE.Quaternion(); b.getWorldQuaternion(q); return q; };
    const rw = new Map<THREE.Bone, THREE.Quaternion>();
    for (const b of [R.hips, ...this.spine, ...this.neck, ...(R.head ? [R.head] : [])]) rw.set(b, restWorld(b));
    this.setWorldQuat(R.hips, qh.clone().multiply(rw.get(R.hips)!));
    this.spine.forEach((b, i) => this.setWorldQuat(b, qh.clone().slerp(qc, (i + 1) / this.spine.length).multiply(rw.get(b)!)));
    if (R.head && P.l_eye && P.r_eye) {
      const nose = world[0], mouth = [9, 10].map((i) => world[i]);
      if (nose && mouth[0] && mouth[1]) {
        const mo = new THREE.Vector3((mouth[0][0] + mouth[1][0]) / 2, -(mouth[0][1] + mouth[1][1]) / 2, -(mouth[0][2] + mouth[1][2]) / 2).applyQuaternion(this.yaw);
        const em = P.l_eye.clone().add(P.r_eye).multiplyScalar(0.5);
        const Fhd = frameOf(P.l_eye.clone().sub(P.r_eye), em.sub(mo));
        if (Fhd) {
          const qhd = new THREE.Quaternion().setFromRotationMatrix(Fhd.multiply(this.Fc.clone().invert()));
          this.neck.forEach((b, i) => this.setWorldQuat(b, qc.clone().slerp(qhd, (i + 1) / (this.neck.length + 1)).multiply(rw.get(b)!)));
          this.setWorldQuat(R.head, qhd.clone().multiply(rw.get(R.head)!));
        }
      }
    }
    const aims: [string, string, string, string | null][] = [];
    for (const s of ["l", "r"]) aims.push([`${s}_upperarm`, `${s}_shoulder`, `${s}_elbow`, `${s}_forearm`], [`${s}_forearm`, `${s}_elbow`, `${s}_wrist`, `${s}_hand`],
      [`${s}_thigh`, `${s}_hip`, `${s}_knee`, `${s}_shin`], [`${s}_shin`, `${s}_knee`, `${s}_ankle`, `${s}_foot`], [`${s}_foot`, `${s}_ankle`, `${s}_toe`, `${s}_toe`]);
    for (const [role, j0, j1, child] of aims) {
      const b = R[role], c = child ? R[child] : undefined;
      if (!b || !c || !P[j0] || !P[j1] || c === b) continue;
      b.updateWorldMatrix(true, true);
      const cur = c.getWorldPosition(v3()).sub(b.getWorldPosition(v3()));
      const want = P[j1]!.clone().sub(P[j0]!);
      if (cur.lengthSq() < 1e-10 || want.lengthSq() < 1e-10) continue;
      const q = new THREE.Quaternion().setFromUnitVectors(cur.normalize(), want.normalize());
      this.setWorldQuat(b, q.multiply(b.getWorldQuaternion(new THREE.Quaternion())));
    }
    // feet on the floor
    this.root.updateWorldMatrix(true, true);
    const low = Math.min(...(this.feet.length ? this.feet : [R.l_shin, R.r_shin]).map((b) => b.getWorldPosition(v3()).y));
    const hw = R.hips.getWorldPosition(v3());
    hw.y += this.floorY - low;
    hw.x = this.restHipsWorld.x; hw.z = this.restHipsWorld.z;
    R.hips.position.copy(R.hips.parent!.worldToLocal(hw));
    R.hips.updateWorldMatrix(false, true);
    return true;
  }
}
