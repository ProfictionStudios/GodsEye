"""Live machine readings for the context panel: CPU %, RAM, GPU, loaded models. Windows API via ctypes (no extra package)."""
import ctypes, threading, time
from ctypes import wintypes

_k32 = ctypes.windll.kernel32
_lock = threading.Lock()
_prev = {"idle": None, "total": None, "pct": None, "t": 0.0}


class _MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _ft(f: wintypes.FILETIME) -> int:
    return (f.dwHighDateTime << 32) | f.dwLowDateTime


def cpu_percent() -> float | None:
    """Whole-machine CPU use since the previous call (None on the very first call). Kernel time includes idle time."""
    idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not _k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
        return None
    i, total = _ft(idle), _ft(kern) + _ft(user)
    with _lock:
        pi, pt = _prev["idle"], _prev["total"]
        now = time.time()
        if pi is not None and total > pt and now - _prev["t"] < 0.25 and _prev["pct"] is not None:
            return _prev["pct"]            # several panels polling at once: reuse a reading taken a moment ago
        _prev.update(idle=i, total=total, t=now)
        if pi is None or total <= pt:
            return None
        pct = round(max(0.0, min(100.0, 100.0 * (1 - (i - pi) / (total - pt)))), 1)
        _prev["pct"] = pct
        return pct


def ram() -> dict:
    m = _MEMSTAT()
    m.dwLength = ctypes.sizeof(_MEMSTAT)
    _k32.GlobalMemoryStatusEx(ctypes.byref(m))
    total, free = m.ullTotalPhys, m.ullAvailPhys
    return {"total_gb": round(total / 2**30, 1), "used_gb": round((total - free) / 2**30, 1), "percent": int(m.dwMemoryLoad)}


cpu_percent()   # prime the counter so the first request already has a reading window


# ---------------------------------------------------------------- which processes use the GPU (Windows performance counters)
_gpu_procs = {"t": 0.0, "rows": [], "busy": False, "error": None}
_PS = (r"$u=(Get-Counter '\GPU Engine(*)\Utilization Percentage' -EA SilentlyContinue).CounterSamples;"
       r"$m=(Get-Counter '\GPU Process Memory(*)\Dedicated Usage' -EA SilentlyContinue).CounterSamples;"
       r"$r=@{};foreach($s in $u){if($s.InstanceName -match 'pid_(\d+)_.*engtype_(\w+)'){$p=[int]$matches[1];if(-not $r[$p]){$r[$p]=@{u=0;m=0}};$r[$p].u+=$s.CookedValue}};"
       r"foreach($s in $m){if($s.InstanceName -match 'pid_(\d+)_'){$p=[int]$matches[1];if(-not $r[$p]){$r[$p]=@{u=0;m=0}};$r[$p].m+=$s.CookedValue}};"
       r"$r.GetEnumerator()|%{$pr=Get-Process -Id $_.Key -EA SilentlyContinue;[pscustomobject]@{pid=$_.Key;name=$pr.ProcessName;"
       r"path=$pr.Path;util=[math]::Round($_.Value.u,1);mem_mb=[math]::Round($_.Value.m/1MB)}}|ConvertTo-Json -Compress")


def _role(name: str, path: str, comfy_pid: int | None, ollama_pids: set) -> str:
    n, p = (name or "").lower(), (path or "").lower()
    if "ollama" in n:
        return "Demon AI (Ollama)"
    if "blender" in n:
        return "3D Engine (Blender)"
    if "unity" in n or "unreal" in n:
        return "game engine"
    if n == "python" and ("comfy" in p or "standalone-env" in p):
        return "Davency (ComfyUI)"
    if n in ("dwm", "csrss"):
        return "Windows desktop"
    if n in ("chrome", "msedge", "msedgewebview2", "firefox", "claude"):
        return "browser / app window"
    return ""


def _refresh_gpu_procs():
    import json as _json, subprocess
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS], capture_output=True, text=True, timeout=20,
                             creationflags=0x08000000).stdout.strip()
        rows = _json.loads(out) if out else []
        rows = [rows] if isinstance(rows, dict) else rows
        rows = [r | {"role": _role(r.get("name"), r.get("path"), None, set())} for r in rows if (r.get("util") or 0) >= 0.5 or (r.get("mem_mb") or 0) >= 200]
        rows.sort(key=lambda r: (-(r.get("util") or 0), -(r.get("mem_mb") or 0)))
        _gpu_procs.update(rows=[{k: r.get(k) for k in ("pid", "name", "util", "mem_mb", "role")} for r in rows[:10]], t=time.time(), error=None)
    except Exception as e:  # noqa
        _gpu_procs.update(error=f"{type(e).__name__}: {e}"[:200], t=time.time())
    finally:
        _gpu_procs["busy"] = False


def gpu_processes(max_age: float = 10.0) -> dict:
    """Per-process GPU use (3D/compute engine utilisation % and dedicated VRAM) from Windows' GPU performance counters, refreshed in
    the background at most every `max_age` seconds (reading the counters takes about 2 s)."""
    if time.time() - _gpu_procs["t"] > max_age and not _gpu_procs["busy"]:
        _gpu_procs["busy"] = True
        threading.Thread(target=_refresh_gpu_procs, daemon=True).start()
    return {"time": _gpu_procs["t"], "processes": _gpu_procs["rows"], "error": _gpu_procs["error"],
            "source": "Windows GPU performance counters (engine utilisation, dedicated memory)"}


# ---- 3D Engine processes: which blender.exe are God's Eye's headless workers (command line runs backend\blender\process.py)
_blender = {"t": 0.0, "rows": [], "busy": False, "error": None}
_PS_BL = ("$p=Get-CimInstance Win32_Process -Filter \"Name='blender.exe'\" | Select-Object ProcessId,ParentProcessId,CommandLine;"
          "if($p){$p|ConvertTo-Json -Compress}")


def _refresh_blender():
    import json as _json, subprocess
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_BL], capture_output=True, text=True, timeout=20,
                             creationflags=0x08000000).stdout.strip()
        rows = _json.loads(out) if out else []
        rows = [rows] if isinstance(rows, dict) else rows
        res = []
        for r in rows:
            cmd = r.get("CommandLine") or ""
            mine = "process.py" in cmd and "godseye" in cmd.lower()
            mode = cmd.split(" -- ", 1)[1].split()[0] if mine and " -- " in cmd else None
            res.append({"pid": r.get("ProcessId"), "parent": r.get("ParentProcessId"), "godseye_worker": mine, "mode": mode})
        _blender.update(rows=res, t=time.time(), error=None)
    except Exception as e:  # noqa
        _blender.update(error=f"{type(e).__name__}: {e}"[:200], t=time.time())
    finally:
        _blender["busy"] = False


def blender_processes(max_age: float = 10.0, fresh: bool = False) -> dict:
    """blender.exe processes on this PC; godseye_worker marks the headless 3D Engine runs God's Eye starts (the user's own Blender
    window is listed but never counted as an orphan). fresh=True reads now (about 1 s) instead of the background cache."""
    if fresh:
        _blender["busy"] = True
        _refresh_blender()
    elif time.time() - _blender["t"] > max_age and not _blender["busy"]:
        _blender["busy"] = True
        threading.Thread(target=_refresh_blender, daemon=True).start()
    return {"time": _blender["t"], "processes": _blender["rows"], "error": _blender["error"]}
