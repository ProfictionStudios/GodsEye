import { useEffect, useState } from "react";
import { Download, ExternalLink, Loader2, Network, Play, Plus, Square, X } from "lucide-react";
import { cluster, type ClusterStatus, type LlamaInfo, type PoolPlan, type PoolStatus } from "../api";
import { useApp } from "../store";
import { kTok } from "../models";
import { useCtxTable } from "./Chat";

/** GPU pool: this PC's GPUs plus every worker PC on your private network (cluster/GodsEye-Worker.bat), each GPU's VRAM and the total.
 * Connect asks the network who is there (and any address you added) and checks each worker's RPC port. Nothing here is estimated:
 * this PC's numbers come from nvidia-smi now, a worker's from llama.cpp on that PC when its worker started. */

const gb = (mb: number) => (mb / 1024).toFixed(1);

export default function ClusterPanel() {
  const [st, setSt] = useState<ClusterStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => cluster.status().then((s) => { setSt(s); setErr(null); }).catch((e) => setErr(e.message));
  useEffect(() => {
    load();
    const t = window.setInterval(() => { if (!document.hidden) load(); }, 20000);
    return () => window.clearInterval(t);
  }, []);

  const connect = async (addresses: string[] = []) => {
    setBusy(true); setNote(null); setErr(null);
    try {
      const s = await cluster.connect(addresses);
      setSt(s);
      const n = s.workers.length;
      const bad = s.workers.filter((w) => !w.online).length;
      setNote(n === 0 ? "No worker answered. Is GodsEye-Worker.bat running on the other PC, on the same Wi-Fi (set to Private)? If your router blocks broadcasts, add the worker's address with +."
        : `${n} worker PC${n > 1 ? "s" : ""} found${bad ? `, ${bad} not reachable on the RPC port` : ""}.`);
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  const add = () => {
    const a = window.prompt("Address of a worker PC on your network (shown in its worker window), e.g. 192.168.1.17");
    if (a && a.trim()) connect([a.trim()]);
  };
  const forget = async (ip?: string) => {
    if (!ip && !window.confirm("Forget every worker PC? They keep running until you close their windows; press Connect to find them again.")) return;
    try { setSt(await cluster.forget(ip)); setNote(null); } catch (e: any) { setErr(e.message); }
  };

  const t = st?.total;
  return (
    <div className="space-y-2 text-[12px]">
      {t && <div className="flex items-baseline justify-between"><span className="text-mute">{t.gpus} GPU{t.gpus === 1 ? "" : "s"} · {t.pcs} PC{t.pcs === 1 ? "" : "s"}</span>
        <span className="tabular-nums text-ink" title={`This PC ${t.this_pc_gb} GB + workers ${t.workers_gb} GB · ${t.free_gb} GB free now`}><span className="font-medium">{t.vram_gb} GB</span> VRAM</span></div>}
      {st?.gpus.map((g, i) => (
        <div key={`${g.pc}-${g.id}-${i}`} className="flex items-center justify-between gap-2" title={`${g.id} · ${gb(g.free_mb)} GB free · ${g.source}${g.ip ? ` · ${g.ip}` : ""}`}>
          <span className="flex min-w-0 items-center gap-2">
            <span className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${g.online ? "bg-ok" : "bg-warn"}`} />
            <span className="min-w-0 truncate text-mute"><span className="text-ink">{g.name.replace(/^NVIDIA GeForce |^AMD Radeon /, "")}</span> <span className="text-faint">· {g.where === "this PC" ? "this PC" : g.pc}</span></span>
          </span>
          <span className={`shrink-0 tabular-nums ${g.online ? "text-ink" : "text-faint line-through"}`}>{gb(g.total_mb)} GB</span>
          {g.where === "worker" && i === st.gpus.findIndex((x) => x.ip === g.ip) &&
            <button className="shrink-0 text-faint hover:text-bad" title={`Forget ${g.pc}`} onClick={() => forget(g.ip!)}><X size={11} /></button>}
        </div>
      ))}
      {(st?.workers ?? []).filter((w) => !w.tag_ok).map((w) => (
        <div key={w.ip} className="text-[11px] text-warn">{w.name} runs llama.cpp {w.tag || "?"}, not {st!.tag}: run GodsEye-Worker.bat /reinstall there.</div>))}
      {(st?.missing ?? []).length > 0 && <div className="text-[11px] text-faint">Not found at the last Connect: {st!.missing.map((m) => m.name).join(", ")}</div>}
      {note && <div className="text-[11px] text-mute">{note}</div>}
      {err && <div className="text-[11px] text-warn">{err}</div>}
      <div className="flex items-center gap-1.5 pt-1">
        <button className="btn !py-1 text-xs" disabled={busy} onClick={() => connect()} title="Find the worker PCs on your network and connect them">
          {busy ? <Loader2 size={12} className="animate-spin" /> : <Network size={12} />} Connect</button>
        <button className="btn !p-1.5" disabled={busy} onClick={add} title="Add a worker PC by its address"><Plus size={12} /></button>
        <a className="btn !p-1.5" href="/api/cluster/worker.bat" download title="Download GodsEye-Worker.bat: copy it to each other PC and double-click it there"><Download size={12} /></a>
        {(st?.workers.length ?? 0) > 0 && <button className="ml-auto text-[11px] text-faint hover:text-ink" onClick={() => forget()}>Forget all</button>}
      </div>
      <PoolModel workers={(st?.workers ?? []).filter((w) => w.online && w.tag_ok).length} />
    </div>
  );
}

/** One model across every connected GPU: llama-server on this PC with --rpc to each worker. What each device holds comes from
 * llama-server's own load log. While it runs it uses the 3090's VRAM: Demon AI models are unloaded when it starts. */
function PoolModel({ workers }: { workers: number }) {
  const { models, model: chatModel } = useApp();
  const ctxTable = useCtxTable();
  const [info, setInfo] = useState<LlamaInfo | null>(null);
  const [pool, setPool] = useState<PoolStatus | null>(null);
  const [model, setModel] = useState("");
  const [ctx, setCtx] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [plan, setPlan] = useState<PoolPlan | null>(null);
  useEffect(() => { if (model) cluster.poolPlan(model).then(setPlan).catch(() => setPlan(null)); }, [model, workers]);   // re-planned when workers change
  const installing = info?.install.status === "downloading" || info?.install.status === "extracting";
  const loading = pool?.status === "loading" && pool.running;

  useEffect(() => {
    let alive = true;
    const tick = () => {
      if (document.hidden) return;
      cluster.llama().then((x) => alive && setInfo(x)).catch(() => {});
      cluster.pool().then((x) => {
        if (!alive) return;
        setPool((old) => {
          if ((old?.status === "ready") !== (x.status === "ready" && x.running)) window.dispatchEvent(new Event("ge-pool-changed"));
          return x;
        });
      }).catch(() => {});
    };
    tick();
    const t = window.setInterval(tick, installing || loading ? 2000 : 15000);
    return () => { alive = false; window.clearInterval(t); };
  }, [installing, loading]);
  useEffect(() => { if (!model && models.length) setModel(models.includes(chatModel) ? chatModel : models[0]); }, [models, model, chatModel]);   // the chat's model

  const act = async (f: () => Promise<any>) => { setBusy(true); setErr(null); try { await f(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const best = ctxTable[model]?.best;
  const mb = (n: number) => `${(n / 1024).toFixed(1)} GB`;

  if (!info) return null;
  return (
    <div className="mt-2 space-y-1.5 border-t border-line pt-2.5">
      <div className="text-[11.5px] font-medium text-mute">Run a model across these GPUs</div>
      {info.installed.length === 0 ? (
        <>
          <div className="text-[11px] text-faint">Needs llama.cpp {info.tag} on this PC too (the same build as the workers).</div>
          {installing ? <div className="flex items-center gap-1.5 text-[11px] text-mute"><Loader2 size={11} className="animate-spin" />
              {info.install.status === "extracting" ? "Unpacking…" : `Downloading ${info.install.file}: ${info.install.done_mb} of about ${info.install.total_mb} MB`}</div>
            : <div className="flex flex-wrap gap-1.5">{info.options.map((o) => (
                <button key={o.flavour} className="btn !py-1 text-[11px]" disabled={busy} onClick={() => act(async () => setInfo(await cluster.install(o.flavour)))}
                  title={`Downloads ${o.mb} MB from github.com/ggml-org/llama.cpp (release ${info.tag})`}><Download size={11} /> {o.label} · {o.mb} MB</button>))}</div>}
          {info.install.status === "failed" && <div className="text-[11px] text-warn">{info.install.error}</div>}
        </>
      ) : pool?.status && (pool.running || pool.status === "failed") ? (
        <>
          <div className="flex items-center justify-between gap-2">
            <span className="min-w-0 truncate"><span className="text-ink">{pool.model}</span> <span className="text-faint">· {kTok(pool.ctx || 0)} · {pool.flavour}</span></span>
            <button className="btn !py-0.5 text-[11px]" disabled={busy} onClick={() => act(async () => { setPool(await cluster.poolStop()); window.dispatchEvent(new Event("ge-pool-changed")); })}>
              <Square size={10} /> {pool.running ? "Stop" : "Clear"}</button>
          </div>
          {pool.status === "loading" && <div className="flex items-start gap-1.5 text-[11px] text-mute"><Loader2 size={11} className="mt-0.5 shrink-0 animate-spin" />
            <span className="min-w-0 break-words">Loading{pool.workers?.length ? ` (sending each worker its share over the network: slow the first time)` : ""}… <span className="text-faint">{pool.last_line}</span></span></div>}
          {pool.status === "failed" && <div className="text-[11px] text-warn">{pool.error}</div>}
          {(pool.devices ?? []).filter((d) => d.total_mb >= 64).map((d) => (   // small host buffers (tens of MB) are left out
            <div key={d.device} className="flex items-center justify-between gap-2 text-[11px]" title={`model ${mb(d.model_mb)} · memory (KV) ${mb(d.kv_mb)} · compute ${mb(d.compute_mb)}`}>
              <span className="min-w-0 truncate text-mute">{d.where === "worker" ? (d.pc || d.ip) : d.where === "cpu" ? "this PC's RAM (CPU)" : "this PC"} <span className="text-faint">· {d.device}</span></span>
              <span className="shrink-0 tabular-nums text-ink">{mb(d.total_mb)}</span></div>))}
          {pool.layers && <div className="text-[11px] text-faint">{pool.layers.on_gpu} of {pool.layers.total} layers on GPUs{(pool.skipped ?? []).length ? ` · not used: ${pool.skipped!.join(", ")}` : ""}</div>}
          {pool.status === "ready" && <div className="text-[11px] text-mute">Ready. The chat now answers with <span className="text-ink">GPU pool</span> (options › Who answers to change it); agents see it as the provider "pool".
            {pool.chat_url && <> <a className="inline-flex items-center gap-0.5 text-gold hover:underline" href={pool.chat_url} target="_blank" rel="noreferrer">llama.cpp chat <ExternalLink size={10} /></a></>}</div>}
        </>
      ) : (
        <>
          <div className="flex gap-1.5">
            <select className="field !py-1 text-[11.5px]" value={model} onChange={(e) => { setModel(e.target.value); setCtx(0); }}>{models.map((m) => <option key={m} value={m}>{m}</option>)}</select>
            <select className="field !w-auto !py-1 text-[11.5px]" value={ctx} onChange={(e) => setCtx(+e.target.value)}
              title={`Up to ${plan ? kTok(plan.max_ctx) : "the model's"} maximum (what the model was trained for). Free VRAM in the pool now: ${plan?.free_gb ?? "?"} GB`}>
              <option value={0}>Auto{plan ? ` · ${kTok(plan.auto)}` : ""}</option>
              {(plan?.options ?? []).map((o) => <option key={o.ctx} value={o.ctx} disabled={!o.fits}>{kTok(o.ctx)}{o.need_gb != null ? ` · ${o.need_gb} GB` : ""}{o.ctx === plan!.max_ctx ? " (model max)" : o.ctx === best ? " (best here)" : ""}{o.fits ? "" : " · too big"}</option>)}</select>
          </div>
          <button className="btn btn-gold !py-1 text-xs" disabled={busy || !model} onClick={() => act(async () => setPool(await cluster.poolUse(model, ctx || undefined)))}
            title="Finds the worker PCs on your network now, unloads the Demon AI models from this PC's GPU, then loads this model across this PC and every worker. The chat then answers with it until you press Stop.">
            {busy ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />} Use multi-GPU (Wi-Fi)</button>
          {plan && <div className="text-[11px] text-faint">Free VRAM {plan.free_gb} GB ({plan.devices.map((d) => `${d.pc === "this PC" ? "this PC" : d.gpu?.replace(/^NVIDIA GeForce |^AMD Radeon /, "")} ${d.gb}`).join(" + ")}) · {model} goes up to {kTok(plan.max_ctx)}: {plan.auto >= plan.max_ctx ? "all of it fits" : `${kTok(plan.auto)} fits now`}</div>}
          <div className="text-[11px] text-faint">{workers ? `${workers} worker PC${workers > 1 ? "s" : ""} connected now; ` : ""}it looks for worker PCs again when you press it, and Auto then uses their VRAM too.</div>
        </>
      )}
      {err && <div className="text-[11px] text-warn">{err}</div>}
    </div>
  );
}
