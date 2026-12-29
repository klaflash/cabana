"""The small app that sends notifications with the robot as their icon.

macOS takes the icon and the name on a notification from the app that sends it. So this is a copy
of terminal-notifier with our icon and name. Until you allow it, terminal-notifier sends them.
"""

import hashlib
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from cabana import config

ICON = config.REPO / "ui/public/icon.png"
TOOL = "terminal-notifier"
IDENTIFIER = "cabana.notifications"
REGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
    "/Support/lsregister"
)


def app() -> Path:
    return config.home_dir() / "cabana.app"


def program() -> Path:
    return app() / "Contents/MacOS" / TOOL


def state(command: str | Path) -> str:
    """What macOS lets this one do: "authorized", "not requested yet", "denied" or ""."""
    try:
        p = subprocess.run(
            [command, "-diagnose"], check=False, capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in p.stdout.splitlines():
        name, _, value = line.strip().partition(" ")
        if name == "authorization":
            return value.strip()
    return ""


def sender() -> str:
    """The command that sends notifications."""
    ours = program()
    return str(ours) if ours.exists() and state(ours) == "authorized" else TOOL


def build() -> bool:
    """Make the app, or make it again after an update of the tool or the icon. True if it did."""
    tool = shutil.which(TOOL)
    source = Path(tool).resolve().parents[1] / f"{TOOL}.app" if tool else None
    if not source or not source.is_dir():
        return False
    parts = (source / "Contents/MacOS" / TOOL, ICON, Path(__file__))
    made_from = hashlib.sha256(b"".join(p.read_bytes() for p in parts)).hexdigest()
    mark = app().with_suffix(".made-from")
    if program().exists() and mark.exists() and mark.read_text() == made_from:
        return False
    with tempfile.TemporaryDirectory(dir=app().parent) as folder:
        new = Path(folder) / "cabana.app"
        shutil.copytree(source, new)
        for p in (new, *new.rglob("*")):
            p.chmod(p.stat().st_mode | 0o200)
        icons = Path(folder) / "cabana.iconset"
        icons.mkdir()
        for size in (16, 32, 128, 256, 512):
            for scale, end in ((1, ""), (2, "@2x")):
                px, out = str(size * scale), icons / f"icon_{size}x{size}{end}.png"
                _run("sips", "-z", px, px, ICON, "--out", out)
        _run("iconutil", "-c", "icns", icons, "-o", new / "Contents/Resources/cabana.icns")
        info = new / "Contents/Info.plist"
        names = {"CFBundleIdentifier": IDENTIFIER, "CFBundleName": "Cabana"}
        plist = plistlib.loads(info.read_bytes()) | names | {"CFBundleIconFile": "cabana"}
        info.write_bytes(plistlib.dumps(plist))
        _run("codesign", "--force", "--sign", "-", new)
        shutil.rmtree(app(), ignore_errors=True)
        new.rename(app())
    # macOS finds apps by itself only in the usual folders, and refuses one it does not know.
    _run(REGISTER, "-f", app())
    mark.write_text(made_from)
    return True


def _run(*args) -> None:
    subprocess.run(args, check=True, capture_output=True, text=True, timeout=30)


def ask() -> None:
    """The first notification makes macOS ask you. It waits for your answer, so we do not."""
    subprocess.Popen(
        [program(), "-title", "Cabana", "-message", "Notifications come from Cabana now."],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
