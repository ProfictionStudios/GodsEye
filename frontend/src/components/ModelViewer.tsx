import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { TransformControls } from "three/examples/jsm/controls/TransformControls.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

export type Shading = "pbr" | "nonormal" | "base" | "clay" | "normals" | "orientation" | "xray";
export type WireMode = "off" | "overlay" | "only";
export type ViewDir = "persp" | "front" | "back" | "left" | "right" | "top" | "bottom";
export type Tool = "none" | "move" | "rotate" | "scale" | "pivot";
/** A part's transform in the model's own frame (glTF axes, relative to the model root). `shift` = how far its pivot moved, in its own frame. */
export interface PartState { position: number[]; quaternion: number[]; scale: number[]; shift: number[] }
export interface ViewerPart { name: string; state: PartState; triangles: number; vertices: number }
export interface ViewerInfo {
  triangles: number; vertices: number; meshes: number; materials: string[]; textures: { name: string; w: number; h: number; role: string }[]; size: number[];
  parts: ViewerPart[];
  /** meshes whose vertices all sit in (nearly) one point or are not finite: they draw nothing */
  collapsed?: string[];
}
interface Props {
  url: string | null; edgesUrl?: string | null; partEdges?: Record<string, number[]> | null; wire?: WireMode; shading?: Shading; grid?: boolean;
  autoRotate?: boolean; resetKey?: number; onInfo?: (i: ViewerInfo) => void; onLoading?: (pct: number | null, err?: string) => void; className?: string;
  interactive?: boolean; ortho?: boolean; view?: { dir: ViewDir; n: number }; selected?: string | null; onSelect?: (name: string | null) => void;
  hidden?: string[]; states?: Record<string, PartState>; tool?: Tool; onEdit?: (name: string, s: PartState) => void; overlayUrl?: string | null;
  pivotRequest?: { name: string; where: "center" | "bottom"; n: number } | null;
  /** draw the loaded model's whole bounding box */
  showBounds?: boolean;
  /** 0 = assembled; >0 moves every part away from the model centre (along centre -> part centre), restoring exactly at 0 */
  explode?: number;
}

const DIRS: Record<Exclude<ViewDir, "persp">, [number, number, number]> = {
  front: [0, 0, 1], back: [0, 0, -1], left: [-1, 0, 0], right: [1, 0, 0], top: [0, 1, 0.0001], bottom: [0, -1, 0.0001],
};

export default function ModelViewer({ url, edgesUrl = null, partEdges = null, wire = "off", shading = "pbr", grid = true, autoRotate = false, resetKey = 0,
  onInfo, onLoading, className = "", interactive = true, ortho = false, view, selected = null, onSelect, hidden, states, tool = "none", onEdit,
  overlayUrl = null, pivotRequest = null, showBounds = false, explode = 0 }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const S = useRef<any>({});
  const cb = useRef({ onSelect, onEdit });
  cb.current = { onSelect, onEdit };
  const [pct, setPct] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loadedKey, setLoadedKey] = useState(0);

  // scene setup / teardown
  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    el.appendChild(renderer.domElement);
    renderer.domElement.style.display = "block";
    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    const key = new THREE.DirectionalLight(0xffffff, 1.4); key.position.set(3, 6, 4); scene.add(key);
    const persp = new THREE.PerspectiveCamera(40, 1, 0.01, 1000);
    persp.position.set(1.6, 1.1, 2.2);
    const orthoCam = new THREE.OrthographicCamera(-1, 1, 1, -1, -100, 1000);
    const controls = new OrbitControls(persp, renderer.domElement);
    controls.enableDamping = true; controls.screenSpacePanning = true; controls.enabled = interactive;
    const gridHelper = new THREE.GridHelper(10, 40, 0x3a3a44, 0x1f1f26); (gridHelper.material as THREE.Material).transparent = true; (gridHelper.material as THREE.Material).opacity = 0.7;
    scene.add(gridHelper);
    const root = new THREE.Group(); scene.add(root);
    const tc = new TransformControls(persp, renderer.domElement);
    tc.setSize(0.8);
    const tcHelper = tc.getHelper(); scene.add(tcHelper);
    const pivotObj = new THREE.Object3D();
    const box = new THREE.BoxHelper(new THREE.Object3D(), 0xf5c542); box.visible = false; scene.add(box);
    const s: any = { renderer, scene, persp, orthoCam, cam: persp, controls, tc, tcHelper, pivotObj, box, gridHelper, root, loaded: null, home: null,
      parts: new Map<string, THREE.Mesh>(), orig: new Map<string, PartState>(), applied: new Map<string, number[]>(), edgeGeos: new Map<string, THREE.BufferGeometry>(),
      orthoHalf: 1, overlay: null };
    S.current = s;
    tc.addEventListener("dragging-changed", (e: any) => {
      controls.enabled = !e.value && interactive;
      if (e.value) return;
      const o: THREE.Object3D | undefined = (tc as any).object;
      if (!o) return;
      if (o === pivotObj) {   // pivot tool: the gizmo moved the pivot point, the mesh stays where it is
        const part: THREE.Mesh | undefined = s.pivotTarget;
        if (!part) return;
        const q = pivotObj.position.clone();
        commitPivot(s, part, q);
      } else if (o.name && s.parts.has(o.name)) {
        cb.current.onEdit?.(o.name, stateOf(s, o as THREE.Mesh));
      }
    });
    tc.addEventListener("objectChange", () => { if (s.box.visible) s.box.update(); });
    const resize = () => {
      const w = el.clientWidth || 1, h = el.clientHeight || 1;
      renderer.setSize(w, h, false); renderer.domElement.style.width = "100%"; renderer.domElement.style.height = "100%";
      persp.aspect = w / h; persp.updateProjectionMatrix();
      fitOrtho(s);
    };
    const ro = new ResizeObserver(resize); ro.observe(el); resize();
    // click (not drag) on a part selects it
    let down: { x: number; y: number } | null = null;
    const onDown = (e: PointerEvent) => { down = (tc as any).axis ? null : { x: e.clientX, y: e.clientY }; };
    const onUp = (e: PointerEvent) => {
      if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 4 || !s.parts.size) { down = null; return; }
      down = null;
      const r = renderer.domElement.getBoundingClientRect();
      const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
      const ray = new THREE.Raycaster(); ray.setFromCamera(ndc, s.cam);
      const hit = ray.intersectObjects([...s.parts.values()].filter((m: THREE.Mesh) => m.visible), false)[0];
      cb.current.onSelect?.(hit ? hit.object.name : null);
    };
    renderer.domElement.addEventListener("pointerdown", onDown);
    renderer.domElement.addEventListener("pointerup", onUp);
    let raf = 0;
    const clock = new THREE.Clock();
    const loop = () => { raf = requestAnimationFrame(loop); controls.update(); s.mixer?.update(clock.getDelta()); renderer.render(scene, s.cam); };
    loop();
    return () => {
      cancelAnimationFrame(raf); ro.disconnect(); controls.dispose(); tc.detach(); tc.dispose();
      renderer.domElement.removeEventListener("pointerdown", onDown); renderer.domElement.removeEventListener("pointerup", onUp);
      root.traverse((o: any) => { o.geometry?.dispose?.(); const ms = Array.isArray(o.material) ? o.material : o.material ? [o.material] : []; ms.forEach((m: any) => { Object.values(m).forEach((v: any) => v?.isTexture && v.dispose()); m.dispose?.(); }); });
      pmrem.dispose(); renderer.dispose(); renderer.domElement.remove(); S.current = {};
    };
  }, [interactive]);

  // exploded view: offsets in each part's parent space from its assembled position, which is kept and restored exactly
  useEffect(() => {
    const s = S.current;
    if (!s.loaded || !s.home) return;
    const centre: THREE.Vector3 = s.home.center;
    s.parts.forEach((m: THREE.Mesh) => {
      if (explode > 0 && !m.userData.assembledPos) m.userData.assembledPos = m.position.clone();
      const base: THREE.Vector3 | undefined = m.userData.assembledPos;
      if (!base) return;
      if (explode <= 0) { m.position.copy(base); delete m.userData.assembledPos; return; }
      m.position.copy(base);
      m.updateMatrixWorld(true);
      const c = new THREE.Box3().setFromObject(m).getCenter(new THREE.Vector3());
      const dir = c.clone().sub(centre);
      if (dir.lengthSq() < 1e-8) dir.set(0, 1, 0);
      dir.normalize().multiplyScalar(explode * s.home.radius * 0.9);
      const parent = m.parent!;
      const a = parent.worldToLocal(c.clone()), b = parent.worldToLocal(c.clone().add(dir));
      m.position.add(b.sub(a));
    });
    if (s.boundsHelper) s.boundsHelper.box.setFromObject(s.loaded);
  }, [explode, loadedKey]);

  // whole-model bounding box
  useEffect(() => {
    const s = S.current;
    if (!s.scene) return;
    if (s.boundsHelper) { s.scene.remove(s.boundsHelper); s.boundsHelper.geometry?.dispose?.(); s.boundsHelper = null; }
    if (showBounds && s.loaded) {
      s.boundsHelper = new THREE.Box3Helper(new THREE.Box3().setFromObject(s.loaded), 0x4fc3f7);
      s.scene.add(s.boundsHelper);
    }
  }, [showBounds, loadedKey]);

  // load model
  useEffect(() => {
    const s = S.current;
    if (!s.root) return;
    s.tc.detach(); s.box.visible = false;
    if (s.loaded) { s.root.remove(s.loaded); s.loaded.traverse((o: any) => o.geometry?.dispose?.()); s.loaded = null; }
    s.edgeGeo?.dispose?.(); s.edgeGeo = null;
    s.edgeGeos.forEach((g: THREE.BufferGeometry) => g.dispose()); s.edgeGeos.clear();
    s.parts.clear(); s.orig.clear(); s.applied.clear(); s.overlay = null;
    setErr(null);
    if (!url) { setPct(null); onLoading?.(null); return; }
    let cancelled = false;
    setPct(0); onLoading?.(0);
    new GLTFLoader().load(url, (gltf) => {
      if (cancelled || !S.current.root) return;
      const obj = gltf.scene;
      const box = new THREE.Box3().setFromObject(obj);
      const size = box.getSize(new THREE.Vector3()), center = box.getCenter(new THREE.Vector3());
      const scale = 1.6 / Math.max(size.x, size.y, size.z, 1e-6);
      obj.scale.setScalar(scale); obj.position.sub(center.multiplyScalar(scale)); obj.position.y += (size.y * scale) / 2;
      s.root.add(obj); s.loaded = obj;
      s.mixer = null;
      if (gltf.animations?.length) {          // a rigged and animated model plays its (first) clip in a loop
        s.mixer = new THREE.AnimationMixer(obj);
        s.mixer.clipAction(gltf.animations[0]).play();
      }
      obj.updateMatrixWorld(true);
      let tris = 0, verts = 0, meshes = 0; const mats = new Set<string>(); const texs = new Map<string, any>();
      const parts: ViewerPart[] = [];
      obj.traverse((o: any) => {
        if (!o.isMesh) return;
        meshes++; o.userData.origMat = o.material;
        const g = o.geometry; const pv = g.attributes.position.count, pt = (g.index ? g.index.count : g.attributes.position.count) / 3;
        verts += pv; tris += pt;
        (Array.isArray(o.material) ? o.material : [o.material]).forEach((m: any) => {
          mats.add(m.name || "material");
          for (const [k, role] of [["map", "base color"], ["normalMap", "normal"], ["roughnessMap", "roughness/metallic"], ["metalnessMap", "roughness/metallic"], ["aoMap", "occlusion"], ["emissiveMap", "emissive"]] as const) {
            const t = m[k]; if (t?.image) texs.set(t.uuid, { name: t.name || k, w: t.image.width, h: t.image.height, role });
          }
        });
        if (o.name) {
          s.parts.set(o.name, o);
          const st = stateOf(s, o);
          s.orig.set(o.name, st); s.applied.set(o.name, [0, 0, 0]);
          parts.push({ name: o.name, state: st, triangles: Math.round(pt), vertices: pv });
        }
      });
      const fb = new THREE.Box3().setFromObject(obj);
      const fc = fb.getCenter(new THREE.Vector3());
      s.home = { center: fc, radius: Math.max(fb.getSize(new THREE.Vector3()).length() / 2, 0.1), size: [size.x, size.y, size.z] };
      setView(s, "persp");
      setPct(null); onLoading?.(null);
      // the real (quad) edges: GLB only stores triangles, so the game mesh ships its edge list separately (per part, in each part's frame)
      if (edgesUrl) {
        fetch(edgesUrl).then((r) => (r.ok ? r.arrayBuffer() : Promise.reject())).then((buf) => {
          if (cancelled || !S.current.loaded) return;
          const all = new Float32Array(buf);
          if (partEdges && Object.keys(partEdges).length) {
            for (const [name, [off, n]] of Object.entries(partEdges)) {
              if (!s.parts.has(name)) continue;
              const g = new THREE.BufferGeometry();
              g.setAttribute("position", new THREE.BufferAttribute(all.slice(off * 6, (off + n) * 6), 3));
              const sh = s.applied.get(name); if (sh && (sh[0] || sh[1] || sh[2])) g.translate(-sh[0], -sh[1], -sh[2]);
              s.edgeGeos.set(name, g);
            }
          } else {
            const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.BufferAttribute(all, 3)); S.current.edgeGeo = g;
          }
          applyLook(S.current, S.current.wire ?? "off", S.current.shading ?? "pbr");
        }).catch(() => {});
      }
      const collapsed: string[] = [];
      obj.traverse((o: any) => {
        if (!o.isMesh) return;
        const b = new THREE.Box3().setFromBufferAttribute(o.geometry.attributes.position);
        const e = b.getSize(new THREE.Vector3());
        if (!isFinite(e.x + e.y + e.z) || Math.max(e.x, e.y, e.z) < 1e-6) collapsed.push(o.name || "mesh");
      });
      onInfo?.({ triangles: Math.round(tris), vertices: verts, meshes, materials: [...mats], textures: [...texs.values()], size: [size.x, size.y, size.z], parts, collapsed });
      applyLook(s, wire, shading);
      setLoadedKey((k) => k + 1);
    }, (e) => { if (e.total) { const p = Math.round((e.loaded / e.total) * 100); setPct(p); onLoading?.(p); } },
    (e) => { if (cancelled) return; const m = (e as any)?.message || "failed to load model"; setErr(m); setPct(null); onLoading?.(null, m); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url]);

  // collision (or any other) overlay drawn as a green wire cage in the model's frame
  useEffect(() => {
    const s = S.current;
    if (!s.loaded) return;
    if (s.overlay) { s.loaded.remove(s.overlay); s.overlay.traverse((o: any) => { o.geometry?.dispose?.(); o.material?.dispose?.(); }); s.overlay = null; }
    if (!overlayUrl) return;
    let cancelled = false;
    new GLTFLoader().load(overlayUrl, (gltf) => {
      if (cancelled || !S.current.loaded) return;
      gltf.scene.traverse((o: any) => {
        if (!o.isMesh) return;
        o.material = new THREE.MeshBasicMaterial({ color: 0x3ddc84, wireframe: true, transparent: true, opacity: 0.85, depthTest: false });
        o.renderOrder = 10;
      });
      s.overlay = gltf.scene; s.loaded.add(gltf.scene);
    });
    return () => { cancelled = true; };
  }, [overlayUrl, loadedKey]);

  useEffect(() => { S.current.wire = wire; S.current.shading = shading; applyLook(S.current, wire, shading); }, [wire, shading]);
  useEffect(() => { if (S.current.gridHelper) S.current.gridHelper.visible = grid; }, [grid]);
  useEffect(() => { if (S.current.controls) { S.current.controls.autoRotate = autoRotate; S.current.controls.autoRotateSpeed = 1.6; } }, [autoRotate]);
  useEffect(() => { const s = S.current; if (!s.controls || !resetKey) return; setView(s, "persp"); }, [resetKey]);
  useEffect(() => { const s = S.current; if (s.controls) useCamera(s, ortho); }, [ortho]);
  useEffect(() => { const s = S.current; if (s.controls && view) setView(s, view.dir); }, [view?.n]);   // eslint-disable-line react-hooks/exhaustive-deps

  // edited transforms and pivots (state changes come from the gizmos, the undo/redo stack, or "discard")
  useEffect(() => {
    const s = S.current;
    if (!s.parts?.size) return;
    for (const [name, o] of s.parts as Map<string, THREE.Mesh>) {
      const st = states?.[name] ?? s.orig.get(name);
      if (!st) continue;
      o.position.fromArray(st.position); o.quaternion.fromArray(st.quaternion); o.scale.fromArray(st.scale);
      const prev = s.applied.get(name) ?? [0, 0, 0], want = st.shift ?? [0, 0, 0];
      const d = [prev[0] - want[0], prev[1] - want[1], prev[2] - want[2]];
      if (d[0] || d[1] || d[2]) {
        o.geometry.translate(d[0], d[1], d[2]); o.geometry.computeBoundingBox(); o.geometry.computeBoundingSphere();
        s.edgeGeos.get(name)?.translate(d[0], d[1], d[2]);
        s.applied.set(name, [...want]);
      }
    }
    syncSelection(s, selected, tool);
  }, [states, loadedKey]);   // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const s = S.current;
    if (!s.parts) return;
    for (const [name, o] of s.parts as Map<string, THREE.Mesh>) o.visible = !(hidden ?? []).includes(name);
    syncSelection(s, selected, tool);
  }, [hidden, selected, tool, loadedKey]);

  useEffect(() => {
    const s = S.current;
    if (!pivotRequest || !s.parts?.has(pivotRequest.name)) return;
    const o: THREE.Mesh = s.parts.get(pivotRequest.name);
    const parent = o.parent!;
    o.updateMatrixWorld(true);
    const wb = new THREE.Box3().setFromObject(o);
    const c = wb.getCenter(new THREE.Vector3());
    const target = pivotRequest.where === "bottom" ? new THREE.Vector3(c.x, wb.min.y, c.z) : c;
    commitPivot(s, o, parent.worldToLocal(target.clone()));
  }, [pivotRequest?.n]);   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div ref={host} className={`relative overflow-hidden ${className}`}>
      {pct !== null && (
        <div className="absolute inset-x-0 bottom-0 z-10 bg-black/50 px-4 py-2 text-xs text-mute backdrop-blur">
          Loading model… {pct}%
          <div className="mt-1 h-0.5 rounded bg-raised"><div className="h-full rounded bg-gold" style={{ width: `${pct}%` }} /></div>
        </div>
      )}
      {err && <div className="absolute inset-0 z-10 flex items-center justify-center p-6 text-center text-xs text-bad">Could not load the 3D model: {err}</div>}
    </div>
  );

  function commitPivot(s: any, part: THREE.Mesh, qParent: THREE.Vector3) {
    // new pivot at qParent (the part's parent frame): the mesh must not move, so shift its geometry the other way
    part.updateMatrixWorld(true);
    const local = part.worldToLocal(part.parent!.localToWorld(qParent.clone()));
    const prev = s.applied.get(part.name) ?? [0, 0, 0];
    const st = stateOf(s, part);
    cb.current.onEdit?.(part.name, { ...st, position: qParent.toArray(), shift: [prev[0] + local.x, prev[1] + local.y, prev[2] + local.z] });
  }
}

function stateOf(s: any, o: THREE.Object3D): PartState {
  return { position: o.position.toArray(), quaternion: o.quaternion.toArray() as number[], scale: o.scale.toArray(), shift: [...(s.applied?.get(o.name) ?? [0, 0, 0])] };
}

function syncSelection(s: any, selected: string | null, tool: Tool) {
  const o: THREE.Mesh | undefined = selected ? s.parts.get(selected) : undefined;
  if (o && o.visible) { s.box.setFromObject(o); s.box.visible = true; } else s.box.visible = false;
  const dragging = (s.tc as any).dragging;
  if (dragging) return;
  if (!o || !o.visible || tool === "none") { s.tc.detach(); s.pivotTarget = null; return; }
  if (tool === "pivot") {
    const parent = o.parent!;
    if (s.pivotObj.parent !== parent) parent.add(s.pivotObj);
    s.pivotObj.position.copy(o.position);
    s.pivotTarget = o;
    s.tc.setMode("translate"); s.tc.setSpace("world"); s.tc.attach(s.pivotObj);
  } else {
    s.pivotTarget = null;
    s.tc.setMode(tool === "move" ? "translate" : tool === "rotate" ? "rotate" : "scale");
    s.tc.setSpace(tool === "move" ? "world" : "local");
    s.tc.attach(o);
  }
}

function fitOrtho(s: any) {
  const el = s.renderer?.domElement; if (!el) return;
  const aspect = (el.clientWidth || 1) / (el.clientHeight || 1);
  const h = s.orthoHalf || 1;
  Object.assign(s.orthoCam, { left: -h * aspect, right: h * aspect, top: h, bottom: -h });
  s.orthoCam.updateProjectionMatrix();
}

function useCamera(s: any, ortho: boolean) {
  const to = ortho ? s.orthoCam : s.persp;
  if (s.cam === to) return;
  const from = s.cam;
  to.position.copy(from.position); to.quaternion.copy(from.quaternion); to.up.copy(from.up);
  if (ortho) {
    const dist = from.position.distanceTo(s.controls.target);
    s.orthoHalf = Math.max(dist * Math.tan(THREE.MathUtils.degToRad(s.persp.fov / 2)) / (from.zoom || 1), 0.05);
    s.orthoCam.zoom = 1;
    fitOrtho(s);
  }
  s.cam = to; s.controls.object = to; s.tc.camera = to;
  s.controls.update();
}

function setView(s: any, dir: ViewDir) {
  const h = s.home; if (!h) return;
  const c: THREE.Vector3 = h.center, r: number = h.radius;
  const cam = s.cam;
  if (dir === "persp") cam.position.copy(c).add(new THREE.Vector3(1.7, 1.2, 2.3).normalize().multiplyScalar(r * 3.1));
  else cam.position.copy(c).add(new THREE.Vector3(...DIRS[dir]).normalize().multiplyScalar(r * 3.1));
  s.controls.target.copy(c);
  cam.lookAt(c);
  if (cam.isOrthographicCamera) { s.orthoHalf = r * 1.15; cam.zoom = 1; fitOrtho(s); }
  s.controls.update();
}

function applyLook(s: any, wire: WireMode, shading: Shading) {
  if (!s?.loaded) return;
  const toRemove: any[] = [];
  s.loaded.traverse((o: any) => { if (o.userData?.isWire) toRemove.push(o); });
  toRemove.forEach((o) => { o.parent?.remove(o); o.material?.dispose?.(); });
  const meshes: any[] = [];
  s.loaded.traverse((o: any) => { if (o.isMesh && !o.userData?.isWire && !(s.overlay && isInside(o, s.overlay))) meshes.push(o); });
  const quadEdges = s.edgeGeo || (s.edgeGeos && s.edgeGeos.size);
  if (quadEdges && wire !== "off") {
    // quad topology view: white model with dark quad lines ("only"), or the textured model with light lines ("overlay")
    for (const o of meshes) {
      const orig = o.userData.origMat;
      const mk = (m: any) => {
        const nm = wire === "only" ? new THREE.MeshStandardMaterial({ color: 0xf2f2f2, roughness: 0.9, metalness: 0 }) : m.clone();
        nm.polygonOffset = true; nm.polygonOffsetFactor = 1; nm.polygonOffsetUnits = 1;
        return nm;
      };
      o.material = Array.isArray(orig) ? orig.map(mk) : mk(orig);
    }
    const lineMat = () => new THREE.LineBasicMaterial({ color: wire === "only" ? 0x111111 : 0xffffff, transparent: wire !== "only", opacity: wire === "only" ? 1 : 0.55 });
    if (s.edgeGeos?.size) {
      for (const o of meshes) {
        const g = s.edgeGeos.get(o.name); if (!g) continue;
        const lines = new THREE.LineSegments(g, lineMat()); lines.userData.isWire = true; o.add(lines);
      }
    } else {
      const lines = new THREE.LineSegments(s.edgeGeo, lineMat()); lines.userData.isWire = true; s.loaded.add(lines);
    }
    return;
  }
  for (const o of meshes) {
    const orig = o.userData.origMat;
    const mk = (m: any) => {
      let nm: any;
      if (shading === "base") nm = new THREE.MeshBasicMaterial({ map: m.map ?? null, color: m.map ? 0xffffff : m.color });
      else if (shading === "clay") nm = new THREE.MeshStandardMaterial({ color: 0xb9b4aa, roughness: 0.85, metalness: 0 });
      else if (shading === "normals") nm = new THREE.MeshNormalMaterial();
      else if (shading === "orientation") {   // Blender's Face Orientation: front faces blue, back faces red (inverted or open surfaces)
        nm = new THREE.MeshBasicMaterial({ color: 0xffffff, side: THREE.DoubleSide });
        nm.onBeforeCompile = (sh: any) => {
          sh.fragmentShader = sh.fragmentShader.replace("#include <dithering_fragment>",
            "#include <dithering_fragment>\n gl_FragColor.rgb = gl_FrontFacing ? vec3(0.26, 0.47, 0.96) : vec3(0.92, 0.26, 0.26);");
        };
        nm.customProgramCacheKey = () => "face-orientation";
      }
      else if (shading === "xray") nm = new THREE.MeshStandardMaterial({ color: 0x9fb6d0, roughness: 0.6, metalness: 0, transparent: true, opacity: 0.3,
        depthWrite: false, side: THREE.DoubleSide });
      else if (shading === "nonormal") { nm = m.clone(); nm.normalMap = null; }
      else nm = m;
      nm.wireframe = wire === "only";
      if (wire === "overlay") { nm.polygonOffset = true; nm.polygonOffsetFactor = 1; nm.polygonOffsetUnits = 1; }
      return nm;
    };
    o.material = Array.isArray(orig) ? orig.map(mk) : mk(orig);
    if (wire === "overlay") {
      const w = new THREE.Mesh(o.geometry, new THREE.MeshBasicMaterial({ color: 0xf259c8, wireframe: true, transparent: true, opacity: 0.22, depthWrite: false }));
      w.userData.isWire = true;
      w.matrixAutoUpdate = false; w.matrix.identity();
      o.add(w);
    }
  }
}

function isInside(o: THREE.Object3D, root: THREE.Object3D) {
  for (let p: THREE.Object3D | null = o; p; p = p.parent) if (p === root) return true;
  return false;
}
