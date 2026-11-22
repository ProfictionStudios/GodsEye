import { useEffect, useState } from "react";
import { Loader2, RefreshCw, Trash2 } from "lucide-react";
import { SwitchRow } from "../ui";
import { Card, Pill, ago } from "./parts";

// Graphify code graphs of the projects opened in the Code tab. Demon gets the slice of the graph related to each request instead of
// whole files, so a long project fits in a normal context window. Built in God's Eye's cache; your project folders are never written.
async function call(url: string, body?: any) {
  const r = await fetch(url, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : undefined);
  const j = await r.json();
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}

export default function ProjectGraphs() {
  const [d, setD] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  const load = () => call("/api/aim/graphs").then(setD).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  const build = async (root: string) => { setBusy(root); setErr(""); try { await call("/api/aim/graphs/build", { root }); await load(); } catch (e: any) { setErr(e.message); } finally { setBusy(""); } };
  return (
    <Card title="Project graphs (Graphify)" right={d && (d.installed ? <Pill tone="ok">Graphify installed</Pill> : <Pill tone="bad">Graphify not found</Pill>)}>
      <p className="mb-3 text-[12px] leading-relaxed text-faint">For projects opened in the Code tab, God's Eye builds a code graph (files, classes, functions, calls, imports) with Graphify, without any AI model.
        Each request then starts with the part of the graph related to it, with file:line, and Demon can ask the graph more. A large project fits in a normal memory length this way, instead of needing a huge window.
        Graphs live in {d?.where ?? "God's Eye's cache"}; your project folders are never written to. They refresh in the background when a project is opened.</p>
      {d && <SwitchRow title="Use project graphs" hint="Build graphs for Code tab projects and give Demon the related slice." on={d.enabled} onChange={async (v) => setD(await call("/api/aim/graphs/enabled", { on: v }))} />}
      <div className="mt-2 space-y-1">
        {!d && !err && <Loader2 size={14} className="animate-spin text-faint" />}
        {d?.graphs.length === 0 && <div className="text-[12px] text-faint">No project opened in the Code tab yet.</div>}
        {d?.graphs.map((g: any) => (
          <div key={g.root} className="flex items-center justify-between gap-3 rounded-lg bg-surface px-3 py-2 text-[12px]">
            <div className="min-w-0"><div className="truncate text-ink">{g.root}</div>
              <div className="text-faint">{g.building ? "building…" : g.built ? `${g.nodes} nodes · ${g.edges} links · ${g.files} code files · built ${ago(g.built)} in ${g.seconds}s` : "no graph yet"}{g.error ? <span className="text-bad"> · {g.error}</span> : null}</div></div>
            <div className="flex shrink-0 gap-1">
              <button className="btn !py-1 text-xs" disabled={!!busy || !d.installed} onClick={() => build(g.root)}>{busy === g.root ? <Loader2 size={13} className="animate-spin" /> : <RefreshCw size={13} />} {g.built ? "Update" : "Build"}</button>
              {g.built && <button className="btn !py-1 text-xs hover:!border-bad hover:!text-bad" disabled={!!busy} title="Delete this graph from God's Eye's cache (the project is not touched)" onClick={async () => { await call("/api/aim/graphs/remove", { root: g.root }); load(); }}><Trash2 size={13} /></button>}
            </div>
          </div>))}
      </div>
      {err && <div className="mt-2 text-[12px] text-bad">{err}</div>}
    </Card>
  );
}
