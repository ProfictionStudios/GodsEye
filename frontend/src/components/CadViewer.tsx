import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { Box, Eye, EyeOff, Focus, Ruler, Scissors } from "lucide-react";

// CAD viewport: the real BREP faces (tessellated by FreeCAD, one id per face) and the real BREP edges, Z up, in millimetres.
export interface ViewComp { name: string; color: number[]; material?: string; verts: number[][]; tris: number[][]; face_of: number[]; faces: any[]; edges: any[]; bbox: number[] }
export interface Pick { kind: "face" | "edge" | "point"; comp: string; info: any; point?: number[] }

type Mode = "shaded" | "edges" | "wire";
const VIEWS: Record<string, [number, number, number]> = { Front: [0, -1, 0], Back: [0, 1, 0], Left: [-1, 0, 0], Right: [1, 0, 0], Top: [0, 0, 1], Bottom: [0, 0, -1], Iso: [1, -1, 0.8] };

export default function CadViewer({ comps, onPick }: { comps: ViewComp[]; onPick?: (p: Pick | null) => void }) {
  const host = useRef<HTMLDivElement>(null);
  const st = useRef<any>({});
  const [mode, setMode] = useState<Mode>("edges");
  const [ortho, setOrtho] = useState(false);
  const [section, setSection] = useState<{ axis: "x" | "y" | "z"; pos: number } | null>(null);
  const [showBox, setShowBox] = useState(false);
  const [explode, setExplode] = useState(0);
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [isolated, setIsolated] = useState<string | null>(null);
  const [measure, setMeasure] = useState(false);
  const [dist, setDist] = useState<number | null>(null);
  const [labels, setLabels] = useState<{ x: number; y: number; t: string }[]>([]);

  // ---- scene setup (once)
  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(window.devicePixelRatio);
    renderer.localClippingEnabled = true;
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    scene.add(new THREE.HemisphereLight(0xffffff, 0x404048, 1.6));
    const sun = new THREE.DirectionalLight(0xffffff, 1.8); sun.position.set(1, -2, 3); scene.add(sun);
    const fill = new THREE.DirectionalLight(0xffffff, 0.6); fill.position.set(-2, 1, -1); scene.add(fill);
    const persp = new THREE.PerspectiveCamera(40, 1, 0.1, 1e6);
    const orthoCam = new THREE.OrthographicCamera(-1, 1, 1, -1, -1e6, 1e6);
    for (const c of [persp, orthoCam]) c.up.set(0, 0, 1);
    const controls = new OrbitControls(persp, renderer.domElement);
    controls.enableDamping = true;
    const root = new THREE.Group(); scene.add(root);
    const axes = new THREE.AxesHelper(1); scene.add(axes);
    const marks = new THREE.Group(); scene.add(marks);
    const s = st.current;
    (window as any).__geCadViewer = s;   // inspection hook (tests read the camera and the model box from here)
    Object.assign(s, { renderer, scene, persp, orthoCam, cam: persp, controls, root, axes, marks, clip: new THREE.Plane(new THREE.Vector3(0, 0, -1), 0), measurePts: [] });
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      renderer.setSize(w, h);
      persp.aspect = w / h; persp.updateProjectionMatrix();
      const r = (s.radius || 100) * 1.04 * Math.max(1, h / Math.max(1, w));
      orthoCam.left = -r * w / h; orthoCam.right = r * w / h; orthoCam.top = r; orthoCam.bottom = -r; orthoCam.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(resize); ro.observe(el); resize();
    let raf = 0;
    const loop = () => { controls.update(); renderer.render(scene, s.cam); s.onFrame?.(); raf = requestAnimationFrame(loop); };
    loop();
    return () => { cancelAnimationFrame(raf); ro.disconnect(); controls.dispose(); renderer.dispose(); el.removeChild(renderer.domElement); };
  }, []);

  // ---- geometry
  useEffect(() => {
    const s = st.current;
    if (!s.root) return;
    s.root.clear();
    s.parts = {};
    const all = new THREE.Box3();
    for (const c of comps) {
      const g = new THREE.BufferGeometry();
      g.setAttribute("position", new THREE.Float32BufferAttribute(c.verts.flat(), 3));
      g.setIndex(c.tris.flat());
      g.computeVertexNormals();
      const col = new THREE.Color(c.color[0], c.color[1], c.color[2]);
      const mat = new THREE.MeshStandardMaterial({ color: col, metalness: 0.15, roughness: 0.55, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1, clippingPlanes: [] });
      const mesh = new THREE.Mesh(g, mat);
      mesh.userData = { comp: c.name, faceOf: c.face_of, faces: c.faces };
      const pos: number[] = [];
      for (const e of c.edges) for (let i = 0; i < e.pts.length - 1; i++) pos.push(...e.pts[i], ...e.pts[i + 1]);
      const eg = new THREE.BufferGeometry(); eg.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      const lines = new THREE.LineSegments(eg, new THREE.LineBasicMaterial({ color: 0x111111, clippingPlanes: [] }));
      lines.userData = { comp: c.name, edges: c.edges };
      const grp = new THREE.Group(); grp.add(mesh, lines); grp.name = c.name;
      const bb = new THREE.Box3(new THREE.Vector3(c.bbox[0], c.bbox[1], c.bbox[2]), new THREE.Vector3(c.bbox[3], c.bbox[4], c.bbox[5]));
      const box = new THREE.Box3Helper(bb, 0xd97757); box.visible = false; grp.add(box);
      s.root.add(grp);
      s.parts[c.name] = { grp, mesh, lines, bb, box, center: bb.getCenter(new THREE.Vector3()) };
      all.union(bb);
    }
    s.all = all;
    const size = all.getSize(new THREE.Vector3());
    s.radius = Math.max(size.length() / 2, 0.5);   // bounding sphere: fits the model from any direction
    s.center = all.getCenter(new THREE.Vector3());
    s.axes.scale.setScalar(s.radius * 0.6);
    fit("Iso");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [comps]);

  const fit = (view: string) => {
    const s = st.current;
    if (!s.center) return;
    const d = new THREE.Vector3(...VIEWS[view]).normalize();
    // fit by the narrower field of view: a tall, narrow viewport would otherwise cut the sides of the model off
    const vf = (40 * Math.PI) / 180, hf = 2 * Math.atan(Math.tan(vf / 2) * Math.max(0.2, s.persp.aspect || 1));
    const dist = (s.radius / Math.sin(Math.min(vf, hf) / 2)) * 1.04;
    const el = host.current;
    if (el) {   // orthographic: the same framing
      const a = el.clientWidth / Math.max(1, el.clientHeight), r = s.radius * 1.04 * Math.max(1, 1 / a);
      Object.assign(s.orthoCam, { left: -r * a, right: r * a, top: r, bottom: -r });
    }
    for (const c of [s.persp, s.orthoCam]) { c.position.copy(s.center).addScaledVector(d, dist); c.up.set(0, 0, Math.abs(d.z) > 0.99 ? 0 : 1); if (Math.abs(d.z) > 0.99) c.up.set(0, d.z > 0 ? 1 : -1, 0); c.lookAt(s.center); }
    s.controls.target.copy(s.center);
    s.orthoCam.zoom = 1; s.orthoCam.updateProjectionMatrix();
    s.controls.update();
  };

  // ---- display options
  useEffect(() => {
    const s = st.current;
    if (!s.parts) return;
    const planes = section ? [s.clip] : [];
    if (section) {
      const n = new THREE.Vector3(section.axis === "x" ? -1 : 0, section.axis === "y" ? -1 : 0, section.axis === "z" ? -1 : 0);
      s.clip.set(n, section.pos);
    }
    for (const [name, p] of Object.entries<any>(s.parts)) {
      p.mesh.material.wireframe = mode === "wire";
      p.mesh.visible = true;
      p.lines.visible = mode === "edges";
      p.mesh.material.clippingPlanes = planes; p.lines.material.clippingPlanes = planes;
      p.box.visible = showBox;
      p.grp.visible = !hidden[name] && (!isolated || isolated === name);
      const off = p.center.clone().sub(s.center).multiplyScalar(explode);
      p.grp.position.copy(off);
    }
    // bounding-box dimension labels, projected every frame
    s.onFrame = showBox && s.all ? () => {
      const el = host.current!;
      const b: THREE.Box3 = s.all;
      const pts: [THREE.Vector3, string][] = [
        [new THREE.Vector3((b.min.x + b.max.x) / 2, b.min.y, b.min.z), `${(b.max.x - b.min.x).toFixed(2)} mm`],
        [new THREE.Vector3(b.max.x, (b.min.y + b.max.y) / 2, b.min.z), `${(b.max.y - b.min.y).toFixed(2)} mm`],
        [new THREE.Vector3(b.max.x, b.min.y, (b.min.z + b.max.z) / 2), `${(b.max.z - b.min.z).toFixed(2)} mm`]];
      const out = pts.map(([v, t]) => { const q = v.clone().project(s.cam); return { x: (q.x + 1) / 2 * el.clientWidth, y: (1 - q.y) / 2 * el.clientHeight, t }; });
      s.frameN = (s.frameN || 0) + 1;
      if (s.frameN % 6 === 0) setLabels(out);
    } : undefined;
    if (!showBox) setLabels([]);
  }, [mode, section, showBox, explode, hidden, isolated, comps]);

  useEffect(() => {
    const s = st.current;
    s.cam = ortho ? s.orthoCam : s.persp;
    if (ortho) { s.orthoCam.position.copy(s.persp.position); s.orthoCam.up.copy(s.persp.up); s.orthoCam.lookAt(s.controls.target); }
    s.controls.object = s.cam;
    s.controls.update();
  }, [ortho]);

  // ---- picking and measuring
  const click = (e: React.MouseEvent) => {
    const s = st.current, el = host.current!;
    if (s.downAt && (Math.abs(e.clientX - s.downAt[0]) > 4 || Math.abs(e.clientY - s.downAt[1]) > 4)) return;   // it was an orbit drag
    const r = el.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    const ray = new THREE.Raycaster(); ray.setFromCamera(ndc, s.cam);
    ray.params.Line = { threshold: (s.radius || 100) * 0.006 };
    const vis = Object.values<any>(s.parts || {}).filter((p) => p.grp.visible);
    const hitsE = mode === "edges" ? ray.intersectObjects(vis.map((p) => p.lines), false) : [];
    const hitsF = ray.intersectObjects(vis.map((p) => p.mesh), false).filter((h) => !section || s.clip.distanceToPoint(h.point) >= 0);
    s.marks.clear();
    if (measure && hitsF[0]) {
      const pt = hitsF[0].point.clone().sub(hitsF[0].object.parent!.position);
      s.measurePts = s.measurePts.length >= 2 ? [pt] : [...s.measurePts, pt];
      for (const p of s.measurePts) { const m = new THREE.Mesh(new THREE.SphereGeometry(s.radius * 0.012), new THREE.MeshBasicMaterial({ color: 0xd97757, depthTest: false })); m.position.copy(p); s.marks.add(m); }
      if (s.measurePts.length === 2) {
        s.marks.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(s.measurePts), new THREE.LineBasicMaterial({ color: 0xd97757, depthTest: false })));
        setDist(s.measurePts[0].distanceTo(s.measurePts[1]));
      } else setDist(null);
      return;
    }
    const edgeFirst = hitsE[0] && (!hitsF[0] || hitsE[0].distance <= hitsF[0].distance + (s.radius || 100) * 0.01);
    if (edgeFirst) {
      const h = hitsE[0], ln = h.object as THREE.LineSegments;
      const seg = Math.floor((h.index ?? 0) / 2);
      let k = 0, found: any = null;
      for (const ed of ln.userData.edges) { k += ed.pts.length - 1; if (seg < k) { found = ed; break; } }
      const hl = new THREE.Line(new THREE.BufferGeometry().setFromPoints((found?.pts || []).map((q: number[]) => new THREE.Vector3(...q).add(ln.parent!.position))), new THREE.LineBasicMaterial({ color: 0xd97757, depthTest: false }));
      s.marks.add(hl);
      onPick?.({ kind: "edge", comp: ln.userData.comp, info: found && { id: found.id, type: found.type, length: found.length, radius: found.radius } });
    } else if (hitsF[0]) {
      const h = hitsF[0], m = h.object as THREE.Mesh;
      const fi = m.userData.faceOf[h.faceIndex ?? 0];
      onPick?.({ kind: "face", comp: m.userData.comp, info: m.userData.faces[fi], point: h.point.toArray().map((v) => +v.toFixed(3)) });
    } else onPick?.(null);
  };

  const Btn = ({ on, children, title, onClick }: { on?: boolean; children: React.ReactNode; title?: string; onClick: () => void }) => (
    <button title={title} onClick={onClick} className={`rounded-md px-2 py-1 text-[11.5px] transition-colors ${on ? "bg-gold text-[color:var(--on-accent)]" : "text-mute hover:bg-raised hover:text-ink"}`}>{children}</button>
  );
  const ax = section?.axis ?? "z";
  const b = st.current.all as THREE.Box3 | undefined;
  const range = b ? [b.min[ax], b.max[ax]] : [0, 1];

  return (
    <div className="relative flex h-full min-h-[360px] w-full flex-col overflow-hidden rounded-xl border border-line bg-[color:var(--vb)]">
      <div className="z-10 flex flex-wrap items-center gap-1 border-b border-line bg-panel/90 px-2 py-1.5">
        {Object.keys(VIEWS).map((v) => <Btn key={v} onClick={() => fit(v)}>{v}</Btn>)}
        <span className="mx-1 h-4 w-px bg-line" />
        <Btn on={!ortho} onClick={() => setOrtho(false)}>Perspective</Btn><Btn on={ortho} onClick={() => setOrtho(true)}>Orthographic</Btn>
        <span className="mx-1 h-4 w-px bg-line" />
        <Btn on={mode === "shaded"} onClick={() => setMode("shaded")}>Shaded</Btn><Btn on={mode === "edges"} onClick={() => setMode("edges")}>Shaded + edges</Btn><Btn on={mode === "wire"} onClick={() => setMode("wire")}>Wireframe</Btn>
        <span className="mx-1 h-4 w-px bg-line" />
        <Btn on={!!section} title="Section view" onClick={() => setSection(section ? null : { axis: "z", pos: b ? (b.min.z + b.max.z) / 2 : 0 })}><Scissors size={12} className="inline" /> Section</Btn>
        <Btn on={showBox} title="Bounding box and overall dimensions" onClick={() => setShowBox(!showBox)}><Box size={12} className="inline" /> Box</Btn>
        <Btn on={measure} title="Click two points to measure" onClick={() => { setMeasure(!measure); setDist(null); st.current.measurePts = []; st.current.marks?.clear(); }}><Ruler size={12} className="inline" /> Measure</Btn>
      </div>
      <div ref={host} className="relative min-h-[300px] flex-1 cursor-crosshair" onPointerDown={(e) => { st.current.downAt = [e.clientX, e.clientY]; }} onClick={click}>
        {labels.map((l, i) => <span key={i} className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 rounded bg-panel/85 px-1.5 py-0.5 text-[11px] text-gold" style={{ left: l.x, top: l.y }}>{l.t}</span>)}
        {measure && <div className="pointer-events-none absolute left-2 top-2 rounded bg-panel/85 px-2 py-1 text-[12px] text-ink">{dist != null ? `Distance ${dist.toFixed(3)} mm` : "Click two points on the model"}</div>}
      </div>
      <div className="z-10 flex flex-wrap items-center gap-3 border-t border-line bg-panel/90 px-2 py-1.5 text-[11.5px] text-mute">
        {section && <span className="flex items-center gap-1.5">Section
          {(["x", "y", "z"] as const).map((a) => <Btn key={a} on={section.axis === a} onClick={() => setSection({ axis: a, pos: b ? (b.min[a] + b.max[a]) / 2 : 0 })}>{a.toUpperCase()}</Btn>)}
          <input type="range" min={range[0]} max={range[1]} step={(range[1] - range[0]) / 200 || 0.1} value={section.pos} onChange={(e) => setSection({ ...section, pos: +e.target.value })} />
          <span className="tabular-nums">{section.pos.toFixed(1)} mm</span></span>}
        <span className="flex items-center gap-1.5">Explode <input type="range" min={0} max={1.5} step={0.05} value={explode} onChange={(e) => setExplode(+e.target.value)} /></span>
        <span className="flex flex-wrap items-center gap-1">{comps.map((c) => (
          <span key={c.name} className={`flex items-center gap-0.5 rounded px-1 ${isolated === c.name ? "bg-raised text-ink" : ""}`}>
            <button title={hidden[c.name] ? "Show" : "Hide"} onClick={() => setHidden({ ...hidden, [c.name]: !hidden[c.name] })}>{hidden[c.name] ? <EyeOff size={12} /> : <Eye size={12} />}</button>
            <button title="Isolate" onClick={() => setIsolated(isolated === c.name ? null : c.name)} className="max-w-[120px] truncate">{c.name}</button>
          </span>))}
          {isolated && <button className="text-gold" onClick={() => setIsolated(null)}><Focus size={12} className="inline" /> show all</button>}</span>
      </div>
    </div>
  );
}
