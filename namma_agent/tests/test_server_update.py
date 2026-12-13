"""In-app update of a deploy/install.sh server (core/updater.py + deploy/self-update.sh)."""
from __future__ import annotations

import json
import subprocess

import pytest

from namma_agent.core import updater


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "_posix", lambda: True)
    monkeypatch.setenv("NAMMA_MANAGED_UPDATE", "systemd")
    monkeypatch.setenv("NAMMA_UPDATE_STATUS", str(tmp_path / "update-status.json"))
    monkeypatch.setenv("NAMMA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(updater, "current_version", lambda: "2.5.0")
    updater._server_proc.clear()
    yield tmp_path
    updater._server_proc.clear()


def _latest(tag="v2.6.0"):
    return lambda repo=None, timeout=None: {"version": tag.lstrip("v"), "tag": tag,
                                             "html_url": "u", "notes": "", "published_at": None}


def test_detection_needs_systemd_not_just_a_terminal(monkeypatch):
    monkeypatch.setattr(updater, "_posix", lambda: True)
    monkeypatch.delenv("NAMMA_MANAGED_UPDATE", raising=False)
    monkeypatch.setenv("INVOCATION_ID", "abc")
    monkeypatch.setattr(updater.os, "getppid", lambda: 4242)     # a shell, not systemd
    assert not updater.server_managed()
    monkeypatch.setattr(updater.os, "getppid", lambda: 1)
    assert updater.server_managed()
    monkeypatch.setenv("NAMMA_MANAGED_UPDATE", "off")
    assert not updater.server_managed()


def test_apply_runs_the_self_update_with_the_release_tag(server, monkeypatch):
    monkeypatch.setattr(updater, "latest_release", _latest())
    calls = []

    class FakeProc:
        def __init__(self, argv, **kw):
            calls.append((argv, kw))
        def poll(self):
            return None
        def wait(self):
            return 1          # failed: the agent must keep running (no exit)

    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    res = updater.apply_update()
    assert res == {"started": True, "managed_by": "server", "status": "running", "latest": "2.6.0"}
    argv, kw = calls[0]
    assert argv[0] == "bash" and argv[1].endswith("self-update.sh")
    assert argv[2] == "v2.6.0" and kw["start_new_session"] is True
    # A second click while it runs doesn't start another.
    assert updater.apply_update()["status"] == "running" and len(calls) == 1


@pytest.mark.parametrize("tag,why", [("v2.6.0; rm -rf /", "unexpected release tag"),
                                     ("v2.5.0", "already up to date")])
def test_bad_or_old_tags_are_refused(server, monkeypatch, tag, why):
    monkeypatch.setattr(updater, "latest_release", _latest(tag))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("must not run"))
    res = updater.apply_update()
    assert res["started"] is False and why in res["error"]


def test_check_reports_a_failed_update(server, monkeypatch):
    monkeypatch.setattr(updater, "latest_release", _latest())
    (server / "update-status.json").write_text(json.dumps(
        {"status": "failed", "version": "2.6.0", "error": "The update stopped at 'install packages'"}))
    r = updater.check_for_update()
    assert r["managed_by"] == "server" and r["status"] == "error" and r["update_available"]
    assert "install packages" in r["error"]


def test_check_after_a_successful_update(server, monkeypatch):
    monkeypatch.setattr(updater, "latest_release", _latest("v2.5.0"))
    (server / "update-status.json").write_text(json.dumps({"status": "done", "version": "2.5.0"}))
    r = updater.check_for_update()
    assert r["status"] == "done" and r["update_available"] is False


def test_self_update_script_is_safe_shell():
    text = (updater._REPO_ROOT / "deploy" / "self-update.sh").read_text(encoding="utf-8")
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert "set -euo pipefail" in text and not any("sudo" in ln for ln in code)
    assert "sha256sum -c" in text and "trap rollback ERR" in text
    assert "\r\n" not in text


def test_a_linked_device_may_update_but_not_shut_down():
    from namma_agent.server.gateway_api import device_may_call
    assert device_may_call("/api/update/apply")
    assert not device_may_call("/api/shutdown") and not device_may_call("/api/uninstall")


def test_unit_marks_the_install_as_self_updating():
    unit = (updater._REPO_ROOT / "deploy" / "namma-agent.service").read_text(encoding="utf-8")
    assert "NAMMA_MANAGED_UPDATE=systemd" in unit and "Restart=on-failure" in unit
