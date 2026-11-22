export type ThemeId = "warm" | "paper" | "studio" | "dark" | "light" | "gold" | "green" | "retro";

export interface ThemeDef { id: ThemeId; name: string; note: string; bg: string; panel: string; accent: string; ink: string }

// The swatch colours mirror the CSS variables in index.css (used only for the preview chips in Settings).
export const THEMES: ThemeDef[] = [
  { id: "warm", name: "Warm Dark", note: "Warm charcoal with a clay accent (default)", bg: "#262624", panel: "#1f1e1d", accent: "#d97757", ink: "#f5f4ee" },
  { id: "paper", name: "Paper", note: "Warm paper light with a clay accent", bg: "#faf9f5", panel: "#f3f1ea", accent: "#c96442", ink: "#141413" },
  { id: "studio", name: "Studio", note: "Neutral graphite with a calm blue accent", bg: "#232322", panel: "#1b1b1a", accent: "#7aa7f5", ink: "#f2f1ec" },
  { id: "retro", name: "Retro Navy", note: "Navy + sky blue, like the Reborn Games poster", bg: "#0e1741", panel: "#16245f", accent: "#5bc8ff", ink: "#ffffff" },
  { id: "dark", name: "Dark", note: "Pure black with a magenta accent", bg: "#000000", panel: "#0c0c0d", accent: "#f259c8", ink: "#ffffff" },
  { id: "light", name: "White", note: "Clean white page, purple accent", bg: "#ffffff", panel: "#f1f3f6", accent: "#6d28d9", ink: "#14161a" },
  { id: "gold", name: "Old Gold", note: "Dark brown-black with old gold", bg: "#0c0904", panel: "#19130a", accent: "#d9b04a", ink: "#f5e9c8" },
  { id: "green", name: "Green", note: "Terminal-style dark green", bg: "#03100a", panel: "#0a2416", accent: "#35e07d", ink: "#e6ffee" },
];

export const DEFAULT_THEME: ThemeId = "warm";
export const applyTheme = (id: ThemeId) => { document.documentElement.dataset.theme = id; try { localStorage.setItem("ge-theme", id); } catch { /* ignore */ } };
export const savedTheme = (): ThemeId => {
  try {
    if (!localStorage.getItem("ge-theme-v2")) {   // 22 Nov 2026: the Claude-like layout switches once to Warm Dark; any theme can be picked again
      localStorage.setItem("ge-theme-v2", "1");
      localStorage.setItem("ge-theme", DEFAULT_THEME);
    }
    return (localStorage.getItem("ge-theme") as ThemeId) || DEFAULT_THEME;
  } catch { return DEFAULT_THEME; }
};

// ---- animations on/off (also follows the OS "reduce motion" setting until you choose)
export const applyMotion = (on: boolean) => { document.documentElement.dataset.motion = on ? "on" : "off"; try { localStorage.setItem("ge-motion", on ? "on" : "off"); } catch { /* ignore */ } };
export const savedMotion = (): boolean => {
  try { const v = localStorage.getItem("ge-motion"); if (v) return v === "on"; } catch { /* ignore */ }
  return !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
};
applyMotion(savedMotion());
