import { useCallback, useEffect, useState } from "react";
import { Check, Download, Loader2, Pin, Save, Trash2, X } from "lucide-react";
import { pm, type CtxPresets, type CtxReport, type PmImage, type PmPanel } from "../memoryApi";

// Project memory of one chat: what is stored on this PC and sent with every request (original pictures, accepted / latest pictures,
// pinned instructions, the summary of older messages), the context usage of the last request and the chat's context preset.

const k = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : String(n));

export function ContextMeter({ r }: { r: CtxReport | undefined }) {
  if (!r || r.error || !r.budget) return null;
  const pct = Math.min(100, Math.round((100 * r.tokens) / r.budget));
  return (
    <span className="flex items-center gap-1.5 text-[11px] text-faint" title={`Last request: ${r.tokens.toLocaleString()} tokens (${r.exact ? "exact count" : "estimate"}) of ${r.budget.toLocaleString()} usable in a ${r.num_ctx.toLocaleString()}-token window. ${r.text_tokens.toLocaleString()} text, ${r.image_tokens.toLocaleString()} pictures (${r.pictures.length}), ${r.tool_tokens.toLocaleString()} tools. ${r.messages_sent} of ${r.messages_total} messages sent${r.summary ? " + summary of the older ones" : ""}.`}>
      <span className="h-1.5 w-14 overflow-hidden rounded bg-raised"><span className={`block h-full ${pct > 85 ? "bg-warn" : "bg-gold"}`} style={{ width: `${pct}%` }} /></span>
      {k(r.tokens)} / {k(r.budget)}
    </span>
  );
}

function Thumb({ img, accepted, onAccept }: { img: PmImage; accepted?: boolean; onAccept?: () => void }) {
  return (
    <div className="relative w-[88px] shrink-0" title={`${img.file} · v${img.version} · ${img.model}${img.request ? ` · ${img.request}` : ""}`}>
      {img.url ? <img src={img.url} className={`h-[88px] w-[88px] rounded border object-cover ${accepted ? "border-ok" : "border-line"}`} /> : <div className="h-[88px] w-[88px] rounded border border-line" />}
      <div className="truncate text-[10px] text-faint">v{img.version} {img.model}</div>
      {onAccept && !accepted && <button className="absolute right-1 top-1 rounded bg-black/70 px-1 text-[10px] text-ok" onClick={onAccept}><Check size={10} className="inline" /> accept</button>}
      {accepted && <span className="absolute right-1 top-1 rounded bg-black/70 px-1 text-[10px] text-ok">accepted</span>}
    </div>
  );
}

export default function ProjectMemory({ cid, model, refresh, onClose, onDeleted }: { cid: string; model?: string; refresh: number; onClose: () => void; onDeleted?: () => void }) {
  const [p, setP] = useState<PmPanel | null>(null);
  const [pre, setPre] = useState<CtxPresets | null>(null);
  const [pin, setPin] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [del, setDel] = useState({ open: false, chat: false });
  const load = useCallback(async () => { try { setP(await pm.forChat(cid)); } catch (e: any) { setErr(e.message); } }, [cid]);
  useEffect(() => { load(); }, [load, refresh]);
  const m = p?.state.active_model || model;
  useEffect(() => { if (m) pm.presets(m, cid).then(setPre).catch(() => setPre(null)); }, [m, cid, refresh]);
  const act = async (fn: () => Promise<unknown>, done?: string) => { setErr(""); setMsg(""); try { await fn(); await load(); if (done) setMsg(done); } catch (e: any) { setErr(e.message); } };
  const accepted = new Set(Object.values(p?.slots || {}).map((s) => s.approved_id).filter(Boolean));
  const ctx = p?.state.context;
  return (
    <div className="fixed bottom-0 right-0 top-12 z-30 flex w-[350px] flex-col border-l border-line bg-panel text-[12px] shadow-2xl">
      <div className="flex items-center gap-2 border-b border-line px-3 py-2">
        <span className="font-medium">Project memory</span><span className="truncate text-faint">{p?.project.name}</span>
        <button className="btn-ghost btn ml-auto !px-1.5 !py-1" onClick={onClose}><X size={14} /></button>
      </div>
      {!p ? <div className="p-6 text-center text-faint">{err || <Loader2 className="mx-auto animate-spin" />}</div> : (
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3">
          <div className="text-[11px] text-faint">Stored on this PC in {p.database}; pictures in {p.storage}. Saved after every change, kept until you delete the project.</div>
          <section>
            <div className="label mb-1">Context</div>
            {ctx && !ctx.error ? <div className="space-y-0.5">
              <ContextMeter r={ctx} />
              <div className="text-faint">Last request to {ctx.model}: {ctx.tokens.toLocaleString()} of {ctx.budget.toLocaleString()} tokens ({ctx.exact ? "exact" : "estimated"}), {ctx.messages_sent}/{ctx.messages_total} messages, {ctx.pictures.length} picture(s), {ctx.pinned} pinned rule(s){ctx.summary ? ", summary of older messages" : ""}.</div>
              {ctx.pictures.map((x, i) => <div key={i} className="text-faint">Picture {i + 1}: {x.label} ({x.file})</div>)}
            </div> : <div className="text-faint">{ctx?.error ? `Not added to the last request: ${ctx.error}` : "No Demon request in this chat yet."}</div>}
            {pre && <div className="mt-2">
              <div className="mb-1 text-faint">Context preset for {pre.model} (model limit {pre.model_max?.toLocaleString() ?? "?"}, fits on the GPU now: {pre.gpu_max.toLocaleString()})</div>
              <div className="grid grid-cols-2 gap-1">
                {pre.presets.map((x) => (
                  <button key={x.key} disabled={!x.available} title={`${x.use}. ${x.reason}`}
                    className={`rounded border px-2 py-1 text-left text-[11px] disabled:opacity-40 ${(p.settings.context_preset || pre.chosen) === x.key ? "border-gold text-gold" : "border-line"}`}
                    onClick={() => act(() => pm.setPreset(cid, x.key, pre.model), `${x.label} set`).then(() => pm.presets(pre.model, cid).then(setPre))}>
                    <div className="font-medium">{x.label} · {k(x.tokens)}</div><div className="text-faint">{x.available ? (x.on_gpu === false ? "part in RAM" : x.need_gb ? `${x.need_gb} GB` : "ok") : "not available"}</div>
                  </button>))}
              </div>
              {!p.settings.context_preset && <div className="mt-1 text-faint">Not set: the global context length ({pre.default_tokens.toLocaleString()}) is used.</div>}
            </div>}
          </section>
          <section>
            <div className="label mb-1">Original references ({p.originals.length})</div>
            <div className="flex gap-2 overflow-x-auto">{p.originals.map((i) => <Thumb key={i.id} img={i} />)}</div>
            {p.originals.length === 0 && <div className="text-faint">No picture uploaded in this chat.</div>}
          </section>
          {p.latest.length > 0 && <section>
            <div className="label mb-1">Generated pictures (newest first)</div>
            <div className="flex gap-2 overflow-x-auto">{p.latest.map((i) => <Thumb key={i.id} img={i} accepted={accepted.has(i.id)} onAccept={() => act(() => pm.accept(p.project.id, i.id), "accepted: it is sent with every following request")} />)}</div>
          </section>}
          <section>
            <div className="label mb-1">Pinned instructions (sent with every request, never summarised away)</div>
            {p.instructions.map((i) => (
              <div key={i.id} className="mb-1 flex items-start gap-1.5"><Pin size={11} className="mt-0.5 shrink-0 text-gold" /><span className="flex-1">{i.text}<span className="text-faint"> · {i.source}</span></span>
                <button className="text-faint hover:text-bad" onClick={() => act(() => pm.unpin(p.project.id, i.id))}><X size={12} /></button></div>))}
            <div className="flex gap-1"><input className="field !py-1 text-[12px]" placeholder="e.g. Never change the rotor colour" value={pin} onChange={(e) => setPin(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && pin.trim() && act(async () => { await pm.pin(p.project.id, pin.trim()); setPin(""); })} />
              <button className="btn !py-1 text-xs" disabled={!pin.trim()} onClick={() => act(async () => { await pm.pin(p.project.id, pin.trim()); setPin(""); })}>Pin</button></div>
          </section>
          {p.summary && <section><div className="label mb-1">Summary of older messages ({p.summary.tokens.toLocaleString()} tokens, {p.summary.model})</div>
            <pre className="max-h-40 overflow-y-auto whitespace-pre-wrap rounded bg-surface p-2 text-[11px] text-mute">{p.summary.text}</pre></section>}
          <section>
            <div className="label mb-1">History</div>
            {p.history.slice(0, 40).map((h) => <div key={h.id} className="mb-0.5 text-[11px]"><span className="text-faint">{new Date(h.ts * 1000).toLocaleString()}</span> {h.text}</div>)}
          </section>
          <section className="flex flex-wrap gap-1.5">
            <button className="btn !py-1 text-xs" onClick={() => act(async () => { const r = await pm.save(p.project.id); if (r.damaged_images.length) throw new Error(`${r.damaged_images.length} stored picture(s) are missing or changed on disk`); }, "saved and checked: every stored picture is intact")}><Save size={12} /> Save project</button>
            <a className="btn !py-1 text-xs" href={pm.exportUrl(p.project.id)}><Download size={12} /> Export project</a>
            <button className="btn !py-1 text-xs !text-bad" onClick={() => setDel({ open: true, chat: false })}><Trash2 size={12} /> Delete project</button>
          </section>
          {del.open && <section className="rounded border border-bad/50 p-2">
            <div className="mb-1">Delete this chat and its project memory: the messages, {p.images_total} stored picture(s), pinned instructions, summaries and history. This cannot be undone.</div>
            <div className="mt-2 flex gap-1.5"><button className="btn !py-1 text-xs !text-bad" onClick={async () => {
              try { await pm.remove(p.project.id, true); onDeleted?.(); } catch (e: any) { setErr(e.message); } }}>Delete</button>
              <button className="btn-ghost btn !py-1 text-xs" onClick={() => setDel({ open: false, chat: false })}>Cancel</button></div>
          </section>}
          {msg && <div className="text-ok">{msg}</div>}
          {err && <div className="text-bad">{err}</div>}
        </div>)}
    </div>
  );
}
