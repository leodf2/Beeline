"""Things BeeLine looks for at the hive (all measured on the game picture).

- the blue honey balloon floating over YOUR hive (the one in the middle of the view)
- the red "Stop Making Honey" button (shown while honey is being made)
- the white "E" key box (shown when you stand on your hive pad)
"""
import cv2
import numpy as np


def _region(frame, x1, y1, x2, y2):
    H, W = frame.shape[:2]
    return frame[int(H * y1):int(H * y2), int(W * x1):int(W * x2)]


def balloon_size(frame):
    """0 = no balloon. Otherwise the share of the middle of the view the balloon covers.
    The balloon is a big, round, see-through blue shape; blue hives and blue bees are
    patchy, so they don't count."""
    reg = _region(frame, 0.30, 0.05, 0.70, 0.60)
    if reg.size == 0:
        return 0.0
    small = cv2.resize(reg, (320, max(8, int(320 * reg.shape[0] / reg.shape[1]))), interpolation=cv2.INTER_AREA)
    m = cv2.inRange(cv2.cvtColor(small, cv2.COLOR_BGR2HSV), (105, 90, 80), (130, 255, 255))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, _lab, st, _c = cv2.connectedComponentsWithStats(m)
    if n <= 1:
        return 0.0
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    area, w, h = st[i, cv2.CC_STAT_AREA], st[i, cv2.CC_STAT_WIDTH], st[i, cv2.CC_STAT_HEIGHT]
    share = area / float(m.size)
    fill = area / float(max(1, w * h))
    round_enough = 0.6 < w / float(max(1, h)) < 1.6
    if share > 0.012 and fill > 0.55 and round_enough:
        return share
    return 0.0


def _share(frame, box, lo, hi, lo2=None, hi2=None):
    hsv = cv2.cvtColor(_region(frame, *box), cv2.COLOR_BGR2HSV)
    if hsv.size == 0:
        return 0.0
    m = cv2.inRange(hsv, lo, hi)
    if lo2 is not None:
        m |= cv2.inRange(hsv, lo2, hi2)
    return float(m.mean()) / 255.0


def making_honey(frame):
    """True while the red 'Stop Making Honey' button is showing."""
    return _share(frame, (0.445, 0.06, 0.59, 0.13), (0, 140, 120), (8, 255, 255), (172, 140, 120), (180, 255, 255)) > 0.3


def at_hive(frame):
    """True when the white 'E' key box is showing (you're standing at your hive)."""
    return _share(frame, (0.41, 0.06, 0.445, 0.13), (0, 0, 215), (180, 40, 255)) > 0.4


def pollen_view(frame):
    """The pollen counter at the top of the screen ("Pollen 1,234/5,678" and its bar), in grey."""
    reg = _region(frame, 0.52, 0.02, 0.66, 0.06)
    if reg.size == 0:
        return None
    return cv2.cvtColor(cv2.resize(reg, (270, 40), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


def pollen_changed(a, b):
    """True if the pollen counter looks different (digits changed = pollen is being collected)."""
    if a is None or b is None or a.shape != b.shape:
        return True
    diff = cv2.absdiff(a, b)
    return float(np.count_nonzero(diff > 45)) / diff.size > 0.004
