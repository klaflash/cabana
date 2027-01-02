"""Pictures an agent attached to a question, prepared for the UI and for the agent's own chat."""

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
def framed(html: str) -> str:
    """A visual as a frame shows it. Without a doctype it never measures shorter than its frame."""
    if html.lstrip()[:9].lower() != "<!doctype":
        html = "<!DOCTYPE html>" + html
    return html + REPORT_SIZE
