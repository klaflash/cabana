"""The app that sends notifications as cabana. macOS's own tools build it, from a fake original."""

import plistlib
import subprocess
import sys

import pytest

from cabana import cli, notify, robot

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS's own tools")


@pytest.fixture
def tool(tmp_path, monkeypatch):
    """A terminal-notifier like Homebrew's: a link to a script beside its read-only app."""
    keg = tmp_path / "keg"
    exe = keg / "terminal-notifier.app/Contents/MacOS/terminal-notifier"
    exe.parent.mkdir(parents=True)
    exe.write_text(
        '#!/bin/sh\n[ "$1" = -diagnose ] || { echo "$@" >>"$SENT"; exit; }\n'
        'echo "  bundle id  x"\necho "  authorization       $ALLOWED"\n'
    )
    exe.chmod(0o555)
    (exe.parents[1] / "Resources").mkdir()
    info = {"CFBundleIdentifier": "x", "CFBundleExecutable": exe.name, "CFBundleName": "x"}
    (exe.parents[1] / "Info.plist").write_bytes(plistlib.dumps(info))
    (keg / "bin").mkdir()
    (keg / "bin/terminal-notifier").write_text("#!/bin/sh\n")
    (keg / "bin/terminal-notifier").chmod(0o555)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/terminal-notifier").symlink_to(keg / "bin/terminal-notifier")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    monkeypatch.setenv("SENT", str(tmp_path / "sent"))
    monkeypatch.setenv("ALLOWED", "not requested yet")
    # macOS must not learn of this fake. It has the name of the real one.
    register = tmp_path / "bin/lsregister"
    register.write_text(f'#!/bin/sh\necho "$@" >>"{tmp_path}/registered"\n')
    register.chmod(0o755)
    monkeypatch.setattr(robot, "REGISTER", str(register))
    return exe


def test_the_app_has_our_name_and_icon(tool, tmp_path):
    assert robot.build()
    info = plistlib.loads((robot.app() / "Contents/Info.plist").read_bytes())
    assert (info["CFBundleIdentifier"], info["CFBundleName"]) == ("cabana.notifications", "Cabana")
    assert (robot.app() / f"Contents/Resources/{info['CFBundleIconFile']}.icns").stat().st_size
    subprocess.run(["codesign", "--verify", "--strict", robot.app()], check=True)
    assert (tmp_path / "registered").read_text() == f"-f {robot.app()}\n"

    assert not robot.build()  # nothing changed
    tool.chmod(0o755)
    tool.write_text(tool.read_text() + "# newer\n")
    assert robot.build()
    assert "# newer" in robot.program().read_text()


def test_it_sends_only_once_you_allow_it(tool, monkeypatch):
    assert robot.sender() == "terminal-notifier"
    robot.build()
    assert robot.sender() == "terminal-notifier"
    monkeypatch.setenv("ALLOWED", "denied")
    assert robot.sender() == "terminal-notifier"
    monkeypatch.setenv("ALLOWED", "authorized")
    assert robot.sender() == str(robot.program())
    assert notify.clickable(7, 4317, "a", "b", "c")[0] == str(robot.program())


@pytest.mark.parametrize(("allowed", "asks"), [("not requested yet", True), ("denied", False)])
def test_setup_asks_only_if_macos_never_did(tool, monkeypatch, capsys, allowed, asks):
    asked = []
    monkeypatch.setattr(robot, "ask", lambda: asked.append(1))
    monkeypatch.setenv("ALLOWED", allowed)
    cli.notifier()
    assert bool(asked) is asks
    assert ("Click Allow" in capsys.readouterr().out) is asks


def test_a_failed_build_keeps_the_old_way(tool, monkeypatch, capsys):
    def broken(*args):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(robot, "_run", broken)
    cli.notifier()
    assert "keep the icon of terminal-notifier" in capsys.readouterr().err
    assert not robot.app().exists() and robot.sender() == "terminal-notifier"
