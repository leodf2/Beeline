"""Session statistics and the hourly Discord report (text + chart picture)."""
import threading
import time

import cv2
import numpy as np

COL = {"gathering": (93, 165, 59), "converting": (26, 140, 245), "travelling": (230, 160, 60), "idle": (110, 110, 110)}
NAMES = {"gathering": "Gathering", "converting": "Making honey", "travelling": "Travelling", "idle": "Other"}


def fmt(secs):
    secs = int(secs)
    h, m, s = secs // 3600, secs % 3600 // 60, secs % 60
    return "%dh%02dm" % (h, m) if h else "%dm%02ds" % (m, s)


class Stats:
    def __init__(self):
        self.lock = threading.Lock()
        self.start = time.time()
        self.state = "idle"
        self.state_since = self.start
        self.spans = []            # (start, end, state)
        self.samples = []          # (time, bag % or None)
        self.events = []           # (time, kind) kind: round, bagfull, token, missed, error
        self.last_report = self.start

    def set_state(self, state):
        with self.lock:
            now = time.time()
            if state != self.state:
                self.spans.append((self.state_since, now, self.state))
                self.state, self.state_since = state, now

    def event(self, kind):
        with self.lock:
            self.events.append((time.time(), kind))

    def sample(self, bag):
        with self.lock:
            self.samples.append((time.time(), bag))
            cutoff = time.time() - 6 * 3600
            if len(self.samples) > 5000:
                self.samples = [s for s in self.samples if s[0] > cutoff]

    def _spans_between(self, a, b):
        spans = self.spans + [(self.state_since, time.time(), self.state)]
        out = []
        for s, e, st in spans:
            s2, e2 = max(s, a), min(e, b)
            if e2 > s2:
                out.append((s2, e2, st))
        return out

    def activity(self, a, b):
        tot = {}
        for s, e, st in self._spans_between(a, b):
            tot[st] = tot.get(st, 0) + (e - s)
        return tot

    def count(self, kind, a, b):
        return sum(1 for t, k in self.events if k == kind and a <= t <= b)

    # ------------------------------------------------------------ report
    def report(self, period_start=None):
        """(title, fields, chart picture) for the period since the last report."""
        with self.lock:
            now = time.time()
            a = period_start or self.last_report
            act = self.activity(a, now)
            sess = self.activity(self.start, now)
            fields = [
                ("This hour", "Rounds: %d\nBag full: %d times\nTokens: %d\nMissed field: %d"
                 % (self.count("round", a, now), self.count("bagfull", a, now),
                    self.count("token", a, now), self.count("missed", a, now))),
                ("Session", "Duration: %s\nRounds: %d\nTokens: %d\nErrors: %d"
                 % (fmt(now - self.start), self.count("round", self.start, now),
                    self.count("token", self.start, now), self.count("error", self.start, now))),
                ("Activity", "\n".join("%s %s: %s" % ({"gathering": "🟢", "converting": "🟠", "travelling": "🔵",
                                                       "idle": "⚪"}[k], NAMES[k], fmt(act.get(k, 0)))
                                       for k in ("gathering", "converting", "travelling", "idle") if act.get(k))
                 or "-"),
            ]
            gather_share = 100.0 * sess.get("gathering", 0) / max(1, now - self.start)
            fields.append(("Efficiency", "%.0f%% of the session spent gathering" % gather_share))
            chart = self.chart(a, now)
            self.last_report = now
        title = "[%s] Hourly Report" % time.strftime("%H:%M:%S")
        return title, fields, chart

    def chart(self, a, b, W=900, H=300):
        img = np.full((H, W, 3), (32, 30, 28), np.uint8)
        L, R = 50, W - 15
        span = max(1.0, b - a)

        def x(t):
            return int(L + (R - L) * (t - a) / span)
        # bag % panel
        top, bot = 30, 190
        cv2.putText(img, "Bag %", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (220, 220, 220), 1, cv2.LINE_AA)
        for p in (0, 50, 100):
            y = int(bot - (bot - top) * p / 100)
            cv2.line(img, (L, y), (R, y), (70, 68, 66), 1)
            cv2.putText(img, str(p), (14, y + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (160, 160, 160), 1, cv2.LINE_AA)
        pts = [(x(t), int(bot - (bot - top) * v / 100)) for t, v in self.samples if a <= t <= b and v is not None]
        if len(pts) > 1:
            poly = np.array(pts + [(pts[-1][0], bot), (pts[0][0], bot)], np.int32)
            overlay = img.copy()
            cv2.fillPoly(overlay, [poly], (40, 150, 200))
            img = cv2.addWeighted(overlay, 0.35, img, 0.65, 0)
            cv2.polylines(img, [np.array(pts, np.int32)], False, (60, 190, 245), 2, cv2.LINE_AA)
        # token / bag-full markers
        for t, k in self.events:
            if a <= t <= b and k == "token":
                cv2.circle(img, (x(t), top - 6), 3, (80, 220, 255), -1)
            if a <= t <= b and k == "missed":
                cv2.drawMarker(img, (x(t), top - 6), (60, 60, 240), cv2.MARKER_TILTED_CROSS, 8, 2)
        # activity bar
        cv2.putText(img, "Activity", (L, 214), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (220, 220, 220), 1, cv2.LINE_AA)
        for s, e, st in self._spans_between(a, b):
            cv2.rectangle(img, (x(s), 222), (max(x(s) + 1, x(e)), 248), COL.get(st, COL["idle"]), -1)
        # legend + time axis
        lx = L
        for k in ("gathering", "converting", "travelling"):
            cv2.rectangle(img, (lx, 262), (lx + 12, 274), COL[k], -1)
            cv2.putText(img, NAMES[k], (lx + 16, 273), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (220, 220, 220), 1, cv2.LINE_AA)
            lx += 150
        for i in range(5):
            t = a + span * i / 4
            cv2.putText(img, time.strftime("%H:%M", time.localtime(t)), (x(t) - 18, 294),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (160, 160, 160), 1, cv2.LINE_AA)
        return img
