"""One model across the GPU pool: llama-server's log is read correctly, the Ollama file is found read-only, the command is right,
and the chat / agents see the pool only while it answers."""
import pytest

from app import cluster, clusterpool

LOG = """build: 13269 (abc) with MSVC for x64
load_tensors: offloading 64 repeating layers to GPU
load_tensors: offloaded 65/65 layers to GPU
load_tensors:   CPU_Mapped model buffer size =   682.03 MiB
load_tensors:        CUDA0 model buffer size =  9120.50 MiB
load_tensors: RPC0[192.168.1.17:50052] model buffer size =  6211.25 MiB
llama_kv_cache:        CUDA0 KV buffer size =   544.00 MiB
llama_kv_cache: RPC0[192.168.1.17:50052] KV buffer size =   544.00 MiB
llama_context:        CUDA0 compute buffer size =   301.75 MiB
llama_context: RPC0[192.168.1.17:50052] compute buffer size =   120.00 MiB
llama_context:  CUDA_Host compute buffer size =    74.01 MiB
main: server is listening on http://127.0.0.1:8091
"""


def test_log_says_what_each_device_holds():
    r = clusterpool.parse_log(LOG)
    by = {d["device"]: d for d in r["devices"]}
    assert by["CUDA0"]["where"] == "this PC" and by["CUDA0"]["total_mb"] == round(9120.5 + 544 + 301.75, 1)
    w = by["RPC0[192.168.1.17:50052]"]
    assert w["where"] == "worker" and w["ip"] == "192.168.1.17" and w["model_mb"] == 6211.25
    assert by["CPU_Mapped"]["where"] == "cpu" and by["CUDA_Host"]["where"] == "cpu"
    assert r["layers"] == {"on_gpu": 65, "total": 65} and r["errors"] == []
    bad = clusterpool.parse_log("llama_model_load: error loading model: unknown model architecture: 'x'\n")
    assert bad["errors"] and bad["layers"] is None


def test_the_model_file_is_ollamas_own_blob(tmp_path):
    blob = tmp_path / "sha256-abc"
    blob.write_bytes(b"GGUF")
    proj = tmp_path / "sha256-def"
    proj.write_bytes(b"GGUF")
    assert clusterpool.ollama_gguf({"modelfile": f"# comment\nFROM {blob}\nFROM {proj}\nTEMPLATE x\n"}) == blob   # weights, not the vision part
    with pytest.raises(ValueError):
        clusterpool.ollama_gguf({"modelfile": "FROM qwen3:latest\n"})
    with pytest.raises(ValueError):
        clusterpool.ollama_gguf({"modelfile": ""})


def test_command_uses_every_worker_and_stays_on_this_pc(tmp_path):
    cmd = clusterpool.build_command(tmp_path / "llama-server.exe", tmp_path / "sha256-abc", "qwen3-coder:30b", 32768,
                                    ["192.168.1.17:50052", "192.168.1.20:50052"])
    assert cmd[cmd.index("--rpc") + 1] == "192.168.1.17:50052,192.168.1.20:50052"
    assert cmd[cmd.index("--host") + 1] == "127.0.0.1" and cmd[cmd.index("-c") + 1] == "32768" and cmd[cmd.index("--alias") + 1] == "qwen3-coder:30b"
    assert "--rpc" not in clusterpool.build_command(tmp_path / "x.exe", tmp_path / "y", "m", 8192, [])


def test_builds_offered_follow_the_driver(monkeypatch):
    monkeypatch.setattr(clusterpool, "cuda_driver", lambda: (13, 4))
    assert clusterpool.suggested() == ["cuda-13.5", "vulkan"]
    monkeypatch.setattr(clusterpool, "cuda_driver", lambda: (12, 6))
    assert clusterpool.suggested() == ["cuda-12.4", "vulkan"]
    monkeypatch.setattr(clusterpool, "cuda_driver", lambda: None)
    assert clusterpool.suggested() == ["vulkan"]
    with pytest.raises(ValueError):
        clusterpool.install("cuda-13.5")       # not for this PC


def test_start_needs_llama_cpp_on_this_pc(tmp_path, monkeypatch):
    monkeypatch.setattr(cluster.C, "DATA_ROOT", tmp_path)
    with pytest.raises(RuntimeError, match="not installed"):
        clusterpool.start("m", {"modelfile": ""}, 8192)


def test_pool_is_offered_only_while_it_answers(tmp_path, monkeypatch):
    from app.aimanager import providers as P
    monkeypatch.setattr(cluster.C, "DATA_ROOT", tmp_path)
    assert "pool" not in P.catalog() and clusterpool.ready_model() is None
    cluster.save_state({"workers": [], "pool": {"model": "qwen3-coder:30b", "status": "ready", "pid": 4242}})
    monkeypatch.setattr(clusterpool, "_ours", lambda pid: pid == 4242)
    monkeypatch.setattr(clusterpool, "_healthy", lambda timeout=1.0: True)
    clusterpool._health.update(t=0.0)
    d = P.catalog()["pool"]
    assert d["cloud"] is False and d["endpoint"] == f"http://127.0.0.1:{clusterpool.POOL_PORT}/v1" and d["type"] == "openai"
    assert P.config_of("pool")["model"] == "qwen3-coder:30b"
    from app.aimanager import taskrouting
    assert taskrouting.available("pool") == (True, "")
    monkeypatch.setattr(clusterpool, "_healthy", lambda timeout=1.0: False)   # llama-server stopped answering
    clusterpool._health.update(t=0.0)
    assert "pool" not in P.catalog()


def test_use_multi_gpu_says_why_no_worker_is_ready(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.setattr(cluster, "connect", lambda addresses=None: {"workers": [
        {"name": "ALLY", "ip": "192.168.1.20", "rpc_port": 50052, "online": True, "tag_ok": False, "tag": "b12000"},
        {"name": "FLOWX13", "ip": "192.168.1.17", "rpc_port": 50052, "online": False, "tag_ok": True, "error": "timed out"}]})
    r = TestClient(main.app, base_url="http://127.0.0.1:8700").post("/api/cluster/pool/use", json={"model": "llama3.2:latest"})
    assert r.status_code == 409
    assert "ALLY runs llama.cpp b12000" in r.json()["detail"] and "FLOWX13 answered but its RPC port 50052 is closed" in r.json()["detail"]
    monkeypatch.setattr(cluster, "connect", lambda addresses=None: {"workers": []})
    r = TestClient(main.app, base_url="http://127.0.0.1:8700").post("/api/cluster/pool/use", json={"model": "llama3.2:latest"})
    assert r.status_code == 409 and "None answered" in r.json()["detail"]


def test_pool_context_goes_up_to_the_model_maximum_when_the_vram_is_there():
    from app import routing
    st = {"workers": [
        {"name": "FLOWX13", "online": True, "tag_ok": True, "devices": [
            {"name": "NVIDIA GeForce RTX 3080 Laptop GPU", "total_mb": 16384, "free_mb": 15900},
            {"name": "NVIDIA GeForce GTX 1650", "total_mb": 4096, "free_mb": 3900},
            {"name": "AMD Radeon(TM) Graphics", "total_mb": 2048, "free_mb": 1900}]},
        {"name": "ALLY", "online": True, "tag_ok": True, "devices": [
            {"name": "AMD Radeon RX 6850M XT", "total_mb": 12272, "free_mb": 11900},
            {"name": "AMD Radeon 780M Graphics", "total_mb": 8192, "free_mb": 7800}]},
        {"name": "OLD", "online": True, "tag_ok": False, "devices": [{"name": "x", "total_mb": 8192, "free_mb": 8000}]}]}
    room = clusterpool.pool_room(st, 21.5)
    assert room["extra_devices"] == 5 and 55 < room["free_gb"] < 60          # a worker on another build is not counted
    qwen = {"name": "qwen3.8:27b", "size_gb": 16.52, "kv_per_token": 34816, "kv_fixed_gb": 0, "max_ctx": 262144}
    p = clusterpool.plan(qwen, 98304, room)
    assert p["auto"] == 262144 and p["max_ctx"] == 262144                     # 3090 alone: 96K; with the pool: the full 256K
    alone = clusterpool.plan(qwen, 98304, clusterpool.pool_room({"workers": []}, 21.5))
    assert alone["auto"] == 98304 and not next(o for o in alone["options"] if o["ctx"] == 262144)["fits"]
    gptoss = {"name": "gpt-oss:20b", "size_gb": 12.85, "kv_per_token": 13056, "kv_fixed_gb": 0.01, "max_ctx": 131072}
    assert clusterpool.plan(gptoss, 131072, room)["auto"] == 131072           # its own maximum: more VRAM cannot add more
    assert max(o["ctx"] for o in clusterpool.plan(gptoss, 131072, room)["options"]) == 131072
    assert routing.need_gb(qwen, 262144) < room["free_gb"]


def test_not_running_process_is_not_ours():
    assert clusterpool._ours(None) is False
    assert clusterpool._image_of(999999) is None
