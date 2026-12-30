"""macOS notifications. A click opens the item in the UI."""

import http.client
import json
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from cabana import config, robot

SOUNDS = config.REPO / "ui/public/sounds"
LABELS = {
    "decision": "Question",
    "push": "Approve push",
    "stopped": "Stopped early",
    "reminder": "Reminder",
    "finished": "Finished",
}
APPLESCRIPT = """on run argv
display notification (item 1 of argv) with title (item 2 of argv) subtitle (item 3 of argv)
end run"""

# Prints "found" if Safari already had the UI open. Changing only the part after # does not
# reload the page, so half-written answers stay.
SAFARI = """on run argv
if application "Safari" is not running then return "none"
tell application "Safari"
repeat with w in windows
try
repeat with t in tabs of w
if URL of t starts with (item 1 of argv) then
set URL of t to (item 2 of argv)
set current tab of w to t
set index of w to 1
activate
return "found"
end if
end repeat
end try
end repeat
end tell
return "none"
end run"""


def dock_app(base: str) -> Path | None:
    """The app that Safari's "Add to Dock" made for the UI, if there is one."""

    def names_ui(value) -> bool:
        if isinstance(value, dict):
            return any(names_ui(v) for v in value.values())
        if isinstance(value, list):
            return any(names_ui(v) for v in value)
        return isinstance(value, str) and f"{value}/".startswith(base)

    for info in sorted((Path.home() / "Applications").glob("*.app/Contents/Info.plist")):
        try:
            plist = plistlib.loads(info.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        made_by = str(plist.get("CFBundleIdentifier", ""))
        if made_by.startswith("com.apple.Safari.WebApp") and names_ui(plist):
            return info.parent.parent
    return None


def page_shows(item_id: int, port: int) -> bool:
    """The Dock app has the UI open, and its page goes to the item without a reload."""
    page = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        origin = {"Origin": f"http://127.0.0.1:{port}"}
        page.request("POST", f"/api/items/{item_id}/show", headers=origin)
        r = page.getresponse()
        return r.status == 200 and json.loads(r.read())["shown"]
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        page.close()


def open_item(item_id: int, port: int) -> None:
    """Show an item in the Dock app, else in the tab that is already open, else in a new one."""
    base = f"http://127.0.0.1:{port}/"
    url = f"{base}#item/{item_id}"
    app = dock_app(base)
    if app:
        to = [] if page_shows(item_id, port) else [url]
        if attempt(["open", "-a", str(app), *to]) is None:
            return
    try:
        # The first time, macOS asks whether this may control Safari.
        p = subprocess.run(
            ["osascript", "-e", SAFARI, base, url],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if p.stdout.strip() == "found":
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    subprocess.run(["open", url], check=False)


def sounds() -> Path:
    """Where macOS finds them. It ignores those inside the app that sends the notification."""
    return Path.home() / "Library/Sounds"


def sound_file(sound: str) -> str:
    """What to pass as -sound. Puts ours in place first, if it is missing or has changed."""
    if sound == "mac":
        return "default"
    source, copy = SOUNDS / f"{sound}.wav", sounds() / f"cabana-{sound}.wav"
    try:
        if not copy.exists() or copy.read_bytes() != source.read_bytes():
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)
    except OSError:
        return "default"
    return copy.name


def clickable(
    item_id: int, port: int, title: str, subtitle: str, message: str, sound: str = config.SOUND
) -> list[str]:
    # It reads a leading bracket or dash as syntax. An invisible space in front prevents that.
    cabana = shutil.which("cabana")
    if cabana:
        on_click = ("-execute", f"{shlex.quote(cabana)} open Q{item_id}")
    else:
        on_click = ("-open", f"http://127.0.0.1:{port}/#item/{item_id}")
    title, subtitle, message = (f"\u200b{x}" for x in (title, subtitle, message))
    return [
        *(robot.sender(), "-title", title, "-subtitle", subtitle, "-message", message),
        *on_click,
        *("-group", f"cabana-Q{item_id}", "-sound", sound_file(sound)),
    ]


def attempt(cmd: list[str]) -> str | None:
    """Run it. Returns what went wrong, if anything."""
    try:
        p = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=15)
    except FileNotFoundError:
        return f"{cmd[0]} is not installed"
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"{cmd[0]}: {type(e).__name__}"
    if p.returncode:
        return f"{cmd[0]}: {' '.join(p.stderr.split())[:200] or f'exit {p.returncode}'}"
    return None


def notify(item, task, port: int, sound: str = config.SOUND) -> None:
    """Never raises. A failed notification must not hold up answers."""
    title = f"{task['project'] or 'No project'} / {task['name'] or task['title']}"
    payload = json.loads(item["payload"] or "{}")
    label = payload.get("label") or ("Approve merge" if payload.get("local") else None)
    subtitle, message = label or LABELS[item["kind"]], item["title"]
    problem = attempt(clickable(item["id"], port, title, subtitle, message, sound))
    if problem:
        print(f"Q{item['id']}: {problem}", file=sys.stderr, flush=True)
        # Built into macOS, but a click cannot open the item.
        if problem := attempt(["osascript", "-e", APPLESCRIPT, message, title, subtitle]):
            print(f"Q{item['id']}: {problem}", file=sys.stderr, flush=True)
