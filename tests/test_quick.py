"""Quick tasks: their own agent and model, and one message that holds the whole workflow."""

import sqlite3
import tomllib
from dataclasses import replace

import pytest
from conftest import sh
from fastapi.testclient import TestClient

from cabana import cli, config
from cabana.config import QUICK, CabanaError, check_cursor, has_cursor
from cabana.store import MIGRATIONS, SCHEMA, Store
from cabana.web.app import create_app
from cabana.worktree import git, keep_fast

HOST = "http://127.0.0.1:4317"
CLAUDE = {r: "c@low" for r in config.ROLES}
QUICK_MODEL = QUICK["cursor"]


@pytest.fixture
def web(sup):
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


@pytest.fixture
def on_claude(ops):
    """The project runs on Claude Code. All others run on Cursor."""
    app = replace(ops.cfg.now.projects["app"], harness="claude-code", models=CLAUDE)
    ops.cfg.now = replace(ops.cfg.now, projects={"app": app})


def quick(ops):
    return ops.store.new_task("Fix the typo", "app", name="Typo", workflow="quick")


def test_a_quick_task_leaves_the_projects_agent(ops, on_claude):
    t = quick(ops)
    assert ops.lead(ops.store.task(t)) == {"agent": "cursor", "model": QUICK_MODEL}
    ops.start(t)
    ops.start(ops.store.new_task("Other", "app", name="Other", workflow="simple"))
    assert ops.runner.agents == [("cursor", QUICK_MODEL), ("claude-code", "c@low")]


def test_a_quick_task_on_cursor_uses_the_quick_model(ops):
    ops.cfg.now = replace(ops.cfg.now, quick=QUICK | {"cursor": "fast-one"})
    ops.start(quick(ops))
    assert ops.runner.agents == [("cursor", "fast-one")]
    assert ops.runner.fast == []  # its model is


@pytest.mark.parametrize(
    ("agent", "model"), [("claude-code", "c@low"), ("claude-code", "x@high"), ("cursor", "m-lead")]
)
def test_another_agent_or_model_ends_quick(ops, on_claude, agent, model):
    t = quick(ops)
    ops.pick_lead(t, agent, model)
    task = ops.store.task(t)
    assert ops.lead(task) == {"agent": agent, "model": model}
    assert (task["workflow"], task["workflow_by"]) == (None, None)
    ops.start(t)
    assert ops.runner.agents == [(agent, model)]
    assert "cabana-feature" in ops.runner.started[0][1]


def test_picking_the_quick_model_keeps_quick(ops, on_claude):
    t = quick(ops)
    ops.pick_lead(t, "cursor", QUICK_MODEL)
    task = ops.store.task(t)
    assert (task["workflow"], task["lead"], task["lead_agent"]) == ("quick", None, None)


def test_without_cursor_it_runs_on_the_projects_agent(ops, on_claude):
    ops.cfg.now = replace(ops.cfg.now, harness="claude-code", models=CLAUDE)
    ops.start(quick(ops))
    assert ops.runner.agents == [("claude-code", "c@low")]


def on(ops, agent):
    """Only the project's agent is set up, and Cursor is still in the settings."""
    app = replace(ops.cfg.now.projects["app"], harness=agent, models=CLAUDE)
    ops.cfg.now = replace(ops.cfg.now, projects={"app": app})


def test_cursor_in_the_settings_but_not_installed(ops, web, monkeypatch):
    monkeypatch.setattr(config, "has_cursor", lambda: False)
    on(ops, "claude-code")
    ops.start(quick(ops))
    on(ops, "codex")
    ops.start(quick(ops))
    assert ops.runner.agents == [("claude-code", "c@low"), ("codex", QUICK["codex"])]
    assert ops.runner.fast == ["s2"]
    assert "finish it as fast as you can" in ops.runner.started[0][1]
    body = {"title": "x", "project": "app", "workflow": "quick"}
    assert web.post("/api/tasks", json=body).json()["quick"]["agent"] is None


@pytest.mark.parametrize(
    ("says", "there"),
    [
        ("Not logged in", False),
        ("Logged in as me", True),
        ("Logged in (unable to fetch user details)", True),  # offline
        ("Something new", True),
    ],
)
def test_a_quick_task_starts_where_cursor_is_logged_in(
    ops, on_claude, tmp_path, monkeypatch, says, there
):
    monkeypatch.setattr(config, "_cursor_logged_out", there)  # out of date, either way
    monkeypatch.setattr(config, "has_cursor", has_cursor)
    monkeypatch.setattr(config, "check_cursor", check_cursor)
    tool = tmp_path / "tools/cursor-agent"
    tool.parent.mkdir()
    tool.write_text(f'#!/bin/sh\n[ "$1" = status ] && echo "{says}"\n')
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}:/usr/bin:/bin")
    ops.start(quick(ops))
    assert ops.runner.agents == [("cursor", QUICK_MODEL) if there else ("claude-code", "c@low")]


def test_picking_codex_keeps_quick(ops):
    t = quick(ops)
    ops.pick_lead(t, "codex", QUICK["codex"])
    task = ops.store.task(t)
    assert (task["workflow"], task["lead"], task["lead_agent"]) == ("quick", None, "codex")
    ops.start(t)
    assert (ops.runner.agents, ops.runner.fast) == ([("codex", QUICK["codex"])], ["s1"])


def test_another_codex_model_ends_quick(ops):
    t = quick(ops)
    ops.pick_lead(t, "codex", "gpt-6-luna@high")
    ops.start(t)
    assert ops.store.task(t)["workflow"] is None and ops.runner.fast == []


def test_only_quick_tasks_are_fast(ops):
    on(ops, "codex")
    ops.start(ops.store.new_task("Other", "app", name="Other", workflow="simple"))
    assert ops.runner.fast == []


def test_a_fast_chat_stays_fast_after_a_resume(ops, repo, tmp_path, monkeypatch):
    start = ops.runner.start
    tree = tmp_path / "tree"

    def with_worktree(project, name, prompt, model, branch, fast=False):
        sh("git", "worktree", "add", "-b", branch, str(tree), cwd=repo)
        return start(project, name, prompt, model, branch, fast)

    monkeypatch.setattr(ops.runner, "start", with_worktree)
    t = quick(ops)
    ops.pick_lead(t, "codex", QUICK["codex"])
    ops.start(t)
    file = tree / ".codex/config.toml"
    assert tomllib.loads(file.read_text()) == {"service_tier": "fast"}
    assert git(tree, "status", "--porcelain") == ""  # never committed
    file.write_text("mine = 1\n")
    keep_fast(tree)
    assert file.read_text() == "mine = 1\n"


def test_each_agent_has_its_own_quick_model(tmp_path):
    (tmp_path / "config.toml").write_text((config.REPO / "config.example.toml").read_text())
    config.save_all(tmp_path, "cursor", {}, {"codex": "gpt-6.2-sol@low"})
    assert config.load(tmp_path).quick == QUICK | {"codex": "gpt-6.2-sol@low"}
    with pytest.raises(CabanaError, match="Claude Code has no model for quick"):
        config.save_all(tmp_path, "cursor", {}, {"claude-code": "x"})


def test_the_first_message_holds_the_workflow(ops):
    app = replace(ops.cfg.now.projects["app"], test=["npm test"], lint=["npm run lint"])
    ops.cfg.now = replace(ops.cfg.now, projects={"app": app})
    t = quick(ops)
    ops.start(t)
    [(_, prompt, _)] = ops.runner.started
    for text in (f"cabana request-push T{t} <<", "`npm test`", "`npm run lint`", "Fix the typo"):
        assert text in prompt
    assert "cabana-feature" not in prompt and "minutes" not in prompt


def test_only_you_make_a_task_quick(ops, task):
    assert cli.parser().parse_args(["new", "x", "--workflow", "quick"]).workflow == "quick"
    with pytest.raises(CabanaError, match="Only the user"):
        ops.choose_workflow(task, "quick")


def test_quick_from_the_page(ops, web):
    out = web.post("/api/tasks", json={"title": "x", "project": "app", "workflow": "quick"}).json()
    assert ops.store.task(out["created"])["workflow"] == "quick"
    assert out["quick"] == {"agent": "cursor", "models": QUICK}


def test_the_model_is_saved_once_for_all(tmp_path):
    text = (config.REPO / "config.example.toml").read_text()
    (tmp_path / "config.toml").write_text(text)
    models = config.load(tmp_path).models
    config.save_all(tmp_path, "cursor", {"cursor": models})
    assert (tmp_path / "config.toml").read_text() == text
    config.save_all(tmp_path, "cursor", {"cursor": models}, {"cursor": "fast-two"})
    assert config.load(tmp_path).quick["cursor"] == "fast-two"
    config.save_all(tmp_path, "claude-code", {"claude-code": CLAUDE})
    config.save_all(tmp_path, "claude-code", {}, {"cursor": "fast-three"})
    assert config.load(tmp_path).quick["cursor"] == "fast-three"
    with pytest.raises(CabanaError, match="quick"):
        config.save_all(tmp_path, "claude-code", {}, {"cursor": " "})
    assert config.load(tmp_path).quick["cursor"] == "fast-three"


def test_a_file_without_it_uses_the_standard_one(tmp_path):
    text = (config.REPO / "config.example.toml").read_text().replace("[quick]", "[unused]")
    (tmp_path / "config.toml").write_text(text)
    assert config.load(tmp_path).quick == QUICK


def test_the_upgrade_turns_levels_into_workflows(tmp_path):
    path = tmp_path / "cabana.db"
    db = sqlite3.connect(path)
    db.executescript(
        SCHEMA.replace(
            "  workflow TEXT,\n  workflow_by TEXT CHECK (workflow_by IN ('user','lead')),\n",
            "  workflow TEXT NOT NULL,\n  level TEXT CHECK (level IN ('simple','complex')),\n"
            "  level_by TEXT CHECK (level_by IN ('user','lead')),\n",
        )
        .replace(
            "  cloud INTEGER NOT NULL DEFAULT 0,\n  automerge INTEGER,\n"
            "  starts_after INTEGER,\n  starts_at TEXT,\n  repeats TEXT,\n",
            "",
        )
        .replace(
            "  agent TEXT,\n  run_id TEXT,\n  rejected INTEGER NOT NULL DEFAULT 0,\n  cost REAL,\n"
            "  stopped INTEGER NOT NULL DEFAULT 0,\n  held_at TEXT,\n"
            "  stops INTEGER NOT NULL DEFAULT 0\n",
            "  agent TEXT\n",
        )
        .replace(",\n  unsent INTEGER NOT NULL DEFAULT 0,\n  question INTEGER", "")
        .replace(MIGRATIONS[15][0] + ";\n", "")
        .replace("  resets_at TEXT,\n", "")
        .replace(MIGRATIONS[18][0] + ";\n", "")
        .replace(MIGRATIONS[23][0] + ";\n", "")
        .replace("user_version = 24", "user_version = 12")
    )
    for level in ("simple", "complex", None):
        db.execute(
            "INSERT INTO task (title, project, workflow, level, level_by, created_at, updated_at) "
            "VALUES ('x', 'app', 'cabana-feature', ?, ?, 'x', 'x')",
            (level, level and "user"),
        )
    db.execute("INSERT INTO link (task_id, url, created_at) VALUES (1, 'u', 'x')")
    db.commit()
    db.close()
    store = Store(path)
    tasks = [store.task(n) for n in (1, 2, 3)]
    assert [t["workflow"] for t in tasks] == ["simple", "complex", None]
    assert [t["workflow_by"] for t in tasks] == ["user", "user", None]
    assert [x["url"] for x in store.links(1)] == ["u"]
    assert store.task(store.new_task("y", "app", workflow="my-own"))["workflow"] == "my-own"
