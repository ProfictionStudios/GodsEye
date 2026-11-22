"""Check a God's Eye .unitypackage in a real Unity Editor, in a throwaway project (never in one of your own projects).

The editor and the render-pipeline package version are taken from your own Unity projects (Unity Hub's project list + each project's
Packages/manifest.json), so the check uses a combination you already work with. The throwaway projects live in
E:\\GodsEye\\cache\\unity-check\\<pipeline>-<editor>; the first run creates one (Unity resolves the pipeline package, which takes a few
minutes), later runs reuse it. Unity runs headless (-batchmode -nographics), imports the package, and an editor script writes what Unity
actually made of it: hierarchy and transforms, LOD Group, colliders, materials (shader, keywords, textures) and texture import settings.
"""
import json, os, re, subprocess, threading, time
from pathlib import Path
from . import config as C

HUB_EDITORS = [Path(r"C:\Program Files\Unity\Hub\Editor")]
PROJECTS_JSON = Path(os.path.expandvars(r"%APPDATA%\UnityHub\projects-v1.json"))
ROOT = C.CACHE_DIR / "unity-check"
PKG = {"urp": "com.unity.render-pipelines.universal", "hdrp": "com.unity.render-pipelines.high-definition"}

CHECK_SCRIPT = r'''using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;

public static class GodsEyeCheck
{
    static string Arg(string k) { var a = Environment.GetCommandLineArgs(); int i = Array.IndexOf(a, k); return i >= 0 && i + 1 < a.Length ? a[i + 1] : null; }
    static string F(float v) => v.ToString("0.#####", CultureInfo.InvariantCulture);
    static string V(Vector3 v) => "[" + F(v.x) + "," + F(v.y) + "," + F(v.z) + "]";
    static string S(string s) => "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";
    static string Arr(IEnumerable<string> xs) => "[" + string.Join(",", xs) + "]";

    public static void Run()
    {
        string model = Arg("-geModel"), outPath = Arg("-geOut");
        var o = new List<string>();
        try
        {
            AssetDatabase.Refresh();
            string dir = "Assets/GodsEye/" + model, fbx = dir + "/" + model + ".fbx";
            var go = AssetDatabase.LoadAssetAtPath<GameObject>(fbx);
            o.Add("\"fbx_found\":" + (go != null ? "true" : "false"));
            o.Add("\"script_found\":" + (File.Exists("Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs") ? "true" : "false"));
            o.Add("\"pipeline_asset\":" + S(UnityEngine.Rendering.GraphicsSettings.defaultRenderPipeline ? UnityEngine.Rendering.GraphicsSettings.defaultRenderPipeline.GetType().Name : "none"));
            if (go != null)
            {
                var nodes = go.GetComponentsInChildren<Transform>(true).Select(t => "{\"path\":" + S(AnimationUtility.CalculateTransformPath(t, go.transform)) +
                    ",\"pos\":" + V(t.localPosition) + ",\"rot\":" + V(t.localEulerAngles) + ",\"scale\":" + V(t.localScale) +
                    ",\"components\":" + Arr(t.GetComponents<Component>().Where(c => c != null && !(c is Transform)).Select(c => S(c.GetType().Name))) + "}");
                o.Add("\"hierarchy\":" + Arr(nodes));
                var lg = go.GetComponent<LODGroup>();
                o.Add("\"lod_group\":" + (lg == null ? "null" : Arr(lg.GetLODs().Select(l => "{\"height\":" + F(l.screenRelativeTransitionHeight) + ",\"renderers\":" +
                    Arr(l.renderers.Where(r => r != null).Select(r => S(r.name))) + "}"))));
                o.Add("\"colliders\":" + Arr(go.GetComponentsInChildren<MeshCollider>(true).Select(c => "{\"name\":" + S(c.name) + ",\"convex\":" +
                    (c.convex ? "true" : "false") + ",\"triangles\":" + (c.sharedMesh ? c.sharedMesh.triangles.Length / 3 : 0) + "}")));
                o.Add("\"renderers\":" + Arr(go.GetComponentsInChildren<Renderer>(true).Select(r => "{\"name\":" + S(r.name) + ",\"materials\":" +
                    Arr(r.sharedMaterials.Select(m => S(m ? m.name : "null"))) + ",\"vertices\":" + (r.GetComponent<MeshFilter>()?.sharedMesh?.vertexCount ?? 0) +
                    ",\"has_tangents\":" + ((r.GetComponent<MeshFilter>()?.sharedMesh?.tangents?.Length ?? 0) > 0 ? "true" : "false") + "}")));
                // where the model's front and top are, in Unity world space (root at identity)
                var lod0 = go.GetComponentsInChildren<Transform>(true).FirstOrDefault(t => t.name.EndsWith("_LOD0")) ?? go.transform;
                Vector3 front = Vector3.negativeInfinity, top = Vector3.negativeInfinity, mn = Vector3.positiveInfinity, mx = Vector3.negativeInfinity;
                foreach (var mf in lod0.GetComponentsInChildren<MeshFilter>(true))
                    foreach (var v in mf.sharedMesh.vertices)
                    {
                        var w = mf.transform.localToWorldMatrix.MultiplyPoint3x4(v);
                        if (w.z > front.z) front = w;
                        if (w.y > top.y) top = w;
                        mn = Vector3.Min(mn, w); mx = Vector3.Max(mx, w);
                    }
                o.Add("\"lod0_front_vertex\":" + V(front) + ",\"lod0_top_vertex\":" + V(top) + ",\"lod0_min\":" + V(mn) + ",\"lod0_max\":" + V(mx));
            }
            var mats = AssetDatabase.FindAssets("t:Material", new[] { dir }).Select(AssetDatabase.GUIDToAssetPath).Select(p => AssetDatabase.LoadAssetAtPath<Material>(p)).Where(m => m);
            o.Add("\"materials\":" + Arr(mats.Select(m => "{\"name\":" + S(m.name) + ",\"shader\":" + S(m.shader ? m.shader.name : "none") +
                ",\"shader_supported\":" + (m.shader && m.shader.isSupported ? "true" : "false") + ",\"keywords\":" + Arr(m.shaderKeywords.OrderBy(k => k).Select(S)) +
                ",\"textures\":" + Arr(m.GetTexturePropertyNames().Where(p => m.GetTexture(p) != null).Select(p => S(p + "=" + m.GetTexture(p).name))) + "}")));
            var texs = AssetDatabase.FindAssets("t:Texture2D", new[] { dir }).Select(AssetDatabase.GUIDToAssetPath);
            o.Add("\"textures\":" + Arr(texs.Select(p => { var ti = AssetImporter.GetAtPath(p) as TextureImporter; var t = AssetDatabase.LoadAssetAtPath<Texture2D>(p);
                return "{\"path\":" + S(p) + ",\"type\":" + S(ti ? ti.textureType.ToString() : "?") + ",\"srgb\":" + (ti != null && ti.sRGBTexture ? "true" : "false") +
                       ",\"size\":" + (t ? t.width : 0) + "}"; })));
            var mi = AssetImporter.GetAtPath(fbx) as ModelImporter;
            if (mi != null)
                o.Add("\"model_importer\":{\"global_scale\":" + F(mi.globalScale) + ",\"file_scale\":" + F(mi.fileScale) + ",\"bake_axis_conversion\":" +
                      (mi.bakeAxisConversion ? "true" : "false") + ",\"remaps\":" + Arr(mi.GetExternalObjectMap().Select(kv => S(kv.Key.name + "->" + (kv.Value ? kv.Value.name : "null")))) + "}");
            o.Add("\"ok\":true");
        }
        catch (Exception e) { o.Add("\"ok\":false,\"exception\":" + S(e.ToString())); }
        File.WriteAllText(outPath, "{" + string.Join(",", o) + "}", new UTF8Encoding(false));
        EditorApplication.Exit(0);
    }
}
'''


def editors() -> dict[str, Path]:
    out = {}
    for root in HUB_EDITORS:
        if root.is_dir():
            for d in root.iterdir():
                exe = d / "Editor" / "Unity.exe"
                if exe.is_file():
                    out[d.name] = exe
    return out


def combos() -> dict[str, dict]:
    """Per pipeline, the newest (editor, package version) pair used by one of your projects whose editor is installed."""
    eds = editors()
    found: dict[str, dict] = {}
    try:
        projects = json.loads(PROJECTS_JSON.read_text(encoding="utf-8")).get("data", {})
    except (OSError, ValueError):
        projects = {}
    for p in projects.values():
        ver = p.get("version")
        if ver not in eds:
            continue
        try:
            deps = json.loads((Path(p["path"]) / "Packages" / "manifest.json").read_text(encoding="utf-8")).get("dependencies", {})
        except (OSError, ValueError, KeyError):
            continue
        for pl, pkg in PKG.items():
            v = deps.get(pkg)
            if v and re.fullmatch(r"\d+\.\d+\.\d+", v):
                key = tuple(int(x) for x in re.findall(r"\d+", ver)[:3])
                if pl not in found or key > found[pl]["_key"]:
                    found[pl] = {"editor": ver, "exe": str(eds[ver]), "package": pkg, "version": v, "from_project": p.get("title"), "_key": key}
    for v in found.values():
        v.pop("_key", None)
    return found


def project(pipeline: str, combo: dict) -> Path:
    d = ROOT / f"{pipeline}-{combo['editor']}"
    (d / "Assets" / "Editor").mkdir(parents=True, exist_ok=True)
    (d / "Packages").mkdir(parents=True, exist_ok=True)
    (d / "Assets" / "Editor" / "GodsEyeCheck.cs").write_text(CHECK_SCRIPT, encoding="utf-8")
    man = d / "Packages" / "manifest.json"
    if not man.is_file():
        man.write_text(json.dumps({"dependencies": {combo["package"]: combo["version"], "com.unity.modules.physics": "1.0.0",
                                                    "com.unity.modules.imageconversion": "1.0.0", "com.unity.modules.imgui": "1.0.0",
                                                    "com.unity.modules.jsonserialize": "1.0.0", "com.unity.modules.uielements": "1.0.0"}}, indent=2),
                       encoding="utf-8")
    return d


_locks = {"urp": threading.Lock(), "hdrp": threading.Lock()}   # one Unity at a time per throwaway project (Unity locks an open project)


def check(pkg_path: str, model: str, pipeline: str, timeout: int = 2400) -> dict:
    """Import pkg_path into the throwaway project for `pipeline` and return what Unity made of it (+ errors from Unity's log).
    Checks of the same pipeline wait for each other."""
    with _locks.setdefault(pipeline, threading.Lock()):
        return _check(pkg_path, model, pipeline, timeout)


def _check(pkg_path: str, model: str, pipeline: str, timeout: int = 2400) -> dict:
    cs = combos()
    if pipeline not in cs:
        return {"skipped": f"no installed Unity editor with {PKG[pipeline]} found in your Unity projects"}
    combo = cs[pipeline]
    d = project(pipeline, combo)
    # a previous import of the same model would be updated in place; start clean so the check sees only this package
    old = d / "Assets" / "GodsEye" / model
    if old.is_dir():
        import shutil
        shutil.rmtree(old, ignore_errors=True)
        for m in (d / "Assets" / "GodsEye").glob(model + ".meta"):
            m.unlink()
    out = d / "godseye_check.json"
    log = d / "godseye_check.log"
    out.unlink(missing_ok=True)
    t0 = time.time()
    # two runs: -importPackage is only processed after -executeMethod has run (and our method quits Unity), so import first, then inspect
    ilog = d / "godseye_import.log"
    runs = [[combo["exe"], "-batchmode", "-nographics", "-quit", "-projectPath", str(d), "-importPackage", str(pkg_path), "-logFile", str(ilog)],
            [combo["exe"], "-batchmode", "-nographics", "-projectPath", str(d), "-executeMethod", "GodsEyeCheck.Run", "-geModel", model, "-geOut", str(out),
             "-logFile", str(log)]]
    code = None
    for cmd in runs:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=0x08000000)
            code = p.returncode
        except subprocess.TimeoutExpired:
            return {"error": f"Unity did not finish within {timeout} s", "log": str(log)}
    res = {"editor": combo["editor"], "package": f"{combo['package']}@{combo['version']}", "from_project": combo["from_project"],
           "seconds": round(time.time() - t0, 1), "exit_code": code, "project": str(d), "log": str(log)}
    try:
        res["unity"] = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        res["unity"] = None
    try:
        lines = (ilog.read_text(encoding="utf-8", errors="replace").splitlines() if ilog.is_file() else []) + log.read_text(encoding="utf-8", errors="replace").splitlines()
        bad = [l.strip() for l in lines if re.search(r"(\berror\b|exception|failed to)", l, re.I) and not re.search(r"\bwarning\b", l, re.I)
               and re.search(r"GodsEye|" + re.escape(model), l)]
        res["log_warnings"] = [l.strip() for l in lines if re.search(r"\bwarning\b", l, re.I) and re.search(r"GodsEye|" + re.escape(model), l)][:10]
        # importer messages Unity writes without the word "warning" (e.g. "File 'x' has inconsistent LOD naming")
        res["log_warnings"] += [l.strip() for l in lines if re.search(re.escape(model), l) and re.search(r"inconsistent|invalid|missing|could not|cannot|not found|unsupported|degenerate", l, re.I)
                                and l.strip() not in res["log_warnings"] and l.strip() not in bad][:10]
        res["log_errors"] = bad[:30]
        res["compile_errors"] = [l.strip() for l in lines if "error CS" in l][:20]
    except OSError:
        res["log_errors"] = ["no Unity log"]
    return res


def verdict(res: dict, summary: dict | None = None) -> dict:
    """ok / failed with plain reasons, from what Unity reported (and the package summary)."""
    reasons, notes = [], []
    u = res.get("unity")
    if res.get("skipped"):
        return {"verdict": "skipped", "reasons": [res["skipped"]]}
    if res.get("error") or not u or not u.get("ok"):
        return {"verdict": "failed", "reasons": [res.get("error") or (u or {}).get("exception") or "Unity wrote no result"]}
    if res.get("compile_errors"):
        reasons.append("script compile errors: " + "; ".join(res["compile_errors"][:3]))
    if res.get("log_errors"):
        reasons.append("errors in Unity's log: " + "; ".join(res["log_errors"][:3]))
    if not u.get("fbx_found"):
        reasons.append("the FBX was not imported")
    if not u.get("script_found"):
        reasons.append("the import script is missing")
    mats = u.get("materials") or []
    want = "HDRP/Lit" if (summary or {}).get("pipeline") == "HDRP" else "Universal Render Pipeline/Lit"
    if not mats:
        reasons.append("no material was imported")
    for m in mats:
        if m.get("shader") != want:
            reasons.append(f"material {m['name']} uses shader {m.get('shader')} (expected {want})")
        tex = " ".join(m.get("textures") or [])
        for prop in (("_BaseColorMap", "_MaskMap", "_NormalMap") if want == "HDRP/Lit" else ("_BaseMap", "_MetallicGlossMap", "_OcclusionMap", "_BumpMap")):
            if prop + "=" not in tex:
                reasons.append(f"material {m['name']} has no texture in {prop}")
    rend = u.get("renderers") or []
    matnames = {m["name"] for m in mats}
    wrong = [r["name"] for r in rend if any(x not in matnames for x in r.get("materials", []))]
    if wrong:
        reasons.append(f"{len(wrong)} renderer(s) do not use the package's material (e.g. {wrong[0]})")
    for t in u.get("textures") or []:
        p = t["path"]
        if p.endswith("_Normal.png") and t.get("type") != "NormalMap":
            reasons.append("the normal map is not imported as a normal map")
        if p.endswith(("_MaskMap.png", "_MetallicSmoothness.png", "_Occlusion.png", "_Normal.png")) and t.get("srgb"):
            reasons.append(f"{p.rsplit('/', 1)[-1]} is imported as sRGB colour (should be linear data)")
        if p.endswith("_BaseColor.png") and not t.get("srgb"):
            reasons.append("the base colour map is not imported as sRGB")
    lods = u.get("lod_group")
    n_parts = (summary or {}).get("parts") or 0
    if not lods:
        reasons.append("no LOD Group on the model")
    else:
        if len(lods) < 3:
            reasons.append(f"LOD Group has {len(lods)} levels (expected 3)")
        if n_parts and len(lods[0]["renderers"]) != n_parts:
            reasons.append(f"LOD0 has {len(lods[0]['renderers'])} renderers (expected the {n_parts} parts)")
        notes.append("LOD levels: " + ", ".join(f"{len(l['renderers'])} renderer(s) until {float(l['height']):.0%} of screen height" for l in lods))
    cols = u.get("colliders") or []
    want_cols = (summary or {}).get("collision_pieces") or 0
    if want_cols and len(cols) != want_cols:
        reasons.append(f"{len(cols)} Mesh Collider(s), expected {want_cols}")
    if any(not c.get("convex") for c in cols):
        reasons.append("a Mesh Collider is not convex")
    if any(c.get("triangles", 0) > 255 for c in cols):
        reasons.append("a convex collider has more than 255 triangles")
    for h in u.get("hierarchy") or []:
        if h["path"] and any(abs(((a + 180) % 360) - 180) > 0.01 for a in h["rot"]) and not h["path"].split("/")[-1].startswith("UCX_"):
            reasons.append(f"{h['path']} imported with a rotation {h['rot']} (axis conversion not applied)")
            break
        if h["path"] and any(abs(s - 1) > 1e-3 for s in h["scale"]):
            reasons.append(f"{h['path']} imported with scale {h['scale']}")
            break
    exp = (summary or {}).get("bbox_blender")
    if exp and u.get("lod0_min"):
        (bx0, by0, bz0), (bx1, by1, bz1) = exp
        want_min, want_max = [-bx1, bz0, -by1], [-bx0, bz1, -by0]   # Blender (x, y, z) -> Unity (-x, z, -y): front (-Y) faces Unity +Z
        size = max(bx1 - bx0, by1 - by0, bz1 - bz0, 1e-6)
        err = max(abs(a - b) for a, b in zip(u["lod0_min"] + u["lod0_max"], want_min + want_max))
        if err > 0.01 * size:
            reasons.append(f"model bounds in Unity {u['lod0_min']}..{u['lod0_max']} differ from the expected {want_min}..{want_max} (orientation or scale)")
        else:
            notes.append(f"bounds match Blender (front faces +Z, Y up, metres; max error {err:.5f} m)")
        fv = (summary or {}).get("front_vertex_blender")
        if fv and u.get("lod0_front_vertex"):
            ex = [-fv[0], fv[2], -fv[1]]
            ferr = max(abs(a - b) for a, b in zip(u["lod0_front_vertex"], ex))
            notes.append(f"front-most vertex {'matches' if ferr < 0.02 * size else 'differs from'} Blender's (not mirrored)" if ferr < 0.02 * size
                         else f"front-most vertex is {u['lod0_front_vertex']}, Blender's maps to {ex} (several vertices may tie for front-most)")
    return {"verdict": "failed" if reasons else "ok", "reasons": reasons, "notes": notes, "warnings": (res.get("log_warnings") or [])[:6]}
