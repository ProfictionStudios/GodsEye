"""The Code agent's file tools: exact edits, line endings, read-before-edit, protection, syntax checks, search, symbols, undo."""


def run(agent, root, name, args, state, edit=True):
    return agent._tool(root, name, args, edit, "t1", state)


def new_state():
    return {"read": set(), "created": set(), "modified": set(), "dirty": False}


def test_edit_requires_reading_first(agent, project):
    (project / "a.py").write_text("x = 1\n", encoding="utf-8")
    st = new_state()
    out, summ = run(agent, project, "edit_file", {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}, st)[:2]
    assert "read a.py first" in summ
    assert (project / "a.py").read_text() == "x = 1\n"
    run(agent, project, "read_file", {"path": "a.py"}, st)
    out, summ = run(agent, project, "edit_file", {"path": "a.py", "old_text": "x = 1", "new_text": "x = 2"}, st)[:2]
    assert summ == "edited a.py"
    assert (project / "a.py").read_text() == "x = 2\n"
    assert st["modified"] == {"a.py"} and st["dirty"]


def test_edit_keeps_crlf_and_tolerates_trailing_spaces(agent, project):
    p = project / "b.cs"
    p.write_bytes(b"class B {\r\n    int a = 1;   \r\n}\r\n")
    st = new_state()
    run(agent, project, "read_file", {"path": "b.cs"}, st)
    res = run(agent, project, "edit_file", {"path": "b.cs", "old_text": "    int a = 1;\n", "new_text": "    int a = 2;\n"}, st)
    assert res[1] == "edited b.cs"
    assert p.read_bytes() == b"class B {\r\n    int a = 2;\r\n}\r\n"


def test_ambiguous_and_missing_old_text_are_refused(agent, project):
    (project / "c.py").write_text("a = 1\na = 1\n", encoding="utf-8")
    st = new_state()
    run(agent, project, "read_file", {"path": "c.py"}, st)
    assert "ambiguous" in run(agent, project, "edit_file", {"path": "c.py", "old_text": "a = 1", "new_text": "b"}, st)[1]
    assert "not found" in run(agent, project, "edit_file", {"path": "c.py", "old_text": "zzz", "new_text": "b"}, st)[1]


def test_write_file_refuses_unread_existing_file_and_creates_new(agent, project):
    (project / "d.txt").write_text("keep", encoding="utf-8")
    st = new_state()
    assert "read d.txt first" in run(agent, project, "write_file", {"path": "d.txt", "content": "new"}, st)[1]
    assert (project / "d.txt").read_text() == "keep"
    res = run(agent, project, "write_file", {"path": "sub/e.py", "content": "print(1)\n"}, st)
    assert res[1] == "created sub/e.py" and st["created"] == {"sub/e.py"}
    # a file it created can be edited without reading again (it knows the content)
    assert run(agent, project, "edit_file", {"path": "sub/e.py", "old_text": "print(1)", "new_text": "print(2)"}, st)[1] == "edited sub/e.py"


def test_protected_paths_and_editing_off(agent, project):
    st = new_state()
    for rel in (".git/config", "node_modules/x.js", ".env"):
        assert "blocked" in run(agent, project, "write_file", {"path": rel, "content": "x"}, st)[1]
    assert run(agent, project, "write_file", {"path": "f.py", "content": "x"}, st, edit=False)[1] == "editing is off"
    assert not (project / "f.py").exists()


def test_syntax_error_is_reported_after_an_edit(agent, project):
    st = new_state()
    res = run(agent, project, "write_file", {"path": "g.py", "content": "def f(:\n    pass\n"}, st)
    assert "(syntax error!)" in res[1] and "syntax error" in res[0]
    res = run(agent, project, "write_file", {"path": "h.json", "content": "{\"a\": }"}, st)
    assert "(syntax error!)" in res[1]


def test_bracket_check_for_c_like_files(agent):
    assert agent._brackets("void F() { if (x) { } }") is None
    assert "never closed" in agent._brackets("void F() {\n  if (x) {\n}")
    assert agent._brackets('var s = "}";  // }\n') is None


def test_search_plain_regex_and_glob(agent, project):
    (project / "a.py").write_text("speed = 3\nSPEED_MAX = 9\n", encoding="utf-8")
    (project / "b.cs").write_text("float speed = 1f;\n", encoding="utf-8")
    st = new_state()
    out = run(agent, project, "search", {"query": "speed"}, st)[0]
    assert "a.py:1" in out and "b.cs:1" in out
    out = run(agent, project, "search", {"query": r"^SPEED_\w+", "regex": True}, st)[0]
    assert "a.py:2" in out and "a.py:1" not in out
    out = run(agent, project, "search", {"query": "speed", "glob": "*.cs"}, st)[0]
    assert "b.cs:1" in out and "a.py" not in out
    assert "bad regex" in run(agent, project, "search", {"query": "(", "regex": True}, st)[1]


def test_find_symbol_finds_definitions_and_uses(agent, project):
    (project / "game.py").write_text("def move_player(dx):\n    return dx\n\nmove_player(3)\n", encoding="utf-8")
    (project / "Player.cs").write_text("public class Player {\n    public void Jump(float h) { }\n    void Update() { Jump(2f); }\n}\n", encoding="utf-8")
    out, summ = agent._find_symbol(project, "move_player")
    assert "game.py:1" in out.split("USED")[0] and "game.py:4" in out.split("USED")[1]
    out, summ = agent._find_symbol(project, "Jump")
    assert "Player.cs:2" in out.split("USED")[0] and "Player.cs:3" in out.split("USED")[1]
    assert "bad name" in agent._find_symbol(project, "two words")[1]


def test_find_symbol_sees_a_definition_on_line_one_of_a_bom_file(agent, project):
    (project / "bom.py").write_bytes("def total(p):\n    return p\n\ntotal(1)\n".encode("utf-8-sig"))   # as PowerShell / Notepad save it
    out, summ = agent._find_symbol(project, "total")
    assert "1 definition" in summ and "bom.py:1" in out.split("USED")[0]


def test_restore_undoes_a_turn_and_can_itself_be_undone(agent, project):
    (project / "keep.py").write_text("v = 1\n", encoding="utf-8")
    st = new_state()
    agent._tool(project, "read_file", {"path": "keep.py"}, True, "turn1", st)
    agent._tool(project, "edit_file", {"path": "keep.py", "old_text": "v = 1", "new_text": "v = 99"}, True, "turn1", st)
    agent._tool(project, "write_file", {"path": "new_file.py", "content": "x = 1\n"}, True, "turn1", st)
    agent.write_manifest(project, "turn1", st)
    r = agent.restore(project, "turn1")
    assert r["restored"] == ["keep.py"] and r["removed"] == ["new_file.py"]
    assert (project / "keep.py").read_text() == "v = 1\n" and not (project / "new_file.py").exists()
    r2 = agent.restore(project, r["undo_of_undo"])       # redo
    assert (project / "keep.py").read_text() == "v = 99\n"


def test_restore_refuses_foreign_or_bad_ids(agent, project, tmp_path):
    import pytest
    with pytest.raises(PermissionError):
        agent.restore(project, "../../etc")
    with pytest.raises(FileNotFoundError):
        agent.restore(project, "does-not-exist")
    other = tmp_path / "other"
    other.mkdir()
    st = {"read": set(), "created": {"a.py"}, "modified": set()}
    agent.write_manifest(other, "foreign", st)
    with pytest.raises(PermissionError):
        agent.restore(project, "foreign")


def test_command_safety_helpers(agent):
    assert agent.cmd_prefix("npm run build -- --watch") == "npm run build"
    assert agent.cmd_prefix("python -m pytest -q") == "python -m pytest"
    assert agent.cmd_prefix("git status") == "git status"
    for bad in ("rm -rf /", "git push origin main --force", "git reset --hard HEAD~1", "Remove-Item -Recurse C:\\", "format c:", "iex (iwr x)"):
        assert agent.DANGER.search(bad), bad
    for ok in ("npm run build", "dotnet build", "python -m pytest -q", "git status"):
        assert not agent.DANGER.search(ok), ok
