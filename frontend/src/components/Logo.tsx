/** God's Eye mark, flat: an almond eye outline with a solid iris and pupil. One accent colour, no gradients. */
export function LogoMark({ size = 28, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" className={`text-gold ${className}`} fill="none" aria-label="God's Eye">
      <path d="M4 32 C14 16 25 12 32 12 C39 12 50 16 60 32 C50 48 39 52 32 52 C25 52 14 48 4 32 Z" stroke="currentColor" strokeWidth="5" strokeLinejoin="round" />
      <circle cx="32" cy="32" r="11" fill="currentColor" />
      <circle cx="32" cy="32" r="5" style={{ fill: "var(--color-bg)" }} />
    </svg>
  );
}

export function Wordmark({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex select-none items-center gap-2.5">
      <LogoMark size={compact ? 26 : 32} />
      {!compact && (
        <div className="text-[16px] font-semibold tracking-tight text-ink">God's Eye</div>
      )}
    </div>
  );
}
