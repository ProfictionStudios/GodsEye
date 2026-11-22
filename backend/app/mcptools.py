"""MCP (Model Context Protocol) client: lets Demon and the 3D pipeline use the MCP servers already configured on this PC
(Claude Code, Claude Desktop, OpenCode, plus God's Eye's own list in config/mcp.json) such as Blender or Unity.
Supports stdio servers and streamable-HTTP servers.

Nothing is started unless you switch a server on for a project (Code tab), test it (Integrations page) or a 3D step that you
started needs it (Open in Blender, Import into Unity); every tool call by the Code agent needs your approval (Allow once / Always).
"""
import base64, json, os, queue, re, subprocess, threading, time
from pathlib import Path
import httpx
from . import config as C

OWN = C.CONFIG_DIR / "mcp.json"     # God's Eye's own servers ({"mcpServers": {name: {command, args, env} | {url}}}); other apps' files are only read

_lock = threading.Lock()
_servers: dict[str, "Server"] = {}


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}


def discover() -> list[dict]:
    """MCP servers configured in Claude Code, Claude Desktop and OpenCode (deduplicated by name + command)."""
    home = Path.home()
    out, seen = [], set()

    def add(name, source, cfg):
        url = cfg.get("url")
        cmd = cfg.get("command")
        args = cfg.get("args") or []
        if isinstance(cmd, list):          # OpenCode style: command is a list
            cmd, args = (cmd[0] if cmd else None), cmd[1:] + list(args)
        transport = "http" if url else "stdio"
        key = (name.lower(), url or f"{cmd} {' '.join(args)}")
        if key in seen or not (url or cmd):
            return
        seen.add(key)
        sid = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        if any(s["id"] == sid for s in out):
            sid = f"{sid}_{re.sub(r'[^a-z0-9]+', '_', source.lower())}"
        out.append({"id": sid, "name": name, "source": source, "transport": transport, "command": cmd, "args": args, "url": url,
                    "env": cfg.get("env") or cfg.get("environment") or {}, "headers": cfg.get("headers") or {}})

    for n, c in (_load(OWN).get("mcpServers") or {}).items():
        add(n, "God's Eye", c)
    cc = _load(home / ".claude.json")
    for n, c in (cc.get("mcpServers") or {}).items():
        add(n, "Claude Code", c)
    for proj, pc in (cc.get("projects") or {}).items():
        for n, c in ((pc or {}).get("mcpServers") or {}).items():
            add(n, f"Claude Code ({Path(proj).name})", c)
    for n, c in (_load(Path(os.environ.get("APPDATA", "")) / "Claude" / "claude_desktop_config.json").get("mcpServers") or {}).items():
        add(n, "Claude Desktop", c)
    for n, c in (_load(home / ".config" / "opencode" / "opencode.json").get("mcp") or {}).items():
        if (c or {}).get("enabled", True) is not False:
            add(n, "OpenCode", {**c, "url": c.get("url") if c.get("type") == "remote" else None})
    return out


def public(s: dict) -> dict:
    """What the UI may see: no environment values or headers (they can hold keys)."""
    srv = _servers.get(s["id"])
    return {k: s[k] for k in ("id", "name", "source", "transport", "url")} | {"command": " ".join([s["command"] or "", *s["args"]]).strip() if s["command"] else None,
                                                                                "running": bool(srv and srv.alive()), "kind": kind_of(s),
                                                                                "tools": len(srv.tools) if srv and srv.alive() and srv.tools is not None else None}


def kind_of(s: dict) -> str | None:
    """Which application a server drives, from its name and command (used to find the Blender / Unity / ComfyUI server)."""
    t = " ".join(str(x) for x in (s.get("name"), s.get("command"), *(s.get("args") or []), s.get("url"))).lower()
    if "blender" in t:
        return "blender"
    if "unity" in t:
        return "unity"
    if "comfy" in t:
        return "comfyui"
    return None


def find(kind: str) -> list[dict]:
    """Discovered servers for one application, God's Eye's own entries first."""
    return [s for s in discover() if kind_of(s) == kind]


def own_servers() -> dict:
    return _load(OWN).get("mcpServers") or {}


def save_own(name: str, cfg: dict | None):
    """Add / replace (cfg) or remove (None) one of God's Eye's own servers; the previous file is kept as mcp.json.bak."""
    d = _load(OWN)
    srv = dict(d.get("mcpServers") or {})
    if cfg is None:
        srv.pop(name, None)
    else:
        srv[name] = cfg
    d["mcpServers"] = srv
    OWN.parent.mkdir(parents=True, exist_ok=True)
    if OWN.is_file():
        OWN.with_suffix(".json.bak").write_text(OWN.read_text(encoding="utf-8"), encoding="utf-8")
    OWN.write_text(json.dumps(d, indent=2), encoding="utf-8")


class Server:
    def __init__(self, cfg: dict):
        self.cfg, self.i, self.tools = cfg, 0, None
        self.lock = threading.Lock()
        self.session = None
        self.p = None
        if cfg["transport"] == "stdio":
            env = dict(os.environ, **{k: str(v) for k, v in (cfg.get("env") or {}).items()})
            self.p = subprocess.Popen([cfg["command"], *cfg["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      env=env, text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=0x08000000)
            self.q = queue.Queue()
            threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout], daemon=True).start()
            self.err: list[str] = []   # last lines the server wrote to stderr (shown when it exits)
            threading.Thread(target=lambda: [self.err.__setitem__(slice(None), (self.err + [l.rstrip()])[-12:]) for l in self.p.stderr], daemon=True).start()
        self.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "godseye-demon", "version": "1"}}, 60)
        self.notify("notifications/initialized")

    def alive(self) -> bool:
        return self.p.poll() is None if self.p else True

    def notify(self, method):
        msg = {"jsonrpc": "2.0", "method": method}
        if self.p:
            self.p.stdin.write(json.dumps(msg) + "\n"); self.p.stdin.flush()
        else:
            try:
                httpx.post(self.cfg["url"], json=msg, headers=self._headers(), timeout=10)
            except Exception:
                pass

    def _headers(self):
        h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **(self.cfg.get("headers") or {})}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        return h

    def rpc(self, method, params, timeout=120):
        with self.lock:
            self.i += 1
            msg = {"jsonrpc": "2.0", "id": self.i, "method": method, "params": params}
            if self.p:
                self.p.stdin.write(json.dumps(msg) + "\n"); self.p.stdin.flush()
                end = time.time() + timeout
                while True:
                    try:   # short waits, so a server that exits (bad command, missing package) is reported at once, not after the timeout
                        line = self.q.get(timeout=1)
                    except queue.Empty:
                        if self.p.poll() is not None:
                            time.sleep(0.3)   # let the stderr reader catch the last lines
                            why = " | ".join(x for x in self.err[-4:] if x.strip())
                            raise RuntimeError((f"the MCP server exited (code {self.p.returncode}) before answering {method}"
                                                + (f": {why}" if why else f"; command: {self.cfg['command']} {' '.join(self.cfg['args'])}"))[:500])
                        if time.time() > end:
                            raise TimeoutError(f"the MCP server did not answer {method} within {timeout} s")
                        continue
                    try:
                        r = json.loads(line)
                    except Exception:
                        continue          # a server printing logs to stdout
                    if r.get("id") == self.i:
                        return r
            r = httpx.post(self.cfg["url"], json=msg, headers=self._headers(), timeout=timeout)
            if r.headers.get("mcp-session-id"):
                self.session = r.headers["mcp-session-id"]
            r.raise_for_status()
            if "text/event-stream" in r.headers.get("content-type", ""):
                for line in r.text.splitlines():
                    if line.startswith("data:"):
                        try:
                            d = json.loads(line[5:].strip())
                        except Exception:
                            continue
                        if d.get("id") == self.i:
                            return d
                raise RuntimeError("no response in the event stream")
            return r.json()

    def list_tools(self) -> list[dict]:
        if self.tools is None:
            r = self.rpc("tools/list", {}, 60)
            if "error" in r:
                raise RuntimeError(r["error"].get("message", str(r["error"])))
            self.tools = r.get("result", {}).get("tools", [])
        return self.tools

    def call(self, tool: str, args: dict, timeout=180, images_to: Path | None = None) -> str:
        """Text of the tool's result. Images are saved as files when images_to (a path without extension) is given."""
        r = self.rpc("tools/call", {"name": tool, "arguments": args}, timeout)
        if "error" in r:
            return "MCP error: " + r["error"].get("message", json.dumps(r["error"]))[:2000]
        res = r.get("result", {})
        parts, n_img = [], 0
        for c in res.get("content", []):
            if c.get("type") == "text":
                parts.append(c.get("text", ""))
            elif c.get("type") == "image" and images_to is not None and c.get("data"):
                ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(c.get("mimeType", ""), ".png")
                f = Path(f"{images_to}{'_' + str(n_img) if n_img else ''}{ext}")
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(base64.b64decode(c["data"]))
                n_img += 1
                parts.append(f"[image saved: {f}]")
            elif c.get("type") == "image":
                parts.append("[the tool returned an image, which Demon cannot view here]")
            elif c.get("type") == "resource":
                parts.append(json.dumps(c.get("resource", {}))[:4000])
        out = "\n".join(parts) or json.dumps(res)[:4000]
        return ("TOOL REPORTED AN ERROR: " if res.get("isError") else "") + out[:16000]

    def close(self):
        if self.p:
            try:
                self.p.kill()
            except Exception:
                pass


def server(sid: str) -> Server:
    with _lock:
        s = _servers.get(sid)
        if s and s.alive():
            return s
        cfg = next((x for x in discover() if x["id"] == sid), None)
        if not cfg:
            raise KeyError(f"MCP server '{sid}' is not configured")
        s = Server(cfg)
        _servers[sid] = s
        return s


def stop(sid: str):
    with _lock:
        s = _servers.pop(sid, None)
    if s:
        s.close()


def stop_all():
    for sid in list(_servers):
        stop(sid)


def fn_name(sid: str, tool: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", f"mcp_{sid}_{tool}")[:64]


def ollama_tools(ids: list[str]) -> tuple[list[dict], dict, list[str]]:
    """Tool schemas for Demon from the enabled servers. Returns (schemas, name -> (server, tool), errors)."""
    schemas, mapping, errors = [], {}, []
    for sid in ids:
        try:
            for t in server(sid).list_tools()[:40]:
                name = fn_name(sid, t["name"])
                params = t.get("inputSchema") or {"type": "object", "properties": {}}
                if params.get("type") != "object":
                    params = {"type": "object", "properties": {}}
                schemas.append({"type": "function", "function": {"name": name, "description": f"[MCP {sid}] " + (t.get("description") or t["name"])[:900], "parameters": params}})
                mapping[name] = (sid, t["name"])
        except Exception as e:
            errors.append(f"{sid}: {type(e).__name__}: {e}"[:200])
    return schemas, mapping, errors
