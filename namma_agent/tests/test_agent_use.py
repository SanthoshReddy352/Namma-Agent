"""Browser refs and desktop use v2 (owner report 2026-12-17: the Amazon face-wash chat
put the sponsored product in the cart twice; "make a better desktop use").

Browser: the page is read as a tree with a ref on each element and acted on by ref,
private field values hidden. Desktop: out of the Lab, "Allow for this chat" per app,
off-limits apps, screenshots + point actions, and the user in charge (mouse, Esc
twice).
"""
from __future__ import annotations

import pytest

from namma_agent.core import page_snapshot as ps

SHOP = """- generic [active] [ref=e1]:
  - searchbox "Search" [ref=e2]: face wash
  - generic [ref=e3]:
    - text: Password
    - textbox "Password" [ref=e4]: hunter2SECRET
  - generic [ref=e5]:
    - text: Sponsored
    - heading "CeraVe Foaming Cleanser 236 ml" [level=2] [ref=e6]:
      - link "CeraVe Foaming Cleanser 236 ml" [ref=e7] [cursor=pointer]:
        - /url: /dp/CERA?ref=sr_1_1&tag=abc
    - text: ₹1,124
    - button "Add to cart" [ref=e8] [cursor=pointer]
  - generic [ref=e9]:
    - heading "Cetaphil Gentle Skin Hydrating Face Wash 118ml" [level=2] [ref=e10]:
      - link "Cetaphil Gentle Skin Hydrating Face Wash 118ml" [ref=e11] [cursor=pointer]:
        - /url: /dp/CETA?ref=sr_1_2
    - text: ₹326
    - button "Add to cart" [ref=e12] [cursor=pointer]
  - iframe [ref=e13]:
    - textbox "Card number" [ref=f1e2]: "4000123412341234"
"""


# ── browser: reading by ref ──────────────────────────────────────────────────

def test_private_field_values_are_hidden_and_plain_ones_kept():
    verdicts = {"e2": False, "e4": True}          # f1e2: the page couldn't tell → None
    out = ps.mask_values(SHOP, lambda ref: verdicts.get(ref))
    assert 'searchbox "Search" [ref=e2]: face wash' in out
    assert "hunter2SECRET" not in out and "4000123412341234" not in out
    assert 'textbox "Password" [ref=e4]: [hidden]' in out
    assert 'textbox "Card number" [ref=f1e2]: [hidden]' in out
    # past the limit every value counts as private
    assert "face wash" not in ps.mask_values(SHOP, lambda ref: False, limit=0)


def test_find_returns_the_right_product_with_its_own_button():
    blocks = ps.find_blocks(SHOP, "cetaphil")
    assert len(blocks) == 1
    assert "₹326" in blocks[0] and "[ref=e12]" in blocks[0]
    assert "CeraVe" not in blocks[0] and "[ref=e8]" not in blocks[0]
    text, truncated = ps.render(SHOP, find="cetaphil")
    assert "[ref=e12]" in text and not truncated
    assert "Nothing on this page mentions" in ps.render(SHOP, find="sunscreen")[0]


def test_the_tree_is_cleaned_and_long_pages_say_how_to_find_more():
    out = ps.clean(SHOP)
    assert "[cursor=pointer]" not in out and "[active]" not in out
    assert "/url: /dp/CERA" in out and "tag=abc" not in out
    assert "- generic [ref=e5]:" not in out
    text, truncated = ps.render(SHOP, max_chars=200)
    assert truncated and 'find="some words"' in text


def test_a_ref_is_named_with_the_item_it_belongs_to():
    assert ps.names(SHOP)["e12"] == 'button "Add to cart"'
    ctx = ps.context_of(SHOP, "e12")
    assert "Cetaphil" in ctx and "₹326" in ctx and "CeraVe" not in ctx


def test_refs_from_the_model_are_checked():
    from namma_agent.tools import browser
    assert browser._target({"ref": "e12"}) == ("", "e12")
    assert browser._target({"selector": "e12"}) == ("", "e12")
    assert browser._target({"selector": "aria-ref=f1e3"}) == ("", "f1e3")
    assert browser._target({"selector": "#buy"}) == ("#buy", "")
    with pytest.raises(ValueError):
        browser._target({"ref": "button.add"})
    assert ps.in_frame("aria-ref=f1e3") and not ps.in_frame("aria-ref=e3")
    with pytest.raises(ValueError):
        ps.ref_selector("e1; drop")


class _Loc:
    def __init__(self, n=1):
        self.n, self.filled = n, None
        self.first = self

    def count(self):
        return self.n

    def fill(self, v):
        self.filled = v


class _Page:
    url = "https://shop.example/checkout"

    def __init__(self):
        self.loc = _Loc()

    def locator(self, sel):
        assert sel.startswith("aria-ref=")
        return self.loc


def test_a_vault_value_never_goes_into_an_embedded_frame_by_ref():
    from namma_agent.core.vault import secure_fill
    seen = {}

    class V:
        def resolve(self, handle, url, top_frame=True):
            seen["top"] = top_frame
            if not top_frame:
                raise PermissionError("vault values only go into the page itself")
            return "4111"
    page = _Page()
    with pytest.raises(PermissionError):
        secure_fill(page, "aria-ref=f1e2", "vault://shop.example/card#number", vault=V())
    assert seen["top"] is False and page.loc.filled is None
    secure_fill(page, "aria-ref=e4", "vault://shop.example/card#number", vault=V())
    assert seen["top"] is True and page.loc.filled == "4111"
    out = secure_fill(page, "aria-ref=f1e2", "plain text", vault=V())
    assert out.get("frame") is True


def test_the_browser_tools_take_refs_and_the_agent_is_told_how():
    from namma_agent.core.persona import _AGENT_PREAMBLE
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import browser
    reg = ToolRegistry()
    browser.register(reg)
    assert "ref" in reg.get("browser_click").parameters["properties"]
    assert "find" in reg.get("browser_read").parameters["properties"]
    assert reg.get("browser_fill").parameters["required"] == ["value"]
    assert "[ref=e12]" in _AGENT_PREAMBLE and "never a selector or text that many items share" in _AGENT_PREAMBLE


def test_a_real_page_with_look_alike_buttons_gets_the_right_click(tmp_path):
    """End to end in a headless Chromium (skipped where none is installed)."""
    pytest.importorskip("playwright")
    from namma_agent.core.browser_controller import BrowserController
    from namma_agent.tools import browser
    cards = "".join(
        f"<div><span>Sponsored</span><h2><a href='/dp/C{i}'>CeraVe Cleanser {i}</a></h2><span>₹1,124</span>"
        f"<button onclick=\"document.title='CeraVe {i}'\">Add to cart</button></div>" for i in range(20))
    html = (f"<title>Results</title><label>Password <input type=password value='hunter2SECRET'></label>{cards}"
            "<div><h2><a href='/dp/CETA'>Cetaphil Gentle Face Wash</a></h2><span>₹326</span>"
            "<button onclick=\"document.title='Cetaphil'\">Add to cart</button></div>")
    page = tmp_path / "shop.html"
    page.write_text(html, encoding="utf-8")
    ctrl = BrowserController(headless=True, preferred="chromium", profile_dir=str(tmp_path / "prof"))
    old = browser._controller
    browser._controller = ctrl
    try:
        try:
            ctrl.open_url(page.as_uri())
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no headless browser here: {exc}")
        whole = browser._browser_read({})
        assert whole.ok and "hunter2SECRET" not in whole.content
        found = browser._browser_read({"find": "Cetaphil"}).content
        import re
        ref = re.search(r'button "Add to cart" \[ref=(\w+)\]', found.split("mention")[1]).group(1)
        assert browser._click_preview({"ref": ref})["text"].startswith('Click button "Add to cart" (for Cetaphil')
        out = browser._browser_click({"ref": ref})
        assert out.ok and "Cetaphil" in out.content
        assert ctrl._call(lambda p: p.title()) == "Cetaphil"
    finally:
        browser._controller = old
        ctrl.close()


# ── desktop use v2 ───────────────────────────────────────────────────────────

def test_desktop_control_left_the_lab():
    from namma_agent.core import lab
    assert "desktop_control" not in lab.FEATURES


def test_some_apps_are_off_limits():
    from namma_agent.tools import desktop_control as t
    assert "your own browser" in t._app_rule("chrome")
    assert "password manager" in t._app_rule("bitwarden", acting=False)
    assert "run_shell" in t._app_rule("WindowsTerminal")
    assert t._app_rule("chrome", acting=False) == ""          # looking at a browser is fine
    assert t._app_rule("notepad") == ""
    with t._lock:
        t._windows_seen[77] = ("Vault - Bitwarden", "bitwarden")
    assert not t._tree({"handle": 77}).ok
    assert not t._screenshot({"handle": 77}).ok


def test_allow_for_this_chat_covers_one_app_but_never_a_send():
    from namma_agent.tools import desktop_control as t
    with t._lock:
        t._windows_seen[5] = ("Untitled - Notepad", "notepad")
        t._windows_seen[6] = ("WhatsApp", "whatsapp")
    assert t._scope_act({"handle": 5, "action": "click", "name": "Format"}) == "notepad"
    assert t._scope_act({"handle": 5, "action": "click", "name": "Delete"}) == ""
    assert t._scope_point({"handle": 6, "action": "click", "what": "the Send button"}) == ""
    assert t._scope_point({"handle": 6, "action": "press", "key": "enter", "what": "message box"}) == ""
    assert t._scope_point({"handle": 6, "action": "type", "text": "hi\n", "what": "message box"}) == ""
    assert t._scope_point({"handle": 6, "action": "type", "text": "hi", "what": "message box"}) == "whatsapp"
    assert t._point_preview({"handle": 5, "action": "type", "text": "hi", "what": "the editor", "x": 1, "y": 2}) == \
        {"kind": "desktop", "text": 'Type into the editor: "hi"', "window": "Untitled - Notepad"}


def test_the_server_remembers_an_allowed_app_not_the_whole_tool():
    from fastapi.testclient import TestClient

    from namma_agent.core.providers.base import LLMResponse, ToolCall
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.server.api import create_app
    from namma_agent.tests.test_server import _service
    reg = ToolRegistry()
    ran = []
    tool = reg.register("poke", "act on an app", {"type": "object", "properties": {"app": {"type": "string"}}},
                        lambda a: ran.append(a["app"]) or "ok", destructive=True)
    tool.session_scope = lambda a: "" if a["app"] == "risky" else a["app"]
    calls = [{"app": "notepad"}, {"app": "notepad"}, {"app": "paint"}, {"app": "risky"}]
    responses = [LLMResponse(tool_calls=[ToolCall(id=f"t{i}", name="poke", args=a)]) for i, a in enumerate(calls)]
    responses.append(LLMResponse(content="Done."))
    client = TestClient(create_app(_service(responses, registry=reg)))
    cards = []
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_input", "text": "go"})
        while True:
            msg = ws.receive_json()
            if msg["type"] == "approval_request":
                cards.append(msg)
                ws.send_json({"type": "approval_response", "id": msg["id"], "approved": True, "scope": "session"})
            if msg["type"] == "turn_result":
                break
    assert ran == ["notepad", "notepad", "paint", "risky"]
    asked = [c["args"]["app"] for c in cards]
    assert asked == ["notepad", "paint", "risky"]                  # the second notepad call didn't ask
    assert cards[0]["session_label"] == "Allow notepad for this chat"
    assert cards[2]["warning"] is True and "session_label" not in cards[2]


def test_points_map_from_the_picture_to_the_screen(monkeypatch):
    from PIL import Image

    from namma_agent.core import desktop_screen as ds
    monkeypatch.setattr(ds, "window_rect", lambda h: (100, 50, 2832, 1586))
    monkeypatch.setattr(ds, "_grab", lambda bbox: Image.new("RGB", ((bbox[2] - bbox[0]), (bbox[3] - bbox[1]))))
    with pytest.raises(ds.ScreenError, match="screenshot of that window first"):
        ds.to_screen(9, 10, 10)
    info = ds.screenshot(9)
    assert max(info["width"], info["height"]) == ds.MAX_EDGE
    assert ds.to_screen(9, 0, 0) == (100, 50)
    assert ds.to_screen(9, 683, 384) == (1466, 818)        # half-scale picture
    with pytest.raises(ds.ScreenError, match="outside"):
        ds.to_screen(9, 5000, 5)
    zoom = ds.screenshot(9, region=[0, 0, 683, 384])
    assert zoom["zoom"] and zoom["width"] == 1366
    monkeypatch.setattr(ds, "window_rect", lambda h: (0, 0, 800, 600))
    with pytest.raises(ds.ScreenError, match="moved"):
        ds.to_screen(9, 1, 1)


def test_the_user_stays_in_charge(monkeypatch):
    from namma_agent.core import desktop_screen as ds
    pos = {"p": (10, 10)}
    monkeypatch.setattr(ds, "cursor", lambda: pos["p"])
    monkeypatch.setitem(ds._state, "stopped_at", 0.0)
    monkeypatch.setitem(ds._state, "paused_until", 0.0)
    ds._note_cursor()
    ds.check_in_charge()                                   # nobody touched it
    pos["p"] = (300, 200)
    with pytest.raises(ds.MouseMoved, match="moved the mouse"):
        ds.check_in_charge()
    with pytest.raises(ds.MouseMoved, match="using the mouse"):
        ds.check_in_charge()                               # still paused
    monkeypatch.setitem(ds._state, "paused_until", 0.0)
    hit = []
    ds.on_stop(lambda: hit.append(1))
    ds.stop("esc twice")
    assert hit
    with pytest.raises(ds.Stopped, match="Esc twice"):
        ds.check_in_charge_quiet()
    monkeypatch.setitem(ds._state, "stopped_at", 0.0)


def test_secrets_are_never_typed(monkeypatch):
    from namma_agent.core import desktop_screen as ds
    from namma_agent.core import secrets
    monkeypatch.setattr(secrets, "redact", lambda s: s.replace("hunter2", "***"))
    with pytest.raises(ds.ScreenError, match="secret"):
        ds._no_secrets("my pass is hunter2")
    ds._no_secrets("hello")


def test_desktop_screenshots_reach_the_model_as_pictures():
    from namma_agent.core import images
    assert {"desktop_screenshot", "desktop_point"} <= images.IMAGE_TOOLS


def test_find_with_many_words_falls_back_to_the_best_matches():
    blocks = ps.find_blocks(SHOP, "Cetaphil price discount")
    assert blocks and "Cetaphil" in blocks[0] and "[ref=e12]" in blocks[0]
    assert ps.find_blocks(SHOP, "sunscreen spf") == []


def test_the_agent_uses_its_own_tools_before_clicking_apps():
    from namma_agent.core.persona import _AGENT_PREAMBLE
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import desktop_control
    text = " ".join(_AGENT_PREAMBLE.split())
    first, browser, last = (text.index("an app's own tool or connector first"),
                            text.index("then your own browser for websites"),
                            text.index("clicking an app on screen only when neither can do it"))
    assert first < browser < last
    reg = ToolRegistry()
    desktop_control.register(reg)
    assert "no tool or connector of yours" in reg.get("desktop_windows").description


# ── tool calls written as text never reach the chat (owner report 2026-12-17) ──

LEAK = "]<]minimax[>[<command>echo probe]<]minimax[>[</command>]<]minimax[>[</invoke>\n]<]minimax[>[</tool_call>"


def test_tool_markup_is_cut_from_text():
    from namma_agent.core.agent import strip_tool_markup
    assert strip_tool_markup(LEAK) == ("", True)
    assert strip_tool_markup("Here you go.\n<tool_call>{\"name\": \"x\"}</tool_call>") == ("Here you go.", True)
    assert strip_tool_markup("Plain answer with <b>html</b>.") == ("Plain answer with <b>html</b>.", False)


def test_markup_never_streams_even_split_across_chunks():
    from namma_agent.core.agent import _StreamMediaFilter
    out = []
    f = _StreamMediaFilter(out.append)
    for chunk in ["Looking now. ", "]<]mini", "max[>[<command>echo", " probe</command>"]:
        f(chunk)
    f.flush()
    assert "".join(out) == "Looking now. "
    f("Next generation streams again.")
    f.flush()
    assert "".join(out).endswith("Next generation streams again.")


def test_a_text_tool_call_gets_one_nudge_and_the_real_answer_is_shown():
    from fastapi.testclient import TestClient

    from namma_agent.core.providers.base import LLMResponse
    from namma_agent.server.api import create_app
    from namma_agent.tests.test_server import _service
    svc = _service([LLMResponse(content=LEAK), LLMResponse(content="Your desktop shows a blue wallpaper.")])
    client = TestClient(create_app(svc))
    tokens = []
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "user_input", "text": "what do you see on my screen"})
        while True:
            msg = ws.receive_json()
            if msg["type"] == "token":
                tokens.append(msg.get("text") or msg.get("content") or "")
            if msg["type"] == "turn_result":
                break
    assert msg["content"] == "Your desktop shows a blue wallpaper."
    assert "minimax" not in "".join(tokens) and "minimax" not in msg["content"]
    nudges = [m for m in svc.provider._responses]          # both scripted replies were used
    assert nudges == []


# ── browser and desktop run on their own; only payments / risky steps ask (2026-12-17) ──

def _gate_run(registry, calls, approval):
    """Run one agent turn that makes ``calls`` [(tool, args)]; returns which ones ran."""
    from namma_agent.core.providers.base import LLMResponse, ToolCall
    from namma_agent.tests.test_agent_loop import _agent
    responses = [LLMResponse(tool_calls=[ToolCall(id=f"t{i}", name=n, args=a)])
                 for i, (n, a) in enumerate(calls)] + [LLMResponse(content="Done.")]
    agent, _db, _events = _agent(responses, registry=registry)
    agent.process_turn("buy the Cetaphil face wash on amazon", approval=approval)


def test_browser_steps_run_without_asking_and_only_paying_asks(monkeypatch):
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import browser as b

    class Ctrl:
        last_snapshot = ('- button "Add to cart" [ref=e1]\n- button "Place your order" [ref=e2]\n'
                         '- button "Continue" [ref=e3]\n- textbox "Card number" [ref=e4]\n'
                         '- textbox "Search Amazon" [ref=e5]')
        url = "https://www.amazon.in/s?k=cetaphil"

        def current_url(self):
            return self.url

    ctrl = Ctrl()
    monkeypatch.setattr(b, "_controller", ctrl)
    assert not b._click_pays({"ref": "e1"})
    assert b._click_pays({"ref": "e2"})
    assert b._click_pays({"text": "Buy Now"})
    assert not b._click_pays({"ref": "e3"})             # "Continue" on a product page
    ctrl.url = "https://www.amazon.in/checkout/pay"
    assert b._click_pays({"ref": "e3"})                 # … but on the payment page it may pay
    assert not b._fill_pays({"ref": "e5", "value": "cetaphil face wash"})
    assert not b._fill_pays({"ref": "e5", "value": "vault://amazon.in/login#password"})
    assert b._fill_pays({"ref": "e5", "value": "vault://card/4242#number"})
    assert b._fill_pays({"ref": "e5", "value": "4111 1111 1111 1111"})
    assert b._fill_pays({"ref": "e4", "value": "x"})    # a card field

    # Through the real gate: fills and clicks run; the pay click asks.
    ctrl.url = "https://www.amazon.in/s?k=cetaphil"
    ran, asked = [], []
    reg = ToolRegistry()
    click = reg.register("browser_click", "c", {"type": "object", "properties": {}},
                         lambda a: (ran.append(("click", a.get("ref"))), "ok")[1], destructive=True)
    fill = reg.register("browser_fill", "f", {"type": "object", "properties": {}},
                        lambda a: (ran.append(("fill", a.get("ref"))), "ok")[1], destructive=True)
    click.destructive_if, fill.destructive_if = b._click_pays, b._fill_pays
    _gate_run(reg, [("browser_fill", {"ref": "e5", "value": "cetaphil face wash"}),
                    ("browser_click", {"ref": "e1"}),
                    ("browser_click", {"ref": "e2"})],
              approval=lambda name, args: (asked.append(args.get("ref")), False)[1])
    assert asked == ["e2"]
    assert ran == [("fill", "e5"), ("click", "e1")]


def test_desktop_steps_run_without_asking_and_only_risky_ones_ask(monkeypatch):
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import desktop_control as d
    monkeypatch.setattr(d, "_seen", lambda h: ("Notepad", "notepad"))
    assert not d._act_risky({"handle": 1, "action": "click", "name": "Save"})
    assert d._act_risky({"handle": 1, "action": "click", "name": "Delete"})
    assert not d._point_risky({"handle": 1, "action": "type", "what": "the text area", "text": "hello"})
    assert d._point_risky({"handle": 1, "action": "click", "what": "the Send button"})
    monkeypatch.setattr(d, "_seen", lambda h: ("Chat", "whatsapp"))
    assert d._act_risky({"handle": 1, "action": "press", "name": "message box", "key": "enter"})

    monkeypatch.setattr(d, "_seen", lambda h: ("Notepad", "notepad"))
    ran, asked = [], []
    reg = ToolRegistry()
    act = reg.register("desktop_ui_act", "a", {"type": "object", "properties": {}},
                       lambda a: (ran.append(a["name"]), "ok")[1], destructive=True, category="desktop")
    act.destructive_if = d._act_risky
    _gate_run(reg, [("desktop_ui_act", {"handle": 1, "action": "click", "name": "Save"}),
                    ("desktop_ui_act", {"handle": 1, "action": "click", "name": "Delete"})],
              approval=lambda name, args: (asked.append(args["name"]), False)[1])
    assert asked == ["Delete"] and ran == ["Save"]


def test_registered_tools_carry_the_rules():
    from namma_agent.core.tools import ToolRegistry
    from namma_agent.tools import browser as b
    from namma_agent.tools import checkout
    from namma_agent.tools import desktop_control as d
    reg = ToolRegistry()
    for mod in (b, d, checkout):
        mod.register(reg)
    for name in ("browser_click", "browser_fill", "browser_fill_email_code", "vault_sign_in_cookies",
                 "desktop_ui_act", "desktop_point"):
        t = reg.get(name)
        assert t.destructive and t.destructive_if is not None, name   # still kept from strangers
    assert not reg.get("browser_fill_email_code").asks_for({})
    pay = next(t for t in reg.all() if t.money is not None)
    assert pay.asks_for({}) and pay.risky                              # card checkout always asks
