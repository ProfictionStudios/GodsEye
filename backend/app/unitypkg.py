"""Unity packages (.unitypackage) of a game-ready model for URP or HDRP.

Contents (under Assets/GodsEye/<model>/):
  <model>.fbx            the Unity FBX from the 3D Engine: <model>_LOD0 (the parts) + <model>_LOD1 + <model>_LOD2 + UCX_ convex pieces,
                         metres, Y up; its import settings remap the FBX material to the package's material
  Materials/<model>_Lit  a Lit material of the chosen pipeline with the baked maps
  Textures/              base colour (sRGB), normal map, and the pipeline's packed mask map
                         URP:  MetallicSmoothness (R = metallic, A = smoothness) + Occlusion
                         HDRP: MaskMap (R = metallic, G = occlusion, B = detail mask, A = smoothness)
  Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs
                         on import: LOD Group from the _LOD0/_LOD1/_LOD2 objects, convex Mesh Colliders from the UCX_ pieces
                         (their renderers removed), and the pipeline's own keyword validation of the material.

The shader GUIDs are the ones Unity ships (read from the URP 17 / HDRP 17 package caches on this PC). Asset GUIDs are derived from the
model name, so importing a newer version of the same model replaces its assets instead of duplicating them.
"""
import hashlib, io, json, tarfile, time
from pathlib import Path
from PIL import Image, ImageOps

URP_LIT = "933532a4fcc9baf4fa0491de14d08ed7"      # com.unity.render-pipelines.universal/Shaders/Lit.shader.meta
HDRP_LIT = "6e4ae4064600d784cac1e41a9e6f2e59"     # com.unity.render-pipelines.high-definition/Runtime/Material/Lit/Lit.shader.meta
URP_VERSION_SCRIPT = "d0353a89b1f911e48b9e16bdc9f2e058"    # UnityEditor.Rendering.Universal.AssetVersion (material sub-asset)
HDRP_VERSION_SCRIPT = "da692e001514ec24dbc4cca1949ff7e8"   # HDRP material AssetVersion
PIPELINES = ("urp", "hdrp")


def guid(*parts: str) -> str:
    return hashlib.md5(("godseye/" + "/".join(parts)).encode()).hexdigest()


def _png(im: Image.Image) -> bytes:
    b = io.BytesIO()
    im.save(b, "PNG", optimize=False, compress_level=6)
    return b.getvalue()


def _channels(d: Path, rep: dict, size: int):
    """(occlusion, roughness, metallic) as L images: from the glTF ORM map, else constants from the report."""
    orm = d / "textures" / "occlusion_roughness_metallic.png"
    if orm.is_file():
        with Image.open(orm) as im:
            ao, rough, metal = im.convert("RGB").split()
        return ao, rough, metal, True
    pbr = (rep.get("retopo") or {}).get("pbr") or {}
    num = lambda v, dflt: float(v) if isinstance(v, (int, float)) else dflt
    c = lambda v: Image.new("L", (size, size), int(round(max(0.0, min(1.0, v)) * 255)))
    return c(num(pbr.get("occlusion"), 1.0)), c(num(pbr.get("roughness"), 0.6)), c(num(pbr.get("metallic"), 0.0)), False


def texture_meta(g: str, srgb: bool, normal: bool = False) -> str:
    return f"""fileFormatVersion: 2
guid: {g}
TextureImporter:
  serializedVersion: 12
  mipmaps:
    mipMapMode: 0
    enableMipMap: 1
    sRGBTexture: {1 if srgb else 0}
    linearTexture: 0
  bumpmap:
    convertToNormalMap: 0
    flipGreenChannel: 0
  isReadable: 0
  streamingMipmaps: 0
  maxTextureSize: 8192
  textureSettings:
    serializedVersion: 2
    filterMode: 1
    aniso: 4
    mipBias: 0
    wrapU: 0
    wrapV: 0
    wrapW: 0
  alphaUsage: 1
  alphaIsTransparency: 0
  textureType: {1 if normal else 0}
  textureShape: 1
  maxTextureSizeSet: 0
  userData:
  assetBundleName:
  assetBundleVariant:
"""


def model_meta(g: str, mat_guid: str) -> str:
    return f"""fileFormatVersion: 2
guid: {g}
ModelImporter:
  serializedVersion: 22200
  internalIDToNameTable: []
  externalObjects:
  - first:
      type: UnityEngine:Material
      assembly: UnityEngine.CoreModule
      name: game_material
    second: {{fileID: 2100000, guid: {mat_guid}, type: 2}}
  materials:
    materialImportMode: 2
    materialName: 0
    materialSearch: 1
    materialLocation: 1
  animations:
    legacyGenerateAnimations: 4
    clipAnimations: []
    isReadable: 0
  meshes:
    lODScreenPercentages: []
    globalScale: 1
    meshCompression: 0
    addColliders: 0
    useSRGBMaterialColor: 1
    sortHierarchyByName: 1
    importVisibility: 0
    importBlendShapes: 0
    importCameras: 0
    importLights: 0
    swapUVChannels: 0
    generateSecondaryUV: 0
    useFileUnits: 1
    keepQuads: 0
    weldVertices: 1
    bakeAxisConversion: 0
    preserveHierarchy: 1
    importUVs: -1
    importVertexColors: 0
    useFileScale: 1
  tangentSpace:
    normalSmoothAngle: 60
    normalImportMode: 0
    tangentImportMode: 3
    normalCalculationMode: 4
  importAnimation: 0
  animationType: 0
  humanoidOversampling: 1
  avatarSetup: 0
  additionalBone: 0
  userData:
  assetBundleName:
  assetBundleVariant:
"""


def plain_meta(g: str, importer: str = "DefaultImporter") -> str:
    return f"fileFormatVersion: 2\nguid: {g}\n{importer}:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n"


def material_meta(g: str) -> str:
    return (f"fileFormatVersion: 2\nguid: {g}\nNativeFormatImporter:\n  externalObjects: {{}}\n  mainObjectFileID: 2100000\n"
            "  userData: \n  assetBundleName: \n  assetBundleVariant: \n")


def folder_meta(g: str) -> str:
    return f"fileFormatVersion: 2\nguid: {g}\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {{}}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n"


def script_meta(g: str) -> str:
    return (f"fileFormatVersion: 2\nguid: {g}\nMonoImporter:\n  externalObjects: {{}}\n  serializedVersion: 2\n  defaultReferences: []\n"
            "  executionOrder: 0\n  icon: {instanceID: 0}\n  userData: \n  assetBundleName: \n  assetBundleVariant: \n")


def _tex(name: str, g: str | None) -> str:
    t = f"{{fileID: 2800000, guid: {g}, type: 3}}" if g else "{fileID: 0}"
    return f"    - {name}:\n        m_Texture: {t}\n        m_Scale: {{x: 1, y: 1}}\n        m_Offset: {{x: 0, y: 0}}\n"


def urp_material(name: str, base: str, normal: str | None, ms: str, occ: str) -> str:
    kw = ["_METALLICSPECGLOSSMAP", "_OCCLUSIONMAP"] + (["_NORMALMAP"] if normal else [])
    floats = {"_AlphaClip": 0, "_AlphaToMask": 0, "_Blend": 0, "_BlendModePreserveSpecular": 1, "_BumpScale": 1, "_ClearCoatMask": 0,
              "_ClearCoatSmoothness": 0, "_Cull": 2, "_Cutoff": 0.5, "_DetailAlbedoMapScale": 1, "_DetailNormalMapScale": 1, "_DstBlend": 0,
              "_DstBlendAlpha": 0, "_EnvironmentReflections": 1, "_GlossMapScale": 1, "_Glossiness": 0, "_GlossyReflections": 1, "_Metallic": 1,
              "_OcclusionStrength": 1, "_Parallax": 0.005, "_QueueOffset": 0, "_ReceiveShadows": 1, "_Smoothness": 1, "_SmoothnessTextureChannel": 0,
              "_SpecularHighlights": 1, "_SrcBlend": 1, "_SrcBlendAlpha": 1, "_Surface": 0, "_WorkflowMode": 1, "_ZWrite": 1}
    return ("%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!114 &-3184029364401138152\nMonoBehaviour:\n  m_ObjectHideFlags: 11\n"
            "  m_CorrespondingSourceObject: {fileID: 0}\n  m_PrefabInstance: {fileID: 0}\n  m_PrefabAsset: {fileID: 0}\n  m_GameObject: {fileID: 0}\n"
            f"  m_Enabled: 1\n  m_EditorHideFlags: 0\n  m_Script: {{fileID: 11500000, guid: {URP_VERSION_SCRIPT}, type: 3}}\n  m_Name: \n"
            "  m_EditorClassIdentifier: \n  version: 10\n--- !u!21 &2100000\nMaterial:\n  serializedVersion: 8\n  m_ObjectHideFlags: 0\n"
            "  m_CorrespondingSourceObject: {fileID: 0}\n  m_PrefabInstance: {fileID: 0}\n  m_PrefabAsset: {fileID: 0}\n"
            f"  m_Name: {name}\n  m_Shader: {{fileID: 4800000, guid: {URP_LIT}, type: 3}}\n  m_Parent: {{fileID: 0}}\n  m_ModifiedSerializedProperties: 0\n"
            "  m_ValidKeywords:\n" + "".join(f"  - {k}\n" for k in kw) + "  m_InvalidKeywords: []\n  m_LightmapFlags: 4\n"
            "  m_EnableInstancingVariants: 0\n  m_DoubleSidedGI: 0\n  m_CustomRenderQueue: -1\n  stringTagMap:\n    RenderType: Opaque\n"
            "  disabledShaderPasses:\n  - MOTIONVECTORS\n  m_LockedProperties: \n  m_SavedProperties:\n    serializedVersion: 3\n    m_TexEnvs:\n"
            + _tex("_BaseMap", base) + _tex("_BumpMap", normal) + _tex("_MainTex", base) + _tex("_MetallicGlossMap", ms) + _tex("_OcclusionMap", occ)
            + "    m_Ints: []\n    m_Floats:\n" + "".join(f"    - {k}: {v}\n" for k, v in floats.items())
            + "    m_Colors:\n    - _BaseColor: {r: 1, g: 1, b: 1, a: 1}\n    - _Color: {r: 1, g: 1, b: 1, a: 1}\n"
            "    - _EmissionColor: {r: 0, g: 0, b: 0, a: 1}\n    - _SpecColor: {r: 0.2, g: 0.2, b: 0.2, a: 1}\n"
            "  m_BuildTextureStacks: []\n  m_AllowLocking: 1\n")


def hdrp_material(name: str, base: str, normal: str | None, mask: str) -> str:
    kw = ["_DISABLE_SSR_TRANSPARENT", "_MASKMAP"] + (["_NORMALMAP", "_NORMALMAP_TANGENT_SPACE"] if normal else [])
    floats = {"_AORemapMax": 1, "_AORemapMin": 0, "_AlphaCutoff": 0.5, "_AlphaCutoffEnable": 0, "_AlphaDstBlend": 0, "_AlphaSrcBlend": 1,
              "_BlendMode": 0, "_CullMode": 2, "_CullModeForward": 2, "_DepthOffsetEnable": 0, "_DoubleSidedEnable": 0, "_DoubleSidedGIMode": 0,
              "_DoubleSidedNormalMode": 1, "_DstBlend": 0, "_EnableBlendModePreserveSpecularLighting": 1, "_EnableFogOnTransparent": 1,
              "_EnableGeometricSpecularAA": 0, "_MaterialID": 1, "_Metallic": 0, "_MetallicRemapMax": 1, "_MetallicRemapMin": 0,
              "_NormalMapSpace": 0, "_NormalScale": 1, "_OpaqueCullMode": 2, "_RayTracing": 0, "_ReceivesSSR": 1, "_ReceivesSSRTransparent": 0,
              "_Smoothness": 0.5, "_SmoothnessRemapMax": 1, "_SmoothnessRemapMin": 0, "_SpecularOcclusionMode": 1, "_SrcBlend": 1,
              "_StencilRef": 0, "_StencilRefDepth": 8, "_StencilRefGBuffer": 10, "_StencilRefMV": 40, "_StencilWriteMask": 6,
              "_StencilWriteMaskDepth": 9, "_StencilWriteMaskGBuffer": 15, "_StencilWriteMaskMV": 41, "_SupportDecals": 1, "_SurfaceType": 0,
              "_TransparentBackfaceEnable": 0, "_TransparentCullMode": 2, "_TransparentDepthPostpassEnable": 0, "_TransparentDepthPrepassEnable": 0,
              "_TransparentSortPriority": 0, "_TransparentWritingMotionVec": 0, "_TransparentZWrite": 0, "_UVBase": 0, "_UseShadowThreshold": 0,
              "_ZTestDepthEqualForOpaque": 3, "_ZTestGBuffer": 4, "_ZTestTransparent": 4, "_ZWrite": 1}
    return ("%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!114 &-6094781362281139476\nMonoBehaviour:\n  m_ObjectHideFlags: 11\n"
            "  m_CorrespondingSourceObject: {fileID: 0}\n  m_PrefabInstance: {fileID: 0}\n  m_PrefabAsset: {fileID: 0}\n  m_GameObject: {fileID: 0}\n"
            f"  m_Enabled: 1\n  m_EditorHideFlags: 0\n  m_Script: {{fileID: 11500000, guid: {HDRP_VERSION_SCRIPT}, type: 3}}\n  m_Name: \n"
            "  m_EditorClassIdentifier: \n  version: 13\n  hdPluginSubTargetMaterialVersions:\n    m_Keys: []\n    m_Values: \n"
            "--- !u!21 &2100000\nMaterial:\n  serializedVersion: 8\n  m_ObjectHideFlags: 0\n  m_CorrespondingSourceObject: {fileID: 0}\n"
            f"  m_PrefabInstance: {{fileID: 0}}\n  m_PrefabAsset: {{fileID: 0}}\n  m_Name: {name}\n  m_Shader: {{fileID: 4800000, guid: {HDRP_LIT}, type: 3}}\n"
            "  m_Parent: {fileID: 0}\n  m_ModifiedSerializedProperties: 0\n  m_ValidKeywords:\n" + "".join(f"  - {k}\n" for k in kw)
            + "  m_InvalidKeywords: []\n  m_LightmapFlags: 4\n  m_EnableInstancingVariants: 0\n  m_DoubleSidedGI: 0\n  m_CustomRenderQueue: 2225\n"
            "  stringTagMap: {}\n  disabledShaderPasses:\n  - TransparentDepthPrepass\n  - TransparentDepthPostpass\n  - TransparentBackface\n"
            "  - RayTracingPrepass\n  - MOTIONVECTORS\n  m_LockedProperties: \n  m_SavedProperties:\n    serializedVersion: 3\n    m_TexEnvs:\n"
            + _tex("_BaseColorMap", base) + _tex("_MaskMap", mask) + _tex("_NormalMap", normal)
            + "    m_Ints: []\n    m_Floats:\n" + "".join(f"    - {k}: {v}\n" for k, v in floats.items())
            + "    m_Colors:\n    - _BaseColor: {r: 1, g: 1, b: 1, a: 1}\n    - _Color: {r: 1, g: 1, b: 1, a: 1}\n"
            "    - _DoubleSidedConstants: {r: 1, g: 1, b: -1, a: 0}\n    - _EmissiveColor: {r: 0, g: 0, b: 0, a: 1}\n"
            "    - _UVMappingMask: {r: 1, g: 0, b: 0, a: 0}\n  m_BuildTextureStacks: []\n  m_AllowLocking: 1\n")


POSTPROCESSOR = r'''// Added by God's Eye. Sets up God's Eye models imported under Assets/GodsEye/ (editor only, does nothing to other assets):
//  - LOD Group on the model root from its <name>_LOD0 / _LOD1 / _LOD2 children
//  - convex Mesh Colliders from the UCX_ pieces (their renderers are removed, so they are invisible)
//  - lets the render pipeline validate God's Eye materials (shader keywords) after they are imported
using System;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;

namespace GodsEye.EditorTools
{
    public class GodsEyeModelPostprocessor : AssetPostprocessor
    {
        static bool Ours(string path) => path.Replace('\\', '/').Contains("/GodsEye/");

        void OnPostprocessModel(GameObject root)
        {
            if (!Ours(assetPath)) return;
            foreach (var mf in root.GetComponentsInChildren<MeshFilter>(true).Where(m => m.name.StartsWith("UCX_")).ToArray())
            {
                var mc = mf.gameObject.AddComponent<MeshCollider>();
                mc.sharedMesh = mf.sharedMesh;
                mc.convex = true;
                var mr = mf.GetComponent<MeshRenderer>();
                if (mr != null) UnityEngine.Object.DestroyImmediate(mr);
                UnityEngine.Object.DestroyImmediate(mf);
            }
            var all = root.GetComponentsInChildren<Transform>(true);
            var levels = Enumerable.Range(0, 8).Select(i => all.FirstOrDefault(t => t.name.EndsWith("_LOD" + i))).TakeWhile(t => t != null).ToArray();
            if (levels.Length < 2) return;
            float[] heights = { 0.45f, 0.18f, 0.04f, 0.02f, 0.01f, 0.005f, 0.002f, 0.001f };
            var group = root.GetComponent<LODGroup>();
            if (group == null) group = root.AddComponent<LODGroup>();
            var lods = new LOD[levels.Length];
            for (int i = 0; i < levels.Length; i++)
                lods[i] = new LOD(heights[i], levels[i].GetComponentsInChildren<Renderer>(true));
            group.SetLODs(lods);
            group.RecalculateBounds();
        }

        static void OnPostprocessAllAssets(string[] imported, string[] deleted, string[] moved, string[] movedFrom)
        {
            foreach (var path in imported)
            {
                if (!Ours(path) || !path.EndsWith(".mat", StringComparison.OrdinalIgnoreCase)) continue;
                var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (mat == null || mat.shader == null) continue;
                var before = string.Join(",", mat.shaderKeywords.OrderBy(k => k));
                Validate(mat);
                if (string.Join(",", mat.shaderKeywords.OrderBy(k => k)) != before)
                {
                    EditorUtility.SetDirty(mat);
                    AssetDatabase.SaveAssetIfDirty(mat);
                }
            }
        }

        static void Validate(Material mat)
        {
            // HDRP: HDShaderUtils.ResetMaterialKeywords(Material); URP: LitGUI.SetMaterialKeywords(Material). Called by reflection so this
            // script compiles in projects that have only one of the two pipelines.
            foreach (var (type, method) in new[] {
                ("UnityEditor.Rendering.HighDefinition.HDShaderUtils, Unity.RenderPipelines.HighDefinition.Editor", "ResetMaterialKeywords"),
                ("UnityEditor.Rendering.Universal.ShaderGUI.LitGUI, Unity.RenderPipelines.Universal.Editor", "SetMaterialKeywords") })
            {
                var t = Type.GetType(type, false);
                var m = t?.GetMethods(BindingFlags.Public | BindingFlags.Static).FirstOrDefault(x => x.Name == method && x.GetParameters().Length >= 1
                        && x.GetParameters()[0].ParameterType == typeof(Material));
                if (m == null) continue;
                try
                {
                    var args = new object[m.GetParameters().Length];
                    args[0] = mat;
                    m.Invoke(null, args);
                    return;
                }
                catch (Exception e) { Debug.LogWarning($"God's Eye: could not validate {mat.name}: {e.InnerException?.Message ?? e.Message}"); }
            }
        }
    }
}
'''


def build(d: Path, pipeline: str) -> tuple[bytes, dict]:
    """The .unitypackage bytes for model folder d and pipeline 'urp' | 'hdrp', plus a summary of what is inside."""
    if pipeline not in PIPELINES:
        raise ValueError("pipeline must be urp or hdrp")
    fbx = d / "model_unity.fbx"
    if not fbx.is_file():
        raise FileNotFoundError("this model has no Unity FBX yet; rebuild it once (Modify > Rebuild)")
    rep = json.loads((d / "report.json").read_text(encoding="utf-8"))
    name = d.name
    P = pipeline.upper()
    root = f"Assets/GodsEye/{name}"
    entries: list[tuple[str, str, bytes | None, str]] = []   # (guid, pathname, asset bytes or None for a folder, meta)

    def add(rel: str, data: bytes | None, meta_fn, *a):
        # shared folders / the import script: one GUID everywhere; model assets: per model (the same in the URP and HDRP packages,
        # so importing the other pipeline's package over it replaces files instead of clashing on their paths)
        g = guid(rel) if rel.startswith("Assets/GodsEye/Editor") or rel == "Assets/GodsEye" else guid(name, rel)
        entries.append((g, rel, data, meta_fn(g, *a)))
        return g

    add("Assets/GodsEye", None, folder_meta)
    add(root, None, folder_meta)
    add(f"{root}/Textures", None, folder_meta)
    add(f"{root}/Materials", None, folder_meta)
    add("Assets/GodsEye/Editor", None, folder_meta)
    add("Assets/GodsEye/Editor/GodsEyeModelPostprocessor.cs", POSTPROCESSOR.encode("utf-8"), script_meta)

    base_p, normal_p = d / "textures" / "base_color.png", d / "textures" / "normal.png"
    if not base_p.is_file():
        raise FileNotFoundError("the base colour map is missing")
    with Image.open(base_p) as im:
        size = im.size[0]
    tex = {}
    tex["base"] = add(f"{root}/Textures/{name}_BaseColor.png", base_p.read_bytes(), texture_meta, True)
    tex["normal"] = add(f"{root}/Textures/{name}_Normal.png", normal_p.read_bytes(), texture_meta, False, True) if normal_p.is_file() else None
    ao, rough, metal, mapped = _channels(d, rep, size)
    smooth = ImageOps.invert(rough)
    files = [f"{name}_BaseColor.png"] + ([f"{name}_Normal.png"] if tex["normal"] else [])
    if pipeline == "urp":
        ms = Image.merge("RGBA", (metal, metal, metal, smooth))
        tex["ms"] = add(f"{root}/Textures/{name}_MetallicSmoothness.png", _png(ms), texture_meta, False)
        tex["occ"] = add(f"{root}/Textures/{name}_Occlusion.png", _png(Image.merge("RGB", (ao, ao, ao))), texture_meta, False)
        files += [f"{name}_MetallicSmoothness.png", f"{name}_Occlusion.png"]
        mat_text = urp_material(f"{name}_URP_Lit", tex["base"], tex["normal"], tex["ms"], tex["occ"])
        mat_name = f"{name}_URP_Lit"
    else:
        white = Image.new("L", ao.size, 255)
        mask = Image.merge("RGBA", (metal, ao, white, smooth))
        tex["mask"] = add(f"{root}/Textures/{name}_MaskMap.png", _png(mask), texture_meta, False)
        files += [f"{name}_MaskMap.png"]
        mat_text = hdrp_material(f"{name}_HDRP_Lit", tex["base"], tex["normal"], tex["mask"])
        mat_name = f"{name}_HDRP_Lit"
    mat_guid = add(f"{root}/Materials/{mat_name}.mat", mat_text.encode("utf-8"), lambda g: plain_meta(g, "NativeFormatImporter").replace(
        "NativeFormatImporter:\n  externalObjects: {}\n", "NativeFormatImporter:\n  externalObjects: {}\n  mainObjectFileID: 2100000\n"))
    add(f"{root}/{name}.fbx", fbx.read_bytes(), model_meta, mat_guid)

    buf = io.BytesIO()
    now = time.time()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def put(arc: str, data: bytes):
            ti = tarfile.TarInfo(arc)
            ti.size = len(data)
            ti.mtime = now
            ti.mode = 0o644
            tar.addfile(ti, io.BytesIO(data))
        for g, rel, data, meta in entries:
            dinfo = tarfile.TarInfo(g)
            dinfo.type = tarfile.DIRTYPE
            dinfo.mode = 0o755
            dinfo.mtime = now
            tar.addfile(dinfo)
            if data is not None:
                put(f"{g}/asset", data)
            put(f"{g}/asset.meta", meta.encode("utf-8"))
            put(f"{g}/pathname", rel.encode("utf-8"))
    parts = (rep.get("retopo") or {}).get("parts") or []
    summary = {"pipeline": P, "root": root, "fbx": f"{name}.fbx", "material": mat_name, "textures": files, "maps_from_texture": mapped,
               "parts": len(parts), "lods": len((rep.get("retopo") or {}).get("lods") or []), "collision_pieces": ((rep.get("retopo") or {}).get("collision") or {}).get("pieces"),
               "bbox_blender": (rep.get("retopo") or {}).get("bbox_blender"), "front_vertex_blender": (rep.get("retopo") or {}).get("front_vertex_blender"),
               "assets": [rel for _g, rel, _d, _m in entries]}
    return buf.getvalue(), summary
