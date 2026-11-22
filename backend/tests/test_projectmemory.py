"""Project memory, versions, approvals, prompt compiler, context manager and model settings (no GPU needed)."""
import asyncio
import json
import os
import stat
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app import comfy, config as C, db
from app.allsides import approval, controller, quality
from app.projectmemory import compiler, context, memory, modelconfig, projectdb, refimages, tokens, versions


def png(path: Path, colour=(200, 60, 40), size=(64, 48)) -> Path:
    Image.new("RGB", size, colour).save(path)
    return path


def asset(tmp_path, name, colour=(200, 60, 40)):
    return db.add_asset("image", png(tmp_path / name, colour), "image/png", {})


def test_original_is_copied_hashed_and_read_only(tmp_path):
    p = memory.create("Helicopter", "allsides")
    src = png(tmp_path / "heli.png")
    o = memory.add_original(p["id"], str(src))
    f = Path(o["path"])
    assert f.is_file() and f.parent == projectdb.project_dir(p["id"]) / "images" and f != src
    assert o["sha256"] == refimages.sha256_file(src) and (o["width"], o["height"]) == (64, 48)
    assert not os.stat(f).st_mode & stat.S_IWRITE          # nothing can write to the stored original
    assert memory.add_original(p["id"], str(src))["id"] == o["id"]   # the same file is stored once
    assert refimages.intact(o)


def test_versions_lineage_restore_and_approval_is_kept(tmp_path):
    pid = memory.create("Fan", "allsides")["id"]
    o = memory.add_original(pid, str(png(tmp_path / "o.png")))
    v1 = versions.add(pid, "left", png(tmp_path / "a.png", (1, 2, 3)).read_bytes(), sources=[o["id"]], parent_id=o["id"], user_prompt="left view")
    approval.approve(pid, "left")
    v2 = versions.add(pid, "left", png(tmp_path / "b.png", (9, 9, 9)).read_bytes(), role="correction", user_prompt="the tail rotor is missing")
    s = versions.slot(pid, "left")
    assert (v1["version"], v2["version"]) == (1, 2) and v2["parent_id"] == v1["id"]
    assert s["current_id"] == v2["id"] and s["approved_id"] == v1["id"]      # a correction never moves the approval
    assert [i["id"] for i in versions.lineage(v2["id"])] == [v2["id"], v1["id"], o["id"]]   # traceable back to the original
    versions.restore(pid, "left", v1["id"])
    assert versions.slot(pid, "left")["status"] == "approved"
    with pytest.raises(ValueError):
        approval.approve_all(pid)                                           # five views have no picture yet


def test_memory_survives_a_restart(tmp_path):
    """TEST 1 (storage part): a new connection, as after closing and reopening the app, sees everything."""
    pid = memory.create("Persist", "chat")["id"]
    memory.add_original(pid, str(png(tmp_path / "o.png")))
    memory.add_instruction(pid, "Never change the colour scheme")
    projectdb._local.c[1].close()
    projectdb._local.c = None                                               # what a restart does to the connection
    p = memory.get(pid)
    assert p["name"] == "Persist" and len(memory.originals(pid)) == 1 and memory.instructions(pid)[0]["text"] == "Never change the colour scheme"
    snap = json.loads((projectdb.project_dir(pid) / "project.json").read_text(encoding="utf-8"))
    assert snap["project"]["id"] == pid and snap["instructions"]


def test_export_and_delete_remove_everything(tmp_path, monkeypatch):
    """TEST 7: delete removes pictures, rows, history and the asset entries made for the project."""
    monkeypatch.setattr(C, "EXPORTS", tmp_path / "exports")
    pid = memory.create("Delete me", "allsides")["id"]
    o = memory.add_original(pid, str(png(tmp_path / "o.png")))
    versions.add(pid, "front", png(tmp_path / "f.png", (5, 5, 5)).read_bytes())
    memory.add_instruction(pid, "keep the cockpit")
    z = memory.export(pid)
    names = zipfile.ZipFile(z).namelist()
    assert "project.json" in names and sum(n.startswith("images/") for n in names) == 2
    aid = o["asset_id"]
    r = memory.delete(pid)
    assert r["rows"]["images"] == 2 and r["rows"]["projects"] == 1 and r["folder_removed"] and r["asset_entries_removed"] == 2
    assert memory.get(pid) is None and not projectdb.project_dir(pid).exists() and db.get_asset(aid) is None
    for t in ("images", "slots", "events", "instructions", "summaries"):
        assert projectdb.conn().execute(f"SELECT COUNT(*) FROM {t} WHERE project_id=?", (pid,)).fetchone()[0] == 0


def test_image_edit_package_sends_the_original_and_current_picture(tmp_path):
    """TEST 3 (package part): a correction after generation carries the picture being edited AND the original upload."""
    cid = db.create_conversation()["id"]
    up = asset(tmp_path, "heli.png", (10, 120, 30))
    db.add_message(cid, "user", "Generate a realistic helicopter from this reference", {"attachments": [up["id"]]})
    gen = asset(tmp_path, "heli_v1.png", (90, 90, 90))
    db.add_message(cid, "assistant", "done", {"media": [{"type": "image", "asset_id": gen["id"]}],
                                              "context": {"request": "Make the tail rotor larger and preserve the original cockpit"}})
    pkg = compiler.compile_image_edit(cid, "Now fix the landing skids", gen["id"])
    assert pkg["picture_assets"][:2] == [gen["id"], up["id"]]
    assert "<Picture 2> is the original reference" in pkg["prompt"] and "Change now: Now fix the landing skids" in pkg["prompt"]
    assert "tail rotor larger" in pkg["prompt"]                            # the earlier correction stays applied
    pid = memory.for_conversation(cid)["id"]
    g = refimages.by_asset(pid, gen["id"])
    assert g["role"] == "generated" and len(memory.originals(pid)) == 1


def test_compaction_keeps_pinned_rules_and_pictures(tmp_path, monkeypatch):
    """TEST 4 (logic): when the history no longer fits, older messages become a stored summary; rules and pictures stay."""
    cid = db.create_conversation()["id"]
    up = asset(tmp_path, "ref.png")
    db.add_message(cid, "user", "Here is my helicopter. Never change the rotor colour.", {"attachments": [up["id"]]})
    for i in range(12):
        db.add_message(cid, "assistant", f"answer {i} " + "word " * 300, {})
        db.add_message(cid, "user", f"question {i} " + "word " * 300, {})
    monkeypatch.setattr(tokens, "_load", lambda m: None)                   # estimate: no Ollama needed

    async def fake_summary(model, msgs, n):
        return {"goal": "helicopter", "decisions": [], "constraints": [], "generated": [], "corrections": [], "open_items": [], "notes": [f"{len(msgs)} msgs"]}
    monkeypatch.setattr(context, "summarise", fake_summary)
    msgs, rep = asyncio.run(compiler.compile_chat(cid, "m", 8192, "SYSTEM"))
    assert rep["compacted"] and rep["summary"] and not rep["over_budget"]
    assert "Never change the rotor colour" in msgs[0]["content"]           # pinned word for word
    assert msgs[-1]["role"] == "user" and len(msgs[-1]["images"]) == 1    # the original is still attached
    assert rep["pictures"][0]["label"].startswith("the original reference")
    assert memory.latest_summary(rep["project"]) is not None


def test_token_counter_matches_known_counts():
    """Counts checked against Ollama's prompt_eval_count on 19 Nov 2026 (qwen3.8:27b): needs Ollama's tokenizer, skipped without it."""
    t = tokens._load("qwen3.8:27b")
    if t is None:
        pytest.skip("Ollama not reachable")
    assert t.count("[e886b7] Hello world! This is a test of the tokenizer.") == 18


def test_model_settings_are_real_or_refused():
    s = modelconfig.validate("edit_h3", {"steps": 40, "guidance": 1.5, "resolution": 2.0, "reference_pictures": 9})
    assert (s["steps"], s["guidance"], s["resolution"], s["reference_pictures"]) == (12, 1.5, 2.4, 5)
    with pytest.raises(ValueError, match="denoise"):
        modelconfig.validate("edit_h3", {"denoise": 0.5})
    from app import quality_modes      # the default working resolution follows the quality mode (ULTRA = H3's native 4 MP)
    assert modelconfig.workflow_params("edit_h3", {"steps": 8}) == {"enhance": False, "steps": 8, "cfg": 1.0, "mp": quality_modes.get("h3_mp"), "extra_mp": 1.0}


def test_h3_workflow_connects_every_picture():
    wf = comfy.build("edit_h3", {"prompt": "x", "extra_images": ["b.png", "c.png", "d.png"], "steps": 7, "cfg": 1.2}, 5, "a.png", "t")
    nodes = {n["id"]: n for n in wf["nodes"]}
    cond = nodes[32]
    linked = {i["name"]: i["link"] for i in cond["inputs"] if i["name"].startswith("images.")}
    assert all(linked[f"images.image_{k}"] for k in (1, 2, 3, 4)) and linked["images.image_5"] is None
    links = {l[0]: l for l in wf["links"]}
    loads = []
    for k in (2, 3, 4):   # follow each input back through the two resize nodes to its LoadImage
        n = nodes[links[linked[f"images.image_{k}"]][1]]
        while n["type"] != "LoadImage":
            n = nodes[links[n["inputs"][0]["link"]][1]]
        loads.append(n["widgets_values"][0])
    assert loads == ["b.png", "c.png", "d.png"] and nodes[38]["widgets_values"][2:4] == [7, 1.2]


def test_proportions_between_views():
    m = lambda w, h: {"aspect": w / h, "obj_w": w, "obj_h": h}
    ok = quality.proportion_checks({"front": m(400, 800), "back": m(410, 800), "left": m(200, 800), "right": m(205, 800), "top": m(400, 200)})
    assert not any(ok.values())
    bad = quality.proportion_checks({"front": m(400, 800), "back": m(600, 800), "left": m(200, 800), "top": m(400, 400)})
    assert bad["back"] and bad["front"] and bad["top"]


def test_all_sides_project_and_rules(tmp_path, monkeypatch):
    async def no_enqueue(j):
        pass
    from app import jobs
    monkeypatch.setattr(jobs, "enqueue", no_enqueue)
    a = asset(tmp_path, "up.png")
    v = controller.create(a["id"], "a desk fan", original_view="front")
    pid = v["project"]["id"]
    assert v["original"]["sha256"] and all(v["views"][x]["status"] == "empty" for x in controller.VIEWS)
    assert v["state"]["original_view"] == "front" and "top and bottom" in v["limits"]["reconstruction"]
    with pytest.raises(ValueError, match="no picture"):
        asyncio.run(controller.correct(pid, "left", "the tail rotor is missing"))
    j = asyncio.run(controller.generate(pid))
    assert j["params"]["op"] == "generate"
    with pytest.raises(ValueError, match="busy"):
        asyncio.run(controller.generate(pid))                              # one generation at a time per project
    from app.allsides import reconstruction
    with pytest.raises(ValueError, match="Approve all six"):
        asyncio.run(reconstruction.start(pid, {}))


def test_parts_route_hands_over_the_approved_views(tmp_path, monkeypatch):
    from app import refstudio
    from app.allsides import partsroute
    monkeypatch.setattr(refstudio, "ROOT", tmp_path / "rs")
    a = asset(tmp_path, "up.png")
    pid = controller.create(a["id"], "a desk fan")["project"]["id"]
    with pytest.raises(ValueError, match="Approve the front"):
        partsroute.link(pid)
    for v, col in (("front", (1, 1, 1)), ("right", (2, 2, 2)), ("top", (3, 3, 3))):
        versions.add(pid, v, png(tmp_path / f"{v}.png", col).read_bytes())
        approval.approve(pid, v)
    versions.add(pid, "back", png(tmp_path / "back.png", (4, 4, 4)).read_bytes())   # drawn but not approved: not handed over
    d = partsroute.link(pid)
    assert d["main"]["accepted"] and d["main"]["versions"][0]["asset_id"] == memory.originals(pid)[0]["asset_id"]
    for v in ("front", "right", "top"):
        assert d["views"][v]["approved"] and d["views"][v]["versions"][0]["asset_id"] == approval.approved_image(pid, v)["asset_id"]
    assert not d["views"]["back"]["versions"] and d["allsides_project"] == pid
    assert partsroute.link(pid)["id"] == d["id"]                           # one parts project per All Sides project
    s = partsroute.summary(pid)
    assert s["id"] == d["id"] and s["parts"] == 0 and s["assembled"] == []
