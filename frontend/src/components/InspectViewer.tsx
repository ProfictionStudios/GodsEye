import { useState } from "react";
import { BarChart3, Box, Focus, RotateCcw, Square } from "lucide-react";
import ModelViewer, { type Shading, type ViewDir, type ViewerInfo, type WireMode } from "./ModelViewer";

// A 3D viewer with inspection tools: frame, reset, the six reference views, wireframe / solid / textured, mesh statistics and
// the bounding box. Every number comes from the loaded GLB (three.js), not from the job's report.

const VIEWS: { dir: ViewDir; label: string }[] = [
  { dir: "front", label: "Front" }, { dir: "back", label: "Back" }, { dir: "left", label: "Left" }, { dir: "right", label: "Right" },
  { dir: "top", label: "Top" }, { dir: "bottom", label: "Bottom" },
];

export default function InspectViewer({ url, className = "h-[420px]", initialLook = "textured" }: { url: string; className?: string;
  initialLook?: "textured" | "solid" | "wire" }) {
  const [view, setView] = useState<{ dir: ViewDir; n: number }>({ dir: "persp", n: 0 });
  const [reset, setReset] = useState(0);
  const [look, setLook] = useState<"textured" | "solid" | "wire">(initialLook);
  const [stats, setStats] = useState(true);
  const [bounds, setBounds] = useState(false);
  const [info, setInfo] = useState<ViewerInfo | null>(null);
  const [err, setErr] = useState("");
  const shading: Shading = look === "solid" ? "clay" : "pbr";
  const wire: WireMode = look === "wire" ? "overlay" : "off";
  const b = (on: boolean) => `rounded px-2 py-1 text-[11px] ${on ? "bg-raised text-ink" : "text-mute hover:text-ink"}`;
  const go = (dir: ViewDir) => setView((v) => ({ dir, n: v.n + 1 }));
  return (
    <div className={`relative overflow-hidden rounded-lg border border-line bg-viewport ${className}`}>
      <ModelViewer key={url} url={url} className="h-full w-full" view={view} resetKey={reset} shading={shading} wire={wire} showBounds={bounds}
        onInfo={setInfo} onLoading={(_, e) => setErr(e || "")} />
      <div className="absolute left-2 right-2 top-2 flex flex-wrap items-center gap-1 rounded-md bg-panel/90 p-1 backdrop-blur">
        <button className={b(false)} title="Fit the whole model in the view (from its real bounding box)" onClick={() => go("persp")}><Focus size={12} className="inline" /> Frame model</button>
        <button className={b(false)} title="Camera back to the start" onClick={() => setReset((r) => r + 1)}><RotateCcw size={12} className="inline" /> Reset</button>
        <span className="mx-1 h-4 w-px bg-line" />
        {VIEWS.map((v) => <button key={v.dir} className={b(view.dir === v.dir)} onClick={() => go(v.dir)}>{v.label}</button>)}
        <span className="mx-1 h-4 w-px bg-line" />
        <button className={b(look === "wire")} onClick={() => setLook("wire")}>Wireframe</button>
        <button className={b(look === "solid")} onClick={() => setLook("solid")}>Solid</button>
        <button className={b(look === "textured")} onClick={() => setLook("textured")}>Textured</button>
        <span className="mx-1 h-4 w-px bg-line" />
        <button className={b(stats)} onClick={() => setStats((x) => !x)}><BarChart3 size={12} className="inline" /> Statistics</button>
        <button className={b(bounds)} onClick={() => setBounds((x) => !x)}><Square size={12} className="inline" /> Bounding box</button>
      </div>
      {err && <div className="absolute inset-x-2 bottom-2 rounded bg-panel/90 px-2 py-1 text-[11.5px] text-bad">Could not load the model: {err}</div>}
      {stats && info && (
        <div className="absolute bottom-2 left-2 max-w-[60%] rounded-md bg-panel/90 px-2.5 py-1.5 text-[11px] leading-relaxed backdrop-blur">
          <div><Box size={11} className="inline text-gold" /> {info.vertices.toLocaleString()} vertices · {info.triangles.toLocaleString()} triangles · {info.meshes} mesh{info.meshes === 1 ? "" : "es"}</div>
          <div className="text-mute">Size {info.size.map((x) => x.toFixed(3)).join(" × ")} m · materials: {info.materials.join(", ") || "none"}</div>
          {info.parts.length > 0 && <div className="text-faint">Objects: {info.parts.map((p) => `${p.name} (${p.triangles.toLocaleString()})`).join(", ")}</div>}
          {(info.collapsed?.length ?? 0) > 0 && <div className="text-bad">Collapsed (draws nothing): {info.collapsed!.join(", ")}</div>}
        </div>)}
    </div>
  );
}
