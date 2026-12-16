"""Phase 24.2: device mesh routing (Lab feature ``mesh``).

Every device that can do work for this agent advertises what it can do right now:

* **this instance** — computed here: a desktop (has a screen, a visible browser,
  files) or a server (headless, always on);
* **the linked phone** — sent in ``phone_hello`` / ``phone_status`` over ``/ws``:
  battery, charging, network, locked or not, the UPI apps installed, and its
  capabilities (SMS codes, fingerprint, camera, location).

:func:`route` picks the device for one step from what the step *needs*, with a
plain-language reason, and :func:`plan` does it for a list of steps. The model
gets a short "devices" block in its prompt and the ``plan_devices`` tool, then
calls the tools of the chosen device: ``phone_*`` tools for the phone, its own
tools for this instance. The router is pure code; it never runs anything.

Example ("pay the electricity bill" on a VPS with a linked phone): find the bill
in mail → server (always on, has the mailbox); pay by UPI → phone (has PhonePe,
unlocked); file the receipt → server.
"""
from __future__ import annotations

import os
import platform
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

#: A phone's advert older than this is treated as offline.
STALE_S = 15 * 60
#: Below this the phone is "low" and a step that can go elsewhere does.
LOW_BATTERY = 15

#: What a step can need → (capability, what to say when no device has it).
NEEDS: dict[str, tuple[str, str]] = {
    "upi":        ("upi", "a phone with a UPI app"),
    "sms_code":   ("sms", "a phone that can read bank messages"),
    "biometric":  ("biometric", "a phone with a fingerprint or face unlock"),
    "camera":     ("camera", "a camera"),
    "location":   ("location", "the phone's location"),
    "call":       ("call", "a phone that can call"),
    "notify_me":  ("notify", "a device that can reach you"),
    "browser":    ("browser", "a browser the agent can drive"),
    "files":      ("files", "this computer's files"),
    "code":       ("code", "a computer with your projects"),
    "always_on":  ("always_on", "a device that is always on"),
    "mail":       ("mail", "a linked mailbox"),
    "web":        ("web", "internet access"),
}

#: The device kinds, in the order a tie is broken (ties go to the earlier one).
KINDS = ("server", "desktop", "phone")


@dataclass
class Advert:
    id: str
    label: str
    kind: str                       # server | desktop | phone
    caps: list[str] = field(default_factory=list)
    battery: Optional[int] = None   # percent; None = mains power / unknown
    charging: bool = False
    network: str = "unknown"        # wifi | cellular | ethernet | offline | unknown
    metered: bool = False
    unlocked: Optional[bool] = None
    apps: list[str] = field(default_factory=list)   # e.g. UPI apps by name
    situation: str = ""             # 24.3: one line, from the phone
    seen_at: float = field(default_factory=time.time)
    local: bool = False             # this instance itself

    def online(self, now: Optional[float] = None) -> bool:
        if self.local:
            return True
        if self.network == "offline":
            return False
        return ((now or time.time()) - self.seen_at) < STALE_S

    def public(self) -> dict:
        d = asdict(self)
        d["online"] = self.online()
        return d


def _has_display() -> bool:
    if os.name == "nt" or platform.system() == "Darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def self_advert(config: Optional[dict] = None, extra_caps: Optional[set] = None) -> Advert:
    """What this instance can do: a desktop with a screen, or a headless server.
    ``extra_caps`` adds what the caller knows from the tool registry (``mail``)."""
    display = _has_display() and not os.environ.get("NAMMA_HEADLESS")
    kind = "desktop" if display else "server"
    caps = ["web", "files", "notify"]
    try:
        import importlib.util
        if importlib.util.find_spec("playwright") is not None:
            caps.append("browser")
    except Exception:  # noqa: BLE001
        pass
    if display:
        caps.append("code")
    if not display:
        caps.append("always_on")
    caps += sorted(extra_caps or ())
    battery, charging = None, False
    try:
        import psutil  # optional
        b = psutil.sensors_battery()
        if b is not None:
            battery, charging = int(b.percent), bool(b.power_plugged)
    except Exception:  # noqa: BLE001
        pass
    label = "This server" if kind == "server" else "This computer"
    return Advert(id="self", label=label, kind=kind, caps=sorted(set(caps)), battery=battery,
                  charging=charging, network="ethernet" if kind == "server" else "unknown",
                  unlocked=True if display else None, local=True)


def phone_advert(label: str, status: dict, device_id: str = "phone") -> Advert:
    """Build a phone's advert from its ``status`` object (all fields optional)."""
    s = status or {}

    def _int(v) -> Optional[int]:
        try:
            return max(0, min(100, int(v)))
        except (TypeError, ValueError):
            return None
    caps = {str(c) for c in (s.get("caps") or []) if isinstance(c, str)}
    apps = [str(a)[:40] for a in (s.get("upi_apps") or s.get("apps") or []) if a][:12]
    if apps:
        caps.add("upi")
    caps |= {"notify", "web"}
    net = str(s.get("network") or "unknown").lower()
    if net not in ("wifi", "cellular", "ethernet", "offline", "unknown"):
        net = "unknown"
    unlocked = s.get("unlocked")
    return Advert(id=device_id, label=(label or "Phone")[:60], kind="phone", caps=sorted(caps),
                  battery=_int(s.get("battery")), charging=bool(s.get("charging")), network=net,
                  metered=bool(s.get("metered")),
                  unlocked=None if unlocked is None else bool(unlocked), apps=apps,
                  situation=str(s.get("situation") or "")[:160])


class Mesh:
    """The adverts this instance knows about (in memory; phones re-send on connect)."""

    def __init__(self, config: Optional[dict] = None):
        self._lock = threading.Lock()
        self._remote: dict[str, Advert] = {}
        self._config = config
        #: Set by the service: what this instance's tools add (``{"mail"}``).
        self.local_caps: Callable[[], set] = lambda: set()

    def update(self, advert: Advert) -> None:
        with self._lock:
            self._remote[advert.id] = advert

    def drop(self, device_id: str) -> None:
        with self._lock:
            self._remote.pop(device_id, None)

    def devices(self) -> list[Advert]:
        with self._lock:
            remote = list(self._remote.values())
        try:
            extra = set(self.local_caps() or ())
        except Exception:  # noqa: BLE001
            extra = set()
        return [self_advert(self._config, extra)] + remote

    def phone(self) -> Optional[Advert]:
        for d in self.devices():
            if d.kind == "phone" and d.online():
                return d
        return None


def _score(d: Advert, cap: str) -> tuple[float, list[str]]:
    """Higher is better; the reasons say why (or why not)."""
    why: list[str] = []
    score = 10.0
    if d.kind == "phone":
        if d.unlocked is False and cap not in ("sms", "notify", "location"):
            score -= 2
            why.append("it is locked, so you'll be asked to unlock it")
        if d.battery is not None and d.battery < LOW_BATTERY and not d.charging:
            score -= 4
            why.append(f"its battery is low ({d.battery}%)")
        if d.network == "cellular" and d.metered and cap in ("browser", "web"):
            score -= 3
            why.append("it is on mobile data")
        # The phone is the right place for what only a phone does well.
        if cap in ("upi", "sms", "biometric", "camera", "location", "call"):
            score += 3
    else:
        if cap in ("browser", "files", "code") and d.kind == "desktop":
            score += 2
        if cap in ("always_on", "mail") and d.kind == "server":
            score += 2
        if d.battery is not None and d.battery < LOW_BATTERY and not d.charging:
            score -= 2
            why.append(f"its battery is low ({d.battery}%)")
    return score, why


def route(needs: list[str], devices: list[Advert]) -> dict:
    """Pick the device for one step. Returns ``{device, label, why, ok}``."""
    needs = [n for n in (needs or []) if n] or ["web"]
    unknown = [n for n in needs if n not in NEEDS]
    if unknown:
        return {"ok": False, "device": None, "label": "",
                "why": f"Unknown need: {', '.join(unknown)}. Known: {', '.join(NEEDS)}."}
    caps = [NEEDS[n][0] for n in needs]
    best: Optional[tuple[float, Advert, list[str]]] = None
    for d in devices:
        if not d.online():
            continue
        if not all(c in d.caps for c in caps):
            continue
        total, notes = 0.0, []
        for c in caps:
            s, w = _score(d, c)
            total += s
            notes += w
        key = (total, -KINDS.index(d.kind) if d.kind in KINDS else -9)
        if best is None or key > (best[0], -KINDS.index(best[1].kind) if best[1].kind in KINDS else -9):
            best = (total, d, notes)
    if best is None:
        missing = [NEEDS[n][1] for n in needs if not any(
            NEEDS[n][0] in d.caps and d.online() for d in devices)]
        return {"ok": False, "device": None, "label": "",
                "why": "No device can do this right now: it needs " + (", ".join(missing) or
                                                                       "all of " + ", ".join(needs))
                       + " (a linked phone must be connected)."}
    _, d, notes = best
    reason = f"{d.label} has {', '.join(NEEDS[n][1] for n in needs)}"
    if notes:
        reason += "; note: " + "; ".join(dict.fromkeys(notes))
    return {"ok": True, "device": d.id, "kind": d.kind, "label": d.label, "why": reason,
            "tools": "phone_* tools" if d.kind == "phone" else "your own tools"}


def plan(steps: list[dict], devices: list[Advert]) -> list[dict]:
    """Route each ``{step, needs}``."""
    out = []
    for s in steps or []:
        r = route(list(s.get("needs") or []), devices)
        out.append({"step": str(s.get("step") or "")[:200], **r})
    return out


def context_block(devices: list[Advert]) -> str:
    """The short block the model sees when the mesh is on."""
    lines = []
    for d in devices:
        if not d.online():
            continue
        bits = [d.kind]
        if d.battery is not None:
            bits.append(f"battery {d.battery}%" + (" charging" if d.charging else ""))
        if d.kind == "phone":
            if d.network != "unknown":
                bits.append(d.network)
            if d.unlocked is not None:
                bits.append("unlocked" if d.unlocked else "locked")
            if d.apps:
                bits.append("UPI: " + ", ".join(d.apps))
            if d.situation:
                bits.append(f"situation: {d.situation}")
        bits.append("can: " + ", ".join(d.caps))
        lines.append(f"- {d.label}{' (this instance)' if d.local else ''}: " + "; ".join(bits))
    if len(lines) < 2:
        return ""
    return ("DEVICES — steps can run on different devices. Before multi-step work that "
            "involves the phone (UPI, bank codes, camera, location) or needs to stay running, "
            "call `plan_devices`, then use the chosen device's tools (`phone_*` for the "
            "phone).\n" + "\n".join(lines))


_mesh: Optional[Mesh] = None
_mesh_lock = threading.Lock()


def get_mesh() -> Mesh:
    global _mesh
    with _mesh_lock:
        if _mesh is None:
            _mesh = Mesh()
        return _mesh


def set_mesh(m: Optional[Mesh]) -> None:
    global _mesh
    with _mesh_lock:
        _mesh = m
