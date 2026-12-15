// Models are shown by their real Demon AI (Ollama) name, e.g. qwen3.8:27b or gemma4:26b-a4b-it-mtp-q4_K_M.
export const modelLabel = (id?: string) => id || "Demon";
export const kTok = (n: number) => (n >= 1024 ? `${Math.round(n / 1024)}K` : String(n));

// The Thinking slider. Each level sets how hard Demon thinks AND how much context it gets: Low-High use half of the model's best
// context, Extra-Ultra three quarters, King the best (measured on this PC, all on the GPU), Max the model's full window.
export const EFFORTS: { name: string; short: string; desc: string }[] = [
  { name: "Low", short: "Low", desc: "Quick, direct answers. Fastest." },
  { name: "Medium", short: "Med", desc: "Balanced. Good for everyday questions." },
  { name: "High", short: "High", desc: "Thinks it through before answering." },
  { name: "Extra", short: "Extra", desc: "Thinks longer and double-checks its reasoning." },
  { name: "Deep", short: "Deep", desc: "Deep thinking, then reviews its own answer once." },
  { name: "Ultra", short: "Ultra", desc: "Exhaustive: thinks deeply and improves its answer twice." },
  { name: "King", short: "King", desc: "This model's best context on your PC (measured, stays fully on the GPU). Plans, answers, then reviews it twice." },
  { name: "Max", short: "Max", desc: "Unlocks the model's full context window. What does not fit the GPU runs from system RAM, so replies get much slower." },
];
export const SVC_KEY: Record<string, string> = { 'Demon AI': 'ollama', Davency: 'comfyui', '3D Engine': 'blender' };
