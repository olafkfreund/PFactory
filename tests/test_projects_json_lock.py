"""Writers of projects.json hold the lock from load to write (#1208).

Each case starts a correctly locked rival write at the read whose result the
writer under test saves. Without the lock across load and write the rival
finishes first and is then overwritten; with it the rival waits and both
changes are in the file.
"""

from __future__ import annotations

import asyncio
import fcntl
import importlib.util
import json
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from agents.tools_pkg.tools import task_control
from server.config import get_settings
from server.routes import context as context_routes, projects as projects_routes
from server.services import auto_fix_service, delegation_tracker, project_paths

Rival = Callable[..., Callable[[], dict[str, Any]]]


@pytest.fixture
def registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    sut = tmp_path / "sut"
    sut.mkdir()
    path = tmp_path / "projects.json"
    path.write_text(json.dumps({"p1": {"name": "p1", "path": str(sut), "settings": {}}}))
    monkeypatch.setattr(project_paths, "get_projects_file", lambda: path)
    return path


@pytest.fixture
def rival(registry: Path, monkeypatch: pytest.MonkeyPatch) -> Rival:
    """Start a correctly locked write at the caller's nth read of the registry."""
    real_read = Path.read_text
    main = threading.get_ident()
    state: dict[str, Any] = {"reads": 0, "thread": None}

    def _locked_toggle() -> None:
        with project_paths.locked_projects_file(registry):
            projects = json.loads(real_read(registry))
            projects["p1"].setdefault("settings", {})["disabledPlanSources"] = {
                "adapters": ["aws"],
                "connectors": [],
            }
            project_paths.write_project_registry(registry, projects)

    def _arm(nth: int, edit: Callable[[], object] = _locked_toggle) -> Callable[[], dict[str, Any]]:
        def _read(self: Path, *a: Any, **k: Any) -> str:
            text = real_read(self, *a, **k)
            if self == registry and threading.get_ident() == main:
                state["reads"] += 1
                if state["reads"] == nth:
                    state["thread"] = threading.Thread(target=edit)
                    state["thread"].start()
                    state["thread"].join(0.5)
                    # Still running: blocked on our lock, or only slow. A free lock
                    # means slow, and unlocked code could then pass by finishing first.
                    if state["thread"].is_alive():
                        with registry.with_suffix(".json.lock").open("a") as probe:
                            try:
                                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                state["unlocked"] = True
                            except BlockingIOError:
                                pass
            return text

        monkeypatch.setattr(Path, "read_text", _read)

        def _finish() -> dict[str, Any]:
            assert state["thread"] is not None, f"rival never fired ({state['reads']} reads)"
            state["thread"].join(5)
            assert not state.get("unlocked"), "the caller read without the lock"
            parsed: dict[str, Any] = json.loads(real_read(registry))
            return parsed

        return _finish

    return _arm


def test_initialize_project(rival: Rival) -> None:
    finish = rival(2)  # read 1 is resolve_project_path; read 2 is the load that gets saved
    asyncio.run(projects_routes.initialize_project("p1"))
    p1 = finish()["p1"]
    assert p1["autoBuildPath"] == ".pfactory"
    assert "disabledPlanSources" in p1["settings"]


def test_context_mirror(rival: Rival) -> None:
    finish = rival(2)  # read 1 is _project_path; read 2 is the load that gets saved
    update = context_routes.ProjectEnvUpdate(gitRepo="o/r")
    asyncio.run(context_routes.update_project_env("p1", update))
    p1 = finish()["p1"]
    assert p1["settings"]["gitRepo"] == "o/r"
    assert "disabledPlanSources" in p1["settings"]


def test_save_config(rival: Rival) -> None:
    finish = rival(1)
    assert auto_fix_service.save_config("p1", {"enabled": True})
    settings = finish()["p1"]["settings"]
    assert "autoFix" in settings
    assert "disabledPlanSources" in settings


def _item(number: int, **extra: Any) -> dict[str, Any]:
    return {"issueNumber": number, "repo": "o/r", "status": "delegated", **extra}


def test_upsert_queue_item(rival: Rival) -> None:
    finish = rival(1)
    auto_fix_service._upsert_queue_item("p1", _item(1))
    settings = finish()["p1"]["settings"]
    assert settings["autoFix"]["queue"] == [_item(1)]
    assert "disabledPlanSources" in settings


def test_two_queue_edits(rival: Rival) -> None:
    finish = rival(1, lambda: auto_fix_service._upsert_queue_item("p1", _item(2)))
    auto_fix_service._upsert_queue_item("p1", _item(1))
    queue = finish()["p1"]["settings"]["autoFix"]["queue"]
    assert sorted(q["issueNumber"] for q in queue) == [1, 2]


def test_a_missing_expected_item_writes_nothing(registry: Path) -> None:
    before = registry.read_bytes()
    assert not auto_fix_service._upsert_queue_item("p1", _item(1), expected=_item(1))
    assert registry.read_bytes() == before


@pytest.mark.parametrize("found", [True, False])  # PR found -> in_review, else declined
@pytest.mark.parametrize("edited", [True, False])
def test_tracker_writes_only_an_unchanged_item(
    registry: Path, monkeypatch: pytest.MonkeyPatch, found: bool, edited: bool
) -> None:
    old = _item(1, delegatedAt="2000-01-01T00:00:00+00:00")
    auto_fix_service._upsert_queue_item("p1", old)
    pr = SimpleNamespace(
        author="copilot", title="Fix #1", body="", number=7, url="u", created_at=datetime.now(UTC)
    )

    class Provider:
        provider_type = "github"

        async def fetch_prs(self, filters: object) -> list[Any]:
            if edited:
                auto_fix_service._upsert_queue_item("p1", _item(1, status="building"))
            return [pr] if found else []

    monkeypatch.setattr(auto_fix_service, "_provider_for", lambda _id: Provider())
    emit = AsyncMock()  # the item has no specId, so the real one would send nothing
    monkeypatch.setattr(delegation_tracker, "_emit_status", emit)
    summary = asyncio.run(delegation_tracker.scan_delegated_tasks("p1"))
    [stored] = auto_fix_service.get_queue("p1")
    moved = "in_review" if found else "declined"
    assert stored["status"] == ("building" if edited else moved)
    assert len(summary["promoted"]) + len(summary["declined"]) == (0 if edited else 1)
    assert [c.args[2] for c in emit.await_args_list] == ([] if edited else [moved])


def test_a_block_that_raises_writes_nothing(registry: Path) -> None:
    before = registry.read_bytes()
    with pytest.raises(RuntimeError), project_paths.updating_projects() as projects:
        projects["p1"]["name"] = "changed"
        raise RuntimeError("refused")
    assert registry.read_bytes() == before


def test_the_lock_is_free_after_a_block(registry: Path) -> None:
    with project_paths.updating_projects() as projects:
        projects["p1"]["name"] = "changed"
    took: list[bool] = []

    def _take() -> None:
        with project_paths.locked_projects_file(registry):
            took.append(True)

    thread = threading.Thread(target=_take)
    thread.start()
    thread.join(1)
    assert took == [True]
    assert json.loads(registry.read_text())["p1"]["name"] == "changed"


def test_an_existing_tracked_project_does_not_rewrite_the_registry(registry: Path) -> None:
    # ensure_tracked_project runs on every pipeline call: only an insert writes.
    pid = projects_routes.ensure_tracked_project("olafkfreund/my-app")
    assert pid == "olafkfreund-my-app"
    assert json.loads(registry.read_text())[pid]["repo"] == "olafkfreund/my-app"
    before = registry.stat().st_mtime_ns, registry.stat().st_ino
    assert projects_routes.ensure_tracked_project("olafkfreund/my-app") == pid
    assert (registry.stat().st_mtime_ns, registry.stat().st_ino) == before


# --- the backend's writer (agents.tools_pkg.tools.task_control._add_project) ---

_ENTRY = {"id": "p2", "name": "p2", "root_path": "/x", "created_at": "t"}


def test_add_project_keeps_a_rival_write(rival: Rival, registry: Path) -> None:
    finish = rival(1)
    task_control._add_project(_ENTRY, "by_id", registry.parent)
    after = finish()
    assert after["p2"]["path"] == "/x"
    assert "disabledPlanSources" in after["p1"]["settings"]


def test_add_project_waits_for_the_web_server_lock(registry: Path) -> None:
    held, release = threading.Event(), threading.Event()

    def _hold() -> None:
        with project_paths.updating_projects() as projects:
            held.set()
            release.wait(5)
            projects["p1"]["name"] = "held"

    holder = threading.Thread(target=_hold)
    holder.start()
    assert held.wait(5)
    adder = threading.Thread(
        target=task_control._add_project, args=(_ENTRY, "by_id", registry.parent)
    )
    adder.start()
    adder.join(0.3)
    waited = adder.is_alive()
    release.set()
    holder.join(5)
    adder.join(5)
    assert waited, "_add_project wrote while the web-server held the lock"
    after = json.loads(registry.read_text())
    assert after["p1"]["name"] == "held"
    assert "p2" in after


def test_add_project_replaces_the_file_atomically(
    registry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = registry.read_bytes()

    def _fail(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", _fail)
    with pytest.raises(OSError, match="disk full"):
        task_control._add_project(_ENTRY, "by_id", registry.parent)
    assert registry.read_bytes() == before
    assert not list(registry.parent.glob(".projects.json.*"))


def test_add_project_still_appends_in_the_list_shape(tmp_path: Path) -> None:
    (tmp_path / "projects.json").write_text(json.dumps({"projects": [{"id": "p1"}]}))
    task_control._add_project(_ENTRY, "list", tmp_path)
    after = json.loads((tmp_path / "projects.json").read_text())
    assert [p["id"] for p in after["projects"]] == ["p1", "p2"]


def test_no_module_resolves_the_registry_under_the_real_home() -> None:
    # The conftest guard works at the settings level, so a module that imported
    # get_projects_file by name is covered too (claude-diff r1 F1).
    from server.services import plan_sources  # noqa: PLC0415

    real = Path.home() / ".pfactory"
    for resolve in (
        plan_sources.get_projects_file,
        projects_routes.get_projects_file,
        project_paths.get_projects_file,
    ):
        path = resolve()
        assert real not in path.parents, path
        assert path.parent == Path(get_settings().PROJECTS_DATA_DIR)


@pytest.mark.parametrize(
    "write",
    [
        lambda: auto_fix_service.save_config("missing", {"enabled": True}),
        lambda: auto_fix_service._upsert_queue_item("missing", _item(1)),
    ],
)
def test_a_missing_project_leaves_the_registry_alone(
    registry: Path, write: Callable[[], object]
) -> None:
    registry.unlink()
    write()
    assert not registry.exists()


def test_add_project_works_without_fcntl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Native Windows has no fcntl, and the MCP server imports this module at startup.
    monkeypatch.setitem(sys.modules, "fcntl", None)
    spec = importlib.util.spec_from_file_location("task_control_no_fcntl", task_control.__file__)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._add_project(_ENTRY, "list", tmp_path)
    assert json.loads((tmp_path / "projects.json").read_text())["projects"] == [_ENTRY]
