// Models are shown by their real Demon AI (Ollama) name, e.g. qwen3.8:27b or gemma4:26b-a4b-it-mtp-q4_K_M.
export const modelLabel = (id?: string) => id || "Demon";
export const kTok = (n: number) => (n >= 1024 ? `${Math.round(n / 1024)}K` : String(n));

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
