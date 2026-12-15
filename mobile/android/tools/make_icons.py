"""Generate the Android app's icons from the desktop app's own sources.

* Tabler outline icons (the web UI's icon set, ``@tabler/icons``) → vector
  drawables ``ic_t_<name>.xml`` (stroke 2, round caps, like the desktop).
* The Roman role emblems in ``webui/src/components/RoleEmblem.jsx`` →
  ``ic_emblem_<role>.xml`` (stroke 1.5).

Run from the repo root after changing the icon list or the emblems:

    python mobile/android/tools/make_icons.py

Stdlib only. Shapes (circle, rect, line, polyline, polygon, ellipse) are turned
into path data; ellipses with ``rotate(...)`` become rotated groups.
"""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TABLER = ROOT / "namma_agent" / "webui" / "node_modules" / "@tabler" / "icons" / "icons" / "outline"
EMBLEMS = ROOT / "namma_agent" / "webui" / "src" / "components" / "RoleEmblem.jsx"
OUT = ROOT / "mobile" / "android" / "app" / "src" / "main" / "res" / "drawable"

ICONS = """
message messages message-circle folder folders school brain settings plus send paperclip microphone
player-stop player-stop-filled player-play copy volume volume-off share dots dots-vertical arrow-left
arrow-right search chevron-right chevron-left chevron-down chevron-up trash pencil edit refresh check x
circle-check circle-x circle alert-triangle info-circle qrcode scan key server server-2 device-mobile
devices link cloud wifi wifi-off adjustments-horizontal user-circle palette bell cpu sparkles tool plug
package world shield-check history chart-line calendar-repeat eye eye-off activity file-text file-upload
code route bolt lock list-check notes clock download external-link photo affiliate sitemap stack-2
logout home layout-grid users player-pause moon sun brightness-half language robot hammer compass
book books flag topology-star-3 database box archive pin rocket mood-smile hand-stop
arrows-maximize chart-dots-3 list-details focus-centered zoom-in zoom-out
car walk bike bus map-pin navigation currency-rupee fingerprint receipt clipboard credit-card wallet arrow-back-up
""".split()

NS = "http://schemas.android.com/apk/res/android"


def fmt(v: float) -> str:
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def circle_d(cx, cy, r):
    return (f"M{fmt(cx - r)},{fmt(cy)}a{fmt(r)},{fmt(r)} 0 1,0 {fmt(2 * r)},0"
            f"a{fmt(r)},{fmt(r)} 0 1,0 {fmt(-2 * r)},0")


def ellipse_d(cx, cy, rx, ry):
    return (f"M{fmt(cx - rx)},{fmt(cy)}a{fmt(rx)},{fmt(ry)} 0 1,0 {fmt(2 * rx)},0"
            f"a{fmt(rx)},{fmt(ry)} 0 1,0 {fmt(-2 * rx)},0")


def rect_d(x, y, w, h, rx=0.0):
    if not rx:
        return f"M{fmt(x)},{fmt(y)}h{fmt(w)}v{fmt(h)}h{fmt(-w)}z"
    rx = min(rx, w / 2, h / 2)
    return (f"M{fmt(x + rx)},{fmt(y)}h{fmt(w - 2 * rx)}a{fmt(rx)},{fmt(rx)} 0 0,1 {fmt(rx)},{fmt(rx)}"
            f"v{fmt(h - 2 * rx)}a{fmt(rx)},{fmt(rx)} 0 0,1 {fmt(-rx)},{fmt(rx)}h{fmt(-(w - 2 * rx))}"
            f"a{fmt(rx)},{fmt(rx)} 0 0,1 {fmt(-rx)},{fmt(-rx)}v{fmt(-(h - 2 * rx))}"
            f"a{fmt(rx)},{fmt(rx)} 0 0,1 {fmt(rx)},{fmt(-rx)}z")


def points_d(pts: str, close: bool) -> str:
    nums = [float(n) for n in re.findall(r"-?\d*\.?\d+(?:e-?\d+)?", pts)]
    pairs = list(zip(nums[0::2], nums[1::2]))
    if not pairs:
        return ""
    d = f"M{fmt(pairs[0][0])},{fmt(pairs[0][1])}" + "".join(f"L{fmt(x)},{fmt(y)}" for x, y in pairs[1:])
    return d + ("z" if close else "")


def shape_to_d(tag: str, a: dict) -> str:
    g = lambda k, d=0.0: float(a.get(k, d) or d)  # noqa: E731
    if tag == "path":
        return a.get("d", "")
    if tag == "circle":
        return circle_d(g("cx"), g("cy"), g("r"))
    if tag == "ellipse":
        return ellipse_d(g("cx"), g("cy"), g("rx"), g("ry"))
    if tag == "rect":
        return rect_d(g("x"), g("y"), g("width"), g("height"), g("rx", g("ry")))
    if tag == "line":
        return f"M{fmt(g('x1'))},{fmt(g('y1'))}L{fmt(g('x2'))},{fmt(g('y2'))}"
    if tag in ("polyline", "polygon"):
        return points_d(a.get("points", ""), tag == "polygon")
    return ""


def vector(paths: list[tuple[str, str]], stroke: float, filled: bool = False) -> str:
    """``paths``: [(path_data, group_rotation_attrs or "")]."""
    body = []
    for d, rot in paths:
        if not d:
            continue
        p = (f'    <path android:pathData="{d}" android:strokeColor="#FF000000" '
             f'android:strokeWidth="{fmt(stroke)}" android:strokeLineCap="round" '
             f'android:strokeLineJoin="round" android:fillColor="{"#FF000000" if filled else "#00000000"}" />')
        body.append(f"    <group {rot}>\n    {p}\n    </group>" if rot else p)
    return (f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<vector xmlns:android="{NS}" android:width="24dp" android:height="24dp" '
            f'android:viewportWidth="24" android:viewportHeight="24">\n' + "\n".join(body) + "\n</vector>\n")


def tabler_icon(name: str) -> str | None:
    f = TABLER / f"{name}.svg"
    if not f.exists():
        return None
    root = ET.fromstring(f.read_text(encoding="utf-8"))
    paths = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "svg" or el.get("stroke") == "none":
            continue                          # the invisible 24x24 bounding path
        d = shape_to_d(tag, el.attrib)
        if d:
            paths.append((d, ""))
    return vector(paths, 2.0)


def emblems() -> dict[str, str]:
    src = EMBLEMS.read_text(encoding="utf-8")
    out = {}
    for m in re.finditer(r"\n  (\w+): \(\n    <>\n([\s\S]*?)\n    </>\n  \),", src):
        role, body = m.group(1), m.group(2)
        paths: list[tuple[str, str]] = []
        # The imperator's laurel leaves are generated with .map(): expand them here.
        for mm in re.finditer(r"\{\[(\[[\s\S]*?\])\]\.map\(\(\[x, y\], i\) => \(\s*<ellipse[^>]*transform=\{`rotate\(\$\{([^}]+)\} \$\{x\} \$\{y\}\)`\}[^>]*/>", body):
            pts = re.findall(r"\[([\d.]+), ([\d.]+)\]", mm.group(1))
            expr = mm.group(2)  # e.g. "-40 + i * 12"
            for i, (x, y) in enumerate(pts):
                angle = eval(expr, {"__builtins__": {}}, {"i": i})  # noqa: S307 — our own JSX
                x, y = float(x), float(y)
                paths.append((ellipse_d(x, y, 1.0, 2.0),
                              f'android:rotation="{fmt(angle)}" android:pivotX="{fmt(x)}" android:pivotY="{fmt(y)}"'))
        body_plain = re.sub(r"\{\[[\s\S]*?\)\)\}", "", body)
        for el in re.finditer(r"<(path|circle|rect|ellipse|line|polyline|polygon)\s([^>]*?)/>", body_plain):
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', el.group(2)))
            paths.append((shape_to_d(el.group(1), attrs), ""))
        out[role] = vector(paths, 1.5)
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    missing = []
    for name in ICONS:
        xml = tabler_icon(name)
        if xml is None:
            missing.append(name)
            continue
        (OUT / f"ic_t_{name.replace('-', '_')}.xml").write_text(xml, encoding="utf-8")
    em = emblems()
    for role, xml in em.items():
        (OUT / f"ic_emblem_{role}.xml").write_text(xml, encoding="utf-8")
    print(f"icons: {len(ICONS) - len(missing)} written, emblems: {len(em)} ({', '.join(sorted(em))})")
    if missing:
        print("missing tabler icons:", ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
