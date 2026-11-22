import { useState } from "react";
import { Loader2 } from "lucide-react";

const LABEL: Record<string, string> = { hips: "Hips / pelvis", spine: "Spine", neck: "Neck", head: "Head" };
const nice = (r: string) => LABEL[r] ?? `${r.startsWith("l_") ? "Left" : "Right"} ${r.slice(2).replace("upperarm", "upper arm").replace("forearm", "forearm")}`;

// Which bone of the character is the hips, the left thigh, ...: read from the skeleton in Blender, guessed from common rig names
// (Mixamo, Mesh2Motion / Unreal, Rigify, Unity humanoid), and editable by hand. The overrides go with the retarget request.
export default function BoneMapPanel({ cid, which, value, onChange }: { cid: string; which: string; value: Record<string, string>; onChange: (m: Record<string, string>) => void }) {
  const [map, setMap] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const load = async () => {
    setBusy(true); setErr("");
    try {
      const r = await fetch(`/api/characters/${cid}/bone-map?version=${encodeURIComponent(which)}`);
      const b = await r.json();
      if (!r.ok) throw new Error(b.detail || r.statusText);
      setMap(b);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  if (!map) return (
    <div>
      <button className="btn !py-1 text-xs" disabled={busy} onClick={load}>{busy ? <Loader2 size={13} className="animate-spin" /> : null} Check bone mapping</button>
      {err && <div className="mt-1 text-[11.5px] text-bad">{err}</div>}
    </div>);
  const bones: string[] = map.bones.map((b: any) => b.name);
  const missing = map.roles.filter((r: string) => map.required.includes(r) && !(value[r] || map.auto[r]));
  return (
    <div className="space-y-0.5">
      {missing.length > 0 ? <div className="text-[11.5px] text-bad">Map these by hand: {missing.map(nice).join(", ")}</div>
        : <div className="text-[11.5px] text-ok">All required bones mapped ({bones.length} bones in the skeleton).</div>}
      <div className="max-h-56 overflow-auto">
        {map.roles.map((r: string) => {
          const cur = value[r] ?? map.auto[r] ?? "";
          return (
            <div key={r} className="flex items-center gap-1 py-0.5">
              <span className={`w-24 shrink-0 text-[11px] ${map.required.includes(r) && !cur ? "text-bad" : "text-faint"}`}>{nice(r)}</span>
              <select className="input min-w-0 flex-1 !py-0.5 !text-[11px]" value={cur} onChange={(e) => onChange({ ...value, [r]: e.target.value })}>
                <option value="">(none)</option>{bones.map((b) => <option key={b} value={b}>{b}{map.auto[r] === b ? " (auto)" : ""}</option>)}
              </select>
            </div>);
        })}
      </div>
    </div>
  );
}
