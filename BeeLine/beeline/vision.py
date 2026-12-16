"""Token detection.

How it works
------------
1. The game picture is shrunk to a standard height (WORK_H) so the detector
   behaves the same whatever size the Roblox window is.
2. Every token picture you taught is turned into a set of "views": a few sizes
   (tokens look bigger when closer) and a few widths (tokens spin, so from the
   side they look narrower). Only the middle of each picture is used, so the
   flowers behind the token don't matter.
3. Each view is slid over the field area (normalised cross-correlation). Spots
   that match well enough become candidates.
4. A candidate is thrown away if it looks more like one of your
   "not a token" pictures than like a token, or if it's where your character
   stands.
5. Detections can be saved to the "seen" folder so a proper AI model can be
   trained on your own screen later.
"""
import glob
import json
import os
import threading
import time

import cv2
import numpy as np

from . import config

WORK_H = 540                      # detector works on a 540-pixel-tall copy of the game
SIZES = (0.8, 1.0, 1.25)
WIDTHS = (1.0, 0.65)              # 1.0 = facing you, 0.65 = turned while spinning
INNER = 0.62                      # use the middle 62% of each picture
SEARCH = (0.04, 0.20, 0.96, 0.92) # left, top, right, bottom of the area searched (fractions of the game)


def sensitivity_to_threshold(s):
    s = max(1, min(10, int(s)))
    return 0.92 - s * 0.025       # 1 -> 0.895 (strict) ... 10 -> 0.67 (loose)


SHAPE_GAP = 0.22                  # outline match may be this much lower than the colour match
CROWD = 5                         # this many look-alikes of one picture in view = probably flowers


def edges(img_bgr):
    """Outline picture: shows the token's shape, icon and rim, ignores colour."""
    g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    return cv2.magnitude(gx, gy)


def _inner(img):
    h, w = img.shape[:2]
    ih, iw = max(6, int(h * INNER)), max(6, int(w * INNER))
    y, x = (h - ih) // 2, (w - iw) // 2
    return img[y:y + ih, x:x + iw]


class Picture:
    def __init__(self, path, img, game_h):
        self.path = path
        self.name = os.path.basename(path)
        self.img = img
        self.game_h = game_h or 1080
        self.views = []      # (template, w, h, edge_template)

    def build(self):
        k = WORK_H / float(self.game_h)
        core = _inner(self.img)
        self.views = []
        for s in SIZES:
            for wf in WIDTHS:
                w = max(5, int(round(core.shape[1] * k * s * wf)))
                h = max(5, int(round(core.shape[0] * k * s)))
                t = cv2.resize(core, (w, h), interpolation=cv2.INTER_AREA)
                if float(t.std()) < 4:       # flat picture, can't be matched
                    continue
                self.views.append((t, w, h, edges(t)))


class Library:
    """The token pictures (and not-token pictures) the user taught."""

    def __init__(self):
        self.lock = threading.Lock()
        self.tokens = []
        self.not_tokens = []
        self._sig = None

    @staticmethod
    def _load_dir(folder):
        return Library._load_files(sorted(glob.glob(os.path.join(folder, "*.png"))))

    @staticmethod
    def _load_files(files):
        out = []
        for f in files:
            img = cv2.imread(f, cv2.IMREAD_COLOR)
            if img is None or img.shape[0] < 8 or img.shape[1] < 8:
                continue
            game_h = 1080
            meta = f[:-4] + ".json"
            try:
                with open(meta) as fh:
                    game_h = int(json.load(fh).get("game_h", 1080))
            except (OSError, ValueError):
                pass
            p = Picture(f, img, game_h)
            p.build()
            if p.views:
                out.append(p)
        return out

    def refresh(self, force=False):
        files = glob.glob(os.path.join(config.TOKENS_DIR, "*.png")) + \
            glob.glob(os.path.join(config.NOT_TOKENS_DIR, "*.png"))
        sig = tuple(sorted((f, os.path.getmtime(f)) for f in files if os.path.exists(f)))
        if sig == self._sig and not force:
            return
        tokens = self._load_dir(config.TOKENS_DIR)
        nots = self._load_dir(config.NOT_TOKENS_DIR)
        with self.lock:
            self.tokens, self.not_tokens, self._sig = tokens, nots, sig

    def add_file(self, path, positive=True):
        """Add one new picture without reloading the others."""
        pics = self._load_files([path])
        with self.lock:
            (self.tokens if positive else self.not_tokens).extend(pics)

    def count(self):
        return len(self.tokens), len(self.not_tokens)

    @staticmethod
    def save_picture(frame_bgr, x, y, size, game_h, positive=True):
        """Cut a square around (x, y) of a game picture and keep it."""
        half = max(6, int(size) // 2)
        H, W = frame_bgr.shape[:2]
        x1, y1 = max(0, int(x) - half), max(0, int(y) - half)
        x2, y2 = min(W, int(x) + half), min(H, int(y) + half)
        crop = frame_bgr[y1:y2, x1:x2]
        if crop.shape[0] < 8 or crop.shape[1] < 8:
            return None
        folder = config.TOKENS_DIR if positive else config.NOT_TOKENS_DIR
        base = os.path.join(folder, ("token_" if positive else "not_") + str(int(time.time() * 1000)))
        cv2.imwrite(base + ".png", crop)
        with open(base + ".json", "w") as fh:
            json.dump({"game_h": int(game_h), "size": int(size)}, fh)
        return base + ".png"

    @staticmethod
    def forget_all():
        for folder in (config.TOKENS_DIR, config.NOT_TOKENS_DIR):
            for f in glob.glob(os.path.join(folder, "*")):
                try:
                    os.remove(f)
                except OSError:
                    pass


_POOL = None


def _pool():
    global _POOL
    if _POOL is None:
        from concurrent.futures import ThreadPoolExecutor
        _POOL = ThreadPoolExecutor(max_workers=max(2, min(8, (os.cpu_count() or 4))))
    return _POOL


class Detection:
    __slots__ = ("x", "y", "score", "name", "w", "h", "ai")

    def __init__(self, x, y, score, name, w, h, ai=None):
        self.x, self.y, self.score, self.name, self.w, self.h = x, y, score, name, w, h
        self.ai = ai      # the AI checker's verdict: above 0 = token, None = checker not trained

    def __repr__(self):
        return "Detection(%d,%d %.2f %s)" % (self.x, self.y, self.score, self.name)


class Detector:
    CHECKER_LOOSEN = 0.03     # with a trained AI checker, the picture match may be a bit looser

    def __init__(self, library, player_spot=(0.5, 0.56), checker=None):
        self.lib = library
        self.checker = checker
        self.player_spot = player_spot
        self.threshold = 0.72
        self._last_seen_save = 0

    def set_sensitivity(self, s):
        self.threshold = sensitivity_to_threshold(s)

    def detect(self, frame_bgr, near=None, near_radius=None, save_seen=False, threshold=None, use_checker=True, guards=True):
        """Find tokens in a full game picture (BGR, game client area).

        near=(x, y) limits the search to a box around that point (faster, used while chasing).
        Returns detections in game-picture pixel coordinates, best first.
        """
        saved_threshold = self.threshold
        checking = use_checker and self.checker is not None and self.checker.ready
        if threshold is not None:
            self.threshold = threshold
        elif checking:
            self.threshold -= self.CHECKER_LOOSEN
        try:
            return self._detect(frame_bgr, near, near_radius, save_seen, checking, guards)
        finally:
            self.threshold = saved_threshold

    def _detect(self, frame_bgr, near, near_radius, save_seen, checking=False, guards=True):
        H, W = frame_bgr.shape[:2]
        k = WORK_H / float(H)
        small = cv2.resize(frame_bgr, (max(1, int(W * k)), WORK_H), interpolation=cv2.INTER_AREA)
        sh, sw = small.shape[:2]
        x1, y1 = int(sw * SEARCH[0]), int(sh * SEARCH[1])
        x2, y2 = int(sw * SEARCH[2]), int(sh * SEARCH[3])
        if near is not None:
            r = int((near_radius or 110))
            nx, ny = int(near[0] * k), int(near[1] * k)
            x1, y1 = max(x1, nx - r), max(y1, ny - r)
            x2, y2 = min(x2, nx + r), min(y2, ny + r)
        if x2 - x1 < 12 or y2 - y1 < 12:
            return []
        area = small[y1:y2, x1:x2]
        with self.lib.lock:
            tokens = list(self.lib.tokens)
            nots = list(self.lib.not_tokens)
        area_edges = edges(area)
        shape_min = self.threshold - SHAPE_GAP if guards else -1.0
        jobs = [(pic, v) for pic in tokens for v in pic.views
                if v[2] < area.shape[0] and v[1] < area.shape[1]]
        # each picture/size is checked on its own CPU core where possible
        results = list(_pool().map(lambda j: self._match_view(area, j[1]), jobs)) if len(jobs) > 2 else \
            [self._match_view(area, j[1]) for j in jobs]
        raw = []
        for (pic, (t, tw, th, et)), found in zip(jobs, results):
            if guards and len(found) >= CROWD:
                # lots of near-identical matches = a repeating flower pattern.
                # Only keep matches clearly better than the crowd.
                bar = found[CROWD - 1][0] + 0.06
                found = [f for f in found if f[0] >= bar]
            for score, loc in found:
                # check the outline too (shape, rim and icon), so a same-coloured flower doesn't count
                ex1, ey1 = max(0, loc[0] - 3), max(0, loc[1] - 3)
                patch = area_edges[ey1:loc[1] + th + 3, ex1:loc[0] + tw + 3]
                if patch.shape[0] < th or patch.shape[1] < tw:
                    continue
                shape = float(cv2.matchTemplate(patch, et, cv2.TM_CCOEFF_NORMED).max())
                if shape < shape_min:
                    continue
                raw.append((score, x1 + loc[0] + tw / 2.0, y1 + loc[1] + th / 2.0,
                            pic.name, tw, th))
        raw.sort(key=lambda r: -r[0])
        px, py = self.player_spot[0] * sw, self.player_spot[1] * sh
        keep = []
        for score, cx, cy, name, tw, th in raw:
            if any(abs(cx - d[1]) < max(tw, d[4]) and abs(cy - d[2]) < max(th, d[5]) for d in keep):
                continue      # same token already found by a better view
            if abs(cx - px) < 14 and abs(cy - py) < 22:
                continue      # that's you
            if nots and self._looks_like_not_token(small, cx, cy, tw, th, score, nots):
                continue
            keep.append((score, cx, cy, name, tw, th))
        ai = [None] * len(keep)
        if keep and self.checker is not None and self.checker.ready:
            patches = []
            for _s, cx, cy, _n, tw, th in keep:
                half = max(5, int(th / INNER / 2))
                pt = small[max(0, int(cy) - half):int(cy) + half, max(0, int(cx) - half):int(cx) + half]
                patches.append(pt if min(pt.shape[:2]) >= 4 else np.zeros((8, 8, 3), np.uint8))
            ai = self.checker.score(patches)
        dets = [Detection(int(cx / k), int(cy / k), s, n, int(tw / k), int(th / k), a)
                for (s, cx, cy, n, tw, th), a in zip(keep, ai)]
        if checking:
            dets = [d for d in dets if d.ai is None or d.ai > 0]
        if save_seen and dets:
            self._save_seen(frame_bgr, dets)
        return dets

    def _match_view(self, area, view):
        t, tw, th = view[0], view[1], view[2]
        res = cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED)
        found = []
        for _ in range(CROWD + 3):
            _, score, _, loc = cv2.minMaxLoc(res)
            if score < self.threshold:
                break
            found.append((float(score), loc))
            res[max(0, loc[1] - th // 2):loc[1] + th // 2 + 1, max(0, loc[0] - tw // 2):loc[0] + tw // 2 + 1] = -1
        return found

    @staticmethod
    def _looks_like_not_token(small, cx, cy, tw, th, pos_score, nots):
        pad = max(tw, th)
        x1, y1 = int(max(0, cx - pad)), int(max(0, cy - pad))
        x2, y2 = int(min(small.shape[1], cx + pad)), int(min(small.shape[0], cy + pad))
        patch = small[y1:y2, x1:x2]
        for pic in nots:
            for t, w, h, _e in pic.views:
                if h >= patch.shape[0] or w >= patch.shape[1]:
                    continue
                if abs(h - th) > th * 0.35:
                    continue
                s = float(cv2.matchTemplate(patch, t, cv2.TM_CCOEFF_NORMED).max())
                if s > pos_score - 0.03 or s > 0.85:
                    return True
        return False

    def _save_seen(self, frame, dets):
        now = time.time()
        if now - self._last_seen_save < 3:
            return
        self._last_seen_save = now
        try:
            files = glob.glob(os.path.join(config.SEEN_DIR, "*.png"))
            if len(files) > 1500:
                for f in sorted(files)[:300]:
                    os.remove(f)
            d = dets[0]
            half = max(d.w, d.h)
            crop = frame[max(0, d.y - half):d.y + half, max(0, d.x - half):d.x + half]
            if crop.size:
                cv2.imwrite(os.path.join(config.SEEN_DIR, "seen_%d_%02d.png" % (int(now * 1000), int(d.score * 100))), crop)
        except OSError:
            pass


def draw(frame_bgr, dets, player_spot=None):
    """Picture with boxes drawn round what the detector found (for the preview)."""
    out = frame_bgr.copy()
    t = max(2, frame_bgr.shape[0] // 300)
    for d in dets:
        cv2.rectangle(out, (d.x - d.w, d.y - d.h), (d.x + d.w, d.y + d.h), (0, 230, 0), t)
        cv2.putText(out, "%d%%" % int(d.score * 100), (d.x - d.w, d.y - d.h - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5 * t, (0, 230, 0), t)
    if player_spot:
        H, W = frame_bgr.shape[:2]
        cv2.drawMarker(out, (int(W * player_spot[0]), int(H * player_spot[1])), (255, 180, 0),
                       cv2.MARKER_CROSS, 20 * t, t)
    return out


class Screen:
    """Grabs pictures of the game window."""

    def __init__(self):
        import mss
        self._mss = mss.mss()

    def grab(self, rect):
        left, top, w, h = rect
        shot = self._mss.grab({"left": left, "top": top, "width": w, "height": h})
        return np.ascontiguousarray(np.array(shot)[:, :, :3])


# ---------------------------------------------------------------- view matching
def view_signature(frame_bgr):
    """A tiny summary of what the camera sees, used to compare views."""
    H, W = frame_bgr.shape[:2]
    crop = frame_bgr[int(H * 0.15):int(H * 0.92), int(W * 0.08):int(W * 0.92)]
    gray = cv2.cvtColor(cv2.resize(crop, (96, 54), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(cv2.resize(crop, (192, 108), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [30, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return gray, hist


def view_similarity(a_bgr, b_bgr):
    """0 = nothing alike, 1 = same view. Mixes layout (where things are) and colours."""
    ga, ha = view_signature(a_bgr)
    gb, hb = view_signature(b_bgr)
    if float(ga.std()) < 3 or float(gb.std()) < 3:      # a blank / loading screen matches nothing
        return 0.0
    layout = float(cv2.matchTemplate(ga, gb, cv2.TM_CCOEFF_NORMED)[0, 0])
    colour = float(cv2.compareHist(ha, hb, cv2.HISTCMP_CORREL))
    return max(0.0, 0.5 * layout + 0.5 * colour)


def frame_change(a_bgr, b_bgr):
    """How much the picture changed between two moments (0 = still)."""
    ga = cv2.resize(cv2.cvtColor(a_bgr, cv2.COLOR_BGR2GRAY), (96, 54), interpolation=cv2.INTER_AREA)
    gb = cv2.resize(cv2.cvtColor(b_bgr, cv2.COLOR_BGR2GRAY), (96, 54), interpolation=cv2.INTER_AREA)
    return float(np.mean(cv2.absdiff(ga, gb)))


def ground_similarity(a_bgr, b_bgr):
    """Compare only the colours of the ground and the sides of the view (flowers, walls, trees),
    leaving out the middle where bees, tokens and sparkles move around."""
    def sig(img):
        H, W = img.shape[:2]
        parts = [img[int(H * 0.72):int(H * 0.86), int(W * 0.05):int(W * 0.95)],     # ground in front
                 img[int(H * 0.25):int(H * 0.70), :int(W * 0.15)],                    # left side
                 img[int(H * 0.25):int(H * 0.70), int(W * 0.85):]]                    # right side
        hs = []
        for p in parts:
            small = cv2.resize(p, (max(8, p.shape[1] // 6), max(8, p.shape[0] // 6)), interpolation=cv2.INTER_AREA)
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            h = cv2.calcHist([hsv], [0, 1, 2], None, [18, 4, 4], [0, 180, 0, 256, 0, 256])
            cv2.normalize(h, h)
            hs.append(h)
        return hs
    sa, sb = sig(a_bgr), sig(b_bgr)
    scores = [max(0.0, float(cv2.compareHist(x, y, cv2.HISTCMP_CORREL))) for x, y in zip(sa, sb)]
    return 0.5 * scores[0] + 0.25 * scores[1] + 0.25 * scores[2]


def place_similarity(a_bgr, b_bgr):
    """How alike two views are as places (best of the whole-view and ground-only checks)."""
    return max(view_similarity(a_bgr, b_bgr), ground_similarity(a_bgr, b_bgr))
