"""Unity packages: structure Unity expects (guid/asset, asset.meta, pathname), stable GUIDs, materials that point at the right
shader and textures, and packed mask maps with the right channels. (The import itself is checked in real Unity by unityverify.)"""
import io, json, re, tarfile

from PIL import Image

from app import unitypkg


def fake_model(tmp_path, name="test_chest"):
    d = tmp_path / name
    (d / "textures").mkdir(parents=True)
    Image.new("RGB", (8, 8), (200, 120, 40)).save(d / "textures" / "base_color.png")
    Image.new("RGB", (8, 8), (128, 128, 255)).save(d / "textures" / "normal.png")
    Image.new("RGB", (8, 8), (230, 51, 255)).save(d / "textures" / "occlusion_roughness_metallic.png")   # AO 0.9, rough 0.2, metal 1
    (d / "model_unity.fbx").write_bytes(b"Kaydara FBX Binary  \x00fake")
    (d / "report.json").write_text(json.dumps({"retopo": {"parts": [{"name": "lid"}, {"name": "base"}], "lods": [{}, {}, {}], "collision": {"pieces": 2}}}))
    return d


def entries(data: bytes) -> dict[str, dict]:
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in t.getmembers():
            if m.isfile():
                g, f = m.name.split("/")
                out.setdefault(g, {})[f] = t.extractfile(m).read()
    return {e["pathname"].decode(): {"guid": g, **e} for g, e in out.items()}


def test_urp_package_layout_and_material(tmp_path):
    d = fake_model(tmp_path)
    data, summary = unitypkg.build(d, "urp")
    e = entries(data)
    root = "Assets/GodsEye/test_chest"
    for p in (f"{root}/test_chest.fbx", f"{root}/Materials/test_chest_URP_Lit.mat", f"{root}/Textures/test_chest_BaseColor.png",
              f"{root}/Textures/test_chest_Normal.png", f"{root}/Textures/test_chest_MetallicSmoothness.png", f"{root}/Textures/test_chest_Occlusion.png",
              "Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs"):
        assert p in e and "asset" in e[p] and e[p]["guid"] in e[p]["asset.meta"].decode()
    assert "folderAsset: yes" in e[f"{root}/Textures"]["asset.meta"].decode()
    mat = e[f"{root}/Materials/test_chest_URP_Lit.mat"]["asset"].decode()
    assert unitypkg.URP_LIT in mat
    for tex, prop in (("BaseColor", "_BaseMap"), ("Normal", "_BumpMap"), ("MetallicSmoothness", "_MetallicGlossMap"), ("Occlusion", "_OcclusionMap")):
        g = e[f"{root}/Textures/test_chest_{tex}.png"]["guid"]
        assert re.search(rf"- {prop}:\n        m_Texture: {{fileID: 2800000, guid: {g}, type: 3}}", mat), prop
    fbx_meta = e[f"{root}/test_chest.fbx"]["asset.meta"].decode()
    assert "name: game_material" in fbx_meta and e[f"{root}/Materials/test_chest_URP_Lit.mat"]["guid"] in fbx_meta
    assert "textureType: 1" in e[f"{root}/Textures/test_chest_Normal.png"]["asset.meta"].decode()
    assert "sRGBTexture: 0" in e[f"{root}/Textures/test_chest_MetallicSmoothness.png"]["asset.meta"].decode()
    assert "sRGBTexture: 1" in e[f"{root}/Textures/test_chest_BaseColor.png"]["asset.meta"].decode()
    ms = Image.open(io.BytesIO(e[f"{root}/Textures/test_chest_MetallicSmoothness.png"]["asset"])).getpixel((0, 0))
    assert ms == (255, 255, 255, 204)                       # metallic 1, smoothness = 1 - roughness 0.2
    assert summary["parts"] == 2 and summary["collision_pieces"] == 2


def test_hdrp_mask_map_and_stable_guids(tmp_path):
    d = fake_model(tmp_path)
    data, _ = unitypkg.build(d, "hdrp")
    e = entries(data)
    root = "Assets/GodsEye/test_chest"
    mat = e[f"{root}/Materials/test_chest_HDRP_Lit.mat"]["asset"].decode()
    assert unitypkg.HDRP_LIT in mat and "_MASKMAP" in mat and "_MetallicRemapMax: 1" in mat
    mask = Image.open(io.BytesIO(e[f"{root}/Textures/test_chest_MaskMap.png"]["asset"])).getpixel((0, 0))
    assert mask == (255, 230, 255, 204)                     # R metallic, G occlusion, B detail mask, A smoothness
    again = entries(unitypkg.build(d, "hdrp")[0])
    assert {p: v["guid"] for p, v in e.items()} == {p: v["guid"] for p, v in again.items()}   # re-export replaces, never duplicates
    urp = entries(unitypkg.build(d, "urp")[0])
    for shared in (f"{root}/test_chest.fbx", f"{root}/Textures/test_chest_BaseColor.png", "Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs"):
        assert urp[shared]["guid"] == e[shared]["guid"]       # same path, same GUID in both pipelines' packages


def test_constants_when_there_is_no_packed_map(tmp_path):
    d = fake_model(tmp_path)
    (d / "textures" / "occlusion_roughness_metallic.png").unlink()
    (d / "report.json").write_text(json.dumps({"retopo": {"pbr": {"roughness": 0.5, "metallic": 0.0, "occlusion": 1.0}}}))
    data, summary = unitypkg.build(d, "hdrp")
    mask = Image.open(io.BytesIO(entries(data)["Assets/GodsEye/test_chest/Textures/test_chest_MaskMap.png"]["asset"])).getpixel((0, 0))
    assert mask[0] == 0 and mask[1] == 255 and abs(mask[3] - 128) <= 1 and summary["maps_from_texture"] is False


def test_missing_unity_fbx_is_reported(tmp_path):
    d = fake_model(tmp_path)
    (d / "model_unity.fbx").unlink()
    try:
        unitypkg.build(d, "urp")
        assert False, "expected FileNotFoundError"
    except FileNotFoundError as ex:
        assert "rebuild" in str(ex)
