"""Phase 13 — Projects as a locked coding agent: workspace-bound code tools
(read-before-edit, unique edits, change log + revert, checks, git), the build /
plan behaviour trees, crew personas, and the room lock in the agent loop."""
from __future__ import annotations

import shutil
import subprocess

import pytest

from namma_agent.core import coding_tree, rooms
from namma_agent.core.delegation import persona_manner
from namma_agent.core.interactive import set_current_session, set_current_workspace
from namma_agent.core.memory import Database
from namma_agent.core.providers.base import LLMResponse, Provider
from namma_agent.core.tools import ToolRegistry
from namma_agent.service import NammaAgentService


class _Silent(Provider):
    name = "silent"

    def __init__(self):
        super().__init__(model="silent")
        self.seen = []

    def is_available(self):
        return True

    def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
        self.seen.append({"messages": messages, "tools": [t["name"] for t in tools or []]})
        return LLMResponse(content="ok", tool_calls=[], usage={})


@pytest.fixture()
def proj(tmp_path, monkeypatch):
    monkeypatch.setenv("NAMMA_DATA_DIR", str(tmp_path / "data"))
    ws = tmp_path / "app"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "main.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (ws / "pyproject.toml").write_text("[tool.ruff]\n", encoding="utf-8")
    prov = _Silent()
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=prov,
                            registry=ToolRegistry(), db=Database(":memory:"))
    svc.auto_title = lambda _sid: None
    p = svc.db.create_project("App")
    svc.db.set_project_workspace(p["id"], str(ws))
    sid = svc.db.create_session_in(project_id=p["id"])
    set_current_session(sid)
    set_current_workspace(None)
    return svc, p, sid, ws, prov


def test_paths_cannot_escape_the_workspace(proj):
    svc, _p, _sid, _ws, _ = proj
    r = svc.registry.execute("code_read", {"path": "../secret.txt"})
    assert not r.ok and "outside the project workspace" in r.error


def test_edit_requires_a_read_and_a_unique_match(proj):
    svc, _p, sid, ws, _ = proj
    r = svc.registry.execute("code_edit", {"path": "src/main.py", "old_string": "a - b",
                                           "new_string": "a + b"})
    assert not r.ok and "code_read" in r.error
    read = svc.registry.execute("code_read", {"path": "src/main.py"})
    assert read.ok and "1\tdef add" in read.content
    r = svc.registry.execute("code_edit", {"path": "src/main.py", "old_string": "a",
                                           "new_string": "x"})
    assert not r.ok and "matches" in r.error
    r = svc.registry.execute("code_edit", {"path": "src/main.py", "old_string": "a - b",
                                           "new_string": "a + b"})
    assert r.ok and "+    return a + b" in r.content
    assert "a + b" in (ws / "src" / "main.py").read_text(encoding="utf-8")


def test_change_log_diff_and_revert(proj):
    from namma_agent.core.coding_tools import change_diffs, revert_change
    svc, _p, sid, ws, _ = proj
    svc.registry.execute("code_write", {"path": "src/new.py", "content": "X = 1\n"})
    diffs = change_diffs(sid)
    assert diffs[0]["path"] == "src/new.py" and diffs[0]["created"] and diffs[0]["added"] == 1
    assert revert_change(sid, "src/new.py")["ok"]
    assert not (ws / "src" / "new.py").exists()


def test_glob_grep_tree_and_detected_checks(proj):
    svc, _p, _sid, _ws, _ = proj
    assert "src/main.py" in svc.registry.execute("code_glob", {"pattern": "**/*.py"}).content
    assert "src/main.py:2:" in svc.registry.execute("code_grep", {"pattern": "return"}).content
    assert "main.py" in svc.registry.execute("code_tree", {}).content
    info = svc.registry.execute("project_instructions", {})
    assert info.ok and "python" in info.content and "No AGENTS.md" in info.content


def test_no_workspace_gives_a_clear_error(tmp_path):
    svc = NammaAgentService(config={"persona": "core", "conversation": {}}, provider=_Silent(),
                            registry=ToolRegistry(), db=Database(":memory:"))
    p = svc.db.create_project("Empty")
    set_current_session(svc.db.create_session_in(project_id=p["id"]))
    set_current_workspace(None)
    r = svc.registry.execute("code_tree", {})
    assert not r.ok and "no workspace folder" in r.error
    out = coding_tree.plan_turn(agent_id="faber", text="build it", session_id=svc.db.create_session_in(
        project_id=p["id"]), db=svc.db)
    assert out.branch == "build.no_workspace"


def test_undo_is_done_by_the_tree_itself(proj):
    svc, _p, sid, ws, _ = proj
    svc.registry.execute("code_write", {"path": "notes.txt", "content": "hi"})
    events = []
    out = coding_tree.plan_turn(agent_id="faber", text="/undo", session_id=sid, db=svc.db,
                                emit=lambda e, p: events.append(e))
    assert out.branch == "build.undo" and out.tools == set()
    assert not (ws / "notes.txt").exists() and "tool_finished" in events


def test_unverified_edits_and_slash_commands(proj):
    svc, _p, sid, _ws, _ = proj
    svc.registry.execute("code_write", {"path": "a.py", "content": "x=1\n"})
    out = coding_tree.plan_turn(agent_id="faber", text="now add docs", session_id=sid, db=svc.db)
    assert out.branch == "build.unverified" and "code_check" in out.note
    assert coding_tree.plan_turn(agent_id="faber", text="/review", session_id=sid,
                                 db=svc.db).branch == "build.review"
    assert coding_tree.plan_turn(agent_id="faber", text="/init", session_id=sid,
                                 db=svc.db).branch == "build.init"
    out = coding_tree.plan_turn(agent_id="mensor", text="ok implement it", session_id=sid, db=svc.db)
    assert out.branch == "plan.wants_build"


def test_save_plan_writes_into_the_workspace(proj):
    svc, p, _sid, ws, _ = proj
    r = svc.registry.execute("save_plan", {"title": "Fix add", "markdown": "1. change - to + in add()\n2. add a regression test for it"})
    assert r.ok and list((ws / ".namma" / "plans").glob("*fix-add.md"))
    assert svc.db.project_agent(p["id"])["last_plan"]["title"] == "Fix add"


@pytest.mark.skipif(not shutil.which("git"), reason="git not installed")
def test_git_tools(proj):
    svc, _p, _sid, ws, _ = proj
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    st = svc.registry.execute("git_status", {})
    assert st.ok and "src/" in st.content


def test_crew_personas_resolve_through_delegation():
    m = persona_manner("censor")
    assert m["name"] == "Censor" and m["dos"]
    with pytest.raises(ValueError):
        persona_manner("not-a-persona-xyz")


def test_a_project_turn_runs_locked_as_faber_or_mensor(proj):
    svc, _p, sid, _ws, prov = proj
    svc.run_turn("look around", sid, mode="chat")
    first = prov.seen[-1]
    assert "You are FABER" in first["messages"][0]["content"]
    assert "code_edit" in first["tools"] and "set_lesson_objectives" not in first["tools"]
    assert "[build planner:" in first["messages"][-1]["content"]
    svc.run_turn("plan it", sid, mode="plan")
    plan = prov.seen[-1]
    assert "You are MENSOR" in plan["messages"][0]["content"]
    assert "code_edit" not in plan["tools"] and "save_plan" in plan["tools"]


def test_rooms_toggle_off_restores_the_general_agent(proj):
    svc, _p, sid, _ws, prov = proj
    svc.agent.rooms_enabled = False
    svc.run_turn("hello", sid)
    assert "You are FABER" not in prov.seen[-1]["messages"][0]["content"]
    assert rooms.resolve(svc.db, sid) == "faber"


# ── room routing banners (normal chats) ─────────────────────────────────────

def test_routing_detects_learning_and_project_behaviour():
    from namma_agent.core import routing
    hit = routing.classify("teach me how recursion works step by step")
    assert hit["target"] == "learning" and "recursion" in hit["label"]
    hit = routing.classify("build me a todo app with a REST api",
                           ["it should use my repo's existing package.json"])
    assert hit["target"] == "projects"
    assert routing.classify("what's the weather in Paris?") is None
    # Sustained behaviour across turns tips it, one stray "what is" does not.
    assert routing.classify("what is a monad?") is None
    assert routing.classify("why does it need bind?",
                            ["what is a monad?", "how does return work?", "explain it step by step"])


def test_route_suggestion_fires_once_per_chat(proj):
    svc, _p, _sid, _ws, _prov = proj
    events = []
    sid = svc.db.create_session()
    svc.run_turn("teach me how recursion works step by step", sid, sink=lambda e, p: events.append((e, p)))
    svc.run_turn("teach me more about recursion, explain it like I'm five", sid,
                 sink=lambda e, p: events.append((e, p)))
    hits = [p for e, p in events if e == "route_suggestion"]
    assert len(hits) == 1 and hits[0]["target"] == "learning"


def test_rooms_api(proj, tmp_path):
    from fastapi.testclient import TestClient

    from namma_agent.server.api import create_app
    svc, p, sid, ws, _prov = proj
    client = TestClient(create_app(svc))
    cat = client.get("/api/rooms/catalog").json()
    assert {a["id"] for a in cat["agents"]} == {"magister", "paedagogus", "interpres", "faber", "mensor"}
    info = client.get(f"/api/projects/{p['id']}/agent").json()
    assert info["exists"] and "python" in info["stack"]
    r = client.post(f"/api/projects/{p['id']}/agent", json={"checks": {"test": "pytest -q"}})
    assert r.json()["checks"] == {"test": "pytest -q"}
    assert client.post(f"/api/projects/{p['id']}/agent",
                       json={"workspace": str(tmp_path / "nope")}).status_code == 400
    svc.registry.execute("code_write", {"path": "x.py", "content": "y = 2\n"})
    ch = client.get(f"/api/sessions/{sid}/changes").json()["changes"]
    assert ch[0]["path"] == "x.py"
    assert client.post(f"/api/sessions/{sid}/changes/revert", json={"path": "x.py"}).json()["ok"]
    hist = client.get(f"/api/sessions/{sid}").json()
    assert hist["room"]["role"] == "Faber"


def test_detect_stack_finds_tests_in_a_plain_python_folder(tmp_path):
    """2026-11-30 launch recording: pricing.py + test_pricing.py (unittest, no
    pyproject) got no test command, so the coding agent's /test had nothing to run."""
    import subprocess
    import sys

    from namma_agent.core.coding_tools import detect_stack
    (tmp_path / "pricing.py").write_text("def double(x):\n    return x * 3\n", encoding="utf-8")
    (tmp_path / "test_pricing.py").write_text(
        "import unittest\nfrom pricing import double\n\n"
        "class T(unittest.TestCase):\n    def test_double(self):\n        self.assertEqual(double(2), 4)\n",
        encoding="utf-8")
    info = detect_stack(str(tmp_path))
    assert "python" in info["stack"]
    cmd = info["checks"]["test"]
    assert cmd == "python -m unittest discover -q"
    # ...and that command really runs the suite (and sees the bug).
    r = subprocess.run([sys.executable, *cmd.split()[1:]], cwd=tmp_path, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode != 0 and "test_double" in (r.stdout + r.stderr)


def test_detect_stack_prefers_pytest_when_the_tests_use_it(tmp_path):
    from namma_agent.core.coding_tools import detect_stack
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_app.py").write_text("import pytest\n\ndef test_x():\n    assert True\n", encoding="utf-8")
    assert detect_stack(str(tmp_path))["checks"]["test"] == "python -m pytest -q"
    (tmp_path / "notes.txt").write_text("no code", encoding="utf-8")
    assert detect_stack(str(tmp_path / "tests"))["stack"] == ["python"]   # test files alone are python


def test_doom_loop_guard_warns_at_3_and_refuses_at_4(proj):
    from namma_agent.core.providers.base import ToolCall

    svc, _p, sid, _ws, _ = proj

    class _RepeatingProvider(Provider):
        name = "repeating"

        def __init__(self):
            super().__init__(model="repeating")
            self.step = 0
            self.messages_seen = []

        def is_available(self):
            return True

        def generate(self, messages, tools=None, stream=False, on_token=None, on_thinking=None):
            self.messages_seen.append(list(messages))
            self.step += 1
            if self.step <= 4:
                return LLMResponse(
                    content="",
                    tool_calls=[ToolCall(id=f"c{self.step}", name="code_read",
                                         args={"path": "src/main.py"})],
                    usage={},
                )
            return LLMResponse(content="Stopped repeating.", tool_calls=[], usage={})

    prov = _RepeatingProvider()
    svc.agent.provider = prov
    events = []
    res = svc.agent.process_turn(
        "read main", sid,
        emit=lambda et, pl: events.append((et, pl)),
    )
    assert res.content == "Stopped repeating."
    started = [pl for et, pl in events if et == "tool_started" and pl["tool"] == "code_read"]
    finished = [pl for et, pl in events if et == "tool_finished" and pl["tool"] == "code_read"]
    planner_events = [pl for et, pl in events if et == "planner" and pl.get("branch") == "build.doom_loop"]
    assert len(started) == 4
    assert len(planner_events) == 1
    assert finished[2]["ok"] is True
    assert finished[3]["ok"] is False
    assert "blocked: repeated identical tool call" in finished[3]["summary"]
    assert any("Stop repeating the same call" in str(m.get("content", "")) for m in prov.messages_seen[3])
    assert any("Doom-loop guard" in str(m.get("content", "")) for m in prov.messages_seen[4])
