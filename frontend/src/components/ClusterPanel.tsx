import { useEffect, useState } from "react";
import { Download, Loader2, Network, Plus, X } from "lucide-react";
import { cluster, type ClusterStatus } from "../api";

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
    </div>
  );
}
