"""Follow a NOCA task (diagnosis): new events in short form and the state, until it ends or waits for the user.
usage: python3 follow.py <task id> [seconds]"""
import json
import os
import subprocess
import sys
import time

os.environ["PATH"] = os.path.expanduser("~/.local/bin") + ":" + os.environ["PATH"]
os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
T, S = sys.argv[1], "godseye"
end = time.time() + float(sys.argv[2] if len(sys.argv) > 2 else 480)
after = 0


def nj(*a):
    p = subprocess.run(["noca", *a, "-o", "json"], capture_output=True, text=True)
    try:
        return json.loads(p.stdout[p.stdout.find("{"):]) if "{" in p.stdout else {}
    except ValueError:
        return {}


while time.time() < end:
    st = nj("task", "status", S, "--task-id", T)
    state = st.get("state") or st.get("status")
    ev = nj("task", "events", S, "--task-id", T, "--after", str(after)).get("events", [])
    for e in ev:
        d = e.get("data") or {}
        txt = d.get("event") or ""
        if d.get("event") == "model_response":
            for p in (d.get("response") or {}).get("parts", []):
                if p.get("tool_name"):
                    txt += f" | TOOL {p['tool_name']} {str(p.get('args'))[:260]}"
                elif p.get("content"):
                    txt += " | TEXT " + str(p["content"])[:200].replace("\n", " ")
        elif d.get("error"):
            txt += f" | ERROR {d.get('error')} {json.dumps({k: v for k, v in d.items() if k not in ('timestamp', 'request_id')})[:300]}"
        elif d.get("event") != "model_request":
            txt += " " + json.dumps(d)[:220]
        print(f"  {e.get('seq')} {e.get('kind')}: {txt}", flush=True)
        after = max(after, int(e.get("seq") or 0))
    fb = nj("task", "feedback", "list", S, "--task-id", T)
    pend = fb.get("requests") or fb.get("feedback") or fb.get("items") or []
    print(f"[{time.strftime('%H:%M:%S')}] state={state} pending={len(pend)}", flush=True)
    if pend:
        print("PENDING " + json.dumps(pend)[:1500], flush=True)
        break
    if state in ("completed", "succeeded", "failed", "stopped", "cancelled"):
        print("RESULT " + json.dumps(nj("task", "result", S, "--task-id", T))[:2500], flush=True)
        break
    time.sleep(8)
