"""Pictures an agent attached to a question, prepared for the UI and for the agent's own chat."""

import base64
import json
from html import escape
from pathlib import Path

from cabana import questions

# A page cannot measure a sandboxed frame, so the frame reports its own size. Its scroll width leaves out
# what sticks out on the left, as centered content does when the frame is too narrow. left() adds that,
# except what is clipped or parked far outside on purpose.
REPORT_SIZE = """
<script>{
  const left = (e) => {
    const x = e.getBoundingClientRect().left, own = x > -2000 ? x : 0;
    const clips = e !== document.body && getComputedStyle(e).overflowX !== "visible";
    return clips ? own : Math.min(own, ...[...e.children].map(left));
  };
  new ResizeObserver(() => { const e = document.documentElement; parent.postMessage({
    cabanaWidth: e.scrollWidth + Math.ceil(Math.max(0, -left(document.body))),
    cabanaHeight: Math.ceil(e.getBoundingClientRect().height),
  }, "*") }).observe(document.documentElement);
}</script>"""
OFFLINE = (
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
    "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:\">"
)
IMAGES = {".png": "image/png", ".svg": "image/svg+xml"}

# Colors come from the runner's theme variables, with fallbacks. fit() is like Frame in ui/.
CHAT_PAGE = """<!DOCTYPE html><meta charset="utf-8"><style>
body{margin:0;font:14px/1.45 var(--font-sans,system-ui);color:var(--foreground,CanvasText)}
.all{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.one{border:1px solid var(--border,#8885);border-radius:10px;padding:10px}
.vis{overflow:hidden;border-radius:6px;margin-bottom:8px}
iframe{display:block;border:0;transform-origin:0 0}img{display:block;width:100%}
p{margin:2px 0 0;font-size:13px;color:var(--muted-foreground,GrayText)}
</style><div class="all">BODY</div><script>
const sizes = new Map();
function fit(f) {
  const room = f.parentElement.clientWidth, s = sizes.get(f) || {width: 0, height: 160};
  const w = Math.max(room, 220, s.width), k = room / w, h = Math.min(600, s.height * k);
  f.style.cssText = `width:${w}px;height:${h / k}px;transform:scale(${k})`;
  f.parentElement.style.height = `${Math.ceil(h)}px`;
}
const all = () => document.querySelectorAll("iframe").forEach(fit);
addEventListener("message", (e) => {
  const f = [...document.querySelectorAll("iframe")].find((x) => x.contentWindow === e.source);
  const width = Number(e.data?.cabanaWidth), height = Number(e.data?.cabanaHeight);
  if (!f || !width || !height) return;
  sizes.set(f, {width: sizes.get(f)?.width ?? Math.min(width, 1600), height});
  fit(f);
});
addEventListener("resize", all);
all();
</script>"""


def framed(html: str) -> str:
    """A visual as a frame shows it. Without a doctype it never measures shorter than its frame."""
    if html.lstrip()[:9].lower() != "<!doctype":
        html = "<!DOCTYPE html>" + html
    return html + REPORT_SIZE


def embed(path: Path, title: str) -> str:
    if path.suffix in IMAGES:
        data = base64.b64encode(path.read_bytes()).decode()
        return f'<img alt="{escape(title)}" src="data:{IMAGES[path.suffix]};base64,{data}">'
    page = "<!DOCTYPE html>" + OFFLINE + framed(path.read_text(errors="replace"))
    return (
        f'<iframe sandbox="allow-scripts" title="{escape(title)}" srcdoc="{escape(page)}"></iframe>'
    )


def chat_page(item, folder: Path) -> str | None:
    """One page with every visual on the card, or None if it has none."""
    several = questions.of(item)
    cards = []
    alone = {
        "title": item["title"],
        "visual": item["visual"],
        "options": json.loads(item["options"]),
    }
    for n, q in enumerate(several or [alone], 1):
        name = f"<p>{n}. {escape(q['title'])}</p>" if several else ""
        if q["visual"]:
            cards.append(f'<div class="vis">{embed(folder / q["visual"], q["title"])}</div>{name}')
        for o in q["options"]:
            if o.get("visual"):
                mark = " (recommended)" if o["recommended"] else ""
                cards.append(
                    f'<div class="vis">{embed(folder / o["visual"], o["label"])}</div>{name}'
                    f"<b>{o['key']}. {escape(o['label'])}</b>{mark}<p>{escape(o['detail'])}</p>"
                )
    if not cards:
        return None
    return CHAT_PAGE.replace("BODY", "".join(f'<div class="one">{c}</div>' for c in cards))
