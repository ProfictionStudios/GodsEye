"""Repository map: commands come only from the project's own files."""
import json

from app import repomap


def test_npm_project_commands_follow_its_scripts_and_lock_file(project):
    (project / "package.json").write_text(json.dumps({"scripts": {"build": "vite build", "test": "vitest", "lint": "eslint .", "dev": "vite"},
                                                     "dependencies": {"react": "^19"}, "devDependencies": {"vite": "^8", "typescript": "^7"}}), encoding="utf-8")
    (project / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    (project / "src").mkdir()
    (project / "src" / "main.tsx").write_text("export {}", encoding="utf-8")
    m = repomap.scan(project)
    assert m["commands"]["build"] == ["pnpm run build"]
    assert m["commands"]["test"] == ["pnpm test"]
    assert m["commands"]["lint"] == ["pnpm run lint"]
    assert any(f.startswith("React") for f in m["frameworks"])
    assert repomap.verify_command(m) == "pnpm test"
    assert "src/main.tsx" in m["entry_points"]


def test_python_project_uses_pytest_only_when_configured(project):
    (project / "app.py").write_text("print(1)\n", encoding="utf-8")
    (project / "tests").mkdir()
    (project / "tests" / "test_app.py").write_text("def test_x(): pass\n", encoding="utf-8")
    m = repomap.scan(project)
    assert any("unittest discover -s tests" in c for c in m["commands"]["test"])   # tests/ is not a package
    (project / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    m = repomap.scan(project)   # cache invalidated by the new config file
    assert any("pytest" in c for c in m["commands"]["test"])


def test_no_commands_invented_for_an_empty_folder(project):
    (project / "notes.txt").write_text("hello", encoding="utf-8")
    m = repomap.scan(project)
    assert repomap.verify_command(m) is None
    assert "No build or test command" in repomap.summary(m)
    assert m["git"] is None


def test_unity_project_is_recognised_from_its_own_files(project):
    (project / "ProjectSettings").mkdir()
    (project / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.6.4f1\n", encoding="utf-8")
    (project / "Packages").mkdir()
    (project / "Packages" / "manifest.json").write_text(json.dumps({"dependencies": {"com.unity.render-pipelines.universal": "17.6.0",
                                                                                        "com.unity.inputsystem": "1.20.0", "com.unity.modules.audio": "1.0.0"}}), encoding="utf-8")
    (project / "Assembly-CSharp.csproj").write_text("<Project><PropertyGroup><DefineConstants>UNITY_6000;ENABLE_INPUT_SYSTEM</DefineConstants></PropertyGroup></Project>", encoding="utf-8")
    (project / "Assets").mkdir()
    (project / "Assets" / "Mover.cs").write_text("class Mover {}", encoding="utf-8")
    m = repomap.scan(project)
    u = m["unity"]
    assert u["version"] == "6000.6.4f1" and u["render_pipeline"] == "URP"
    assert u["input"].startswith("Input System")
    assert "com.unity.modules.audio" not in u["packages"]
    assert repomap.verify_command(m) == "unity-compile"
