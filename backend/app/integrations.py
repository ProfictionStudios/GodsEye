"""One honest view of every tool God's Eye can work with: the built-in integrations (Ollama, ComfyUI, the 3D Engine, Blender with its
MCP add-on, Unity, Git, the terminal, the file system) and every MCP server found on this PC, with tools listed live from the server.
Nothing here starts a server: tools are listed only when you press Test (or a task you started needs that server)."""
import asyncio, shutil, subprocess, time
from pathlib import Path
from . import config as C, services, mcptools, studio, unityverify

_tool_cache: dict[str, dict] = {}     # server id -> {"time", "tools": [{name, description}], "error"}


def _ver(cmd: list[str]) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, **services.hidden_kwargs())
        return (r.stdout or r.stderr).strip().splitlines()[0] if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


async def builtins() -> list[dict]:
    ol, cm, bl = await asyncio.gather(services.ollama_status(), services.comfy_status(deep=False), services.blender_status())
    addon = studio.blender_addon()
    bsrv = studio.blender_server()
    usrv = studio.unity_server()
    eds = unityverify.editors()
    projects = await asyncio.to_thread(studio.unity_projects)
    git = await asyncio.to_thread(_ver, ["git", "--version"])
    dotnet = await asyncio.to_thread(_ver, ["dotnet", "--version"]) if shutil.which("dotnet") else None
    live_blender = await asyncio.to_thread(services._port_open, studio.BLENDER_MCP_PORT)
    s = C.get_settings()
    out = [
        {"id": "ollama", "name": "Demon (Ollama)", "state": ol.get("state"), "detail": ol.get("version") and f"Ollama {ol['version']}",
         "facts": {"models": len(ol.get("models") or []), "loaded": [m.get("name") for m in ol.get("loaded") or []] if isinstance(ol.get("loaded"), list) else None},
         "used_for": "chat, the Code agent, picture analysis, prompt writing, part naming"},
        {"id": "comfyui", "name": "Davency (ComfyUI)", "state": cm.get("state"), "detail": cm.get("version") and f"ComfyUI {cm['version']}",
         "facts": {"url": C.COMFY_URL}, "used_for": "images, video, 3D generation (God's Eye talks to ComfyUI's own API)"},
        {"id": "engine3d", "name": "3D Engine (Blender, headless)", "state": bl.get("state"), "detail": bl.get("version") and f"Blender {bl['version']}",
         "facts": {"exe": bl.get("exe")}, "used_for": "mesh cleanup, quad rebuild, baking, parts, LODs, collision, every export"},
        {"id": "blender", "name": "Blender (your window, MCP add-on)",
         "state": "connected" if live_blender and addon["enabled"] else "ready" if addon["enabled"] and bsrv else "disconnected",
         "detail": ("MCP add-on answering on port 9876" if live_blender else "Blender is closed; Open in Blender starts it") if addon["enabled"]
                   else "MCP for Blender add-on not enabled" if addon["installed"] else "MCP for Blender add-on not installed",
         "facts": {"addon": addon, "mcp_server": bsrv and bsrv["name"], "open_windows": len([1 for s_ in studio._blender.values() if studio._pid_alive(s_["pid"])])},
         "used_for": "Open in Blender (the model's editable scene), checked through the Blender MCP server; Re-export after editing"},
        {"id": "unity", "name": "Unity", "state": "connected" if usrv and studio.unity_mcp_reachable() else "ready" if eds else "disconnected",
         "detail": (f"{len(eds)} editor{'s' if len(eds) != 1 else ''}: " + ", ".join(sorted(eds))) if eds else "no Unity editor found in Unity Hub's folder",
         "facts": {"projects": [{k: p[k] for k in ("title", "path", "version", "pipeline", "open", "unity_mcp")} for p in projects[:12]],
                   "check_pipelines": sorted(unityverify.combos()), "mcp_server": usrv and usrv["name"], "mcp_reachable": studio.unity_mcp_reachable() if usrv else False, "bridges": studio.unity_bridges()},
         "used_for": "URP / HDRP packages, the headless import check, Install into a project, the Code agent's C# compile check"},
        {"id": "git", "name": "Git", "state": "connected" if git else "disconnected", "detail": git or "git not found on PATH",
         "used_for": "the Code agent's git status / diff / log / commit (commit needs your approval)"},
        {"id": "terminal", "name": "Terminal (PowerShell)", "state": "connected" if shutil.which("powershell.exe") else "disconnected",
         "detail": "commands run only after you approve them (or you allowed that command before)",
         "used_for": "the Code agent's build / test / run commands and background processes"},
        {"id": "files", "name": "File system", "state": "connected", "detail": str(C.DATA_ROOT),
         "facts": {"code_projects": (s.get("code_recent") or [])[:8], ".NET SDK": dotnet},
         "used_for": "the Code agent reads and edits files only inside the project folder you open (backups of every replaced file)"},
    ]
    return out


def servers() -> list[dict]:
    out = []
    for s in mcptools.discover():
        p = mcptools.public(s)
        c = _tool_cache.get(s["id"])
        if c:
            p["tool_list"] = c.get("tools")
            p["tools_error"] = c.get("error")
            p["tools_time"] = c.get("time")
        p["own"] = s["source"] == "God's Eye"
        out.append(p)
    return out


def list_tools(sid: str, keep: bool = False) -> dict:
    """Connect to one server, list its tools (live, not from a cache file), and stop it again unless it was already running / keep."""
    was = sid in mcptools._servers and mcptools._servers[sid].alive()
    t0 = time.time()
    try:
        tools = mcptools.server(sid).list_tools()
        res = {"time": time.time(), "seconds": round(time.time() - t0, 1),
               "tools": [{"name": t["name"], "description": (t.get("description") or "").strip().split("\n")[0][:200]} for t in tools]}
    except Exception as e:  # noqa
        res = {"time": time.time(), "seconds": round(time.time() - t0, 1), "tools": None, "error": f"{type(e).__name__}: {e}"[:300]}
    finally:
        if not was and not keep:
            mcptools.stop(sid)
    _tool_cache[sid] = res
    return res


async def all_status() -> dict:
    return {"builtin": await builtins(), "mcp": await asyncio.to_thread(servers), "own_file": str(mcptools.OWN), "time": time.time()}
