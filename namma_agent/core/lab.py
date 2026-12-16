"""Phase 24: the Lab switch for frontier features.

Phase 24's features are research-grade, so each one is off until the user turns
it on in Settings → Lab. ``lab.enabled`` is the master switch; each feature has
its own switch under ``lab.features``. A feature is on only when both are.

Tools for a Lab feature register with ``requires=lab.requires("<id>")``. While
the feature is off the tool stays registered (it is listed in Toolsets with the
reason) but the model never sees it and the executor refuses it.
"""
from __future__ import annotations

from typing import Callable, Optional

#: id → (label, one-line description, where it runs)
FEATURES: dict[str, tuple[str, str, str]] = {
    "mesh": (
        "Device mesh",
        "Pick the device each step runs on (phone, this computer, the server), "
        "from what each device says it can do right now.",
        "server",
    ),
    "situation": (
        "Situation summary",
        "Your phone keeps a private timeline (calendar, Do Not Disturb, Bluetooth, "
        "rough place) and sends only a one-line summary, so nudges wait for a "
        "better moment.",
        "phone",
    ),
    "desktop_control": (
        "Desktop control",
        "Read and use other apps' windows on this computer through the "
        "accessibility tree. Every click and keystroke asks first.",
        "desktop",
    ),
    "cloud_browser": (
        "Cloud browser",
        "A browser on your own server that you can watch live and take over from "
        "the desktop or phone.",
        "server",
    ),
    "shadow_display": (
        "Shadow display",
        "Run an app on a hidden second screen on your phone while you keep using "
        "it. Needs Shizuku.",
        "phone",
    ),
    "mailbox": (
        "Agent mailbox",
        "An address you forward receipts and tickets to. The agent files what "
        "arrives.",
        "server",
    ),
    "open_commerce": (
        "Open commerce",
        "Search and order from open-network (Beckn / ONDC) sellers through a "
        "gateway you set up.",
        "server",
    ),
}


_cache: dict = {"key": None, "lab": {}}


def _files_key() -> tuple:
    """Which config files are in use and when they last changed (a few stat calls)."""
    import os

    from namma_agent.config import config_file, overlay_file
    key = []
    for f in (config_file(), overlay_file()):
        try:
            st = os.stat(f)
            key.append((str(f), st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((str(f), None, None))
    return tuple(key)


def _cfg(config: Optional[dict]) -> dict:
    if config is not None:
        return (config or {}).get("lab") or {}
    # Each Lab tool checks its switch whenever the model's tool list is built; reading
    # and merging the YAML every time cost ~20 ms per check. Re-read only on change.
    key = _files_key()
    if key != _cache["key"]:
        from namma_agent.config import load_config
        _cache["lab"] = (load_config() or {}).get("lab") or {}
        _cache["key"] = key
    return _cache["lab"]


def enabled(feature: str, config: Optional[dict] = None) -> bool:
    """True when the Lab master switch and this feature's switch are both on."""
    if feature not in FEATURES:
        return False
    lab = _cfg(config)
    if not lab.get("enabled"):
        return False
    return bool((lab.get("features") or {}).get(feature))


def requires(feature: str) -> Callable[[], str]:
    """A ``requires`` check for ToolRegistry.register: "" when on, else why not."""
    label = FEATURES[feature][0]

    def check() -> str:
        try:
            return "" if enabled(feature) else f"{label} is a Lab feature that is off (Settings → Lab)."
        except Exception:  # noqa: BLE001 — a broken config reads as off
            return f"{label} is a Lab feature that is off (Settings → Lab)."
    return check


def guard(feature: str, handler: Callable):
    """Wrap a Lab tool's handler so a call while the feature is off is refused
    (``requires`` hides the tool from the model; this stops a direct call)."""
    check = requires(feature)

    def run(args):
        why = check()
        if why:
            from namma_agent.core.tools import ToolResult
            return ToolResult(ok=False, content="", error=why)
        return handler(args)
    run.__name__ = getattr(handler, "__name__", "lab_tool")
    return run


def state(config: Optional[dict] = None) -> dict:
    """What Settings → Lab shows."""
    lab = _cfg(config)
    on = bool(lab.get("enabled"))
    feats = lab.get("features") or {}
    return {
        "enabled": on,
        "features": [
            {"id": fid, "label": label, "description": desc, "where": where,
             "on": bool(feats.get(fid)), "active": on and bool(feats.get(fid))}
            for fid, (label, desc, where) in FEATURES.items()
        ],
    }


def set_state(enabled_: Optional[bool] = None, features: Optional[dict] = None) -> dict:
    """Persist switches (unknown feature ids are ignored) and return the new state."""
    from namma_agent.config import update_config
    upd: dict = {}
    if enabled_ is not None:
        upd["enabled"] = bool(enabled_)
    if features:
        upd["features"] = {k: bool(v) for k, v in features.items() if k in FEATURES}
    merged = update_config({"lab": upd}) if upd else None
    return state(merged)
