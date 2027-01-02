"""Takes the screenshots on the install page from the real UI with fake data.

From the top folder: `uv run python tests/browser/site_shots.py task`, then the same with `settings`.
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path[:0] = ["tests/browser", "src"]
from playwright.sync_api import sync_playwright
from server import World, ago, config, new_computer, robot

from cabana.store import now


def chart(bars):
    ys = [61, 50, 57, 36, 44, 33, 17]
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 258 110" style="display:block;background:#232323">'
    for y in [20, 50, 80]:
        svg += f'<path stroke="#383838" d="M15 {y}H243"/>'
    for i, d in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
        x = 27 + 34 * i
        svg += f'<text fill="#bbb" font-family="system-ui" font-size="10" text-anchor="middle" x="{x}" y="98">{d}</text>'
        if bars:
            svg += f'<rect x="{x - 10}" y="{ys[i]}" width="20" height="{80 - ys[i]}" rx="3" fill="#ed9979"/>'
    if not bars:
        line = "M" + " ".join(f"{27 + i * 34} {y}" for i, y in enumerate(ys))
        svg += f'<path d="{line} V80 H27Z" fill="#ed9979" opacity=".12"/><path d="{line}" fill="none" stroke="#ed9979" stroke-width="2.5"/>'
        for i, y in enumerate(ys):
            svg += f'<circle cx="{27 + i * 34}" cy="{y}" r="3.5" fill="#ed9979"/>'
    return '<body style="margin:0;background:#232323">' + svg + "</svg></body>"


GROUP = sys.argv[1]
HERE = Path("ui/site")
SHOTS = HERE / "art/shots"


def setup(w):
    opus = {
        "lead": "claude-opus-5-6@medium",
        "strong": "claude-opus-5-6@high",
        "cheap": "claude-sonnet-5-6@high",
        "review": "claude-opus-5-6@medium",
    }
    config.save_all(w.ops.cfg.home, "claude-code", {"claude-code": opus})
    folder = w.ops.cfg.home / "workflows"
    folder.mkdir(exist_ok=True)
    (folder / "ui-change.md").write_text((HERE / "ui-change.md").read_text())
    w.sup.refresh()
    for i, (name, project) in enumerate(
        [
            ("Add keyboard shortcuts", "app"),
            ("Update pricing page", "website"),
            ("Fix mobile navigation", "website"),
        ]
    ):
        t = w.task(name, name, project)
        w.working(t)
        w.store.set("session", w.store.session(t)["id"], turn_at=ago(minutes=7 + i * 6))
    return w.task("Show weekly activity on the dashboard", "Weekly activity")


def first(w, t):
    return w.ask(
        t,
        "How fresh should the activity numbers be?",
        options=[
            {
                "key": "a",
                "label": "Update every hour",
                "detail": "The dashboard opens at once. Numbers can be an hour old.",
            },
            {
                "key": "b",
                "label": "Count on every visit",
                "detail": "Always exact. Opening the page takes about 2 seconds.",
            },
        ],
        brief="I’d update them every hour. Nobody plans a week by the minute.",
        undo="About an hour of work to switch later. No data is lost.",
        risks=["Something you just finished can be missing for up to an hour"],
        decided=["Weeks start on Monday, like the calendar", "Archived projects are not counted"],
        summary="The data is ready.",
    )


def second(w, t):
    options = []
    for key, name, detail in [
        ("a", "Bars", "Compare individual days."),
        ("b", "Line", "See the trend over time."),
    ]:
        f = w.folder / (key + ".html")
        f.write_text(chart(key == "a"))
        options.append({"key": key, "label": name, "detail": detail, "visual": str(f)})
    return w.ask(
        t,
        "How should we show weekly activity?",
        options=options,
        brief="I’d use bars so it’s easy to spot the busiest day.",
        undo="We can switch charts later.",
        risks=[],
        summary="The data is ready.",
    )


def item(n, asked, evidence, source="task"):
    return {
        "n": n,
        "from": source,
        "asked": asked,
        "result": "pass",
        "evidence": evidence,
        "screenshot": None,
    }


def proof_clip(page, main, width):
    top = main.get_by_role("heading", name="Show weekly activity").first.bounding_box()["y"] - 46
    end = main.get_by_role("button", name="Bars, to compare").bounding_box()
    return {"x": 0, "y": top, "width": width, "height": end["y"] + end["height"] + 22 - top}


def approved(w, times, workflow, project="app"):
    for _ in range(times):
        t = w.store.new_task("Old", project, name="Old", workflow=workflow)
        w.store.set("task", t, branch=f"old-{t}")
        q = w.store.add_item(t, "push", "Old", "Old.", payload="{}")
        w.store.set("item", q, state="answered", answer="Approved. https://x/1", answered_at=now())
        w.ops.done(t)


def union(page, locators, pad):
    boxes = [l.bounding_box() for l in locators]
    x = min(b["x"] for b in boxes) - pad
    y = min(b["y"] for b in boxes) - pad
    return {
        "x": x,
        "y": y,
        "width": max(b["x"] + b["width"] for b in boxes) + pad - x,
        "height": max(b["y"] + b["height"] for b in boxes) + pad - y,
    }


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
    browser = pw.chromium.launch()
    w = World(Path(tmp))
    w.use_fakes(setattr)
    os.environ.update(new_computer(Path(tmp) / "computer"))
    (Path(tmp) / "computer/go").touch()
    robot.app = lambda: Path(tmp) / "cabana.app"
    t = setup(w)
    w.serve()
    try:

        def open_(url, width=1100, height=900):
            page = browser.new_page(
                viewport={"width": width, "height": height},
                device_scale_factor=2,
                reduced_motion="reduce",
            )
            page.set_default_timeout(5000)
            page.goto(w.url + "/#" + url)
            page.wait_for_timeout(900)
            return page

        def save(page, name, **kw):
            page.screenshot(path=SHOTS / f"{name}.png", **kw)
            print(name, kw.get("clip") or page.viewport_size)
            page.close()

        def answer(q):
            w.ops.answer(q, "a")
            w.store.drop_pending(t, "delivered")

        if GROUP == "task":
            q = first(w, t)
            for name, width, height in (("card", 1100, 945), ("card-phone", 390, 1250)):
                save(open_("queue", width, height), name)
            answer(q)

            q = second(w, t)
            for name, width in (("design", 1180), ("design-phone", 390)):
                page = open_("queue", width, 1500)
                card = page.locator(f"#item{q}")
                box = card.bounding_box()
                end = card.get_by_text("Open larger").last.bounding_box()
                save(
                    page,
                    name,
                    clip={
                        "x": box["x"] + 1,
                        "y": box["y"] + 1,
                        "width": box["width"] - 2,
                        "height": end["y"] + end["height"] + 30 - box["y"],
                    },
                )
            answer(q)

            proof = {
                "items": [
                    item(
                        1,
                        "Show weekly activity on the dashboard",
                        "GET /dashboard: 200\n7 bars, Mon to Sun",
                    ),
                    item(
                        2,
                        "Update every hour",
                        "Finished a task at 14:20.\n14:59  Thu 6\n15:00  Thu 7",
                        f"Q{q - 1}",
                    ),
                    item(
                        3,
                        "Bars, to compare individual days",
                        "Each bar matches its day in the database.\nMon 3  Tue 5  Wed 4  Thu 7  Fri 6  Sat 8  Sun 10",
                        f"Q{q}",
                    ),
                ]
            }
            push = w.request_push(
                t,
                "Show weekly activity",
                added=64,
                removed=8,
                proof=proof,
                risks=["Something you just finished can be missing for up to an hour"],
            )
            w.store.set(
                "item",
                push,
                brief="Added the bar chart to the dashboard. Each bar shows the total for one day.",
            )
            for name, width in (("proof", 500),):
                page = open_(f"task/{t}", width, 1400)
                main = page.get_by_role("main")
                main.get_by_role("button", name="3 of 3 confirmed").click()
                main.get_by_role("button", name="Update every hour").click()
                page.wait_for_timeout(400)
                save(page, name, clip=proof_clip(page, main, width))
            save(open_(f"task/{t}", 390, 804), "phone")
        if GROUP == "settings":
            approved(w, 7, "ui-change")
            approved(w, 10, "ui-change", "website")
            config.save_automerge(w.ops.cfg.home, None, "earned")
            w.ops.cfg.reload()
            for name, width, height in (("settings", 1100, 1500), ("settings-phone", 390, 1800)):
                page = open_("queue", width, height)
                if width > 680:
                    page.locator("#side").hover()
                else:
                    page.get_by_role("button", name="Menu").or_(
                        page.get_by_role("button", name="Open menu")
                    ).first.click()
                page.get_by_role("button", name="Settings").first.click()
                dialog = page.get_by_role("dialog", name="Settings", exact=True)
                dialog.get_by_role("button", name="Workflows", exact=True).click()
                dialog.get_by_role("button", name="Steps of Ui change").or_(
                    dialog.get_by_role("button", name="Steps of UI change")
                ).click()
                page.wait_for_timeout(500)
                if width > 680:
                    dialog.locator('ol[aria-label^="Steps of"]').screenshot(
                        path=SHOTS / f"{name}-steps.png"
                    )
                dialog.get_by_role("region", name="Approvals of").screenshot(
                    path=SHOTS / f"{name}-counts.png"
                )
                page.close()

    finally:
        w.stop()
        browser.close()
