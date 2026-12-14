"""GPU pool: worker answers are cleaned, only private addresses are accepted, totals add up, connect remembers and reports."""
import json
from pathlib import Path

import pytest

from app import cluster

REPLY = {"godseye_worker": 1, "name": "FLOWX13", "tag": cluster.LLAMA_TAG, "backend": "cuda-13.5", "rpc_port": 50052, "started": "2026-12-15T02:00:00",
         "devices": [{"id": "CUDA0", "name": "NVIDIA GeForce RTX 3080 Laptop GPU", "total_mb": 16384, "free_mb": 15800, "integrated": False},
                     {"id": "CUDA1", "name": "NVIDIA GeForce GTX 1650", "total_mb": 4096, "free_mb": 3900, "integrated": False}]}


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setattr(cluster.C, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(cluster, "local_gpus", lambda: [{"id": "CUDA0", "name": "NVIDIA GeForce RTX 3090", "total_mb": 24576, "used_mb": 1900, "free_mb": 22676}])
    up = {"192.168.1.17": True}
    monkeypatch.setattr(cluster, "probe", lambda ip, port, timeout=1.5: (True, 4.2, "") if up.get(ip) else (False, None, "timed out"))
    return up


def test_reply_is_cleaned_and_untrusted_fields_are_dropped():
    raw = json.dumps({**REPLY, "name": "x" * 500, "evil": "rm -rf", "devices": REPLY["devices"] + [{"id": "Vulkan0", "total_mb": "lots"}] + ["junk"]}).encode()
    w = cluster._clean_reply(raw, "192.168.1.17")
    assert w["ip"] == "192.168.1.17" and len(w["name"]) == 40 and "evil" not in w
    assert [d["id"] for d in w["devices"]] == ["CUDA0", "CUDA1", "Vulkan0"] and w["devices"][2]["total_mb"] == 0
    assert cluster._clean_reply(b"not json", "1.2.3.4") is None
    assert cluster._clean_reply(json.dumps({"name": "printer"}).encode(), "1.2.3.4") is None   # not a God's Eye worker


def test_only_private_lan_addresses_are_accepted():
    assert cluster.private_ipv4(" 192.168.1.17 ") == "192.168.1.17"
    for bad in ("8.8.8.8", "127.0.0.1", "169.254.1.1", "::1", "example.com"):
        with pytest.raises(ValueError):
            cluster.private_ipv4(bad)


def test_connect_counts_this_pc_and_every_worker_gpu(pool, monkeypatch):
    seen = {}

    def fake_discover(extra=()):
        seen["extra"] = list(extra)
        return {"workers": [cluster._clean_reply(json.dumps(REPLY).encode(), "192.168.1.17")], "sent_to": ["255.255.255.255"], "send_errors": [],
                "reply_port": 50054, "worker_on_this_pc": False, "interfaces": []}

    monkeypatch.setattr(cluster, "discover", fake_discover)
    r = cluster.connect(["192.168.1.17"])
    assert seen["extra"] == ["192.168.1.17"]
    assert [g["name"] for g in r["gpus"]] == ["NVIDIA GeForce RTX 3090", "NVIDIA GeForce RTX 3080 Laptop GPU", "NVIDIA GeForce GTX 1650"]
    t = r["total"]
    assert t["gpus"] == 3 and t["pcs"] == 2 and t["vram_gb"] == round((24576 + 16384 + 4096) / 1024, 1)
    assert t["this_pc_gb"] == 24.0 and t["workers_gb"] == 20.0
    assert r["workers"][0]["tag_ok"] and r["workers"][0]["online"] and r["manual"] == ["192.168.1.17"]
    saved = json.loads((Path(cluster.C.DATA_ROOT) / "cluster" / "state.json").read_text())
    assert saved["workers"][0]["name"] == "FLOWX13"


def test_offline_worker_is_listed_but_not_counted(pool, monkeypatch):
    monkeypatch.setattr(cluster, "discover", lambda extra=(): {"workers": [cluster._clean_reply(json.dumps(REPLY).encode(), "192.168.1.17")],
                                                               "sent_to": [], "send_errors": [], "reply_port": 50054, "worker_on_this_pc": False, "interfaces": []})
    cluster.connect()
    pool["192.168.1.17"] = False          # the worker window was closed
    r = cluster.status()
    assert r["total"]["gpus"] == 1 and r["total"]["vram_gb"] == 24.0 and r["offline"] == ["FLOWX13"]
    assert sum(1 for g in r["gpus"] if not g["online"]) == 2


def test_missing_worker_and_wrong_build_are_reported(pool, monkeypatch):
    old = {**REPLY, "tag": "b12000"}
    monkeypatch.setattr(cluster, "discover", lambda extra=(): {"workers": [cluster._clean_reply(json.dumps(old).encode(), "192.168.1.17")],
                                                               "sent_to": [], "send_errors": [], "reply_port": 50054, "worker_on_this_pc": False, "interfaces": []})
    r = cluster.connect()
    assert r["workers"][0]["tag_ok"] is False
    monkeypatch.setattr(cluster, "discover", lambda extra=(): {"workers": [], "sent_to": [], "send_errors": [], "reply_port": 50054,
                                                               "worker_on_this_pc": False, "interfaces": []})
    r = cluster.connect()
    assert r["missing"] == [{"ip": "192.168.1.17", "name": "FLOWX13"}] and r["total"]["pcs"] == 1


def test_forget_one_or_all(pool, monkeypatch):
    monkeypatch.setattr(cluster, "discover", lambda extra=(): {"workers": [cluster._clean_reply(json.dumps(REPLY).encode(), "192.168.1.17")],
                                                               "sent_to": [], "send_errors": [], "reply_port": 50054, "worker_on_this_pc": False, "interfaces": []})
    cluster.connect(["192.168.1.17"])
    r = cluster.forget("192.168.1.17")
    assert r["workers"] == [] and r["manual"] == []
    cluster.connect()
    assert cluster.forget()["total"]["pcs"] == 1


def test_probe_reports_a_closed_port():
    ok, ms, err = cluster.probe("127.0.0.1", 9, 0.5)   # nothing listens on the discard port
    assert ok is False and ms is None and err


def test_worker_script_and_connect_script_use_the_same_build_and_ports():
    root = Path(__file__).resolve().parents[2] / "cluster"
    w = (root / "GodsEye-Worker.bat").read_bytes()
    c = (root / "GodsEye-Connect.bat").read_bytes()
    assert f"$TAG = '{cluster.LLAMA_TAG}'".encode() in w
    assert f"$RPC_PORT = {cluster.RPC_PORT}".encode() in w and f"$DISC_PORT = {cluster.DISCOVERY_PORT}".encode() in w
    assert cluster.MAGIC.split()[0] in w                          # it answers the same question
    for s in (w, c):
        assert b"\r\n" in s and s.count(b"\n#PS-BEGIN") == 1      # CRLF for cmd.exe; one line-start marker for the PowerShell part
        s.decode("ascii")
