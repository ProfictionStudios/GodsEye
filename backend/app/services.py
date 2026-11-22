"""Real connection checks for Demon AI, Davency and 3D Engine, plus GPU / VRAM management."""
import asyncio, json, os, re, subprocess, time
from pathlib import Path
import httpx
from . import config as C

_blender_cache: dict = {}


def _status(state: str, **kw):
    return {"state": state, **kw}  # state: connected | disconnected | error


# ---------------------------------------------------------------- GPU
def gpu_info() -> dict:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8, creationflags=0x08000000).stdout.strip().splitlines()[0]
        n, used, total, util, temp = [x.strip() for x in out.split(",")]
        return {"available": True, "name": n, "used_mb": int(used), "total_mb": int(total), "util": int(util), "temp": int(temp)}
    except Exception as e:
        return {"available": False, "error": str(e)}


def gpu_power() -> dict:
    """Real power-limit state from nvidia-smi."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=power.draw,power.limit,power.default_limit,power.min_limit,power.max_limit,clocks.gr,clocks.max.gr",
                              "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=8, creationflags=0x08000000).stdout.strip().splitlines()[0]
        v = [float(x) for x in out.split(",")]
        return {"draw_w": v[0], "limit_w": v[1], "default_w": v[2], "min_w": v[3], "max_w": v[4], "clock_mhz": v[5], "max_clock_mhz": v[6]}
    except Exception as e:
        return {"error": str(e)}


def set_gpu_power(maximum: bool) -> dict:
    """Move the board power limit to the hardware maximum (or back to default). Needs an elevated process; reports honestly."""
    cur = gpu_power()
    if "error" in cur:
        return {**cur, "applied": False}
    target = int(cur["max_w"] if maximum else cur["default_w"])
    if int(cur["limit_w"]) == target:
        return {**cur, "applied": True, "note": f"Power limit already {target} W"}
    p = subprocess.run(["nvidia-smi", "-pl", str(target)], capture_output=True, text=True, timeout=20, creationflags=0x08000000)
    after = gpu_power()
    if p.returncode == 0:
        return {**after, "applied": True, "note": f"Power limit set to {target} W (resets on reboot)"}
    # not elevated: run the helper script, which elevates itself (silent or with a Windows prompt, depending on UAC settings)
    return run_elevated_power(maximum)


def run_elevated_power(maximum: bool) -> dict:
    """Run enable-gpu-max.ps1 (elevates itself and waits), then read back the real power limit."""
    script = C.ROOT / "enable-gpu-max.ps1"
    target = int(gpu_power().get("max_w" if maximum else "default_w", 0))
    args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)] + ([] if maximum else ["-Restore"])
    try:
        subprocess.run(args, capture_output=True, text=True, timeout=120, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return {**gpu_power(), "applied": False, "note": "Timed out waiting for the Windows admin prompt. Approve it, then press the button again."}
    after = gpu_power()
    ok = int(after.get("limit_w", 0)) == target and target > 0
    return {**after, "applied": ok, "needs_admin": not ok,
            "note": f"GPU power limit is now {int(after.get('limit_w', 0))} W (resets on reboot)." if ok else
                    "Windows did not allow the change (the admin request was declined or failed). See logs\\gpu-max.log."}


# ---------------------------------------------------------------- Ollama
async def ollama_status() -> dict:
    try:
        async with httpx.AsyncClient(timeout=6) as c:
            v = (await c.get(f"{C.OLLAMA_URL}/api/version")).json().get("version")
            tags = (await c.get(f"{C.OLLAMA_URL}/api/tags")).json().get("models", [])
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
        models = [{"name": m["name"], "size_gb": round(m["size"] / 2**30, 1),
                   "params": m.get("details", {}).get("parameter_size"), "quant": m.get("details", {}).get("quantization_level")}
                  for m in tags]
        loaded = [{"name": m["name"], "vram_gb": round(m.get("size_vram", 0) / 2**30, 1)} for m in ps]
        return _status("connected", url=C.OLLAMA_URL, version=v, models=models, loaded=loaded)
    except httpx.ConnectError:
        return _status("disconnected", url=C.OLLAMA_URL, error="Demon AI is not reachable (is it running?)")
    except Exception as e:
        return _status("error", url=C.OLLAMA_URL, error=f"{type(e).__name__}: {e}")


def pick_default_model(names: list[str]) -> str:
    pref = C.get_settings().get("preferred_model")
    if pref and pref in names:
        return pref
    for m in C.PREFERRED_MODELS:
        if m in names:
            return m
    return names[0] if names else ""


async def ollama_unload_all() -> list[str]:
    """Unload (not kill) every model currently resident in VRAM so Davency gets the whole GPU."""
    unloaded = []
    try:
        async with httpx.AsyncClient(timeout=30) as c:
            ps = (await c.get(f"{C.OLLAMA_URL}/api/ps")).json().get("models", [])
            for m in ps:
                await c.post(f"{C.OLLAMA_URL}/api/generate", json={"model": m["name"], "keep_alive": 0})
                unloaded.append(m["name"])
    except Exception:
        pass
    if unloaded:
        await asyncio.sleep(1.5)
    return unloaded


# ---------------------------------------------------------------- ComfyUI
async def comfy_status(deep: bool = True) -> dict:
    res = {"url": C.COMFY_URL}
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(f"{C.COMFY_URL}/system_stats")
            api_ok = r.status_code == 200
            res["api"] = {"ok": api_ok, "status": r.status_code}
            if api_ok:
                s = r.json()
                res["version"] = s["system"].get("comfyui_version")
                res["pytorch"] = s["system"].get("pytorch_version")
                res["devices"] = [d["name"] for d in s.get("devices", [])]
            f = await c.get(f"{C.COMFY_URL}/")
            res["frontend"] = {"ok": f.status_code == 200 and "<html" in f.text.lower(), "status": f.status_code}
            if deep:
                # The earlier HTTP 403: ComfyUI rejects requests whose Origin host differs from the Host header.
                bad = await c.get(f"{C.COMFY_URL}/system_stats", headers={"Origin": "http://localhost:8188"})
                good = await c.get(f"{C.COMFY_URL}/system_stats", headers={"Origin": "http://127.0.0.1:8188"})
                res["origin_check"] = {
                    "mismatched_origin_status": bad.status_code, "matching_origin_status": good.status_code,
                    "explanation": ("Davency returns 403 when a request's Origin hostname differs from its Host header "
                                    "(e.g. page opened as localhost but API called on 127.0.0.1). God's Eye's backend sends "
                                    "no Origin header, so it is unaffected; in a browser use one hostname consistently."),
                }
        if res["api"]["ok"] and res["frontend"]["ok"]:
            return _status("connected", **res)
        return _status("error", error="Davency answered but the API or web UI check failed", **res)
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return _status("disconnected", error="Davency is not reachable on 127.0.0.1:8188", **res)
    except Exception as e:
        return _status("error", error=f"{type(e).__name__}: {e}", **res)


def hidden_kwargs() -> dict:
    """Process-creation options that guarantee no visible window (and no console flashes from child tools)."""
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {"creationflags": 0x08000000 | 0x00000200, "startupinfo": si}  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP


def comfy_start() -> bool:
    """Start the E: Davency install exactly as Comfy Desktop does (no-op if already running)."""
    import socket
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", 8188))
        return False
    except OSError:
        pass
    finally:
        s.close()
    args = [str(C.COMFY_PY), "-s", "ComfyUI\\main.py", "--enable-assets", "--enable-manager",
            "--extra-model-paths-config", str(C.COMFY_YAML), "--input-directory", str(C.COMFY_IN),
            "--output-directory", str(C.COMFY_OUT), "--listen", "127.0.0.1", "--port", "8188"]
    # CREATE_NO_WINDOW only (NOT detached): the process keeps a hidden console, so the tools ComfyUI spawns (git, pip)
    # inherit it instead of opening visible terminal windows.
    subprocess.Popen(args, cwd=str(C.COMFY_DIR), stdout=open(C.LOGS / "comfyui_stdout.log", "ab"), stderr=subprocess.STDOUT, **hidden_kwargs())
    return True


async def comfy_free() -> bool:
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"{C.COMFY_URL}/free", json={"unload_models": True, "free_memory": True})
            return r.status_code == 200
    except Exception:
        return False


# ---------------------------------------------------------------- Blender
def find_blender() -> dict | None:
    best = None
    if C.BLENDER_ROOT.exists():
        for d in C.BLENDER_ROOT.iterdir():
            exe = d / "blender.exe"
            m = re.search(r"(\d+)\.(\d+)", d.name)
            if exe.exists() and m:
                key = (int(m.group(1)), int(m.group(2)))
                if best is None or key > best[0]:
                    best = (key, exe)
    return {"exe": str(best[1]), "version_dir": f"{best[0][0]}.{best[0][1]}"} if best else None


def _mcp_configured() -> bool:
    try:
        return "blender" in json.loads(C.OPENCODE_CFG.read_text(encoding="utf-8-sig")).get("mcp", {})
    except Exception:
        return False


async def blender_status(force: bool = False) -> dict:
    b = find_blender()
    if not b:
        return _status("disconnected", error="Blender installation not found under Program Files\\Blender Foundation")
    if force or "headless" not in _blender_cache:
        try:
            out = await asyncio.to_thread(
                lambda: subprocess.run([b["exe"], "-b", "--factory-startup", "--python-expr",
                                        "import bpy;print('GE_OK',bpy.app.version_string)"],
                                       capture_output=True, text=True, timeout=90, creationflags=0x08000000).stdout)
            m = re.search(r"GE_OK (\S+)", out)
            _blender_cache["headless"] = {"ok": bool(m), "version": m.group(1) if m else None}
        except Exception as e:
            _blender_cache["headless"] = {"ok": False, "error": str(e)}
    h = _blender_cache["headless"]
    running = any("blender.exe" in l.lower() for l in await asyncio.to_thread(
        lambda: subprocess.run(["tasklist", "/FI", "IMAGENAME eq blender.exe", "/NH"], capture_output=True, text=True,
                               creationflags=0x08000000).stdout.splitlines()))
    info = dict(exe=b["exe"], version=h.get("version"), headless=h, mcp_configured=_mcp_configured(), gui_running=running,
                note="God's Eye drives 3D Engine headless (blender -b). The OpenCode 3D Engine MCP is left untouched.")
    if h.get("ok"):
        return _status("connected", **info)
    return _status("error", error=h.get("error") or "3D Engine started but the Python check failed", **info)


async def all_status() -> dict:
    o, c, b = await asyncio.gather(ollama_status(), comfy_status(deep=False), blender_status())
    return {"ollama": o, "comfyui": c, "blender": b, "gpu": await asyncio.to_thread(gpu_info), "time": time.time()}

# ---------------------------------------------------------------- self-healing (watchdog + refresh buttons)
def _port_open(port: int) -> bool:
    import socket
    s = socket.socket()
    s.settimeout(0.5)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _process_running(image: str) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"], capture_output=True, text=True, **hidden_kwargs()).stdout
    return image.lower() in out.lower()


def _listener_pid(port: int) -> int | None:
    out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, **hidden_kwargs()).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
            return int(parts[4])
    return None


def _cmdline(pid: int) -> str:
    out = subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"],
                         capture_output=True, text=True, timeout=20, **hidden_kwargs()).stdout
    return out.strip()


def ollama_start() -> bool:
    """Start the Demon AI server hidden (no-op if its process is already running)."""
    if _process_running("ollama.exe"):
        return False
    exe = Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"))
    if not exe.exists():
        return False
    subprocess.Popen([str(exe), "serve"], stdout=open(C.LOGS / "ollama_stdout.log", "ab"), stderr=subprocess.STDOUT, **hidden_kwargs())
    return True


async def _wait_connected(fn, timeout: int):
    t0 = time.time()
    st = await fn()
    while st["state"] != "connected" and time.time() - t0 < timeout:
        await asyncio.sleep(2)
        st = await fn()
    return st


async def heal(name: str, active_jobs: int = 0) -> dict:
    """Verify one service and repair it if it is down. Returns what was checked and done, in plain words."""
    actions: list[str] = []
    if name == "ollama":
        st = await ollama_status()
        if st["state"] != "connected":
            started = await asyncio.to_thread(ollama_start)
            actions.append("Started the Demon AI server" if started else "Demon AI is running but not answering; waiting for it")
            st = await _wait_connected(ollama_status, 45)
        ok = st["state"] == "connected"
        msg = f"Connected, {len(st.get('models', []))} models available." if ok else (st.get("error") or "Demon AI did not come up. Check that it is installed.")
    elif name == "comfyui":
        st = await comfy_status(deep=True)
        if st["state"] == "connected":
            ok, msg = True, f"Connected (v{st.get('version')}). API and web page both answer."
        else:
            pid = await asyncio.to_thread(_listener_pid, 8188)
            if pid is None:
                await asyncio.to_thread(comfy_start)
                actions.append("Started Davency")
            else:
                cmd = await asyncio.to_thread(_cmdline, pid)
                if "ComfyUI" in cmd and "main.py" in cmd and active_jobs == 0:
                    await asyncio.to_thread(lambda: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, **hidden_kwargs()))
                    await asyncio.sleep(2)
                    await asyncio.to_thread(comfy_start)
                    actions.append("Davency was running but not answering, so it was restarted")
                else:
                    actions.append("Something is using port 8188 and it was left alone" + (" (a job is running)" if active_jobs else ""))
            st = await _wait_connected(lambda: comfy_status(deep=False), 120)
            ok = st["state"] == "connected"
            msg = f"Connected (v{st.get('version')})." if ok else (st.get("error") or "Davency did not come up. See logs\\comfyui_stdout.log.")
    elif name == "blender":
        st = await blender_status(force=True)
        ok = st["state"] == "connected"
        msg = f"3D Engine {st.get('version')} runs headless correctly." if ok else (st.get("error") or "3D Engine did not respond.")
    else:
        return {"name": name, "ok": False, "state": "error", "actions": [], "message": "Unknown service"}
    return {"name": name, "ok": ok, "state": st["state"], "actions": actions, "message": msg}


async def watchdog(active_jobs_fn):
    """Keeps Ollama and ComfyUI up without anyone pressing anything: re-starts a service that is down,
    backing off for 10 minutes after 3 failed attempts so a broken install is not restarted in a loop."""
    await asyncio.sleep(4)
    fails = {"ollama": 0, "comfyui": 0}
    resume = {"ollama": 0.0, "comfyui": 0.0}
    log = C.LOGS / "watchdog.log"
    while True:
        try:
            if C.get_settings().get("autostart_comfy", True):
                for name, fn in (("ollama", ollama_status), ("comfyui", lambda: comfy_status(deep=False))):
                    st = await fn()
                    if st["state"] == "connected":
                        fails[name] = 0
                    elif st["state"] == "disconnected" and time.time() >= resume[name]:
                        r = await heal(name, active_jobs_fn())
                        with open(log, "a", encoding="utf-8") as f:
                            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {name}: {'; '.join(r['actions']) or 'checked'} -> {r['state']} ({r['message']})\n")
                        if not r["ok"]:
                            fails[name] += 1
                            if fails[name] >= 3:
                                resume[name], fails[name] = time.time() + 600, 0
        except Exception:
            pass
        await asyncio.sleep(20)
