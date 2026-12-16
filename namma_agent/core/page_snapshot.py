"""The agent's view of a web page: every link, button and field with its own tag.

Owner report 2026-12-17 (an Amazon face-wash search): ``browser_read`` gave the
page as plain text plus a field list, so the model could only click by CSS
selector or visible text. Every result card has the same "Add to cart" button
(``input[name="submit.addToCart"]``), so each click hit the first card, a sponsored
one, and the wrong product went into the cart twice.

Agents that do this well (Playwright MCP under Codex and Claude Code, Claude in
Chrome) read the page as its accessibility tree, with a unique reference on each
element (``button "Add to cart" [ref=e10]``) right under the product and price it
belongs to, and act on the reference. Playwright has this built in:
``page.aria_snapshot(mode="ai")`` writes the tree with refs and the
``aria-ref=e10`` selector finds that element again (refs in an embedded frame look
like ``f1e3``). This module turns that tree into what the model reads:

* field values are kept only for plain fields (a search box); passwords, card
  numbers, codes and anything that looks like them show ``[hidden]``, and vault
  values are masked as everywhere else;
* noise goes (pure wrapper lines, ``[cursor=pointer]``, tracking query strings on
  link addresses);
* ``find`` returns only the parts of the page that mention some words, each with
  the card or section around it, so the right button is next to the right product
  even on a long results page.
"""
from __future__ import annotations

import re
from typing import Callable, Optional
from urllib.parse import urlsplit

#: A reference from the last read: ``e12``, or ``f1e3`` inside an embedded frame.
REF_RE = re.compile(r"^(?:f\d+)?e\d+$")
#: Field roles whose value the tree prints after a colon.
_VALUE_ROLES = ("textbox", "searchbox", "combobox", "spinbutton")
_VALUE_LINE = re.compile(
    r"^(?P<head>\s*- (?P<role>" + "|".join(_VALUE_ROLES) + r")\b[^\n]*?\[ref=(?P<ref>[\w]+)\][^\n:]*): (?P<value>.+)$")
_REF_IN_LINE = re.compile(r"\[ref=([\w]+)\]")
_NAMED = re.compile(r'^\s*- (?P<role>[\w-]+)(?: "(?P<name>(?:[^"\\]|\\.)*)")?')
#: Lines that only wrap other lines (no name, no text of their own).
_WRAPPER = re.compile(r"^\s*- (?:generic|group|none|presentation)(?: \[[^\]]*\])*:?$")
_UNNAMED_IMG = re.compile(r"^\s*- img(?: \[[^\]]*\])*$")
_URL_LINE = re.compile(r"^(?P<head>\s*- /url: )(?P<url>.+)$")

#: In the page, for one field: is its value private? (password, card, code, PIN…)
SENSITIVE_JS = """(e) => {
  const t = (e.type || '').toLowerCase(), ac = (e.autocomplete || '').toLowerCase();
  const lab = e.labels && e.labels[0] ? e.labels[0].innerText : '';
  const hint = [e.name, e.id, e.getAttribute && e.getAttribute('aria-label'), e.placeholder, lab]
    .filter(Boolean).join(' ').toLowerCase();
  if (t === 'password') return true;
  if (/cc-|one-time-code|password|transaction/.test(ac)) return true;
  return /pass|card|cvv|cvc|csc|otp|\\bpin\\b|mpin|secret|token|aadhaar|ssn|account.?n|ifsc|upi|iban|routing/.test(hint);
}"""


def is_ref(value: str) -> bool:
    return bool(REF_RE.match(str(value or "").strip()))


def ref_selector(ref: str) -> str:
    ref = str(ref or "").strip()
    if not is_ref(ref):
        raise ValueError(f"{ref!r} isn't a reference from browser_read (they look like e12 or f1e3)")
    return f"aria-ref={ref}"


def ref_of(selector: str) -> str:
    """The ref inside an ``aria-ref=…`` selector, or ""."""
    s = str(selector or "")
    return s[len("aria-ref="):] if s.startswith("aria-ref=") else ""


def in_frame(selector: str) -> bool:
    """A ref selector that points inside an embedded frame (``f1e3``)."""
    return ref_of(selector).startswith("f")


def mask_values(snapshot: str, is_sensitive: Callable[[str], Optional[bool]], limit: int = 40) -> str:
    """Hide private field values. ``is_sensitive(ref)`` asks the page; None (couldn't
    tell) or past ``limit`` fields counts as private."""
    asked = 0
    out = []
    for line in snapshot.splitlines():
        m = _VALUE_LINE.match(line)
        if m:
            asked += 1
            verdict = is_sensitive(m["ref"]) if asked <= limit else None
            if verdict is not False:
                line = f"{m['head']}: [hidden]"
        out.append(line)
    return "\n".join(out)


def _short_url(url: str) -> str:
    url = url.strip().strip('"')
    try:
        parts = urlsplit(url)
    except ValueError:
        return url[:160]
    base = url.split("?", 1)[0].split("#", 1)[0] if parts.query else url
    return base if len(base) <= 160 else base[:159] + "…"


def clean(snapshot: str) -> str:
    out = []
    for line in snapshot.splitlines():
        line = line.replace(" [cursor=pointer]", "").replace(" [active]", "")
        if _WRAPPER.match(line) or _UNNAMED_IMG.match(line):
            continue
        m = _URL_LINE.match(line)
        if m:
            line = m["head"] + _short_url(m["url"])
        out.append(line)
    return "\n".join(out)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


_ACTIONABLE = re.compile(r"^\s*- (button|textbox|searchbox|combobox|checkbox|radio|spinbutton|slider|"
                         r"switch|menuitem|tab|option)\b")
_TITLE = re.compile(r'^\s*- (?:(?:heading|link) "|text: )')


def _item_root(lines: list[str], ind: list[int], i: int, max_block: int) -> int:
    """The line that starts the item around line ``i``: climb until the part holds
    both something to act on and a title (a product card: its name and its button),
    and never past ``max_block`` lines."""
    n = len(lines)

    def end_of(k: int) -> int:
        j = k + 1
        while j < n and ind[j] > ind[k]:
            j += 1
        return j

    best = i
    while True:
        part = lines[best:end_of(best)]
        if any(_ACTIONABLE.match(x) for x in part) and any(_TITLE.match(x) for x in part):
            return best
        p = best - 1
        while p >= 0 and ind[p] >= ind[best]:
            p -= 1
        if p < 0 or end_of(p) - p > max_block:
            return best
        best = p


def find_blocks(snapshot: str, query: str, max_block: int = 80, max_blocks: int = 12) -> list[str]:
    """The parts of the tree that mention every word of ``query``: each match with the
    largest enclosing section of at most ``max_block`` lines (a product card, a form),
    so its buttons come with it."""
    words = [w for w in str(query or "").lower().split() if w]
    if not words:
        return []
    lines = snapshot.splitlines()
    ind = [_indent(x) for x in lines]
    n = len(lines)

    def end_of(i: int) -> int:
        j = i + 1
        while j < n and ind[j] > ind[i]:
            j += 1
        return j

    # Lines with every word; if none has them all, the lines with the most of them
    # ("Size 118ml Add to cart price" still finds the size and the button).
    scores = [sum(w in x.lower() for w in words) for x in lines]
    top = max(scores, default=0)
    if top == 0:
        return []
    taken: list[tuple[int, int]] = []
    for i, line in enumerate(lines):
        if scores[i] < top:
            continue
        if any(s <= i < e for s, e in taken):
            continue
        best = _item_root(lines, ind, i, max_block)
        span = (best, end_of(best))
        taken = [t for t in taken if not (span[0] <= t[0] and t[1] <= span[1])]
        taken.append(span)
        if len(taken) >= max_blocks:
            break
    taken.sort()
    blocks = []
    for s, e in taken:
        base = ind[s]
        blocks.append("\n".join(x[base:] if _indent(x) >= base else x for x in lines[s:e]))
    return blocks


def names(snapshot: str) -> dict[str, str]:
    """ref → 'button "Add to cart"', for result lines and approval cards."""
    out = {}
    for line in snapshot.splitlines():
        r = _REF_IN_LINE.search(line)
        m = _NAMED.match(line)
        if r and m:
            out[r.group(1)] = f'{m["role"]} "{m["name"]}"' if m["name"] else m["role"]
    return out


def context_of(snapshot: str, ref: str, max_block: int = 25) -> str:
    """A few words around one element (its card's first named lines), so an approval
    card says which product's "Add to cart" this is."""
    lines = snapshot.splitlines()
    idx = next((i for i, x in enumerate(lines) if f"[ref={ref}]" in x), -1)
    if idx < 0:
        return ""
    ind = [_indent(x) for x in lines]
    best = _item_root(lines, ind, idx, max_block)
    bits = []
    for x in lines[best:idx]:
        m = _NAMED.match(x)
        if m and m["name"] and m["role"] in ("link", "heading", "text"):
            bits.append(m["name"])
        elif x.strip().startswith("- text: "):
            bits.append(x.strip()[len("- text: "):])
    seen, uniq = set(), []
    for b in bits:
        b = b.strip().strip('"')
        if b and b not in seen:
            seen.add(b)
            uniq.append(b)
    text = " · ".join(uniq[:4])
    return text if len(text) <= 200 else text[:199] + "…"


def render(snapshot: str, find: str = "", max_chars: int = 12000) -> tuple[str, bool]:
    """What browser_read shows: the cleaned tree (or the ``find`` parts) within
    ``max_chars``; returns (text, truncated)."""
    if find:
        blocks = find_blocks(snapshot, find)
        if not blocks:
            return (f'Nothing on this page mentions "{find}". Read without find, or try other words.', False)
        text = "\n---\n".join(clean(b) for b in blocks)
    else:
        text = clean(snapshot)
    if len(text) <= max_chars:
        return text, False
    cut = text.rfind("\n", 0, max_chars)
    cut = cut if cut > 0 else max_chars
    rest = text[cut:].count("\n")
    return (text[:cut] + f"\n[… {rest} more lines. Call browser_read with find=\"some words\" to see "
            "the part of the page you need, e.g. a product's name]", True)
