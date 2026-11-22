"""3D Reference Studio: project files, choices, part list and task linking (no GPU: the drawing itself is tested end to end)."""
import asyncio

import pytest

from app import db, jobs, refstudio


@pytest.fixture(autouse=True)
def studio_root(tmp_path, monkeypatch):
    monkeypatch.setattr(refstudio, "ROOT", tmp_path / "reference-studio")
    yield


def _with_picture(pid, slot="main", key=None, tmp=None):
    """Give a slot one fake version (an existing asset), as a finished drawing step would."""
    f = refstudio._dir(pid) / "images" / f"x_{slot}_{key}.png"
    from PIL import Image
    Image.new("RGB", (64, 64), (200, 200, 200)).save(f)
    a = db.add_asset("image", f, "image/png", {"for": "test"})

    def put(d):
        s = d["main"] if slot == "main" else d["views"][key] if slot == "view" else next(i for i in d["parts"]["items"] if i["id"] == key)
        s["versions"].append({"asset_id": a["id"], "prompt": "test"})
        s["current"] = len(s["versions"]) - 1
    refstudio.update(pid, put)
    return a["id"]


def test_create_and_fields():
    d = refstudio.create({"prompt": "a rusty helicopter", "category": "vehicle", "angle": "front", "refs": ["nope"]})
    assert d["name"] == "a rusty helicopter" and d["category"] == "vehicle" and d["angle"] == "front"
    assert d["refs"] == []                     # unknown assets are dropped
    assert set(d["views"]) == set(refstudio.VIEWS6)
    d = refstudio.set_fields(d["id"], {"style": "realistic", "angle": "upside-down"})
    assert d["style"] == "realistic" and d["angle"] == "front"
    assert [p["id"] for p in refstudio.projects()] == [d["id"]]
    with pytest.raises(KeyError):
        refstudio.load("../../etc")


def test_steps_need_an_accepted_picture():
    d = refstudio.create({"name": "empty"})
    with pytest.raises(ValueError):
        asyncio.run(refstudio.start(d["id"], "main"))          # no prompt and no picture
    d = refstudio.set_fields(d["id"], {"prompt": "a barrel"})
    for op in ("views", "parts"):
        with pytest.raises(ValueError, match="Accept"):
            asyncio.run(refstudio.start(d["id"], op))
    _with_picture(d["id"])
    with pytest.raises(ValueError, match="nothing|Accept"):
        refstudio.choose(d["id"], "view", "front", approved=True)   # the view has no picture yet
    d = refstudio.choose(d["id"], "main", None, approved=True)
    assert d["main"]["accepted"]
    d = refstudio.choose(d["id"], "main", None, version=0)        # picking a version again un-accepts it
    assert not d["main"]["accepted"]


def test_views_task_links_slots_and_cancel_shows(monkeypatch):
    queued = []

    async def fake_enqueue(j):
        queued.append(j)
    monkeypatch.setattr(jobs, "enqueue", fake_enqueue)
    d = refstudio.create({"prompt": "a chest"})
    _with_picture(d["id"])
    refstudio.choose(d["id"], "main", None, approved=True)
    _with_picture(d["id"], "view", "front")
    j = asyncio.run(refstudio.start(d["id"], "views", only_missing=True))
    assert j["stages"] == refstudio.STAGES["views"]
    d = refstudio.load(d["id"])
    assert d["views"]["front"].get("job") is None and d["views"]["front"]["status"] == "empty"   # already drawn: left alone
    assert all(d["views"][v]["job"] == j["id"] and d["views"][v]["status"] == "queued" for v in ("back", "left", "right", "top", "bottom"))
    asyncio.run(jobs.finish(j, "cancelled", error="Cancelled"))      # cancelled while queued: the slots show it
    pub = refstudio.public(refstudio.load(d["id"]))
    assert pub["views"]["back"]["status"] == "cancelled"
    # a retried task keeps its stages and re-links the slots to the new task
    r = jobs.retry(j["id"])
    assert r["stages"] == refstudio.STAGES["views"] and r["params"]["op"] == "views"
    refstudio._attach(r, "waiting")
    assert refstudio.load(d["id"])["views"]["back"]["job"] == r["id"]


def test_parts_list_edit_and_model_rules(monkeypatch):
    async def fake_enqueue(j):
        pass
    monkeypatch.setattr(jobs, "enqueue", fake_enqueue)
    d = refstudio.create({"prompt": "a helicopter"})
    _with_picture(d["id"])
    refstudio.choose(d["id"], "main", None, approved=True)
    d = refstudio.add_part(d["id"], "Main Rotor")
    d = refstudio.add_part(d["id"], "main rotor")
    assert [i["id"] for i in d["parts"]["items"]] == ["main_rotor", "main_rotor_2"]
    d = refstudio.rename_part(d["id"], "main_rotor_2", "tail rotor")
    assert d["parts"]["items"][1]["name"] == "tail rotor" and d["parts"]["items"][1]["id"] == "main_rotor_2"
    with pytest.raises(ValueError):
        refstudio.rename_part(d["id"], "main_rotor_2", "  ")
    d = refstudio.remove_part(d["id"], "main_rotor_2")
    assert len(d["parts"]["items"]) == 1
    with pytest.raises(ValueError, match="no picture"):
        asyncio.run(refstudio.start_model(d["id"], "part:main_rotor", {}))
    _with_picture(d["id"], "part", "main_rotor")
    with pytest.raises(ValueError, match="Approve"):
        asyncio.run(refstudio.start_model(d["id"], "part:main_rotor", {}))
    refstudio.choose(d["id"], "part", "main_rotor", approved=True)
    j = asyncio.run(refstudio.start_model(d["id"], "part:main_rotor", {}))
    assert j["kind"] == "model3d" and j["params"]["name"].endswith("_main_rotor") and j["params"]["parts"] == "off"
    with pytest.raises(ValueError, match="front, left, back and right"):
        asyncio.run(refstudio.start_model(d["id"], "views", {}))
    pub = refstudio.public(refstudio.load(d["id"]))
    assert pub["models"][0]["job"]["id"] == j["id"] and pub["models"][0]["label"] == "part: Main Rotor"


def test_outline_overlap():
    from PIL import Image, ImageDraw

    def shape(box, size=(300, 300), ellipse=False):
        im = Image.new("L", size, 0)
        (ImageDraw.Draw(im).ellipse if ellipse else ImageDraw.Draw(im).rectangle)(box, fill=255)
        return im
    iou, diff = refstudio.overlap(shape((50, 50, 150, 250)), shape((10, 10, 60, 110), (200, 200)))   # same shape, other place and scale
    assert iou > 0.97 and diff.mode == "RGB"
    iou2, _ = refstudio.overlap(shape((50, 50, 250, 250)), shape((50, 50, 250, 250), ellipse=True))   # square vs circle: pi/4
    assert 0.74 < iou2 < 0.82
    iou3, diff3 = refstudio.overlap(shape((50, 50, 250, 100)), shape((50, 50, 100, 250)))              # wide vs tall
    assert iou3 < 0.3
    r, g, b = diff3.split()
    assert b.histogram()[255] > 0 and r.histogram()[255] == 0     # the wide model covers the tall reference: blue only (model only)
    _, diff4 = refstudio.overlap(shape((50, 50, 100, 250)), shape((50, 50, 250, 100)))
    r, g, b = diff4.split()
    assert r.histogram()[255] > 0 and b.histogram()[255] == 0     # tall model inside a wide reference: red only (reference only)


def test_task_manager_lists_studio_tasks():
    """A finished studio comparison stores only the model's NAME under result.model: the Task Manager must still list it
    (it crashed with HTTP 500 on that in testing), with the studio's own stages and the pictures as outputs."""
    from app import main
    j = jobs.new_job("refstudio", {"project": "x", "op": "compare", "model": "fan", "_stages": refstudio.STAGES["compare"]})
    asyncio.run(jobs.finish(j, "done", result={"project": "x", "model": "fan", "score": 60}))
    k = jobs.new_job("refstudio", {"project": "x", "op": "part", "part": "rotor", "_stages": refstudio.STAGES["part"]})
    asyncio.run(jobs.finish(k, "done", result={"media": [{"type": "image", "url": "/api/assets/a/file", "name": "rotor"}]}))
    jobs._jobs.pop(j["id"]); jobs._jobs.pop(k["id"])          # as after a restart: read back from the database
    rows = {r["id"]: r for r in main.tasks()["recent"]}
    assert rows[j["id"]]["outputs"] == [] and rows[k["id"]]["outputs"][0]["name"] == "rotor"


def test_queue_pause_flag():
    assert jobs.PAUSED["v"] is False
    jobs.PAUSED["v"] = True
    try:
        assert jobs.PAUSED["v"]
    finally:
        jobs.PAUSED["v"] = False
