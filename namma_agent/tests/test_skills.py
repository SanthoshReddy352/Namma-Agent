"""Tests for the skill system (procedural memory ported from hermes-agent)."""
from __future__ import annotations

import os

import pytest

from namma_agent.core.builtins import register_skill_tools
from namma_agent.core.skills import SkillStore, parse_frontmatter
from namma_agent.core.tools import ToolRegistry


def test_parse_frontmatter():
    fm, body = parse_frontmatter("---\nname: x\ndescription: hello\n---\n\n# Body\ntext")
    assert fm["name"] == "x"
    assert fm["description"] == "hello"
    assert "# Body" in body


def test_parse_frontmatter_none():
    fm, body = parse_frontmatter("# no frontmatter\njust text")
    assert fm == {}
    assert body.startswith("# no frontmatter")


def test_bundled_skills_discovered(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    names = {s.name for s in store.all()}
    # Seed skills that ship with Namma Agent.
    assert {"deep-research", "organize-files", "one-three-one-rule"} <= names


def test_render_includes_body(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    body = store.render("deep-research")
    assert body is not None
    assert "Procedure" in body
    assert body.startswith("# Skill: deep-research")


def test_render_unknown(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    assert store.render("does-not-exist") is None


def test_create_and_reload(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    skill = store.create("My Cool Skill", "when to use it", "# Body\nstep 1", category="test")
    assert skill.name == "my-cool-skill"
    assert skill.source == "user"
    assert (tmp_path / "skills" / "my-cool-skill" / "SKILL.md").exists()
    # Survives a reload (round-trips through disk).
    store.reload()
    assert store.get("my-cool-skill") is not None


def test_user_overrides_bundled(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    store.create("deep-research", "overridden", "# Overridden body")
    assert store.get("deep-research").source == "user"
    assert "Overridden body" in store.render("deep-research")


# The two real duplicate pairs from the user's catalog, verbatim — one skill
# saved twice because dedup only ever compared exact slugs.
_SHELL_A = ("windows-safe-shell",
            "Execute shell commands safely on Windows with proper syntax "
            "adaptation and pre-checks.")
_SHELL_B = ("robust-windows-shell",
            "Enhances shell command execution on Windows by providing procedures "
            "to ensure command compatibility, error handling, and avoidance of "
            "common pitfalls.")
_DELEGATE_A = ("delegate-task-completion",
               "Provides a framework for receiving, executing, and reporting "
               "delegated tasks to ensure all sub-tasks are addressed and "
               "results are delivered.")
_DELEGATE_B = ("robust-task-delegation",
               "A skill for effectively delegating and completing sub-tasks, "
               "particularly in research or agent roles, with built-in error "
               "handling and retry mechanisms to improve success rates.")


class _FakeEmbedder:
    """Stand-in for the Engram embedder. Vectors are one-hot over a topic, so
    two blurbs about the same topic score 1.0 and everything else 0.0 — enough
    to exercise the semantic branch without a live endpoint."""

    TOPICS = {"shell": ("shell", "windows", "command"),
              "delegate": ("delegat", "sub-task", "sub-tasks"),
              "draw": ("diagram", "excalidraw", "visual")}

    def __init__(self, up=True):
        self.up = up
        self.calls = 0

    def available(self):
        return self.up

    def embed(self, texts):
        self.calls += 1
        if not self.up:
            return None
        out = []
        for t in texts:
            low = (t or "").lower()
            out.append([1.0 if any(w in low for w in words) else 0.0
                        for words in self.TOPICS.values()])
        return out


def test_find_similar_semantic_catches_a_rename(tmp_path):
    # Word overlap cannot see that these two are the same skill (measured over
    # the real catalog it separated duplicates from unrelated skills by 0.03);
    # the embedding channel can.
    store = SkillStore(user_dir=tmp_path / "skills", embedder=_FakeEmbedder())
    store.create(*_DELEGATE_A, "# Body")
    hit = store.find_similar(*_DELEGATE_B)
    assert hit is not None and hit.name == "delegate-task-completion"
    assert store.find_similar(
        "backup-postgres",
        "Dump a Postgres database to a timestamped archive and verify it") is None


def test_find_similar_lexical_fallback_when_embeddings_are_down(tmp_path):
    down = _FakeEmbedder(up=False)
    store = SkillStore(user_dir=tmp_path / "skills", embedder=down)
    store.create(*_SHELL_A, "# Body")
    # The narrow offline rule still catches the obvious rename…
    hit = store.find_similar(*_SHELL_B)
    assert hit is not None and hit.name == "windows-safe-shell"
    # …and does not fire on a skill that merely shares a word.
    assert store.find_similar(
        "robust-task-delegation",
        "Delegate sub-tasks with error handling and retries") is None
    assert down.calls == 0          # circuit-broken channel is never called


def test_find_similar_exact_name_needs_no_embedder(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    store.create(*_SHELL_A, "# Body")
    assert store.find_similar("windows-safe-shell").name == "windows-safe-shell"
    # An exact name always matches — including a bundled skill, so a "new" skill
    # can never shadow one that ships with the app.
    assert store.find_similar("quiz-design").name == "quiz-design"
    assert store.find_similar(
        "backup-postgres",
        "Dump a Postgres database to a timestamped archive and verify it") is None


def test_drafts_are_flagged_and_listed(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    store.create("proposed", "when to use", "# Body", category="draft",
                 tags=["draft", "capture"])
    store.create("approved", "when to use", "# Body", category="general")
    assert store.get("proposed").is_draft is True
    assert store.get("approved").is_draft is False
    assert [s.name for s in store.drafts()] == ["proposed"]


def test_delete_removes_a_learned_skill_but_never_a_bundled_one(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills", disabled=["temp"])
    store.create("temp", "desc", "# Body")
    assert store.get("temp").enabled is False
    ok, detail = store.delete("temp")
    assert ok and "temp" in detail
    assert store.get("temp") is None
    assert not (tmp_path / "skills" / "temp").exists()
    # discarding also clears it from the disabled-set (no ghost entry in config)
    assert "temp" not in store.disabled_names()
    # bundled skills are turned off, never deleted — they'd be unrecoverable
    ok, detail = store.delete("deep-research")
    assert not ok and "bundled" in detail
    assert store.get("deep-research") is not None
    ok, detail = store.delete("nope")
    assert not ok and "no skill" in detail


def test_update_skill(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    store.create("temp", "desc", "# Old")
    store.update("temp", body="# New body", description="new desc")
    skill = store.get("temp")
    assert skill.description == "new desc"
    assert "New body" in store.render("temp")


@pytest.mark.skipif(os.name == "nt",
                    reason="inline-shell expansion uses /bin/bash (POSIX only)")
def test_inline_shell_opt_in(tmp_path):
    udir = tmp_path / "skills"
    (udir / "echoer").mkdir(parents=True)
    (udir / "echoer" / "SKILL.md").write_text(
        "---\nname: echoer\ndescription: d\n---\nValue: !`echo HELLO`\n", encoding="utf-8"
    )
    off = SkillStore(user_dir=udir, allow_inline_shell=False)
    assert "!`echo HELLO`" in off.render("echoer")
    on = SkillStore(user_dir=udir, allow_inline_shell=True)
    assert "HELLO" in on.render("echoer")


def test_skill_tools(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    reg = ToolRegistry()
    register_skill_tools(reg, store)
    assert {"list_skills", "use_skill", "create_skill", "update_skill"} <= set(reg.names())

    listed = reg.execute("list_skills", {})
    assert listed.ok and "deep-research" in listed.content

    used = reg.execute("use_skill", {"name": "deep-research"})
    assert used.ok and "Procedure" in used.content

    created = reg.execute("create_skill", {
        "name": "from-tool", "description": "d", "body": "# B",
    })
    assert created.ok
    assert store.get("from-tool") is not None


# ── ported hermes catalog ────────────────────────────────────────────────────

def test_ported_hermes_skills_present(tmp_path):
    """The bulk hermes port landed and loads (category injected from the folder)."""
    store = SkillStore(user_dir=tmp_path / "skills")
    by_name = {s.name: s for s in store.all()}
    assert {"deep-research", "one-three-one-rule", "organize-files"} <= set(by_name)
    assert by_name["organize-files"].category == "productivity"
    assert by_name["deep-research"].category == "research"


# ── prerequisites / support ──────────────────────────────────────────────────

def _mk(udir, name, frontmatter_extra="", body="# Body"):
    d = udir / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: d\n{frontmatter_extra}---\n{body}\n", encoding="utf-8")


def test_prerequisites_parsed_and_support(tmp_path):
    udir = tmp_path / "skills"
    _mk(udir, "needs-cli", "prerequisites:\n  commands: [definitely-not-a-real-binary-xyz]\n")
    _mk(udir, "needs-env", "prerequisites:\n  env_vars: [NAMMA_TEST_NOPE_VAR]\n")
    _mk(udir, "plain", "")
    store = SkillStore(user_dir=udir)

    cli = store.get("needs-cli")
    assert cli.requires_commands == ["definitely-not-a-real-binary-xyz"]
    assert not cli.supported and any("command not found" in m for m in cli.missing())

    env = store.get("needs-env")
    assert env.requires_env == ["NAMMA_TEST_NOPE_VAR"]
    assert not env.supported

    assert store.get("plain").supported  # no prerequisites ⇒ always ready


def test_supported_env_present(tmp_path, monkeypatch):
    udir = tmp_path / "skills"
    _mk(udir, "needs-env", "prerequisites:\n  env_vars: [NAMMA_TEST_PRESENT]\n")
    monkeypatch.setenv("NAMMA_TEST_PRESENT", "1")
    store = SkillStore(user_dir=udir)
    assert store.get("needs-env").supported


# ── enable / disable ─────────────────────────────────────────────────────────

def test_disabled_excluded_from_agent_catalog(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills", disabled=["deep-research"])
    assert store.get("deep-research").enabled is False
    assert "deep-research" not in store.catalog_text()
    # Still listed for the UI.
    assert "deep-research" in {s.name for s in store.all()}
    # use_skill / render refuse it.
    assert store.render("deep-research") is None


def test_unsupported_excluded_from_agent_catalog(tmp_path):
    udir = tmp_path / "skills"
    _mk(udir, "needs-cli", "prerequisites:\n  commands: [definitely-not-a-real-binary-xyz]\n")
    store = SkillStore(user_dir=udir)
    assert "needs-cli" not in store.catalog_text()   # missing prereq ⇒ hidden from agent


def test_set_enabled_roundtrip(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills")
    assert store.set_enabled("deep-research", False).enabled is False
    assert store.disabled_names() == ["deep-research"]
    assert "deep-research" not in store.catalog_text()
    store.set_enabled("deep-research", True)
    assert store.disabled_names() == []
    assert "deep-research" in store.catalog_text()


def test_use_skill_refuses_disabled(tmp_path):
    store = SkillStore(user_dir=tmp_path / "skills", disabled=["deep-research"])
    reg = ToolRegistry()
    register_skill_tools(reg, store)
    res = reg.execute("use_skill", {"name": "deep-research"})
    assert not res.ok and "disabled" in res.error
    # And it's absent from the agent's list_skills.
    listed = reg.execute("list_skills", {})
    assert "deep-research" not in listed.content


def test_service_toggle_persists(tmp_path):
    """set_skill_enabled writes skills.disabled to config.local.yaml and the next
    SkillStore built from that config honors it."""
    from namma_agent import config as cfgmod

    base = tmp_path / "config.yaml"
    base.write_text("skills: {}\n", encoding="utf-8")

    store = SkillStore(user_dir=tmp_path / "uskills")
    store.set_enabled("deep-research", False)
    cfgmod.update_config({"skills": {"disabled": store.disabled_names()}}, path=str(base))

    merged = cfgmod.load_config(str(base))
    assert merged["skills"]["disabled"] == ["deep-research"]
    again = SkillStore(user_dir=tmp_path / "uskills",
                       disabled=merged["skills"]["disabled"])
    assert again.get("deep-research").enabled is False


def test_approve_clears_the_draft_marker_on_disk(tmp_path):
    """Approving a draft must survive a reload: enabling alone left the
    `category: draft` / `draft` tag in SKILL.md, so it came back as a draft."""
    store = SkillStore(user_dir=tmp_path)
    store.create("proposed", "when to use", "# Body", category="draft",
                 tags=["draft", "capture"])
    store.set_enabled("proposed", False)
    approved = store.approve("proposed")
    assert approved.enabled and not approved.is_draft
    assert approved.category == "general" and approved.tags == ["capture"]
    again = SkillStore(user_dir=tmp_path, disabled=store.disabled_names())
    assert again.get("proposed").is_draft is False
    assert again.get("proposed").enabled is True
    assert again.drafts() == []
    assert "# Body" in again.get("proposed").body


def _svc(tmp_path):
    from namma_agent.core.memory import Database
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_setup_mode import _Script
    return NammaAgentService(config={"persona": "core", "conversation": {},
                                     "skills": {"user_dir": str(tmp_path)}},
                             provider=_Script([]), db=Database(":memory:"))


def test_service_enabling_a_draft_approves_it_for_good(tmp_path):
    """The Skills tab's Approve is toggle(enabled=true): after it, the skill is
    no longer listed as a draft — now and when Settings is reopened."""
    svc = _svc(tmp_path)
    svc.skills.create("proposed", "when to use", "# Body", category="draft",
                      tags=["draft", "consolidator"])
    svc.set_skill_enabled("proposed", False)
    r = svc.set_skill_enabled("proposed", True)
    assert r["ok"] and r["enabled"] is True and r["draft"] is False
    row = next(s for s in svc.skills_detail() if s["name"] == "proposed")
    assert row["draft"] is False and row["enabled"] is True
    # "Reopen Settings" after a restart: a fresh store from the saved config.
    fresh = SkillStore(user_dir=tmp_path, disabled=svc.config["skills"]["disabled"])
    assert fresh.get("proposed").is_draft is False and fresh.get("proposed").enabled


def test_startup_heals_drafts_approved_before_the_fix(tmp_path):
    """A draft the user enabled under the old Approve (enabled, still marked
    draft) is finished off at startup instead of being asked about again."""
    store = SkillStore(user_dir=tmp_path)
    store.create("approved-earlier", "when", "# B", category="draft", tags=["draft"])
    store.create("still-pending", "when", "# B", category="draft", tags=["draft"])
    svc = _svc_with_disabled(tmp_path, ["still-pending"])
    assert svc.skills.get("approved-earlier").is_draft is False
    assert svc.skills.get("still-pending").is_draft is True
    assert svc.skills.get("still-pending").enabled is False


def _svc_with_disabled(tmp_path, disabled):
    from namma_agent.core.memory import Database
    from namma_agent.service import NammaAgentService
    from namma_agent.tests.test_setup_mode import _Script
    return NammaAgentService(config={"persona": "core", "conversation": {},
                                     "skills": {"user_dir": str(tmp_path),
                                                "disabled": disabled}},
                             provider=_Script([]), db=Database(":memory:"))
