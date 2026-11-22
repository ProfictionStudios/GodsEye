"""End-to-end: the Code agent (local Demon) builds a game-ready asset with God's Eye's studio tools and installs it into a Unity project.

Runs one Code-tab turn through the API against the given project folder (use a THROWAWAY Unity project) and answers the agent's
approval cards with "Allow once" (each one is printed). Prints every tool step and the final answer.

    backend\\.venv\\Scripts\\python.exe backend\\e2e\\agent_studio.py <throwaway unity project> ["request"]
"""
import json, sys, time
from pathlib import Path
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config as C   # noqa: E402

B = "http://127.0.0.1:8700"
_before = {k: C.get_settings().get(k) for k in ("code_last", "code_recent")}   # opening a folder changes these; put them back at the end
root = sys.argv[1]
prompt = sys.argv[2] if len(sys.argv) > 2 else ("Use God's Eye to create a game-ready wooden barrel with iron bands, wait for it, then install it into this "
                                                 "Unity project. Tell me its parts, its size, and what was checked.")
body = {"root": root, "prompt": prompt, "agent": "demon", "edit": True, "confirm_edit": True, "md_auto": False, "cmds": False, "verify": True, "effort": 1}
t0 = time.time()
final, tools, approvals = "", [], []
with httpx.Client(timeout=None) as c:
    o = c.post(f"{B}/api/code/open", json={"path": root})
    assert o.status_code == 200, o.text
    with c.stream("POST", f"{B}/api/code/chat", json=body) as r:
        if r.status_code != 200:
            r.read()
            print("HTTP", r.status_code, r.text[:400])
        buf = ""
        for chunk in r.iter_text():
            buf += chunk
            while "\n\n" in buf:
                block, buf = buf.split("\n\n", 1)
                line = next((l for l in block.split("\n") if l.startswith("data: ")), None)
                if not line:
                    continue
                ev = json.loads(line[6:])
                t = ev.get("type")
                stamp = f"{time.time() - t0:6.0f}s"
                if t == "tool":
                    tools.append(ev.get("name"))
                    print(stamp, "TOOL", ev.get("name"), "|", (ev.get("summary") or "")[:200], flush=True)
                elif t == "approval":
                    approvals.append(ev.get("detail"))
                    print(stamp, "APPROVAL", ev.get("kind"), "|", ev.get("detail"), flush=True)
                    a = c.post(f"{B}/api/code/approve", json={"id": ev["id"], "decision": "once"})
                    print(stamp, "  -> allowed once", a.status_code, flush=True)
                elif t == "token":
                    final += ev.get("text") or ev.get("token") or ""
                elif t == "done":
                    final = ev.get("final") or final
                    print(stamp, "DONE model", ev.get("model"), "changed", ev.get("changed"), flush=True)
                elif t == "error":
                    print(stamp, "ERROR", ev.get("error"), flush=True)
print("\n=== FINAL ANSWER ===\n" + (final or "")[:4000])
print("\napprovals:", len(approvals), "| studio tools used:", [x for x in tools if x and x.startswith("studio")])
C.save_settings(_before)
print("restored the Code tab's last folder and recent list")
