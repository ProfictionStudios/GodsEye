"""Unity C# compile check: project parsing everywhere; a real compile only where Unity and the .NET SDK are installed."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app import unitycheck

CSPROJ = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="4.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><LangVersion>9.0</LangVersion><AssemblyName>Assembly-CSharp</AssemblyName><DefineConstants>UNITY_6000;ENABLE_INPUT_SYSTEM</DefineConstants></PropertyGroup>
  <ItemGroup><Compile Include="Assets\\Scripts\\A.cs" /></ItemGroup>
  <ItemGroup><Reference Include="UnityEngine"><HintPath>C:\\nowhere\\UnityEngine.dll</HintPath></Reference></ItemGroup>
  <ItemGroup><ProjectReference Include="Unity.InputSystem.csproj"><Name>Unity.InputSystem</Name></ProjectReference></ItemGroup>
</Project>"""


def test_parse_csproj_and_owner(project):
    (project / "Assembly-CSharp.csproj").write_text(CSPROJ, encoding="utf-8")
    pr = unitycheck.parse_csproj(project / "Assembly-CSharp.csproj")
    assert pr["name"] == "Assembly-CSharp" and pr["projrefs"] == ["Unity.InputSystem"] and "ENABLE_INPUT_SYSTEM" in pr["defines"]
    assert pr["compile"][0].endswith("A.cs")
    projects = {"Assembly-CSharp": pr}
    (project / "Assets" / "Scripts").mkdir(parents=True)
    assert unitycheck.owner(project, "Assets/Scripts/A.cs", projects) == "Assembly-CSharp"
    assert unitycheck.owner(project, "Assets/Editor/Tool.cs", projects) == "Assembly-CSharp-Editor"
    (project / "Assets" / "Game").mkdir()
    (project / "Assets" / "Game" / "Game.asmdef").write_text(json.dumps({"name": "MyGame.Runtime"}), encoding="utf-8")
    assert unitycheck.owner(project, "Assets/Game/Sub/B.cs", projects) == "MyGame.Runtime"


def test_no_scripts_changed_is_a_pass(project):
    r = unitycheck.compile_check(project, ["Assets/Scenes/Main.unity"])
    assert r["ok"] is True and r["skipped"]


REAL = Path(r"E:\trial\ai local")


@pytest.mark.skipif(not ((REAL / "Assembly-CSharp.csproj").is_file() and shutil.which("dotnet") and unitycheck.csc()),
                    reason="needs the local Unity project, its Library and the .NET SDK")
def test_real_unity_compile_catches_errors(tmp_path):
    """Copies the real project's csproj + scripts (Library linked, not copied) and injects two errors."""
    tmp = tmp_path / "unity"
    tmp.mkdir()
    shutil.copy2(REAL / "Assembly-CSharp.csproj", tmp / "Assembly-CSharp.csproj")
    pr = unitycheck.parse_csproj(REAL / "Assembly-CSharp.csproj")
    for src in pr["compile"]:
        rel = Path(src).relative_to(REAL)
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, tmp / rel)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tmp / "Library"), str(REAL / "Library")], capture_output=True)
    try:
        ok = unitycheck.compile_check(tmp, [str(Path(pr["compile"][0]).relative_to(REAL)).replace("\\", "/")])
        assert ok["ok"] is True, ok["text"]
        (tmp / "Assets" / "Broken.cs").write_text("using UnityEngine;\npublic class Broken : MonoBehaviour { void Start() { int x = \"s\"; } }\n", encoding="utf-8")
        bad = unitycheck.compile_check(tmp, ["Assets/Broken.cs"])
        assert bad["ok"] is False and any(e["code"] == "CS0029" and e["file"] == "Assets/Broken.cs" for e in bad["errors"])
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(tmp / "Library")], capture_output=True)   # removes the link only
