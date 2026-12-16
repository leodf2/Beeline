"""BeeLine's AI checker: a small learned model that answers "is this a token?".

The picture matcher (vision.py) finds candidate spots quickly. This checker then
looks at each spot and decides token / not token. It is trained on YOUR
answers: every token you click is a "yes", every right-click is a "no", and
plain patches of your field (mostly flowers) are extra "no" examples.

Model: shape features (gradient histograms, "HOG") + colour histogram ->
a small neural network (one hidden layer) written with numpy, so nothing
extra to install. Training takes a few seconds and runs in the background.
"""
import glob
import os
import threading

import cv2
import numpy as np

from . import config
from .config import log

SIDE = 32
MODEL_FILE = os.path.join(config.DATA_DIR, "token_checker.npz")
AUTO_NEG_DIR = os.path.join(config.DATA_DIR, "not_tokens_auto")
AI_YES_DIR = os.path.join(config.DATA_DIR, "ai_tokens")       # tokens you confirmed in the review grid
REVIEW_DIR = os.path.join(config.DATA_DIR, "to_review")       # guesses collected while farming
for _d in (AUTO_NEG_DIR, AI_YES_DIR, REVIEW_DIR):
    os.makedirs(_d, exist_ok=True)
MAX_REVIEW = 400
MIN_YES, MIN_NO = 3, 10

def hog(gray):
    """Gradient-direction histograms in 8x8 cells, normalised over 2x2 cell blocks."""
    g = gray.astype(np.float32)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=1)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=1)
    mag = np.sqrt(gx * gx + gy * gy)
    ang = (np.degrees(np.arctan2(gy, gx)) % 180.0) / 20.0          # 9 bins of 20 degrees
    b0 = np.floor(ang).astype(np.int32) % 9
    frac = ang - np.floor(ang)
    b1 = (b0 + 1) % 9
    cells = SIDE // 8
    hist = np.zeros((cells, cells, 9), np.float32)
    cy, cx = np.divmod(np.arange(SIDE * SIDE), SIDE)
    cy, cx = (cy // 8).reshape(SIDE, SIDE), (cx // 8).reshape(SIDE, SIDE)
    np.add.at(hist, (cy, cx, b0), mag * (1 - frac))
    np.add.at(hist, (cy, cx, b1), mag * frac)
    blocks = []
    for i in range(cells - 1):
        for j in range(cells - 1):
            v = hist[i:i + 2, j:j + 2].ravel()
            v = v / (np.linalg.norm(v) + 1e-6)
            blocks.append(np.minimum(v, 0.2))
    out = np.concatenate(blocks)
    return out / (np.linalg.norm(out) + 1e-6)


def features(patch_bgr):
    p = cv2.resize(patch_bgr, (SIDE, SIDE), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(p, cv2.COLOR_BGR2GRAY)
    shape = hog(gray) * 4.0
    hsv = cv2.cvtColor(p, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [12, 4], [0, 180, 0, 256]).ravel()
    hist /= hist.sum() + 1e-6
    # brightness pattern: tokens have a bright rim and a contrasting icon
    small = cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    small = (small - small.mean()) / (small.std() + 1e-6) * 0.1
    return np.concatenate([shape, hist * 2.0, small]).astype(np.float32)


def _augment(img):
    """Extra training copies: turned (spinning), a little bigger/smaller, brighter/darker."""
    out = [img]
    h, w = img.shape[:2]
    for wf in (0.8, 0.6):
        sq = cv2.resize(img, (max(4, int(w * wf)), h))
        pad = (w - sq.shape[1]) // 2
        canvas = img.copy()
        canvas[:, pad:pad + sq.shape[1]] = sq
        out.append(canvas)
    c = max(2, int(min(h, w) * 0.08))
    out.append(img[c:h - c, c:w - c])                                   # a bit zoomed in
    out.append(cv2.copyMakeBorder(img, c, c, c, c, cv2.BORDER_REPLICATE))  # a bit zoomed out
    out.append(cv2.convertScaleAbs(img, alpha=1.15, beta=10))
    out.append(cv2.convertScaleAbs(img, alpha=0.85, beta=-10))
    return out


def _load(folder, limit=None):
    files = sorted(glob.glob(os.path.join(folder, "*.png")))
    if limit:
        files = files[-limit:]
    imgs = []
    for f in files:
        im = cv2.imread(f, cv2.IMREAD_COLOR)
        if im is not None and min(im.shape[:2]) >= 8:
            imgs.append(im)
    return imgs


class TinyNet:
    """features -> 32 hidden units (ReLU) -> token probability."""

    def __init__(self, n_in=None, hidden=32, params=None):
        if params is not None:
            self.mu, self.sd, self.W1, self.b1, self.W2, self.b2 = params
            return
        rng = np.random.default_rng(0)
        self.mu = np.zeros(n_in, np.float32)
        self.sd = np.ones(n_in, np.float32)
        self.W1 = (rng.standard_normal((n_in, hidden)) * np.sqrt(2.0 / n_in)).astype(np.float32)
        self.b1 = np.zeros(hidden, np.float32)
        self.W2 = (rng.standard_normal((hidden, 1)) * np.sqrt(1.0 / hidden)).astype(np.float32)
        self.b2 = np.zeros(1, np.float32)

    def logits(self, X):
        h = np.maximum(0, ((X - self.mu) / self.sd) @ self.W1 + self.b1)
        return (h @ self.W2 + self.b2).ravel()

    def fit(self, X, y, w, epochs=150, lr=0.01, l2=1e-3):
        self.mu = X.mean(0)
        self.sd = X.std(0) + 1e-3
        Xn = (X - self.mu) / self.sd
        params = [self.W1, self.b1, self.W2, self.b2]
        m = [np.zeros_like(p) for p in params]
        v = [np.zeros_like(p) for p in params]
        rng = np.random.default_rng(1)
        t = 0
        n = len(X)
        for _ in range(epochs):
            order = rng.permutation(n)
            for s in range(0, n, 128):
                idx = order[s:s + 128]
                xb, yb, wb = Xn[idx], y[idx], w[idx]
                hpre = xb @ self.W1 + self.b1
                h = np.maximum(0, hpre)
                z = (h @ self.W2 + self.b2).ravel()
                p = 1 / (1 + np.exp(-np.clip(z, -30, 30)))
                dz = ((p - yb) * wb / wb.sum())[:, None]
                gW2 = h.T @ dz + l2 * self.W2
                gb2 = dz.sum(0)
                dh = (dz @ self.W2.T) * (hpre > 0)
                gW1 = xb.T @ dh + l2 * self.W1
                gb1 = dh.sum(0)
                t += 1
                for i, (p_, g) in enumerate(zip(params, (gW1, gb1, gW2, gb2))):
                    m[i] = 0.9 * m[i] + 0.1 * g
                    v[i] = 0.999 * v[i] + 0.001 * g * g
                    p_ -= lr * (m[i] / (1 - 0.9 ** t)) / (np.sqrt(v[i] / (1 - 0.999 ** t)) + 1e-8)

    def save(self, path):
        np.savez(path, mu=self.mu, sd=self.sd, W1=self.W1, b1=self.b1, W2=self.W2, b2=self.b2)

    @classmethod
    def load(cls, path):
        d = np.load(path)
        return cls(params=(d["mu"], d["sd"], d["W1"], d["b1"], d["W2"], d["b2"]))


class Checker:
    def __init__(self):
        self.net = None
        self.lock = threading.Lock()
        self.training = False
        self.info = "not trained yet"
        self.load()

    @property
    def ready(self):
        return self.net is not None

    def load(self):
        if os.path.exists(MODEL_FILE):
            try:
                self.net = TinyNet.load(MODEL_FILE)
                self.info = "ready"
            except Exception:
                self.net = None

    def train_async(self, done=None):
        if self.training:
            return
        self.training = True

        def work():
            try:
                self.train()
            except Exception as e:
                log("checker training failed: %s" % e)
                self.info = "training failed (see log)"
            finally:
                self.training = False
                if done:
                    done()
        threading.Thread(target=work, daemon=True).start()

    def train(self):
        yes = _load(config.TOKENS_DIR) + _load(AI_YES_DIR, limit=1500)
        no = _load(config.NOT_TOKENS_DIR)
        auto = _load(AUTO_NEG_DIR, limit=1500)
        if len(yes) < MIN_YES or len(no) + len(auto) < MIN_NO:
            self.info = "needs at least %d tokens taught" % MIN_YES
            return False
        X, y, w = [], [], []
        for im in yes:
            for a in _augment(im):
                X.append(features(a)); y.append(1.0); w.append(1.0)
        for im in no:                      # things you said are NOT tokens count extra
            for a in _augment(im)[:3]:
                X.append(features(a)); y.append(0.0); w.append(3.0)
        for im in auto:
            X.append(features(im)); y.append(0.0); w.append(1.0)
        X = np.array(X, np.float32)
        y = np.array(y, np.float32)
        w = np.array(w, np.float32)
        # balance yes/no so lots of flower examples don't drown out the tokens
        pos, neg = w[y == 1].sum(), w[y == 0].sum()
        w[y == 1] *= max(1.0, neg / max(pos, 1e-6))
        net = TinyNet(X.shape[1])
        net.fit(X, y, w, epochs=120 if len(X) < 3000 else 60)
        with self.lock:
            self.net = net
        net.save(MODEL_FILE)
        self.info = "ready (learned from %d tokens and %d not-tokens)" % (len(yes), len(no) + len(auto))
        log("checker trained: " + self.info)
        return True

    def score(self, patches):
        """Confidence for each patch: above 0 = token."""
        with self.lock:
            net = self.net
        if net is None or not patches:
            return [1.0] * len(patches)
        X = np.array([features(p) for p in patches], np.float32)
        return [float(v) for v in net.logits(X)]

    def reset(self):
        with self.lock:
            self.net = None
        self.info = "not trained yet"
        for f in [MODEL_FILE] + glob.glob(os.path.join(AUTO_NEG_DIR, "*.png")) + \
                glob.glob(os.path.join(AI_YES_DIR, "*.png")) + glob.glob(os.path.join(REVIEW_DIR, "*.png")):
            try:
                os.remove(f)
            except OSError:
                pass


def save_auto_negatives(frame, size, avoid, count=15, rng=None):
    """Save plain patches of the field (away from tokens) as extra 'not a token' examples."""
    rng = rng or np.random.default_rng()
    H, W = frame.shape[:2]
    half = max(8, int(size) // 2)
    saved = 0
    files = sorted(glob.glob(os.path.join(AUTO_NEG_DIR, "*.png")))
    for f in files[:-900] if len(files) > 1000 else []:
        os.remove(f)
    import time
    stamp = int(time.time() * 1000)
    for _ in range(count * 6):
        if saved >= count:
            break
        x = int(rng.integers(int(W * 0.06) + half, int(W * 0.94) - half))
        y = int(rng.integers(int(H * 0.25) + half, int(H * 0.92) - half))
        if any(abs(x - ax) < half * 3 and abs(y - ay) < half * 3 for ax, ay in avoid):
            continue
        cv2.imwrite(os.path.join(AUTO_NEG_DIR, "auto_%d_%02d.png" % (stamp, saved)),
                    frame[y - half:y + half, x - half:x + half])
        saved += 1
    return saved


def save_hard_negatives(frame, dets, avoid, inner, limit=25):
    """Spots that look a bit like a token but scored too low to be one (in a real field
    these are nearly always flowers). They're the most useful 'not a token' examples."""
    import time
    stamp = int(time.time() * 1000)
    saved = 0
    for d in sorted(dets, key=lambda d: -d.score):
        if saved >= limit:
            break
        half = max(6, int(d.h / inner / 2))
        if any(abs(d.x - ax) < half * 2 and abs(d.y - ay) < half * 2 for ax, ay in avoid):
            continue
        crop = frame[max(0, d.y - half):d.y + half, max(0, d.x - half):d.x + half]
        if min(crop.shape[:2]) < 8:
            continue
        cv2.imwrite(os.path.join(AUTO_NEG_DIR, "hard_%d_%02d.png" % (stamp, saved)), crop)
        avoid = list(avoid) + [(d.x, d.y)]
        saved += 1
    return saved


def save_for_review(frame, dets, inner):
    """Keep guesses seen while farming so you can sort them later in one go."""
    files = glob.glob(os.path.join(REVIEW_DIR, "*.png"))
    if len(files) >= MAX_REVIEW:
        return 0
    import time
    stamp = int(time.time() * 1000)
    n = 0
    for i, d in enumerate(dets[:6]):
        half = max(6, int(d.h / inner / 2))
        crop = frame[max(0, d.y - half):d.y + half, max(0, d.x - half):d.x + half]
        if min(crop.shape[:2]) < 8:
            continue
        cv2.imwrite(os.path.join(REVIEW_DIR, "g_%d_%d_%02d.png" % (stamp, i, int(d.score * 100))), crop)
        n += 1
    return n


def review_files():
    return sorted(glob.glob(os.path.join(REVIEW_DIR, "*.png")))


def sort_reviewed(path, is_token):
    """Move a reviewed guess to the AI checker's yes or no pile."""
    import shutil
    dest = AI_YES_DIR if is_token else AUTO_NEG_DIR
    try:
        shutil.move(path, os.path.join(dest, os.path.basename(path)))
    except OSError:
        pass
