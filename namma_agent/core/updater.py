"""Update checking + applying for an installed Namma Agent.

The app ships as source (a git clone or an unpacked release) run from a project
``.venv``, so an "update" is: fetch the new source, reinstall any changed
dependencies, and rebuild the web UI. That work is done by the platform update
script (``installers/update.ps1`` / ``installers/update.sh``) — this module:

  * reports the installed version (``current_version``),
  * asks GitHub for the latest released version (``check_for_update``), and
  * launches the update script detached so it can replace files while the app
    exits and then relaunches (``apply_update``).

Network/path failures are returned as data, never raised — a failed update check
must never break a running app.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

from namma_agent.core.logger import logger
from namma_agent.version import __version__

#: owner/repo the updates are published from (matches the git remote).
DEFAULT_REPO = "SanthoshReddy352/Namma-Agent"

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def current_version() -> str:
    return __version__


def parse_version(v: str) -> tuple[int, int, int]:
    """Lenient semver parse: 'v2.3.1' / '2.3' / 'release-2.3.1' → (2,3,1)."""
    nums = [int(n) for n in re.findall(r"\d+", str(v or ""))][:3]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def _http_json(url: str, timeout: float) -> object:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Namma-Agent-Updater",
        "Accept": "application/vnd.github+json",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def latest_release(repo: str = DEFAULT_REPO, timeout: float = 6.0) -> dict | None:
    """Latest published release (falls back to the newest tag). None if unreachable."""
    try:
        d = _http_json(f"https://api.github.com/repos/{repo}/releases/latest", timeout)
        if isinstance(d, dict) and d.get("tag_name"):
            return {"version": str(d["tag_name"]).lstrip("vV"), "tag": d["tag_name"],
                    "html_url": d.get("html_url"), "notes": d.get("body") or "",
                    "published_at": d.get("published_at")}
    except Exception as exc:  # noqa: BLE001 — no releases yet / offline / rate-limited
        logger.debug("[updater] releases/latest failed: %s", exc)
    try:
        tags = _http_json(f"https://api.github.com/repos/{repo}/tags", timeout)
        if isinstance(tags, list) and tags:
            name = str(tags[0].get("name") or "")
            return {"version": name.lstrip("vV"), "tag": name,
                    "html_url": f"https://github.com/{repo}/releases", "notes": "",
                    "published_at": None}
    except Exception as exc:  # noqa: BLE001
        logger.debug("[updater] tags failed: %s", exc)
    return None


# ── server installs (deploy/install.sh + systemd) ───────────────────────────
#
# The service user owns the checkout and the venv, so "Update now" (also from a
# desktop app or phone linked to the server) runs deploy/self-update.sh as that
# user: fetch the release tag, reinstall packages, swap in the prebuilt UI. When it
# succeeds the agent exits with RESTART_EXIT, which the unit's Restart=on-failure
# turns into a restart on the new code. Nothing runs as root.

RESTART_EXIT = 75
_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+$")
_STATUS_ACTIVE = ("running",)


def _self_update_script() -> Path:
    return _REPO_ROOT / "deploy" / "self-update.sh"


def _posix() -> bool:
    return os.name != "nt"


def server_managed() -> bool:
    """True for a deploy/install.sh server: running under systemd (or told so by
    ``NAMMA_MANAGED_UPDATE=systemd``) from a git checkout that has the self-update."""
    if not _posix():
        return False
    flag = os.environ.get("NAMMA_MANAGED_UPDATE", "").strip().lower()
    if flag in ("off", "no", "0"):
        return False
    # INVOCATION_ID alone isn't enough: a shell started from a systemd-managed
    # terminal inherits it. A system service's ExecStart process has PID 1 as parent.
    under_systemd = flag == "systemd" or (bool(os.environ.get("INVOCATION_ID"))
                                          and os.getppid() == 1)
    return under_systemd and (_REPO_ROOT / ".git").exists() and _self_update_script().exists()


def _status_path() -> Path:
    from namma_agent.config import data_dir
    return Path(os.environ.get("NAMMA_UPDATE_STATUS") or (data_dir() / "update-status.json"))


def server_update_status() -> dict:
    try:
        return json.loads(_status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_server_proc: dict = {}


def _apply_server_update(repo: str, timeout: float) -> dict:
    proc = _server_proc.get("p")
    if proc is not None and proc.poll() is None:
        return {"started": True, "managed_by": "server", "status": "running"}
    latest = latest_release(repo, timeout)
    if not latest or not latest.get("version"):
        return {"started": False, "managed_by": "server", "error": "could not reach the update server"}
    tag = str(latest.get("tag") or "")
    if not _TAG_RE.match(tag):
        return {"started": False, "managed_by": "server", "error": f"unexpected release tag {tag!r}"}
    if parse_version(latest["version"]) <= parse_version(current_version()):
        return {"started": False, "managed_by": "server", "error": "already up to date"}
    from namma_agent.config import data_dir
    log_dir = data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = open(log_dir / "update.log", "ab")  # noqa: SIM115 — handed to the child
    try:
        proc = subprocess.Popen(["bash", str(_self_update_script()), tag], cwd=str(_REPO_ROOT),
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                env={**os.environ, "NAMMA_UPDATE_STATUS": str(_status_path())})
    except Exception as exc:  # noqa: BLE001
        log.close()
        return {"started": False, "managed_by": "server", "error": str(exc)}
    _server_proc["p"] = proc
    import threading

    def _wait():
        rc = proc.wait()
        log.close()
        if rc == 0:
            logger.info("[updater] updated to %s; restarting the service", tag)
            # Give the status page a moment, then let systemd restart us on the new code.
            threading.Timer(1.5, lambda: os._exit(RESTART_EXIT)).start()
        else:
            logger.warning("[updater] self-update to %s failed (exit %s); see data/logs/update.log",
                           tag, rc)
    threading.Thread(target=_wait, name="self-update", daemon=True).start()
    logger.info("[updater] self-update to %s started", tag)
    return {"started": True, "managed_by": "server", "status": "running", "latest": latest["version"]}


def check_for_update(repo: str = DEFAULT_REPO, timeout: float = 6.0) -> dict:
    """Compare the installed version to the latest published one.

    Under the desktop app (``NAMMA_DESKTOP=1``) the Electron shell owns updates
    (electron-updater): the check is forwarded to it as a ``desktop_command`` and
    the answer says ``managed_by: "desktop"`` — the shell reports progress with
    its own native UI. The version comparison is still returned for display."""
    from namma_agent.core import desktop

    if desktop.enabled():
        return _desktop_check(repo, timeout)
    if server_managed():
        return _server_check(repo, timeout)
    cur = current_version()
    latest = latest_release(repo, timeout)
    if not latest or not latest.get("version"):
        return {"current": cur, "latest": None, "update_available": False,
                "error": "could not reach the update server"}
    available = parse_version(latest["version"]) > parse_version(cur)
    return {"current": cur, "latest": latest["version"], "update_available": available,
            "html_url": latest.get("html_url"), "notes": latest.get("notes", ""),
            "published_at": latest.get("published_at")}


_ACTIVE = ("available", "downloading", "ready", "installing")


def _server_check(repo: str, timeout: float) -> dict:
    """A server install: the version comparison plus the self-update's progress."""
    cur = current_version()
    st = server_update_status()
    proc = _server_proc.get("p")
    running = proc is not None and proc.poll() is None
    latest = latest_release(repo, timeout)
    newer = bool(latest and latest.get("version")
                 and parse_version(latest["version"]) > parse_version(cur))
    status = ("running" if running else
              "error" if st.get("status") == "failed" and newer else
              "done" if st.get("status") == "done" and not newer else "idle")
    return {"current": cur, "latest": (latest or {}).get("version") or cur,
            "update_available": newer or running, "managed_by": "server", "status": status,
            "error": st.get("error") if status == "error" else None,
            "html_url": (latest or {}).get("html_url"), "notes": (latest or {}).get("notes", ""),
            "published_at": (latest or {}).get("published_at")}


def _desktop_check(repo: str, timeout: float) -> dict:
    """Desktop app: ask the shell's electron-updater to check (unless it already
    knows of an update) and wait briefly for its answer, so the web UI's banner
    and Settings → About show a real "Update available" on first load."""
    from namma_agent.core import desktop

    cur = os.environ.get("NAMMA_DESKTOP_VERSION", "").strip() or current_version()
    state = desktop.update_state()
    if state.get("status") not in _ACTIVE:
        seq = desktop.update_seq()
        if desktop.command("update_check"):
            state = desktop.wait_update_state(seq, min(timeout, 8.0))
    status = state.get("status") or "unknown"
    latest = state.get("version") or None
    return {
        "current": cur,
        "latest": latest if status in _ACTIVE else (latest or cur),
        "update_available": status in _ACTIVE and bool(latest),
        "status": status,
        "progress": state.get("progress"),
        "error": state.get("error"),
        "managed_by": "desktop",
        "html_url": f"https://github.com/{repo}/releases/tag/v{latest}" if status in _ACTIVE and latest else None,
    }


def _update_script() -> Path:
    return _REPO_ROOT / "installers" / ("update.ps1" if os.name == "nt" else "update.sh")


def apply_update() -> dict:
    """Launch the platform update script **detached** so it can update files and
    relaunch the app after this process exits. Returns immediately.

    Desktop installs never run the git-pull script (it assumes a source checkout,
    a ``.venv`` and port 8000): the request is handed to the Electron shell,
    which downloads and installs the new NSIS build with electron-updater."""
    from namma_agent.core import desktop

    if server_managed() and not desktop.enabled():
        return _apply_server_update(DEFAULT_REPO, 6.0)
    if desktop.enabled():
        if desktop.command("update_apply"):
            return {"started": True, "managed_by": "desktop"}
        return {"started": False, "managed_by": "desktop",
                "error": "the desktop app is not connected"}
    script = _update_script()
    if not script.exists():
        return {"started": False, "error": f"updater script not found: {script}"}
    try:
        if os.name == "nt":
            CREATE_NEW_CONSOLE = 0x00000010
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-File", str(script), "-Relaunch"],
                cwd=str(_REPO_ROOT), creationflags=CREATE_NEW_CONSOLE,
                close_fds=True)
        else:
            subprocess.Popen(
                ["bash", str(script), "--relaunch"],
                cwd=str(_REPO_ROOT), start_new_session=True, close_fds=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[updater] failed to launch update script: %s", exc)
        return {"started": False, "error": str(exc)}
    logger.info("[updater] update started via %s — app will relaunch", script.name)
    return {"started": True, "script": str(script)}
