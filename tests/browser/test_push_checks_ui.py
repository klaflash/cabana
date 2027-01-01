"""What the push card says about the checks of the workflow's steps, in a real browser."""

import pytest
from playwright.sync_api import expect
from test_ui import ui, w  # noqa: F401

TESTS = [f"tests/test_{n}.py" for n in range(8)]


@pytest.mark.parametrize("where", ["queue", "task"])
def test_the_card_shows_checks_and_changed_tests(w, ui, where):  # noqa: F811
    t = w.task()
    w.request_push(t, steps_checked=["Smoke"], skipped=["Verify"], tests_changed=TESTS)
    page = ui(f"#task/{t}" if where == "task" else "")
    main = page.get_by_role("main")
    for text in ("Tests passed", "Lint passed", "Smoke passed", "Verify skipped", "Tests changed"):
        expect(main.get_by_text(text, exact=True)).to_be_visible()
    expect(main.get_by_text(TESTS[4])).to_be_visible()
    expect(main.get_by_text(TESTS[5])).to_have_count(0)
    expect(main.get_by_text("and 3 more")).to_be_visible()


def test_a_project_without_tests_but_with_a_check(w, ui):  # noqa: F811
    w.request_push(w.task(), checks=[], steps_checked=["Smoke"], tests_changed=["a b.spec.ts"])
    main = ui().get_by_role("main")
    expect(main.get_by_text("Smoke passed")).to_be_visible()
    expect(main.get_by_text("No tests configured")).to_have_count(0)
    expect(main.get_by_text("a b.spec.ts")).to_be_visible()


def test_a_changed_pipeline_and_a_change_that_is_not_shown_in_full(w, ui):  # noqa: F811
    w.request_push(w.task(), pipeline_changed=[".gitlab-ci.yml"], partial=True)
    main = ui().get_by_role("main")
    expect(main.get_by_text("Changes the pipeline that checks it")).to_be_visible()
    expect(main.get_by_text(".gitlab-ci.yml")).to_be_visible()
    expect(main.get_by_text("At least")).to_be_visible()


def test_an_older_card_shows_as_before(w, ui):  # noqa: F811
    w.request_push(w.task(), checks=[])
    main = ui().get_by_role("main")
    expect(main.get_by_text("No tests configured")).to_be_visible()
    for text in ("Tests changed", "skipped"):
        expect(main.get_by_text(text)).to_have_count(0)


def test_you_can_approve_while_the_tests_run(w, ui):  # noqa: F811
    t = w.task()
    q = w.request_push(t, checks=["Lint"], tests={"state": "running"})
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_text("Tests running")).to_be_visible()
    expect(main.get_by_text("Lint passed")).to_be_visible()
    main.get_by_role("button", name="Merge into main").click()
    expect(page.get_by_text("Approved, goes on once the tests pass")).to_be_visible()
    expect(main.get_by_text("Lint passed")).to_have_count(0)
    assert w.store.item(q)["state"] == "open"


def test_the_card_names_tests_that_are_not_clean(w, ui):  # noqa: F811
    t = w.task()
    tests = {"state": "passed", "flaky": ["a.py::one"], "before": ["b.py::two"]}
    proof = {"items": [], "checked": "abcdef123456"}
    proof["items"] = [
        {"n": 1, "from": "task", "asked": "A page", "result": "pass", "evidence": "ok"}
        | {"screenshot": None}
    ]
    w.request_push(t, checks=["Lint"], tests=tests, proof=proof)
    main = ui(f"#task/{t}").get_by_role("main")
    expect(main.get_by_text("1 test fails, also without this change")).to_be_visible()
    expect(main.get_by_text("a.py::one")).to_be_visible()
    expect(main.get_by_text("b.py::two")).to_be_visible()
    expect(main.get_by_text("Checked at abcdef1, before the last changes")).to_be_visible()
