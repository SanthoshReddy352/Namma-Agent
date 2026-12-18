"""Make the notification small icon from the app's logo.

Android draws a notification's small icon as a white-on-transparent mask (it
ignores colour), so a full-colour logo turns into a white square. This traces
the silhouette of the engraved bust in desktop/resources/icon.png (the same
source as the launcher icon, see make_launcher.py) into one vector path with
even-odd holes for the blindfold and the face, and writes
res/drawable/ic_stat_namma.xml. Every notification the app posts uses it, with
@color/notification_accent as its tint.

    python mobile/android/tools/make_stat_icon.py

Pillow only: no potrace or OpenCV needed.
"""
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "desktop" / "resources" / "icon.png"
OUT = ROOT / "mobile" / "android" / "app" / "src" / "main" / "res" / "drawable" / "ic_stat_namma.xml"
BG = (246, 248, 252)
GRID = 96          # trace on a 96×96 grid
BLUR = 1.2         # merge the engraving's hatching into solid areas
INK = 45           # 0–255: grid cells darker than this count as logo
EPS = 0.8          # simplification tolerance, in grid cells
VIEW = 24          # the vector's viewport: 24dp, 1dp padding (Material status icon)
PAD = 1.0


def ink_mask() -> list[list[int]]:
    im = Image.open(SRC).convert("RGBA")
    rgb = Image.new("RGBA", im.size, BG + (255,))
    rgb.alpha_composite(im)
    ink = rgb.convert("L").point(lambda v: 255 if v < 200 else 0)
    ink = ink.crop(ink.getbbox())
    side = max(ink.size)
    sq = Image.new("L", (side, side), 0)
    sq.paste(ink, ((side - ink.width) // 2, (side - ink.height) // 2))
    small = sq.resize((GRID, GRID), Image.BOX).filter(ImageFilter.GaussianBlur(BLUR))
    return [[1 if small.getpixel((x, y)) > INK else 0 for x in range(GRID)] for y in range(GRID)]


def drop_specks(m: list[list[int]]) -> None:
    """Remove ink islands and fill holes smaller than 1/400 of the grid."""
    n = len(m)
    for val in (1, 0):
        seen = [[False] * n for _ in range(n)]
        for y in range(n):
            for x in range(n):
                if m[y][x] != val or seen[y][x]:
                    continue
                stack, pts, edge = [(x, y)], [], False
                seen[y][x] = True
                while stack:
                    cx, cy = stack.pop()
                    pts.append((cx, cy))
                    edge |= cx in (0, n - 1) or cy in (0, n - 1)
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if 0 <= nx < n and 0 <= ny < n and not seen[ny][nx] and m[ny][nx] == val:
                            seen[ny][nx] = True
                            stack.append((nx, ny))
                if len(pts) < n * n // 400 and not (val == 0 and edge):
                    for px, py in pts:
                        m[py][px] = 1 - val


def loops(m: list[list[int]]) -> list[list[tuple[int, int]]]:
    """The boundaries between ink and paper, as closed loops of cell corners."""
    n = len(m)

    def ink(x: int, y: int) -> bool:
        return 0 <= x < n and 0 <= y < n and m[y][x] == 1

    nxt: dict = defaultdict(list)
    for y in range(n):
        for x in range(n):
            if not ink(x, y):
                continue
            if not ink(x, y - 1):
                nxt[(x + 1, y)].append((x, y))
            if not ink(x, y + 1):
                nxt[(x, y + 1)].append((x + 1, y + 1))
            if not ink(x - 1, y):
                nxt[(x, y)].append((x, y + 1))
            if not ink(x + 1, y):
                nxt[(x + 1, y + 1)].append((x + 1, y))
    out = []
    while any(nxt.values()):
        start = next(k for k, v in nxt.items() if v)
        loop, cur = [start], nxt[start].pop()
        while cur != start:
            loop.append(cur)
            cur = nxt[cur].pop()
        out.append(loop)
    return out


def rdp(pts: list, eps: float) -> list:
    if len(pts) < 3:
        return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    dx, dy = x2 - x1, y2 - y1
    length = (dx * dx + dy * dy) ** 0.5 or 1e-9
    i, dmax = 0, 0.0
    for k in range(1, len(pts) - 1):
        x, y = pts[k]
        d = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / length
        if d > dmax:
            i, dmax = k, d
    if dmax > eps:
        return rdp(pts[: i + 1], eps)[:-1] + rdp(pts[i:], eps)
    return [pts[0], pts[-1]]


def simplify(loop: list, eps: float) -> list:
    a = loop[0]
    j = max(range(len(loop)), key=lambda k: (loop[k][0] - a[0]) ** 2 + (loop[k][1] - a[1]) ** 2)
    return rdp(loop[: j + 1], eps)[:-1] + rdp(loop[j:] + [a], eps)[:-1]


def chaikin(p: list, rounds: int = 2) -> list:
    for _ in range(rounds):
        q = []
        for i in range(len(p)):
            (x0, y0), (x1, y1) = p[i], p[(i + 1) % len(p)]
            q += [(0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1), (0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1)]
        p = q
    return p


def path_data() -> str:
    m = ink_mask()
    drop_specks(m)
    scale = (VIEW - 2 * PAD) / GRID
    parts = []
    for loop in loops(m):
        pts = simplify(loop, EPS)
        if len(pts) < 3:
            continue
        smooth = chaikin(pts)
        smooth = simplify(smooth, 0.12)                     # drop near-collinear points
        xy = [(PAD + x * scale, PAD + y * scale) for x, y in smooth]
        parts.append("M" + "L".join(f"{x:.2f},{y:.2f}" for x, y in xy) + "Z")
    return "".join(parts)


def main() -> None:
    d = path_data()
    OUT.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!-- The app's logo (the engraved bust) as a notification small icon: white on\n"
        "     transparent, traced by mobile/android/tools/make_stat_icon.py. Don't edit by hand. -->\n"
        '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        f'    android:width="24dp" android:height="24dp" android:viewportWidth="{VIEW}" android:viewportHeight="{VIEW}">\n'
        f'    <path android:fillColor="#FFFFFFFF" android:fillType="evenOdd"\n        android:pathData="{d}" />\n'
        "</vector>\n",
        encoding="utf-8")
    print(OUT, len(d), "chars")


if __name__ == "__main__":
    main()
