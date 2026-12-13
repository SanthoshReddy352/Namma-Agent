"""Travel time for the brief's commute line (Phase 20.3).

Opt-in: it runs only when the user sets a home address in Settings →
Proactivity. Places are turned into coordinates with OpenStreetMap's Nominatim
and the drive is timed with the public OSRM router; both are keyless. When the
router can't be reached the time is estimated from the straight-line distance.
Geocodes are cached on disk, so a place is looked up once.
"""
from __future__ import annotations

import json
import math
import re
import threading
import urllib.parse
import urllib.request
from typing import Callable, Optional

from namma_agent.core.logger import logger

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM = "https://router.project-osrm.org/route/v1/driving"
_UA = "NammaAgent/2 (personal assistant; travel time for a daily brief)"
_lock = threading.Lock()

#: Places that aren't somewhere you travel to.
_VIRTUAL = re.compile(r"https?://|meet\.google|zoom\.us|teams\.microsoft|webex|online|virtual|^call$",
                      re.IGNORECASE)


def is_physical(location: str) -> bool:
    loc = (location or "").strip()
    return len(loc) >= 3 and not _VIRTUAL.search(loc)


def _get_json(url: str, timeout: float = 10.0):
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — fixed https hosts
        return json.loads(resp.read().decode("utf-8", "replace"))


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(h))


class Travel:
    """``minutes(origin, destination)`` → drive minutes, or None when a place
    can't be found. ``fetch`` is injectable for tests."""

    def __init__(self, cache_path=None, fetch: Callable[[str], object] = _get_json):
        self.cache_path = cache_path
        self.fetch = fetch
        self._cache: dict = {}
        if cache_path is not None:
            try:
                self._cache = json.loads(open(cache_path, encoding="utf-8").read())
            except (OSError, ValueError):
                self._cache = {}

    def _save(self) -> None:
        if self.cache_path is None:
            return
        try:
            with open(self.cache_path, "w", encoding="utf-8") as fh:
                json.dump(self._cache, fh)
        except OSError:
            pass

    def geocode(self, place: str) -> Optional[tuple[float, float]]:
        key = " ".join((place or "").lower().split())
        if not key:
            return None
        with _lock:
            if key in self._cache:
                hit = self._cache[key]
                return tuple(hit) if hit else None
        q = urllib.parse.urlencode({"q": place, "format": "json", "limit": 1})
        try:
            rows = self.fetch(f"{NOMINATIM}?{q}") or []
            hit = (float(rows[0]["lat"]), float(rows[0]["lon"])) if rows else None
        except Exception as exc:  # noqa: BLE001 — offline: no commute line, nothing cached
            logger.info("[travel] geocode failed: %s", exc)
            return None
        with _lock:
            self._cache[key] = list(hit) if hit else None
            self._save()
        return hit

    def minutes(self, origin: str, destination: str) -> Optional[dict]:
        a, b = self.geocode(origin), self.geocode(destination)
        if not a or not b:
            return None
        km = haversine_km(a, b)
        try:
            data = self.fetch(f"{OSRM}/{a[1]},{a[0]};{b[1]},{b[0]}?overview=false") or {}
            route = (data.get("routes") or [{}])[0]
            if route.get("duration") is not None:
                return {"minutes": max(1, round(route["duration"] / 60)),
                        "km": round(route.get("distance", km * 1000) / 1000, 1), "estimate": False}
        except Exception as exc:  # noqa: BLE001 — fall back to an estimate
            logger.info("[travel] route failed: %s", exc)
        # Straight line × 1.4 for roads, at 25 km/h city traffic.
        return {"minutes": max(1, round(km * 1.4 / 25 * 60)), "km": round(km * 1.4, 1), "estimate": True}
