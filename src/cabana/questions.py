"""Several questions on one card. They are in the item's payload, and so are your answers, one for each
question in the same order. The item itself has no options then."""

import json
import re
from collections.abc import Sequence

from cabana.config import CabanaError
from cabana.gate import option_text


def of(item) -> list[dict]:
    """The card's questions. None on a card that asks only one thing."""
    return json.loads(item["payload"] or "{}").get("questions") or []


def answers(item) -> list[dict]:
    """What you answered to each: `option` is the key you picked or None, `text` what you typed."""
    return json.loads(item["payload"] or "{}").get("answers") or []


def asks(item) -> str:
    """What the card asks, in words."""
    parts = [f"{n}. {q['title']}\n{q['brief']}" for n, q in enumerate(of(item), 1)]
    return "\n\n".join(parts) or item["brief"]


def check(item, given: Sequence[dict]) -> list[dict]:
    """The answers as they are saved. Raises unless every question has one."""
    found = of(item)
    if len(given) != len(found):
        raise CabanaError(f"Q{item['id']} has {len(found)} questions, not {len(given)}.")
    out, missing = [], []
    for n, (q, a) in enumerate(zip(found, given, strict=True), 1):
        key, text = a.get("option"), (a.get("text") or "").strip()
        if key and key not in [o["key"] for o in q["options"]]:
            raise CabanaError(f"Question {n} of Q{item['id']} has no option {key}.")
        if not (key or text):
            missing.append(str(n))
        out.append({"option": key or None, "text": text})
    if missing:
        raise CabanaError(
            f"Q{item['id']} needs an answer to every question. Missing: {', '.join(missing)}."
        )
    return out


def said(q: dict, answer: dict) -> str:
    """One answer in full: the option's text, with what you typed below it."""
    picked = next((option_text(o) for o in q["options"] if o["key"] == answer["option"]), "")
    return "\n\n".join(x for x in (picked, answer["text"]) if x)


def together(item, given: Sequence[dict]) -> str:
    """All answers as one text."""
    pairs = enumerate(zip(of(item), given, strict=True), 1)
    return "\n\n".join(f"{n}. {q['title']}\n{said(q, a)}" for n, (q, a) in pairs)


def parse(item, text: str) -> list[dict]:
    """Answers written as text: `1a 2b`, or one per line, such as `3 my own words`. A line without a
    question's number belongs to the answer above it."""
    found = of(item)
    how = f'Answer all {len(found)} of its questions by number, such as "1a" "2 your own words".'
    given: dict[int, str] = {}

    def add(n: int, value: str) -> None:
        if n in given:
            raise CabanaError(f"Question {n} of Q{item['id']} has two answers. {how}")
        given[n] = value

    if re.fullmatch(r"(\s*\d+\s*[.:)]?\s*[a-d]\b[\s.,;]*)+", text, re.IGNORECASE):
        for n, key in re.findall(r"(\d+)\s*[.:)]?\s*([a-d])\b", text, re.IGNORECASE):
            add(int(n), key)
    else:
        last = None
        for line in text.strip().splitlines():
            m = re.match(r"\s*(\d+)(?:\s*[.:)]\s*|\s+|(?=[a-d]\s*$))(.*)$", line, re.IGNORECASE)
            if m and 0 < int(m[1]) <= len(found):
                last = int(m[1])
                add(last, m[2])
            elif last:
                given[last] += f"\n{line}"
            else:
                raise CabanaError(f"Q{item['id']} has several questions. {how}")
    if extra := [n for n in given if not 0 < n <= len(found)]:
        raise CabanaError(f"Q{item['id']} has no question {extra[0]}. {how}")
    out = []
    for n, q in enumerate(found, 1):
        first, _, rest = given.get(n, "").strip().partition("\n")
        key = first.strip().rstrip(".").lower()
        if len(key) == 1 and key in "abcd":  # `check` refuses one that is no option
            out.append({"option": key, "text": rest})
        else:
            out.append({"option": None, "text": given.get(n, "")})
    return check(item, out)


def number(item, n: int | None) -> int | None:
    """Raises if the card has no question with this number."""
    if n is not None and not 0 < n <= len(of(item)):
        raise CabanaError(f"Q{item['id']} has no question {n}.")
    return n
