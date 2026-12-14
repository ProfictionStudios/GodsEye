"""GPU pool on your private Wi-Fi: finds the God's Eye GPU workers (other PCs running cluster/GodsEye-Worker.bat), checks that
their llama.cpp RPC server accepts connections, and reports every GPU with its VRAM: this PC's own (nvidia-smi) and each worker's
(as llama.cpp measured it on that PC when the worker started), plus the combined total.

Discovery (plain UDP, private network only, nothing leaves your LAN):
  God's Eye sends "GODSEYE-DISCOVER 1" to UDP port 50053: the limited broadcast, each network interface's directed broadcast, and
  any address you typed in. Each worker answers with one JSON packet: computer name, llama.cpp build, backend (CUDA / Vulkan),
  RPC port and the GPUs it shares. Windows lets unicast answers to a broadcast in for 3 seconds, so this PC needs no firewall rule.
  A TCP connect to the worker's RPC port then shows whether its ggml RPC server is up.
"Connected" = found, reachable and remembered here (<data>/cluster/state.json). llama.cpp's RPC has no session of its own: a model
started across the pool (llama-server --rpc ...) is what actually uses the workers' VRAM.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config as C

LLAMA_TAG = "b13269"        # the llama.cpp build every PC must run (RPC only works between identical builds); same as the worker script
DISCOVERY_PORT = 50053      # workers listen here (UDP)
REPLY_PORT = 50054          # God's Eye sends from (and receives answers on) this port
RPC_PORT = 50052
MAGIC = b"GODSEYE-DISCOVER 1"
WAIT_S = 2.5                # answers to a broadcast are let in by Windows for 3 s
NOWIN = 0x08000000

_lock = threading.Lock()
_if_cache: dict = {"t": 0.0, "v": []}


def _dir():
    d = C.DATA_ROOT / "cluster"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_state() -> dict:
    try:
        return json.loads((_dir() / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"workers": [], "manual": []}


def save_state(st: dict) -> None:
    p = _dir() / "state.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# ---------------------------------------------------------------- this PC
def local_gpus() -> list[dict]:
    """Every NVIDIA GPU in this PC, measured now with nvidia-smi."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=8, creationflags=NOWIN).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        try:
            i, name, total, used, free = [x.strip() for x in line.split(",")]
            gpus.append({"id": f"CUDA{i}", "name": name, "total_mb": int(total), "used_mb": int(used), "free_mb": int(free)})
        except ValueError:
            continue
    return gpus


def interfaces() -> list[dict]:
    """This PC's IPv4 addresses with their network and broadcast address (cached for a minute)."""
    if time.time() - _if_cache["t"] < 60:
        return _if_cache["v"]
    ps = ("Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred -ErrorAction SilentlyContinue | "
          "Select-Object IPAddress,PrefixLength,InterfaceAlias | ConvertTo-Json -Compress")
    rows = []
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20, creationflags=NOWIN).stdout
        data = json.loads(out or "[]")
        for r in data if isinstance(data, list) else [data]:
            ip = ipaddress.ip_address(r["IPAddress"])
            if ip.is_loopback or ip.is_link_local or int(r["PrefixLength"]) >= 31:   # /32 and /31 (VPN tunnels) have no broadcast
                continue
            net = ipaddress.ip_network(f"{ip}/{int(r['PrefixLength'])}", strict=False)
            rows.append({"ip": str(ip), "network": str(net), "broadcast": str(net.broadcast_address), "name": r.get("InterfaceAlias") or ""})
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        pass
    _if_cache.update(t=time.time(), v=rows)
    return rows


# ---------------------------------------------------------------- workers
def private_ipv4(addr: str) -> str:
    """The address if it is a private (LAN) IPv4 address, else ValueError. RPC is unauthenticated: never beyond your own network."""
    ip = ipaddress.ip_address(addr.strip())
    if ip.version != 4 or not ip.is_private or ip.is_loopback or ip.is_link_local:
        raise ValueError(f"{addr} is not a private IPv4 address on your own network")
    return str(ip)


def _clean_reply(raw: bytes, ip: str) -> dict | None:
    """A worker's answer, reduced to known fields of sane size (it comes from the network, so nothing in it is trusted)."""
    try:
        d = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("godseye_worker") != 1:
        return None
    s = lambda v, n=80: str(v or "")[:n]
    n = lambda v: max(0, min(int(v or 0), 10**7)) if str(v or "0").lstrip("-").isdigit() else 0
    devs = []
    for x in (d.get("devices") or [])[:16]:
        if isinstance(x, dict):
            devs.append({"id": s(x.get("id"), 24), "name": s(x.get("name")), "total_mb": n(x.get("total_mb")), "free_mb": n(x.get("free_mb")),
                         "integrated": bool(x.get("integrated"))})
    port = n(d.get("rpc_port")) or RPC_PORT
    return {"ip": ip, "name": s(d.get("name"), 40) or ip, "tag": s(d.get("tag"), 20), "backend": s(d.get("backend"), 20),
            "rpc_port": port if 0 < port < 65536 else RPC_PORT, "devices": devs, "started": s(d.get("started"), 32)}


def discover(extra: list[str] | tuple = ()) -> dict:
    """Ask every worker on the network to answer; returns the answers and where the question went."""
    with _lock:
        ifs = interfaces()
        mine = {i["ip"] for i in ifs}
        targets = ["255.255.255.255"] + sorted({i["broadcast"] for i in ifs}) + list(extra)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        if hasattr(socket, "SIO_UDP_CONNRESET"):   # Windows: an ICMP "port unreachable" must not end the listening early
            sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        try:
            sock.bind(("0.0.0.0", REPLY_PORT))
            port = REPLY_PORT
        except OSError:
            sock.bind(("0.0.0.0", 0))
            port = sock.getsockname()[1]
        sent, errors = [], []
        for t in targets:
            try:
                sock.sendto(MAGIC, (t, DISCOVERY_PORT))
                sent.append(t)
            except OSError as e:
                errors.append(f"{t}: {e.strerror or e}")
        found: dict[str, dict] = {}
        on_this_pc = False
        end = time.time() + WAIT_S
        while True:
            left = end - time.time()
            if left <= 0:
                break
            sock.settimeout(left)
            try:
                raw, (ip, _) = sock.recvfrom(65535)
            except socket.timeout:
                break
            except OSError:          # a stray network error: keep listening until the time is up
                time.sleep(0.05)
                continue
            w = _clean_reply(raw, ip)
            if not w:
                continue
            if ip in mine or ip.startswith("127."):
                on_this_pc = True   # a worker running on this PC shares this PC's own GPU: not counted twice
                continue
            found[ip] = w
        sock.close()
    return {"workers": list(found.values()), "sent_to": sent, "send_errors": errors, "reply_port": port, "worker_on_this_pc": on_this_pc,
            "interfaces": ifs}


def probe(ip: str, port: int, timeout: float = 1.5) -> tuple[bool, float | None, str]:
    """Is the worker's RPC server accepting TCP connections? (ok, milliseconds, error)"""
    t = time.perf_counter()
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True, round((time.perf_counter() - t) * 1000, 1), ""
    except OSError as e:
        return False, None, (e.strerror or type(e).__name__)


def _probe_all(workers: list[dict], timeout: float) -> None:
    if not workers:
        return
    with ThreadPoolExecutor(max_workers=min(8, len(workers))) as ex:
        for w, (ok, ms, err) in zip(workers, ex.map(lambda w: probe(w["ip"], w["rpc_port"], timeout), workers)):
            w.update(online=ok, latency_ms=ms, error=err)


def connect(addresses: list[str] | None = None) -> dict:
    """Find every worker (broadcast + remembered and typed addresses), check each RPC port, remember them, return the pool."""
    st = load_state()
    manual = sorted(set(st.get("manual") or []) | {private_ipv4(a) for a in (addresses or [])})
    d = discover(manual)
    ws = d["workers"]
    _probe_all(ws, 2.0)
    now = time.time()
    for w in ws:
        w["tag_ok"] = w["tag"] == LLAMA_TAG
        w["seen"] = now
    found = {w["ip"] for w in ws}
    missing = [{"ip": w["ip"], "name": w.get("name", w["ip"])} for w in st.get("workers", []) if w["ip"] not in found]
    st.update(workers=ws, manual=manual, missing=missing, connected_at=now,
              last={k: d[k] for k in ("sent_to", "send_errors", "reply_port", "worker_on_this_pc")})
    save_state(st)
    return status(fresh=False)


def forget(address: str | None = None) -> dict:
    """Disconnect: forget one worker (and its typed address) or all of them. The worker PCs keep running until you close them."""
    st = load_state()
    if address:
        st["workers"] = [w for w in st.get("workers", []) if w["ip"] != address]
        st["manual"] = [a for a in st.get("manual", []) if a != address]
    else:
        st.update(workers=[], manual=[], missing=[], connected_at=None)
    save_state(st)
    return status(fresh=False)


def status(fresh: bool = True) -> dict:
    """Every GPU in the pool with its VRAM, and the totals. fresh=True re-checks each worker's RPC port (quickly)."""
    st = load_state()
    ws = st.get("workers") or []
    if fresh:
        _probe_all(ws, 0.8)
    here = local_gpus()
    gpus = [{"pc": socket.gethostname(), "where": "this PC", "ip": None, "online": True, "source": "nvidia-smi, now", **g} for g in here]
    for w in ws:
        for dv in w.get("devices", []):
            gpus.append({"pc": w["name"], "where": "worker", "ip": w["ip"], "online": bool(w.get("online")), "id": dv["id"], "name": dv["name"],
                         "total_mb": dv["total_mb"], "free_mb": dv["free_mb"], "used_mb": max(0, dv["total_mb"] - dv["free_mb"]),
                         "integrated": dv.get("integrated", False), "source": f"llama.cpp on {w['name']}, when its worker started"})
    on = [g for g in gpus if g["online"]]
    gb = lambda mb: round(mb / 1024, 1)
    return {
        "tag": LLAMA_TAG, "ports": {"rpc": RPC_PORT, "discovery": DISCOVERY_PORT, "reply": REPLY_PORT},
        "gpus": gpus, "workers": ws, "missing": st.get("missing") or [], "manual": st.get("manual") or [],
        "connected_at": st.get("connected_at"), "last": st.get("last") or {},
        "total": {"gpus": len(on), "pcs": 1 + sum(1 for w in ws if w.get("online")), "vram_gb": gb(sum(g["total_mb"] for g in on)),
                  "free_gb": gb(sum(g["free_mb"] for g in on)), "this_pc_gb": gb(sum(g["total_mb"] for g in on if g["where"] == "this PC")),
                  "workers_gb": gb(sum(g["total_mb"] for g in on if g["where"] == "worker"))},
        "offline": [w["name"] for w in ws if not w.get("online")],
    }


# ---------------------------------------------------------------- API
router = APIRouter(prefix="/api/cluster")


class ConnectIn(BaseModel):
    addresses: list[str] = []


@router.get("/status")
async def api_status():
    return await asyncio.to_thread(status)


@router.post("/connect")
async def api_connect(b: ConnectIn):
    try:
        return await asyncio.to_thread(connect, b.addresses)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/forget")
async def api_forget(b: ConnectIn):
    return await asyncio.to_thread(forget, b.addresses[0] if b.addresses else None)


@router.get("/worker.bat")
def worker_bat():
    """The worker installer + launcher, to copy to the other PCs."""
    p = C.ROOT / "cluster" / "GodsEye-Worker.bat"
    if not p.is_file():
        raise HTTPException(404, "cluster/GodsEye-Worker.bat is missing")
    return FileResponse(p, filename="GodsEye-Worker.bat", media_type="application/octet-stream")
