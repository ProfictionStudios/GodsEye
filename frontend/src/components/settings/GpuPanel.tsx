import { useEffect, useState } from "react";
import { Loader2, Power } from "lucide-react";
import { aim } from "../../aimApi";
import QualityMode from "../QualityMode";
import { Card, Fact, Pill } from "./parts";

const bar = (v: number, max: number) => (
  <span className="mt-1 block h-1.5 overflow-hidden rounded bg-raised"><span className="block h-full bg-gold" style={{ width: `${Math.min(100, (v / Math.max(1, max)) * 100)}%` }} /></span>
);

export default function GpuPanel() {
  const [g, setG] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => {
    let stop = false;
    const tick = () => aim.gpu().then((x) => { if (!stop) setG(x); }).catch(() => {});
    tick();
    const t = window.setInterval(tick, 3000);
    return () => { stop = true; window.clearInterval(t); };
  }, []);
  const unload = async (t: "demon" | "davency") => {
    setBusy(t); setMsg(null);
    try { const r = await aim.unload(t); setMsg({ ok: r.ok, text: r.note + (r.unloaded?.length ? ` (${r.unloaded.join(", ")})` : "") }); } catch (e: any) { setMsg({ ok: false, text: e.message }); } finally { setBusy(""); }
  };
  if (!g) return <Card title="GPU and VRAM"><Loader2 size={16} className="animate-spin text-faint" /></Card>;
  const gpu = g.gpu || {};
  return (
    <>
      <Card title={`GPU and VRAM · ${gpu.name ?? "GPU"}`} right={g.running_job ? <Pill tone="gold">running: {g.running_job.kind}</Pill> : <Pill tone="ok">idle</Pill>}>
        <div className="grid gap-4 sm:grid-cols-4">
          <div className="text-[12px] text-faint">GPU use<div className="text-[15px] text-ink">{gpu.util ?? "?"}%</div>{bar(gpu.util ?? 0, 100)}</div>
          <div className="text-[12px] text-faint">VRAM<div className="text-[15px] text-ink">{((gpu.used_mb ?? 0) / 1024).toFixed(1)} / {((gpu.total_mb ?? 0) / 1024).toFixed(0)} GB</div>{bar(gpu.used_mb ?? 0, gpu.total_mb ?? 1)}</div>
          <div className="text-[12px] text-faint">RAM<div className="text-[15px] text-ink">{g.ram?.used_gb} / {g.ram?.total_gb} GB</div>{bar(g.ram?.used_gb ?? 0, g.ram?.total_gb ?? 1)}</div>
          <div className="text-[12px] text-faint">CPU · GPU temp<div className="text-[15px] text-ink">{g.cpu_percent ?? "?"}% · {gpu.temp ?? "?"} °C</div>{bar(g.cpu_percent ?? 0, 100)}</div>
        </div>
        <div className="mt-4">
          <Fact k="Running now" v={g.running_job ? `${g.running_job.kind}: ${g.running_job.label} · ${g.running_job.stage ?? ""}` : "nothing"} />
          <Fact k="Demon models loaded" v={g.demon_loaded.length ? g.demon_loaded.map((m: any) => `${m.name} (${m.vram_gb} GB VRAM${m.on_gpu_share != null && m.on_gpu_share < 1 ? `, ${Math.round(m.on_gpu_share * 100)}% on GPU, rest on CPU` : ""})`).join(" · ") : "none"} />
          <Fact k="Davency" v={g.davency.connected ? `${g.davency.torch_vram_gb} GB cached by PyTorch · ${g.davency.running} running, ${g.davency.pending} waiting` : "not connected"} />
          <Fact k="Processes on the GPU" v={(g.processes?.processes ?? []).map((p: any) => `${p.role || p.name} (pid ${p.pid}): ${p.util}% · ${p.mem_mb} MB`).join(" · ") || "none measured"} />
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <button className="btn !py-1 text-xs" disabled={!!busy || !!g.running_job || !g.demon_loaded.length} onClick={() => unload("demon")}>{busy === "demon" ? <Loader2 size={13} className="animate-spin" /> : <Power size={13} />} Unload Demon models</button>
          <button className="btn !py-1 text-xs" disabled={!!busy || !!g.running_job || !g.davency.connected} onClick={() => unload("davency")}>{busy === "davency" ? <Loader2 size={13} className="animate-spin" /> : <Power size={13} />} Free Davency VRAM</button>
          {g.running_job && <span className="self-center text-[11px] text-faint">Unloading is disabled while a generation runs.</span>}
        </div>
        {msg && <div className={`mt-2 text-[12px] ${msg.ok ? "text-ok" : "text-bad"}`}>{msg.text}</div>}
      </Card>
      <Card title="Memory rules on this GPU">
        <ul className="list-disc space-y-1 pl-5 text-[12px] text-mute">{g.policy.map((p: string) => <li key={p}>{p}</li>)}</ul>
      </Card>
      <Card title="Performance profile">
        <p className="mb-3 text-[12px] text-faint">FAST: smaller budgets and 1 MP pictures. HIGH QUALITY (balanced): medium budgets, 2.4 MP. ULTRA PRECISION: the largest budgets, 4 MP native pictures, 4K textures; slower, and it never lowers quality to fit.</p>
        <QualityMode />
      </Card>
    </>
  );
}
