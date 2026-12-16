"""Reads how full your bag is from the pollen bar on screen.

During setup (F6 twice, with an EMPTY bag) BeeLine remembers what the empty bar
looks like at 60 points from its left end to its right end. Later, every point
that looks different from "empty" counts as filled, which gives a percentage.
"""
SAMPLES = 60


def points(left, right, W, H):
    """Screen points (inside the game picture) along the bar, left to right."""
    lx, ly = left[0] * W, left[1] * H
    rx, ry = right[0] * W, right[1] * H
    out = []
    for i in range(SAMPLES):
        t = i / (SAMPLES - 1)
        out.append((int(round(lx + (rx - lx) * t)), int(round(ly + (ry - ly) * t))))
    return out


def bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


def sample(img_bgr, pts, origin=(0, 0)):
    """Colours (r, g, b) at the points. img may be a crop starting at origin."""
    ox, oy = origin
    out = []
    h, w = img_bgr.shape[:2]
    for x, y in pts:
        px = img_bgr[min(h - 1, max(0, y - oy)), min(w - 1, max(0, x - ox))]
        out.append([int(px[2]), int(px[1]), int(px[0])])
    return out


def percent(colours, empty, tolerance):
    """Share of the bar that no longer looks empty, 0-100."""
    if not empty or len(empty) != len(colours):
        return None
    filled = sum(1 for c, e in zip(colours, empty) if max(abs(a - b) for a, b in zip(c, e)) > tolerance)
    return 100.0 * filled / len(colours)
