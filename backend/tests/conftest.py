"""Shared fixtures. Tests never touch the real settings, backups or projects: everything runs in pytest's temp folders."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # backend/ -> import app.*


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    return root


@pytest.fixture
def agent(tmp_path, monkeypatch):
    """The code agent module with its backup folder redirected to a temp folder."""
    from app import codeagent
    monkeypatch.setattr(codeagent, "BACKUPS", tmp_path / "backups")
    return codeagent


@pytest.fixture(autouse=True)
def temp_database(tmp_path, monkeypatch):
    r"""Every test uses its own empty database, never E:\GodsEye\database\godseye.db (jobs a test creates would show in the Task Manager)."""
    from app import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    db._local.c = None
    db.init()
    yield
    c = getattr(db._local, "c", None)
    if c is not None:
        c.close()
    db._local.c = None


@pytest.fixture(autouse=True)
def temp_core_log(tmp_path, monkeypatch):
    r"""The AI core's structured log (core.jsonl) goes to a temp folder, never E:\GodsEye\logs."""
    from app.core import store
    monkeypatch.setattr(store, "_log_path", lambda: tmp_path / "core.jsonl")


@pytest.fixture(autouse=True)
def temp_project_memory(tmp_path, monkeypatch):
    r"""Project memory (projects.db + picture folders) in a temp folder, never E:\GodsEye\projects."""
    from app.projectmemory import projectdb
    monkeypatch.setattr(projectdb, "ROOT", tmp_path / "projects")
    projectdb._local.c = None
    yield
    c = getattr(projectdb._local, "c", None)
    if c is not None:
        c[1].close()
    projectdb._local.c = None
