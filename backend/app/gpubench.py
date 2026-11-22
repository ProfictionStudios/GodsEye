"""Measures real tensor-core throughput so Max Power can tell whether the 'gpu-unlock' tweak is active.

God's Eye does NOT apply the unlock (it is a boot-time firmware exploit); it only measures. A dense BF16/FP16 matrix
multiply with FP32 accumulation is timed on the GPU using ComfyUI's own PyTorch. Reference numbers for the RTX 3090 come
from the gpu-unlock README (75 -> 125 TFLOPS BF16), so the verdict is a hint, not proof: power/thermal limits and other
GPU work change the result.
"""
import asyncio, json, subprocess, time
from . import config as C, services

RESULT_FILE = C.CONFIG_DIR / "gpu_benchmark.json"
REF = {"3090": {"stock": 75, "unlocked": 125}}

SCRIPT = r'''
import torch, time, json
d = "cuda"
out = {"name": torch.cuda.get_device_name(0), "torch": torch.__version__}
n = 8192
for tag, dt in (("bf16", torch.bfloat16), ("fp16", torch.float16)):
    a = torch.randn(n, n, device=d, dtype=dt); b = torch.randn(n, n, device=d, dtype=dt)
    for _ in range(8): a @ b
    torch.cuda.synchronize()
    iters = 40; t = time.perf_counter()
    for _ in range(iters): a @ b
    torch.cuda.synchronize(); dtm = time.perf_counter() - t
    out[tag + "_tflops"] = round(2 * n ** 3 * iters / dtm / 1e12, 1)
    del a, b
torch.cuda.empty_cache()
print("@@BENCH@@" + json.dumps(out))
'''


def last() -> dict | None:
    try:
        return json.loads(RESULT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def verdict(name: str, bf16: float) -> dict:
    key = next((k for k in REF if k in name and "Ti" not in name), None)
    if not key:
        return {"state": "unknown", "text": "No published reference for this GPU, so only the measured speed is shown."}
    s, u = REF[key]["stock"], REF[key]["unlocked"]
    if bf16 >= u * 0.84:
        return {"state": "active", "text": f"{bf16} TFLOPS is near the unlocked rate (~{u}). The unlock looks ACTIVE.", "stock": s, "unlocked": u}
    if bf16 <= s * 1.17:
        return {"state": "stock", "text": f"{bf16} TFLOPS matches the stock half-rate (~{s}). The unlock is NOT active.", "stock": s, "unlocked": u}
    return {"state": "inconclusive", "text": f"{bf16} TFLOPS is between stock (~{s}) and unlocked (~{u}). Power/thermal limits or other GPU work can cause this; re-run when the GPU is idle.", "stock": s, "unlocked": u}


async def run(busy: bool) -> dict:
    if busy:
        raise RuntimeError("A generation job is running. Wait for it to finish, then measure.")
    await services.ollama_unload_all()
    await services.comfy_free()
    await asyncio.sleep(2)
    before = await asyncio.to_thread(services.gpu_power)
    t0 = time.time()
    p = await asyncio.to_thread(lambda: subprocess.run([str(C.COMFY_PY), "-I", "-c", SCRIPT], capture_output=True, text=True, timeout=240,
                                                       creationflags=0x08000000))
    line = next((l for l in p.stdout.splitlines() if l.startswith("@@BENCH@@")), None)
    if not line:
        raise RuntimeError("Benchmark failed: " + (p.stderr or p.stdout)[-400:])
    res = json.loads(line[len("@@BENCH@@"):])
    res["verdict"] = verdict(res["name"], res["bf16_tflops"])
    res["power"] = before
    res["seconds"] = round(time.time() - t0, 1)
    res["time"] = time.time()
    C.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res
