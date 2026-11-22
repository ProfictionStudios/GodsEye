"""Bridge to other AI agents already signed in on this PC (Claude Code, Codex, Kimi).

God's Eye never reads their credentials: it launches each vendor's own CLI, which uses the login it already has.
Safety: nothing is sent to a cloud agent unless YOU pick it (agent selector or @name) AND have enabled that agent
in Settings; every run happens in an empty scratch folder with the agent in read-only / plan mode (no shell, no file
writes). Prompts you send to an agent go to that vendor's service under your account - local Demon stays the default.
"""
import asyncio, os, re, shutil, subprocess, threading, time
from pathlib import Path
from . import config as C

SCRATCH = C.ROOT / "agents" / "sandbox"
SCRATCH.mkdir(parents=True, exist_ok=True)
NPM = Path(os.path.expandvars(r"%APPDATA%\npm"))
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def _claude_exe():
    p = NPM / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    return str(p) if p.exists() else shutil.which("claude")


def _codex_exe():
    p = Path.home() / ".codex" / "plugins" / ".plugin-appserver" / "codex.exe"
    return str(p) if p.exists() else shutil.which("codex")


def _npm_js(pkg: str, *entries: str):
    """An npm global CLI run as `node <entry script>` (the .cmd shims in the npm folder need cmd.exe, which re-parses arguments)."""
    node = shutil.which("node")
    for e in entries:
        f = NPM / "node_modules" / pkg / e
        if f.is_file() and node:
            return [node, str(f)]
    return None


def _gemini_cmd():
    return _npm_js("@google/gemini-cli", "bundle/gemini.js", "dist/index.js", "dist/src/index.js")


def _opencode_cmd():
    exe = shutil.which("opencode")
    if exe and exe.lower().endswith(".exe"):
        return [exe]
    return _npm_js("opencode-ai", "bin/opencode", "bin/opencode.js")


def _kimi_cmd():
    main = NPM / "node_modules" / "@moonshot-ai" / "kimi-code" / "dist" / "main.mjs"
    node = shutil.which("node")
    return [node, str(main)] if main.exists() and node else None


# id -> definition. build(prompt) returns (argv, stdin_text)
AGENTS = {
    "claude": {"name": "Claude Code", "provider": "Anthropic",
               "exe": lambda: [_claude_exe()] if _claude_exe() else None,
               "build": lambda base, prompt: (base + ["-p", "--output-format", "text", "--permission-mode", "plan", "--no-session-persistence",
                                                       "--disallowedTools", "Bash", "Edit", "Write", "NotebookEdit"], prompt)},
    "codex": {"name": "Codex", "provider": "OpenAI",
              "exe": lambda: [_codex_exe()] if _codex_exe() else None,
              "build": lambda base, prompt: (base + ["exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--color", "never",
                                                      "-C", str(SCRATCH), "-"], prompt)},
    "kimi": {"name": "Kimi Code", "provider": "Moonshot AI",
             "exe": _kimi_cmd,
             # no --yolo/--auto: in non-interactive mode anything that would need approval is not auto-approved
             "build": lambda base, prompt: (base + ["-p", prompt, "--output-format", "text"], None)},
    # Gemini CLI: the request goes in on standard input; approval mode "default" means anything that needs approval (shell, file
    # writes) is refused in non-interactive mode. Added 19 Nov 2026, not installed on this PC yet, so untested here.
    "gemini": {"name": "Gemini CLI", "provider": "Google", "install": "npm install -g @google/gemini-cli",
               "exe": _gemini_cmd,
               "build": lambda base, prompt: (base + ["-p", "Answer the request given on standard input.", "--approval-mode", "default"], prompt)},
    # OpenCode: only in the empty scratch folder, whose opencode.json denies edits, shell and web fetches (see _opencode_guard).
    "opencode": {"name": "OpenCode", "provider": "OpenCode (local or your configured provider)", "install": "npm install -g opencode-ai",
                 "exe": _opencode_cmd, "scratch_only": True,
                 "build": lambda base, prompt: (base + ["run", prompt], None)},
}
# how each CLI takes a model name (None: the CLI has no documented model flag; its own default is used)
MODEL_FLAG = {"claude": "--model", "codex": "-m", "gemini": "-m", "opencode": "-m", "kimi": None}


def _opencode_guard():
    import json as _json
    (SCRATCH / "opencode.json").write_text(_json.dumps({"$schema": "https://opencode.ai/config.json",
                                                         "permission": {"edit": "deny", "bash": "deny", "webfetch": "deny"}}), encoding="utf-8")
NOT_SUPPORTED = [
    {"id": "antigravity", "name": "Antigravity", "provider": "Google",
     "why": "Antigravity is installed, but it is an IDE whose agent can only be used inside its own window - it has no command-line/headless interface God's Eye can call."},
]


def _version(base: list[str]) -> str | None:
    try:
        out = subprocess.run(base + ["--version"], capture_output=True, text=True, timeout=20, cwd=SCRATCH, creationflags=0x08000000)
        return (out.stdout or out.stderr).strip().splitlines()[0][:60]
    except Exception:
        return None


def detect() -> list[dict]:
    enabled = C.get_settings().get("agents_enabled", {}) or {}
    out = []
    for aid, a in AGENTS.items():
        base = a["exe"]()
        out.append({"id": aid, "name": a["name"], "provider": a["provider"], "installed": bool(base), "enabled": bool(enabled.get(aid)),
                    "path": base[-1] if base else None, "version": _version(base) if base else None, "install": a.get("install"),
                    "model_flag": MODEL_FLAG.get(aid)})
    return out


def _kill(p: subprocess.Popen):
    try:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000, timeout=10)
    except Exception:
        pass


def _for_workspace(agent_id: str, argv: list[str], cwd: str, edit: bool) -> list[str]:
    """Point the agent at a project folder. Read-only by default; edit=True lets it change files in that folder (never run shell commands)."""
    argv = [cwd if x == str(SCRATCH) else x for x in argv]
    if edit and agent_id == "claude" and "--disallowedTools" in argv:
        i = argv.index("--disallowedTools")
        argv = argv[:i] + ["--disallowedTools", "Bash"]
        argv[argv.index("plan")] = "acceptEdits"
    if edit and agent_id == "codex":
        argv[argv.index("read-only")] = "workspace-write"
    return argv


async def run(agent_id: str, prompt: str, on_chunk, timeout: int = 420, cwd: str | None = None, edit: bool = False, model: str | None = None) -> dict:
    """Run one agent; on_chunk(text) is awaited for stdout as it arrives. Returns {ok, text, seconds, error?}.
    cwd: run inside this project folder instead of the empty scratch folder. edit: allow it to modify files there."""
    a = AGENTS.get(agent_id)
    if not a:
        return {"ok": False, "text": "", "error": f"unknown agent {agent_id}", "seconds": 0}
    if not (C.get_settings().get("agents_enabled", {}) or {}).get(agent_id):
        return {"ok": False, "text": "", "error": f"{a['name']} is not enabled. Enable it in Settings > Other agents first.", "seconds": 0}
    base = a["exe"]()
    if not base:
        return {"ok": False, "text": "", "error": f"{a['name']} is not installed", "seconds": 0}
    if edit and agent_id == "kimi":
        return {"ok": False, "text": "", "error": "Editing files is not supported for Kimi Code here (read-only only).", "seconds": 0}
    if a.get("scratch_only") and (cwd or edit):
        return {"ok": False, "text": "", "error": f"{a['name']} runs only read-only in God's Eye's empty scratch folder (not in project folders) until "
                                                  "its permission handling is verified here.", "seconds": 0}
    if agent_id == "opencode":
        _opencode_guard()
    argv, stdin_text = a["build"](base, prompt)
    if model and MODEL_FLAG.get(agent_id):   # inserted right after the executable (and its sub-command for codex/opencode)
        at = len(base) + (1 if agent_id in ("codex", "opencode") else 0)
        argv = argv[:at] + [MODEL_FLAG[agent_id], model] + argv[at:]
    if cwd:
        argv = _for_workspace(agent_id, argv, cwd, edit)
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    t0 = time.time()
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, cwd=cwd or str(SCRATCH), creationflags=0x08000000, env=dict(os.environ, NO_COLOR="1", TERM="dumb"))
    err_buf: list[bytes] = []

    def pump_out():
        for line in iter(proc.stdout.readline, b""):
            loop.call_soon_threadsafe(q.put_nowait, line)
        loop.call_soon_threadsafe(q.put_nowait, None)

    def pump_err():
        err_buf.append(proc.stderr.read())

    threading.Thread(target=pump_out, daemon=True).start()
    threading.Thread(target=pump_err, daemon=True).start()
    if stdin_text is not None:
        try:
            proc.stdin.write(stdin_text.encode("utf-8"))
            proc.stdin.close()
        except Exception:
            pass
    text = ""
    try:
        while True:
            try:
                line = await asyncio.wait_for(q.get(), timeout=max(1, timeout - (time.time() - t0)))
            except asyncio.TimeoutError:
                _kill(proc)
                return {"ok": False, "text": text.strip(), "error": f"{a['name']} did not finish within {timeout}s", "seconds": round(time.time() - t0, 1)}
            if line is None:
                break
            chunk = ANSI.sub("", line.decode("utf-8", "replace"))
            text += chunk
            await on_chunk(chunk)
        rc = await asyncio.to_thread(proc.wait)
    except asyncio.CancelledError:
        _kill(proc)
        raise
    err = ANSI.sub("", b"".join(err_buf).decode("utf-8", "replace")).strip()
    ok = rc == 0 and bool(text.strip())
    res = {"ok": ok, "text": text.strip(), "seconds": round(time.time() - t0, 1), "exit": rc}
    if not ok:
        res["error"] = (text.strip() or err or f"{a['name']} exited with code {rc} and no output")[-600:]
        if re.search(r"authenticate|sign in|log ?in|expired|unauthori[sz]ed|401", res["error"], re.I):
            res["error"] += f"  → Sign in to {a['name']} again in its own app/terminal, then retry."
    return res
