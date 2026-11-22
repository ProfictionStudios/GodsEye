// Friendly names for the local models. The real Demon AI id is always shown next to it on the Models page.
export interface Alias { name: string; tag: string; blurb: string }

export const ALIASES: Record<string, Alias> = {
  "qwen3.5:9b": { name: "Demon O1 Fast", tag: "Fast", blurb: "Smallest model (9B): the quickest replies and the lightest on VRAM." },
  "qwen3.5:27b": { name: "Demon O1 Writing", tag: "Writing", blurb: "27B model: balanced, a good pick for writing and summaries." },
  "qwen3.6:27b": { name: "Demon O1 Coding", tag: "Coding", blurb: "27B model: suggested for code and structured answers." },
  "qwen3.8:27b": { name: "Demon O1 Advanced", tag: "Advanced", blurb: "Newest 27B model: best all-round answers. The default." },
  "qwen3.6:35b": { name: "Demon O1 Advanced XL", tag: "Advanced XL", blurb: "Largest model (35B): deepest answers, slowest, uses the most VRAM." },
};

export const modelLabel = (id?: string) => (id ? ALIASES[id]?.name ?? `Demon · ${id}` : "Demon");
export const modelTag = (id?: string) => (id ? ALIASES[id]?.tag ?? "" : "");

export const EFFORTS: { name: string; desc: string }[] = [
  { name: "Low", desc: "Quick, direct answers. Fastest." },
  { name: "Medium", desc: "Balanced. Good for everyday questions." },
  { name: "High", desc: "Thinks it through before answering." },
  { name: "Extra", desc: "Thinks longer and double-checks its reasoning." },
  { name: "Max", desc: "Deep thinking, then reviews its own answer once." },
  { name: "Ultra", desc: "Exhaustive: thinks deeply and improves its answer twice." },
  { name: "Code King", desc: "Built for code: plans, writes, then reviews it twice for bugs. Slowest." },
];
export const SVC_KEY: Record<string, string> = { 'Demon AI': 'ollama', Davency: 'comfyui', '3D Engine': 'blender' };
