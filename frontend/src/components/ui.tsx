import { useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

/** Animated on/off switch. The whole row is clickable. */
export function Toggle({ on, onChange, disabled, label }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; label?: string }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} className="switch" onClick={() => onChange(!on)} />;
}

/** A setting row: title and one short line on the left, a switch (or any control) on the right. */
export function Setting({ title, hint, children }: { title: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="row">
      <div className="min-w-0"><div className="text-[13.5px] text-ink">{title}</div>{hint && <div className="mt-0.5 text-[12px] leading-snug text-faint">{hint}</div>}</div>
      <div className="shrink-0">{children}</div>
    </div>
  );
}

export function SwitchRow({ title, hint, on, onChange, disabled }: { title: string; hint?: ReactNode; on: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return <Setting title={title} hint={hint}><Toggle on={on} onChange={onChange} disabled={disabled} label={title} /></Setting>;
}

/** Long explanations stay out of the way until asked for. */
export function More({ label = "Learn more", children }: { label?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-2">
      <button className="flex items-center gap-1 text-[12px] text-faint hover:text-mute" onClick={() => setOpen(!open)}>
        <ChevronDown size={13} className={`transition-transform ${open ? "rotate-180" : ""}`} /> {label}
      </button>
      {open && <div className="slidedown mt-2 space-y-2 text-[12px] leading-relaxed text-mute">{children}</div>}
    </div>
  );
}
