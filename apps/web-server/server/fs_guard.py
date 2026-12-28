"""No request follows a link out of a project.

A repository, or an agent run, can leave a link in a project folder that points
at a server secret. The audit hook refuses it for every in-process open, list,
write and delete of a request, so no route has to check for itself. Covered:
request handlers, sync handlers, ``asyncio.to_thread`` and tasks a request
starts. Not covered: subprocesses, ``run_in_executor``, plain threads, tasks
started outside a request, and ``stat`` (a link can be seen, not read).
"""

# string paths on purpose: this runs on every file a request opens
# ruff: noqa: PTH100, PTH115, PTH118, PTH206
from __future__ import annotations

import ctypes
import errno
import os
import sys
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar

from starlette.types import ASGIApp, Receive, Scope, Send

_IN_REQUEST: ContextVar[bool] = ContextVar("fs_guard", default=False)
# event -> (indexes of the paths, indexes of their dir_fd)
_EVENTS: dict[str, tuple[tuple[int, ...], tuple[int, ...]]] = {
    "open": ((0,), ()),
    "os.listdir": ((0,), ()),
    "os.scandir": ((0,), ()),
    "os.remove": ((0,), (1,)),
    "os.rmdir": ((0,), (1,)),
    "os.mkdir": ((0,), (2,)),
    "os.chmod": ((0,), (2,)),
    "os.rename": ((0, 1), (2, 3)),
    "os.link": ((0, 1), (2, 3)),
    "os.symlink": ((1,), (2,)),
    "os.truncate": ((0,), ()),
    "shutil.rmtree": ((0,), (1,)),
}


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


# (spellings of a folder, the places its project may lead to)
_Folders = list[tuple[tuple[str, ...], tuple[str, ...]]]


def _group(folders: list[str]) -> _Folders:
    reals = tuple(os.path.realpath(f) for f in folders)
    return [((f, r), reals) for f, r in zip(folders, reals, strict=True)]


@lru_cache(maxsize=1)
def _registered(
    stamp: tuple[int, ...],  # noqa: ARG001 - the cache key
    spaces: tuple[str, ...],
) -> tuple[_Folders, tuple[str, ...]]:
    """Per registered project: its folder, task workspace and clone folder.

    Also the spellings of the workspace roots. Cached until the registry file
    (``stamp``) or a workspace root changes.
    """
    from server.services.project_paths import load_projects  # noqa: PLC0415

    folders = [
        entry
        for pid, p in load_projects().items()
        if p.get("path")
        for entry in _group([os.path.abspath(p["path"]), *(os.path.join(s, pid) for s in spaces)])
    ]
    forms = (f for s in spaces for f in (os.path.abspath(s), os.path.realpath(s)))
    return folders, tuple(dict.fromkeys(forms))


def _project_folders(given: str) -> _Folders:
    """Every folder a request's path may belong to, and where its links may lead.

    This list is the only answer to "where else may a link lead".
    """
    # lazy: these modules import the app, and the app imports this one
    from server.routes.pfactory_tasks import _resolve_workspace_root  # noqa: PLC0415
    from server.services.project_paths import get_projects_file  # noqa: PLC0415
    from server.services.project_workspace_service import workspace_root  # noqa: PLC0415

    tasks = str(_resolve_workspace_root() / "workspaces")
    spaces = tuple(dict.fromkeys((tasks, str(workspace_root()))))
    try:
        st = get_projects_file().stat()
        stamp: tuple[int, ...] = (st.st_ino, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        stamp = ()
    folders, roots = _registered(stamp, spaces)
    if any(_inside(given, form) for forms, _ in folders for form in forms):
        return folders
    # a clone or task workspace without a registry entry stands on its own
    for root in roots:
        if given != root and _inside(given, root):
            child = os.path.relpath(given, root).split(os.sep)[0]
            return _group([os.path.join(root, child)])
    return []


def _real(path: str) -> str:
    """``os.path.realpath``, asked of the kernel where it can be (much faster)."""
    if sys.platform != "linux":
        return os.path.realpath(path)
    try:
        fd = os.open(path, os.O_PATH)
    except OSError:  # it does not exist yet, or a link in it dangles
        return os.path.realpath(path)
    try:
        return os.readlink(f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)


class _OpenHow(ctypes.Structure):
    _fields_: ClassVar = [(n, ctypes.c_uint64) for n in ("flags", "mode", "resolve")]


_LIBC = ctypes.CDLL(None, use_errno=True) if sys.platform == "linux" else None
# openat2(2): O_PATH, RESOLVE_NO_SYMLINKS
_HOW = _OpenHow(0o10000000 | os.O_CLOEXEC, 0, 0x04)


def _no_link_on(path: str) -> bool:
    """One syscall for the usual case. False means "look closer", never "refuse"."""
    if _LIBC is None:
        return False
    fd = _LIBC.syscall(437, -100, os.fsencode(path), ctypes.byref(_HOW), ctypes.sizeof(_HOW))
    if fd < 0:  # missing, with no link on the way there; anything else is checked
        return ctypes.get_errno() == errno.ENOENT
    os.close(fd)
    return True


def _outside(given: str, real: str) -> bool:
    """``real`` is outside the innermost project folder that holds ``given``."""
    if given == real:
        return False
    best, allowed = "", None
    for forms, reals in _project_folders(given):
        for form in forms:
            if len(form) > len(best) and _inside(given, form):
                best, allowed = form, reals
    return allowed is not None and not any(_inside(real, f) for f in allowed)


def leaves_project(path: str) -> bool:
    """True when ``path`` is in a project folder but a link takes it outside.

    ``..`` after a link counts from the link's target, so the part before each
    ``..`` is looked at too, not only the path as written.
    """
    if _no_link_on(path):
        return False
    token = _IN_REQUEST.set(False)  # our own reads are not checked
    try:
        real = _real(path)
        parts = os.path.join(Path.cwd(), path).split(os.sep)
        starts = [os.sep.join(parts[:i]) or os.sep for i, part in enumerate(parts) if part == ".."]
        return any(_outside(os.path.abspath(start), real) for start in (path, *starts))
    finally:
        _IN_REQUEST.reset(token)


def _audit(event: str, args: tuple[Any, ...]) -> None:
    spec = _EVENTS.get(event)
    if spec is None or not _IN_REQUEST.get():
        return
    indexes, fds = spec
    # a name relative to a dir_fd (rmtree's own steps) cannot be resolved
    if any(len(args) > i and args[i] not in (-1, None) for i in fds):
        return
    for i in indexes:
        # a file number (already open) has no path to check
        if isinstance(args[i], (str, bytes, os.PathLike)) and leaves_project(os.fsdecode(args[i])):
            raise PermissionError("This link leaves its project")


sys.addaudithook(_audit)


class RequestFsGuard:
    """ASGI middleware: switch the check on for every request and socket."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = _IN_REQUEST.set(scope["type"] != "lifespan")
        try:
            await self.app(scope, receive, send)
        finally:
            _IN_REQUEST.reset(token)
