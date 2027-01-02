"""Files, images and folders that you add to a task, for its agents to read."""

import json
import mimetypes
import re
import shutil
import subprocess
import time
import uuid
from collections.abc import AsyncIterator, Iterable
from contextlib import suppress
from pathlib import Path
from urllib.parse import unquote, urlsplit

from cabana.config import CabanaError
from cabana.store import Store

MAX_BYTES = 100 * 1024 * 1024
MAX_FILES = 50  # of one task
HEAD = "Files from the user, to read for context:"  # the page shows these as tags, by this line
KEEP_SECONDS = 7 * 24 * 3600  # a copy that no task has, because a draft in the bar may
PICK_SECONDS = 600
PICKER = """
ObjC.import('AppKit')
const app = $.NSApplication.sharedApplication
app.setActivationPolicy($.NSApplicationActivationPolicyAccessory)
const panel = $.NSOpenPanel.openPanel
panel.canChooseFiles = true
panel.canChooseDirectories = true
panel.allowsMultipleSelection = true
panel.message = 'Add files or folders to the task'
panel.prompt = 'Add'
app.activateIgnoringOtherApps(true)
const picked = panel.runModal == $.NSModalResponseOK ? ObjC.deepUnwrap(panel.URLs.valueForKey('path')) : []
JSON.stringify(picked)
"""


def _is_image(name: str) -> bool:
    kind = mimetypes.guess_type(name)[0] or ""
    return kind.startswith("image/") or name.lower().endswith((".heic", ".webp", ".avif"))


def about(path: str) -> dict:
    """How the page and the agents see it. It may be gone by now."""
    p = Path(path)
    kind = "folder" if p.is_dir() else "image" if _is_image(p.name) else "file"
    return {"path": path, "name": p.name or path, "kind": kind}


def _uploads(home: Path) -> Path:
    return home / "files" / "added"


def _named(store: Store, folder: str) -> bool:
    """Whether a task, a message or an answer has the copy in this folder."""
    return bool(
        store.one(
            "SELECT 1 FROM file WHERE instr(path, ?1) "
            "UNION ALL SELECT 1 FROM message WHERE instr(body, ?1) "
            "UNION ALL SELECT 1 FROM item WHERE instr(answer, ?1) OR instr(payload, ?1)",
            folder,
        )
    )


def _sweep(home: Path, store: Store) -> None:
    """Delete old copies that nothing names any more."""
    for folder in _uploads(home).glob("*"):
        with suppress(OSError):
            old = time.time() - folder.stat().st_mtime > KEEP_SECONDS
            if old and not _named(store, folder.name):
                shutil.rmtree(folder)


def _place(home: Path, store: Store, name: str) -> Path:
    """Where to put a copy. Each has its own folder, so it keeps its name."""
    _sweep(home, store)
    clean = re.sub(r"[\x00-\x1f\x7f/\\:]+", " ", name).strip()
    if not clean.strip("."):
        clean = "file"
    stem, suffix = Path(clean).stem[:100], Path(clean).suffix[:20]
    folder = _uploads(home) / uuid.uuid4().hex
    folder.mkdir(parents=True)
    return folder / f"{stem}{suffix}"


async def save(home: Path, store: Store, name: str, chunks: AsyncIterator[bytes]) -> dict:
    """Keep what you pasted or dropped. The browser does not say where that is on this computer."""
    path = _place(home, store, name)
    size = 0
    try:
        with path.open("wb") as f:
            async for chunk in chunks:
                size += len(chunk)
                if size > MAX_BYTES:
                    raise CabanaError(
                        f"{path.name} is larger than {MAX_BYTES // 1024**2} MB. Use /add to link it."
                    )
                f.write(chunk)
    except BaseException:
        shutil.rmtree(path.parent, ignore_errors=True)
        raise
    return about(str(path))


def _path(text: str) -> Path | None:
    """The path in a pasted line: plain, quoted, escaped as in a terminal, or a file:// address."""
    text = text.strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    if text.startswith("file://"):
        text = unquote(urlsplit(text).path)
    with suppress(OSError, RuntimeError, ValueError):
        for x in (text, re.sub(r"\\(.)", r"\1", text)):
            path = Path(x).expanduser()
            if path.is_absolute() and path.exists():
                return path.absolute()
    return None


def check(path: str) -> Path:
    """Refuse what an agent could not read either."""
    p = Path(path)
    if not p.is_absolute() or re.search(r"[\x00-\x1f\x7f]", path) or not p.exists():
        raise CabanaError(f"{p.name or path} is no longer there. Remove it or add it again.")
    try:
        if p.is_dir():
            next(p.iterdir(), None)
        else:
            with p.open("rb"):
                pass
    except OSError as e:
        raise CabanaError(f"cabana may not read {path}.") from e
    return p


def find(home: Path, store: Store, lines: Iterable[str]) -> list[dict]:
    """What these paths lead to, or nothing if one of them leads nowhere. Files and folders stay where
    they are. Images are copied, because a screenshot is often in a folder that empties itself."""
    paths = [_path(x) for x in lines]
    if None in paths:
        return []
    out = []
    for p in dict.fromkeys(paths):
        check(str(p))
        small = p.is_file() and _is_image(p.name) and p.stat().st_size <= MAX_BYTES
        if small and _uploads(home) not in p.parents:
            p = Path(shutil.copyfile(p, _place(home, store, p.name)))
        out.append(about(str(p)))
    return out


def pick() -> list[str]:
    """Ask in a window of macOS, which knows the paths that a browser keeps to itself."""
    try:
        p = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", PICKER],
            check=False,
            capture_output=True,
            text=True,
            timeout=PICK_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return []
    except OSError as e:
        raise CabanaError("Could not open the file picker. Paste the path instead.") from e
    if p.returncode:
        raise CabanaError("Could not open the file picker. Paste the path instead.")
    return json.loads(p.stdout)


def _check_count(paths: list[str]) -> None:
    if len(paths) > MAX_FILES:
        raise CabanaError(f"You can add at most {MAX_FILES} files. Add their folder instead.")


def _check_all(paths: list[str]) -> None:
    _check_count(paths)
    for path in paths:
        check(path)


def add(store: Store, task_id: int, paths: list[str]) -> None:
    """Call it in a transaction."""
    _check_all(paths)
    for path in paths:
        store.add_file(task_id, path)


def replace(store: Store, task_id: int, paths: list[str]) -> None:
    """Make these the files of a task. One it already has may be gone by now, and does not stop you
    from changing the rest. Call it in a transaction."""
    had = store.added(task_id)
    _check_count(paths)
    for path in paths:
        if path not in had:
            check(path)
            store.add_file(task_id, path)
    for path in had:
        if path not in paths:
            store.remove_file(task_id, path)


def below(text: str, paths: list[str]) -> str:
    """What you wrote to an agent, with the files below it. They are part of the text, so they go
    wherever it goes: to a new chat, to the verifier, and back to you if you undo."""
    if not paths:
        return text
    _check_all(paths)
    lines = [f"- {x['path']} ({x['kind']})" for x in map(about, paths)]
    return "\n\n".join(x for x in (text.strip(), "\n".join([HEAD, *lines])) if x)


def words(text: str) -> str:
    """Only what you wrote, or the names of the files if that is all."""
    said, head, files = text.rpartition(HEAD)
    if not head:
        return text
    return said.strip() or ", ".join(
        Path(x[2:].rpartition(" (")[0]).name for x in files.strip().splitlines()
    )
