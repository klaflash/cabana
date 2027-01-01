"""The skill that writes workflows must show a format that cabana accepts."""

import re

from cabana import workflows

TEXT = (workflows.REPO / "skills/workflow/SKILL.md").read_text()
ADDITION, FLOW, ROLE = re.findall(r"```md\n(.*?)```", TEXT, re.DOTALL)


def test_its_examples_work(tmp_path):
    for kind, name, text in (("workflows", "ui-change", FLOW), ("agents", "auditor", ROLE)):
        (tmp_path / kind).mkdir()
        (tmp_path / kind / f"{name}.md").write_text(text)
    (tmp_path / "additions/workflows").mkdir(parents=True)
    (tmp_path / "additions/workflows/simple.md").write_text(ADDITION)
    files = workflows.Catalog(tmp_path)
    assert files.problems == []
    assert files.workflows["simple"].text.endswith(ADDITION.strip())
    flow = files.workflows["ui-change"]
    assert not flow.auto
    assert [s.name for s in flow.steps] == ["Mockup", "Build", "Polish", "Verify"]
    assert (flow.steps[2].skill, flow.steps[3].check) == ("impeccable", "npm run e2e")
    assert files.roles["auditor"].step == "Audit"


def test_it_names_all_that_cabana_ships():
    for kind in workflows.KINDS:
        for path in (workflows.REPO / kind).glob("*.md"):
            assert f"`{path.stem}`" in TEXT
