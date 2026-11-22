import { useCallback, useEffect, useState } from "react";
import { Check, Database, Loader2, Pencil, Plus, Search, Trash2, X } from "lucide-react";
import { core } from "../../coreApi";
import { useApp } from "../../store";
import { Card, Pill, ago } from "./parts";

export default function AgentMemory() {
  const { settings } = useApp();
  const folders: string[] = settings.code_recent ?? [];
  const [root, setRoot] = useState<string>(folders[0] ?? "");
  const [data, setData] = useState<{ notes: any[]; user: any[]; index: any[] } | null>(null);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<any[] | null>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [edit, setEdit] = useState<{ id: string; text: string } | null>(null);
  const [add, setAdd] = useState({ text: "", kind: "decision" });
  const load = useCallback(() => core.memory(root || null).then(setData).catch((e) => setMsg({ ok: false, text: e.message })), [root]);
  useEffect(() => { load(); }, [load]);
  const idx = data?.index?.[0];
  const run = async (k: string, fn: () => Promise<any>, ok: (r: any) => string) => {
    setBusy(k); setMsg(null);
    try { const r = await fn(); setMsg({ ok: true, text: ok(r) }); await load(); } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  return (
    <>
      <Card title="Agent memory and retrieval">
        <p className="mb-3 text-[12px] text-faint">What agents remember. Project memory holds decisions, architecture notes and task results per project folder; agents add to it
          and you can edit or delete anything. Your long-term memory (preferences) is only added to with your approval. Before a task, agents retrieve only the passages that
          match it (keyword search with BM25 ranking over the indexed project files, notes and earlier chats); a whole repository is never pasted in.</p>
        <div className="flex flex-wrap items-center gap-2">
          <select className="input max-w-md !py-1 !text-[12px]" value={root} onChange={(e) => setRoot(e.target.value)}>
            <option value="">All projects</option>{folders.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
          {root && <button className="btn !py-1 text-xs" disabled={!!busy} onClick={() => run("index", () => core.index(root), (r) => `Indexed ${r.files} files into ${r.chunks} passages (${r.new_chunks} new, ${r.removed_files} files removed) in ${r.seconds}s. ${r.embeddings?.embedded ? `${r.embeddings.embedded} embedded with ${r.embeddings.model}.` : (r.embeddings?.reason ? "Vectors: " + r.embeddings.reason + "." : "")}`)}>
            {busy === "index" ? <Loader2 size={13} className="animate-spin" /> : <Database size={13} />} Index this project</button>}
          {idx && <span className="text-[11.5px] text-faint">{idx.files} files · {idx.chunks} passages · {idx.embedded ? `${idx.embedded} with vectors` : "keyword search only"} · {ago(idx.updated)}</span>}
        </div>
        <div className="mt-3 flex items-center gap-2">
          <input className="input flex-1 !py-1 !text-[12px]" placeholder="Try a search the way an agent would (e.g. where is the player jump handled)" value={q} onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && q.trim()) core.search(q, root || null).then((r) => setHits(r.hits)); }} />
          <button className="btn !py-1 text-xs" disabled={!q.trim()} onClick={() => core.search(q, root || null).then((r) => setHits(r.hits))}><Search size={13} /> Search</button>
        </div>
        {hits && <div className="mt-2 space-y-1.5">{hits.length ? hits.map((h, i) => (
          <div key={i} className="rounded-lg border border-line p-2 text-[12px]"><div className="mb-0.5 flex gap-2"><Pill>{h.kind}</Pill><span className="text-faint">{h.source}{h.line ? `:${h.line}` : ""}</span></div>
            <pre className="max-h-28 overflow-auto whitespace-pre-wrap text-[11.5px] text-mute">{String(h.text).slice(0, 800)}</pre></div>)) : <div className="text-[12px] text-faint">Nothing matched.</div>}</div>}
        {msg && <div className={`mt-2 text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
      </Card>

      <Card title={`Project memory${root ? "" : " (all projects)"}`}>
        <div className="mb-3 flex flex-wrap gap-2">
          <select className="input !py-1 !text-[12px]" value={add.kind} onChange={(e) => setAdd({ ...add, kind: e.target.value })}>
            <option value="decision">Decision</option><option value="architecture">Architecture</option><option value="note">Note</option>
          </select>
          <input className="input flex-1 !py-1 !text-[12px]" placeholder={root ? "Add a decision or note for this project" : "Pick a project above to add notes"} disabled={!root} value={add.text} onChange={(e) => setAdd({ ...add, text: e.target.value })} />
          <button className="btn !py-1 text-xs" disabled={!root || !add.text.trim()} onClick={() => run("add", () => core.addNote(add.text, root, add.kind), () => "Saved").then(() => setAdd({ ...add, text: "" }))}><Plus size={13} /> Add</button>
        </div>
        {(data?.notes ?? []).map((n) => (
          <div key={n.id} className="flex items-start gap-2 border-t border-line py-1.5 text-[12.5px]">
            <Pill tone={n.kind === "decision" || n.kind === "architecture" ? "gold" : "mute"}>{n.kind}</Pill>
            {edit && edit.id === n.id
              ? <input className="input flex-1 !py-0.5 !text-[12px]" value={edit.text} autoFocus onChange={(e) => setEdit({ id: edit.id, text: e.target.value })} />
              : <div className="min-w-0 flex-1 text-mute">{n.text}<div className="text-[10.5px] text-faint">{n.source} · {ago(n.updated)}{!root && n.root ? ` · ${n.root}` : ""}</div></div>}
            {edit && edit.id === n.id
              ? <><button className="btn-ghost btn !p-1" onClick={() => run("e" + n.id, () => core.editNote(n.id, edit.text), () => "Updated").then(() => setEdit(null))}><Check size={13} /></button>
                <button className="btn-ghost btn !p-1" onClick={() => setEdit(null)}><X size={13} /></button></>
              : <><button className="btn-ghost btn !p-1" title="Edit" onClick={() => setEdit({ id: n.id, text: n.text })}><Pencil size={13} /></button>
                <button className="btn-ghost btn !p-1" title="Delete" onClick={() => run("d" + n.id, () => core.deleteNote(n.id), () => "Deleted")}><Trash2 size={13} /></button></>}
          </div>
        ))}
        {!data?.notes?.length && <div className="text-[12px] text-faint">No project memory yet. Agents add task results and decisions here as they work.</div>}
      </Card>

      <Card title="Your long-term memory">
        <p className="mb-2 text-[12px] text-faint">The same memory chat uses (edit it in Context and Memory). Agents read it when it matches a task.</p>
        {(data?.user ?? []).slice(0, 40).map((m) => <div key={m.id} className="border-t border-line py-1 text-[12.5px] text-mute">{m.text}</div>)}
        {!data?.user?.length && <div className="text-[12px] text-faint">Empty.</div>}
      </Card>
    </>
  );
}
