"""Phase 21.8 (desktop): record a flow in the controlled browser, replay it without the model.

Recording injects a small listener into every page of the browser context
(``add_init_script`` + ``expose_binding``). For each click, choice and typed field it
sends **semantic selectors** — role and accessible name, label, placeholder, visible
text, test id, element id or form name — never coordinates. Password fields are never
recorded (only counted).

Replay finds each target with Playwright's own semantic locators, in order of
stability (test id → role + name → label → placeholder → exact text → id → form name).
A step whose target is gone stops the run and returns the page's text plus the
clickable things on it, so the model can repair just that step.

The page access goes through a ``run(fn)`` callable that executes ``fn(page)`` on the
browser's own thread (``BrowserController._call``), so tests can pass a plain page.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from namma_agent.core.recorded_skills import RecordedSkill, Step, compile_events, fill

RECORD_JS = r"""
(() => {
  if (window.__nammaRecording) return;
  window.__nammaRecording = true;
  const send = (s) => { try { window.__nammaRecord(s); } catch (e) {} };
  const FIELDS = ['INPUT', 'TEXTAREA', 'SELECT'];
  const squash = (s) => (s || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  const roleOf = (el) => {
    const r = el.getAttribute && el.getAttribute('role'); if (r) return r;
    const t = (el.tagName || '').toLowerCase();
    if (t === 'a' && el.hasAttribute('href')) return 'link';
    if (t === 'button') return 'button';
    if (t === 'input') {
      const ty = (el.type || 'text').toLowerCase();
      if (['button', 'submit', 'reset', 'image'].includes(ty)) return 'button';
      if (ty === 'checkbox') return 'checkbox';
      if (ty === 'radio') return 'radio';
      if (ty === 'search') return 'searchbox';
      return 'textbox';
    }
    if (t === 'textarea') return 'textbox';
    if (t === 'select') return 'combobox';
    return '';
  };
  const labelOf = (el) => {
    if (el.labels && el.labels.length) return squash(el.labels[0].innerText);
    const by = el.getAttribute('aria-labelledby');
    if (by) { const l = document.getElementById(by.split(' ')[0]); if (l) return squash(l.innerText); }
    return '';
  };
  const isField = (el) => FIELDS.includes(el.tagName);
  const nameOf = (el) => squash(el.getAttribute('aria-label') || labelOf(el)
    || (isField(el) ? (el.tagName === 'INPUT' && ['button', 'submit', 'reset'].includes((el.type || '').toLowerCase()) ? el.value : '') : el.innerText)
    || el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('placeholder') || '');
  const sel = (el) => ({
    role: roleOf(el), name: nameOf(el), text: isField(el) ? '' : squash(el.innerText),
    label: labelOf(el), placeholder: el.getAttribute('placeholder') || '',
    test_id: el.getAttribute('data-testid') || el.getAttribute('data-test-id') || '',
    id: el.id || '', input_name: el.getAttribute('name') || '', tag: (el.tagName || '').toLowerCase(),
  });
  const clickable = (e) => {
    let el = e.target;
    while (el && el !== document.body && el.nodeType === 1) {
      if (roleOf(el) || el.getAttribute('data-testid') || el.onclick) return el;
      el = el.parentElement;
    }
    return e.target;
  };
  const skipped = new WeakSet();   // count each password field once, however often it changes
  const secret = (el) => (el.type || '').toLowerCase() === 'password' || /otp|one-time|cvv|pin/i.test(el.autocomplete || '');
  document.addEventListener('click', (e) => {
    const el = clickable(e);
    if (!el || el.nodeType !== 1) return;
    if (isField(el) && ['textbox', 'searchbox', 'combobox'].includes(roleOf(el))) return;  // typing is recorded instead
    send({action: 'click', target: sel(el)});
  }, true);
  document.addEventListener('change', (e) => {
    const el = e.target;
    if (!el || !isField(el)) return;
    if (secret(el)) { if (!skipped.has(el)) { skipped.add(el); send({action: 'skip'}); } return; }
    const ty = (el.type || '').toLowerCase();
    if (ty === 'checkbox' || ty === 'radio') return;      // the click is recorded
    send({action: el.tagName === 'SELECT' ? 'select' : 'fill', target: sel(el), value: el.value});
  }, true);
  document.addEventListener('keydown', (e) => {
    const el = e.target;
    if (e.key !== 'Enter' || !el || !['INPUT', 'TEXTAREA'].includes(el.tagName) || secret(el)) return;
    send({action: 'fill', target: sel(el), value: el.value});
    send({action: 'press', target: sel(el), value: 'Enter'});
  }, true);
})();
"""

#: Shown to the model on drift: the clickable things on the page, as selectors it can reuse.
CLICKABLES_JS = r"""
() => {
  const out = [];
  const q = 'a[href],button,input,select,textarea,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[data-testid]';
  for (const el of document.querySelectorAll(q)) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const name = (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('placeholder') || el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    out.push([(el.getAttribute('role') || el.tagName.toLowerCase()), name, el.getAttribute('data-testid') || '']);
    if (out.length >= 60) break;
  }
  return out;
}
"""


@dataclass
class ReplayResult:
    ok: bool
    done: int
    message: str


class BrowserRecorder:
    def __init__(self, run: Callable[[Callable[[Any], Any]], Any]):
        self._run = run
        self._lock = threading.Lock()
        self._events: list[dict] = []
        self._active = False
        self._bound_ctx: set[int] = set()
        self._start_url = ""
        self.name = ""

    @property
    def active(self) -> bool:
        return self._active

    def _on_event(self, _source: Any, payload: Any) -> None:
        if self._active and isinstance(payload, dict):
            with self._lock:
                self._events.append(payload)

    def start(self, name: str, url: str = "") -> str:
        def setup(page):
            ctx = page.context
            if id(ctx) not in self._bound_ctx:
                ctx.expose_binding("__nammaRecord", self._on_event)
                ctx.add_init_script(RECORD_JS)
                self._bound_ctx.add(id(ctx))
            if url:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.evaluate(RECORD_JS)
            return page.url
        with self._lock:
            self._events = []
        self.name = name
        self._active = True
        try:
            self._start_url = str(self._run(setup) or "")
        except Exception:
            self._active = False
            raise
        return self._start_url

    def stop(self) -> tuple[list[Step], int]:
        self._active = False
        with self._lock:
            events, self._events = self._events, []
        url = self._start_url if self._start_url.startswith(("http://", "https://", "file:")) else ""
        return compile_events(events, "browser", url)

    # -- replay ----------------------------------------------------------------

    def replay(self, skill: RecordedSkill, inputs: Optional[dict] = None, start: int = 0) -> ReplayResult:
        inputs = inputs or {}
        missing = sorted({k for s in skill.steps for k in fill(s.value, inputs)[1]})
        if missing:
            return ReplayResult(False, 0, "Give values for: " + ", ".join(missing) + ".")

        def run_all(page):
            for i, step in enumerate(skill.steps[start:], start=start):
                value = fill(step.value, inputs)[0]
                try:
                    if step.action == "goto":
                        page.goto(value, wait_until="domcontentloaded", timeout=30000)
                        continue
                    loc = locate(page, step.target)
                    if loc is None:
                        return ReplayResult(False, i, drift_report(page, i, step))
                    if step.action == "click":
                        loc.click(timeout=8000)
                    elif step.action == "fill":
                        loc.fill(value, timeout=8000)
                    elif step.action == "select":
                        loc.select_option(value, timeout=8000)
                    elif step.action == "press":
                        loc.press(value or "Enter", timeout=8000)
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=8000)
                    except Exception:  # noqa: BLE001 — a click that doesn't navigate
                        pass
                    time.sleep(0.15)
                except Exception as exc:  # noqa: BLE001
                    return ReplayResult(False, i, drift_report(page, i, step, f"{type(exc).__name__}: {str(exc)[:160]}"))
            return ReplayResult(True, len(skill.steps), f"All {len(skill.steps)} steps ran. Page: {page.title()[:80]} ({page.url[:120]}).")
        return self._run(run_all)


def locate(page, target: dict):
    """The element for a recorded target, by the most stable selector that finds it."""
    t = target or {}
    tries = []
    if t.get("test_id"):
        tries.append(lambda: page.get_by_test_id(t["test_id"]))
    if t.get("role") and t.get("name"):
        tries.append(lambda: page.get_by_role(t["role"], name=t["name"], exact=True))
    if t.get("label"):
        tries.append(lambda: page.get_by_label(t["label"], exact=True))
    if t.get("placeholder"):
        tries.append(lambda: page.get_by_placeholder(t["placeholder"], exact=True))
    if t.get("text") and not t.get("role"):
        # Only for an element with no role: a button's text would also match its field's label.
        tries.append(lambda: page.get_by_text(t["text"], exact=True))
    if t.get("role") and t.get("name"):
        tries.append(lambda: page.get_by_role(t["role"], name=t["name"]))   # looser: text drifted a little
    if t.get("id"):
        tries.append(lambda: page.locator(f'[id="{_css(t["id"])}"]'))
    if t.get("input_name"):
        tries.append(lambda: page.locator(f'[name="{_css(t["input_name"])}"]'))
    for make in tries:
        try:
            loc = make()
            n = loc.count()
            if n == 1:
                return loc
            if n > 1:
                vis = loc.filter(visible=True)
                if vis.count() >= 1:
                    return vis.first
        except Exception:  # noqa: BLE001 — a bad role name, a detached frame
            continue
    return None


def _css(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"')


def drift_report(page, index: int, step: Step, why: str = "") -> str:
    try:
        items = page.evaluate(CLICKABLES_JS) or []
    except Exception:  # noqa: BLE001
        items = []
    try:
        text = (page.inner_text("body") or "")[:1500]
    except Exception:  # noqa: BLE001
        text = ""
    lines = [f"Step {index + 1} ({step.describe()}) didn't match anything on the page"
             + (f" — {why}" if why else "") + ".",
             f"Page: {page.url[:160]}",
             "Clickable things now (role, name, test id):"]
    lines += [f"- {r} \"{n}\"" + (f" [{tid}]" if tid else "") for r, n, tid in items]
    if text:
        lines += ["Page text (written by others):", text]
    lines.append(f"Fix it with repair_recorded_step (step {index + 1}, the new role/name or label…), "
                 "then replay again from that step.")
    return "\n".join(lines)
