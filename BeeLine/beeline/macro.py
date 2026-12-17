"""The farming loop: reset -> make honey -> walk to field -> gather (+ grab tokens) -> repeat."""
import glob
import math
import os
import shutil
import threading
import time

import cv2
import numpy as np

from . import bagmeter, classifier, config, hive, notify, patterns, stats, vision, winio
from .config import log


class Stopped(Exception):
    pass


# ---------------------------------------------------------------- routes
HIVE_SLOT = 1    # which of the 6 hive slots you use; each slot has its own routes


def slot_dir(slot=None):
    return os.path.join(config.ROUTES_DIR, "hive %d" % (slot or HIVE_SLOT))


def _safe(name):
    return "".join(c for c in name if c not in '\\/:*?"<>|').strip()


def route_file(name, write=False):
    """Routes live in routes/hive N/ for the hive slot you picked. Routes recorded before hive
    slots existed sit in routes/ and are used for any slot that has no route of its own."""
    mine = os.path.join(slot_dir(), _safe(name) + ".txt")
    if write:
        os.makedirs(slot_dir(), exist_ok=True)
        return mine
    shared = os.path.join(config.ROUTES_DIR, _safe(name) + ".txt")
    return mine if os.path.exists(mine) or not os.path.exists(shared) else shared


def is_shared_route(name):
    return os.path.dirname(route_file(name)) == os.path.normpath(config.ROUTES_DIR)


def list_routes():
    files = glob.glob(os.path.join(config.ROUTES_DIR, "*.txt")) + glob.glob(os.path.join(slot_dir(), "*.txt"))
    names = {os.path.splitext(os.path.basename(f))[0] for f in files}
    return sorted(n for n in names if not n.endswith(BACK))


BACK = ".back"   # "<field>.back.txt" = the way back from that field to the hive


def has_way_back(name):
    return os.path.exists(route_file(name + BACK))


def load_route(name):
    """Route file lines look like  1234|down|w  (same format as the old AutoHotkey macro).
    Mouse lines:  1234|move|dx,dy   1234|rdown|   1234|rup|
    Key events come back as (t, True/False, key); mouse events as (t, None, ("move", dx, dy)) etc."""
    events = []
    with open(route_file(name), encoding="utf-8", errors="ignore") as f:
        for line in f:
            p = line.strip().split("|")
            if len(p) < 2 or not p[0].strip().isdigit():
                continue
            t = int(p[0]) / 1000.0
            if p[1] == "move" and len(p) >= 3:
                try:
                    dx, dy = (int(v) for v in p[2].split(","))
                except ValueError:
                    continue
                events.append((t, None, ("move", dx, dy)))
            elif p[1] in ("rdown", "rup"):
                events.append((t, None, (p[1],)))
            elif len(p) >= 3:
                key = winio.AHK_NAMES.get(p[2], p[2].lower())
                if key in winio.KEYS:
                    events.append((t, p[1] == "down", key))
    return events


def save_route(name, events):
    with open(route_file(name, write=True), "w", encoding="utf-8") as f:
        for t, down, key in events:
            ms = int(t * 1000)
            if down is None:
                if key[0] == "move":
                    f.write("%d|move|%d,%d\n" % (ms, key[1], key[2]))
                else:
                    f.write("%d|%s|\n" % (ms, key[0]))
            else:
                f.write("%d|%s|%s\n" % (ms, "down" if down else "up", key))


def mouse_total(events):
    return (sum(k[1] for _t, d, k in events if d is None and k[0] == "move"),
            sum(k[2] for _t, d, k in events if d is None and k[0] == "move"))


def reversed_mouse(events):
    """The route's mouse movements played backwards: turns the camera back the way it came."""
    moves = [(t, d, k) for t, d, k in events if d is None]
    if not any(k[0] == "move" for _t, _d, k in moves):
        return []
    end = moves[-1][0]
    out = []
    for t, _d, k in reversed(moves):
        if k[0] == "move":
            out.append((end - t, None, ("move", -k[1], -k[2])))
        else:
            out.append((end - t, None, ("rup",) if k[0] == "rdown" else ("rdown",)))
    return out


def snapshot_file(name, which, write=False):
    """Picture of the view at the start ('start') or end ('end') of a recorded route."""
    return route_file(name, write)[:-4] + "." + which + ".png"


def save_snapshot(name, which, frame):
    ok, buf = cv2.imencode(".png", frame)
    if ok:
        buf.tofile(snapshot_file(name, which, write=True))


def load_snapshot(name, which):
    f = snapshot_file(name, which)
    if not os.path.exists(f):
        return None
    return cv2.imdecode(np.fromfile(f, np.uint8), cv2.IMREAD_COLOR)


def route_turns(events):
    """Net camera turn steps in a route (+1 per ',' press, -1 per '.')."""
    return sum((1 if k == "," else -1) for _t, down, k in events if down and k in (",", "."))


def find_old_routes():
    """Folders where the old AutoHotkey macro may have saved routes."""
    home = os.path.expanduser("~")
    cands = [os.path.join(os.environ.get("APPDATA", ""), "BSS Macro", "paths")]
    for base in ("Desktop", "Downloads", "Documents", os.path.join("OneDrive", "Desktop")):
        cands += glob.glob(os.path.join(home, base, "BSS Macro*", "paths"))
        cands += glob.glob(os.path.join(home, base, "*", "BSS Macro*", "paths"))
    cands += glob.glob("C:\\BSS Macro*\\paths")
    return [c for c in cands if os.path.isdir(c) and glob.glob(os.path.join(c, "*.txt"))]


def import_routes(folders):
    n = 0
    for folder in folders:
        for f in glob.glob(os.path.join(folder, "*.txt")):
            dest = os.path.join(config.ROUTES_DIR, os.path.basename(f))
            if not os.path.exists(dest):
                shutil.copy2(f, dest)
                n += 1
    return n


class Recorder:
    """Records the keys you press (and how you move the mouse) while walking to a field."""

    def __init__(self):
        self.active = False
        self.events = []
        self.held = set()
        self.t0 = 0
        self.right = False
        self._acc = [0, 0, 0.0]      # mouse movement gathered over 10 ms

    def begin(self):
        self.events, self.held, self.right = [], set(), False
        self._acc = [0, 0, 0.0]
        self.t0 = time.perf_counter()
        self.active = True

    def on_key(self, name, down):
        if not self.active or name not in winio.ROUTE_KEYS:
            return
        if down and name in self.held:
            return          # key repeat
        if not down and name not in self.held:
            return
        self._flush_mouse()
        (self.held.add if down else self.held.discard)(name)
        self.events.append((time.perf_counter() - self.t0, down, name))

    def on_mouse(self, kind, dx, dy):
        if not self.active:
            return
        t = time.perf_counter() - self.t0
        if kind == "move":
            if self._acc[0] or self._acc[1]:
                if t - self._acc[2] > 0.01:
                    self._flush_mouse()
                    self._acc = [dx, dy, t]
                else:
                    self._acc[0] += dx
                    self._acc[1] += dy
            else:
                self._acc = [dx, dy, t]
        elif kind == "rdown" and not self.right:
            self._flush_mouse()
            self.right = True
            self.events.append((t, None, ("rdown",)))
        elif kind == "rup" and self.right:
            self._flush_mouse()
            self.right = False
            self.events.append((t, None, ("rup",)))

    def _flush_mouse(self):
        dx, dy, t = self._acc
        if dx or dy:
            self.events.append((t, None, ("move", dx, dy)))
        self._acc = [0, 0, 0.0]

    def end(self):
        self._flush_mouse()
        self.active = False
        t = time.perf_counter() - self.t0
        for k in list(self.held):
            self.events.append((t, False, k))
        if self.right:
            self.events.append((t, None, ("rup",)))
        self.events.sort(key=lambda e: e[0])
        return self.events


# ---------------------------------------------------------------- the bot
PATTERNS = {
    # list of (keys, length multiplier)
    "Square": [("w", 1), ("d", 1), ("s", 1), ("a", 1)],
    "Diamond": [("w d", 1), ("d s", 1), ("s a", 1), ("a w", 1)],
    "Lines": [("d", 3), ("w", .5), ("a", 3), ("w", .5), ("d", 3), ("s", .5), ("a", 3), ("s", .5)],
    "Zigzag": [("w d", 1), ("w a", 1), ("w d", 1), ("s a", 1), ("s d", 1), ("s a", 1)],
}


class Bot:
    def __init__(self, settings, library, status_cb, preview_cb=None):
        self.S = settings
        self.lib = library
        self.status_cb = status_cb
        self.preview_cb = preview_cb
        self.checker = classifier.Checker()
        self._tokens_on = False
        self._last_token_check = 0
        self.detector = vision.Detector(library, checker=self.checker)
        self.thread = None
        self.running = False
        self.paused = False
        self._stop = threading.Event()
        self.held = set()
        self.mouse_held = False
        self.screen = None
        self.rect = None
        self.tokens_collected = 0
        self.last_bag = None
        self.discord = notify.Discord(settings)
        self.stats = stats.Stats()
        self.cam_turns = 0          # camera turn steps not yet undone (+ = ',')
        self.mouse_undo = []        # mouse movements that undo the last route's camera turns
        self.preview_on = True
        self._last_preview = 0
        self._last_review = 0

    # ------------------------------------------------ control
    def start(self):
        if self.running:
            return
        self._stop.clear()
        self.paused = False
        self.running = True
        self.stats = stats.Stats()
        self.thread = threading.Thread(target=self._main, daemon=True)
        self.thread.start()
        threading.Thread(target=self._reporter, daemon=True).start()

    def _reporter(self):
        """Every 15 s note the bag %, and send the hourly Discord report on the hour."""
        try:
            scr = vision.Screen()
        except Exception:
            scr = None
        every = max(10, int(self.S["report_minutes"])) * 60
        nxt = (int(time.time()) // every + 1) * every          # next full hour (or period)
        while self.running and not self._stop.is_set():
            try:
                self.stats.sample(self.bag_percent(scr) if scr and self.bag_ready() else None)
            except Exception:
                pass
            if time.time() >= nxt:
                nxt += every
                if self.S["hourly_reports"] and self.discord.on:
                    title, fields, chart = self.stats.report()
                    self.discord.send("", "info", chart, title=title, fields=fields)
            self._stop.wait(15)

    def stop(self):
        self._stop.set()
        self.paused = False

    def toggle_pause(self):
        if self.running:
            self.paused = not self.paused
            if self.paused:
                self.status("Paused. Press F2 (or Resume) to carry on.")

    def status(self, text):
        log(text)
        self.status_cb(text)

    def _main(self):
        try:
            self.screen = vision.Screen()
            self._loop()
        except Stopped:
            self.stats.set_state("idle")
            self.status("Stopped.")
            self.discord.send("Stopped. %d tokens grabbed this session." % self.tokens_collected, "warn")
        except Exception as e:     # keep the app alive and tell the user
            import traceback
            log(traceback.format_exc())
            self.status("Something went wrong: %s (details in beeline_log.txt)" % e)
            self.stats.event("error")
            self.discord.send("Something went wrong: %s" % e, "bad", self.safe_grab())
        finally:
            self.release_all()
            self.running = False
            self.paused = False

    # ------------------------------------------------ timing / input
    def check(self):
        if self._stop.is_set():
            raise Stopped()
        if self.paused:
            keys, mouse = set(self.held), self.mouse_held
            self.release_all()
            while self.paused and not self._stop.is_set():
                time.sleep(0.1)
            if self._stop.is_set():
                raise Stopped()
            winio.activate_game()
            for k in keys:
                self.down(k)
            if mouse:
                self.mouse(True)

    def wait(self, seconds):
        end = time.perf_counter() + seconds
        while True:
            self.check()
            left = end - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    def down(self, k):
        self.held.add(k)
        winio.key_down(k)

    def up(self, k):
        self.held.discard(k)
        winio.key_up(k)

    def move(self, keys, seconds):
        ks = keys.split()
        for k in ks:
            self.down(k)
        self.wait(seconds)
        for k in ks:
            self.up(k)

    def mouse(self, down):
        self.mouse_held = down
        (winio.mouse_down if down else winio.mouse_up)()

    def release_all(self):
        for k in set(winio.ROUTE_KEYS) | self.held:
            winio.key_up(k)
        if getattr(self, "right_held", False):
            winio.right_up()
            self.right_held = False
        if self.mouse_held:
            winio.mouse_up()
        self.held, self.mouse_held = set(), False

    def update_rect(self):
        r = winio.game_rect()
        if not r:
            raise RuntimeError("can't find the Roblox window")
        self.rect = r
        return r

    def grab(self):
        return self.screen.grab(self.rect)

    # ------------------------------------------------ main loop
    def _loop(self):
        S = self.S
        if not winio.activate_game():
            self.status("Roblox isn't open. Open Bee Swarm Simulator first.")
            return
        field = S["field"]
        if not field or not os.path.exists(route_file(field)):
            self.status("Pick a field with a recorded route first (Fields tab).")
            return
        route = load_route(field)
        self.update_rect()
        self.detector.set_sensitivity(S["token_sensitivity"])
        self.lib.refresh()
        if S["collect_tokens"] and not self.lib.tokens:
            self.status("No token pictures yet, so tokens will be skipped. (Tokens tab -> Teach)")
        start_view = load_snapshot(field, "start")
        end_view = load_snapshot(field, "end")
        self.cam_turns = 0
        self.mouse_undo = []
        self.discord.send("Started farming **%s** with the **%s** pattern." % (field, S["pattern"]), "good")
        if end_view is None:
            log("route %s has no start/end pictures: no camera alignment or arrival check" % field)
            self.discord.send("The **%s** route is an old recording without pictures, so I can't line up the camera "
                              "or check I reached the field. Please record it again (Fields tab)." % field, "warn")
        rnd = 0
        need_reset = True          # first round: start from the hive spawn
        lost_rounds = 0
        while True:
            rnd += 1
            if need_reset:
                self.status("Round %d: going back to the hive" % rnd)
                self.stats.set_state("travelling")
                self.reset_character()
            self.status("Round %d: making honey" % rnd)
            self.stats.set_state("converting")
            self.make_honey(rnd)
            self.stats.set_state("travelling")
            if not need_reset:
                # we walked back, so we're on the hive pad, not the spawn point the
                # field route starts from. The bag is empty now, so a reset loses nothing.
                self.reset_character()
            self.go_to_field(rnd, field, route, start_view, end_view)
            self.status("Round %d: gathering in %s" % (rnd, field))
            self.stats.set_state("gathering")
            t0, tok0 = time.time(), self.tokens_collected
            full = self.gather(rnd)
            if self._lost:
                lost_rounds += 1
                self.stats.event("missed")
                if lost_rounds >= 4:
                    self.status("Couldn't get to %s 4 rounds in a row, so BeeLine stopped. "
                                "Try recording the route again." % field)
                    self.discord.send("Stopped: couldn't get to **%s** 4 rounds in a row (no pollen "
                                      "collected). Please record the route again." % field, "warn", self.safe_grab())
                    self.stats.set_state("idle")
                    return
                self.discord.send("Round %d: not collecting pollen, so I'm not in %s. Resetting and trying again."
                                  % (rnd, field), "warn", self.safe_grab())
                need_reset = True
                continue
            lost_rounds = 0
            self.stats.event("round")
            if full:
                self.stats.event("bagfull")
            mins = (time.time() - t0) / 60
            bag = (" Bag %d%%." % self.last_bag) if self.last_bag is not None else ""
            self.discord.send("Round %d: %s after %.1f min.%s Tokens grabbed: %d (total %d)."
                              % (rnd, "bag full" if full else "gather time up", mins, bag,
                                 self.tokens_collected - tok0, self.tokens_collected),
                              "info", self.safe_grab())
            need_reset = not self.walk_back_to_hive(field)

    def walk_to_field_only(self, field):
        """Used when recording the way back: reset and walk the route, nothing else."""
        self._stop.clear()
        self.screen = vision.Screen()
        winio.activate_game()
        self.update_rect()
        self.reset_character()
        self.face_start(load_snapshot(field, "start"), None)
        self.play_route(load_route(field))
        self.release_all()

    def walk_back_to_hive(self, field):
        """Walk the recorded way back so the pollen in your bag isn't lost. True if we got to the hive."""
        if not has_way_back(field):
            return False
        self.stats.set_state("travelling")
        self.status("Walking back to the hive with your pollen")
        self.play_route(load_route(field + BACK))
        for _ in range(8):                      # the E prompt shows up when you're on your hive pad
            if hive.at_hive(self.grab()) or hive.making_honey(self.grab()):
                return True
            self.wait(0.5)
        self.status("Didn't make it back to the hive, resetting instead")
        self.discord.send("Didn't make it back to the hive with the way-back route, reset instead.", "warn",
                          self.safe_grab())
        return False

    def go_to_field(self, rnd, field, route, start_view, end_view):
        """Walk the route; if the view at the end doesn't look like the field, reset and try again."""
        tries = 1 + max(0, int(self.S["route_retries"]))
        for attempt in range(1, tries + 1):
            self.face_start(start_view, route)
            self.status("Round %d: walking to %s%s" % (rnd, field, "" if attempt == 1 else " (try %d)" % attempt))
            self.play_route(route)
            self.cam_turns += route_turns(route)
            self.mouse_undo = reversed_mouse(route)
            if end_view is None or not self.S["check_arrival"]:
                return True
            self.wait(0.6)
            here = self.grab()
            score = vision.place_similarity(here, end_view)
            hive = vision.place_similarity(here, start_view) if start_view is not None else 0.0
            need = float(self.S["arrival_level"])
            log("arrival check: field %.2f, hive %.2f (needs %.2f)" % (score, hive, need))
            # arrived if it clearly looks like the field, or fairly like it and more like it than the hive
            if score >= 0.6 or (score >= need and score > hive + 0.05):
                if attempt > 1:
                    self.discord.send("Made it to %s on try %d." % (field, attempt), "good")
                return True
            self.stats.event("missed")
            self.discord.send("Round %d: didn't reach %s (match %d%%). %s"
                              % (rnd, field, score * 100, "Resetting to try again." if attempt < tries else
                                 "Trying to gather here anyway (I'll stop if no pollen comes in)."), "warn", here)
            if attempt < tries:
                self.status("Didn't reach %s, resetting to try again" % field)
                self.reset_character()
        return False

    def face_start(self, start_view, route):
        """Turn the camera the way it was when the route was recorded."""
        if self.mouse_undo:
            # play the last route's mouse movements backwards to undo its camera turns
            self.status("Turning the camera back...")
            self.play_route(self.mouse_undo)
            self.mouse_undo = []
        if start_view is None:
            # no picture to compare with: just undo the turns we know about
            self.turn_camera(-self.cam_turns)
            self.cam_turns = 0
            return
        self.cam_turns = 0
        best, best_i = vision.view_similarity(self.grab(), start_view), 0
        if best >= 0.75:
            return
        scores = [best]
        for i in range(1, 8):              # look around in 8 steps (45 degrees each)
            self.turn_camera(1)
            self.wait(0.45)
            sc = vision.view_similarity(self.grab(), start_view)
            scores.append(sc)
            if sc > best:
                best, best_i = sc, i
        self.turn_camera(1)                # back to where we began (8 steps = full circle)
        self.wait(0.3)
        log("camera alignment scores: " + " ".join("%.2f" % x for x in scores))
        if best_i:
            self.turn_camera(best_i if best_i <= 4 else best_i - 8)
            self.wait(0.4)

    def turn_camera(self, steps):
        key = "," if steps > 0 else "."
        for _ in range(abs(int(steps)) % 8):
            winio.tap(key)
            self.wait(0.12)

    def safe_grab(self):
        try:
            return self.grab() if self.screen and self.rect else None
        except Exception:
            return None

    def reset_character(self):
        """Esc, R, Enter: respawn at the hive, then wait until the game picture is still."""
        winio.activate_game()
        self.release_all()
        winio.tap("esc")
        self.wait(0.7)
        winio.tap("r")
        self.wait(0.7)
        winio.tap("enter")
        self.wait(float(self.S["respawn_seconds"]))
        self.wait_until_still()

    def wait_until_still(self, max_extra=6.0):
        """After respawning, wait until the picture stops moving (game loaded, camera settled)."""
        end = time.perf_counter() + max_extra
        prev, calm = self.grab(), 0
        while time.perf_counter() < end and calm < 2:
            self.wait(0.3)
            cur = self.grab()
            calm = calm + 1 if vision.frame_change(prev, cur) < 2.5 else 0
            prev = cur

    def make_honey(self, rnd):
        """Press E at the hive and keep making honey until the bag is empty AND the blue
        balloon over your hive is gone."""
        S = self.S
        bag = self.bag_ready()
        frame = self.grab()
        balloon = hive.balloon_size(frame)
        if bag and self.bag_empty() and not balloon:
            self.status("Bag is empty and no balloon, nothing to turn into honey")
            return
        if rnd == 1 and not bag and not balloon and not S["convert_first_round"]:
            self.status("Round 1: skipping honey (your bag should be empty)")
            return
        if not hive.making_honey(frame):
            self.wait(0.5)
            winio.tap("e")
        self.wait(2)
        watch = hive.at_hive(frame) or hive.making_honey(self.grab())    # can we see the hive buttons?
        limit = 1200 if (watch or bag) else float(S["convert_seconds"])  # 20 min safety limit when watching
        t0 = time.perf_counter()
        done_checks, last_e, lost = 0, time.perf_counter(), 0
        start_pct = self.bag_percent()
        while time.perf_counter() - t0 < limit:
            frame = self.grab()
            balloon = hive.balloon_size(frame)
            busy = hive.making_honey(frame)
            pct = self.bag_percent() if bag else None
            empty = self.bag_empty(pct) if bag else not busy
            if watch:
                if not balloon and empty:
                    done_checks += 1
                    if done_checks >= 3:            # gone for 3 checks in a row = really finished
                        self.status("Honey made, bag empty and balloon gone!")
                        break
                else:
                    done_checks = 0
                if not busy and hive.at_hive(frame) and (balloon or not empty) and time.perf_counter() - last_e > 5:
                    winio.tap("e")                  # honey-making stopped early: start it again
                    last_e = time.perf_counter()
                if not busy and not hive.at_hive(frame):
                    lost += 1
                    if lost >= 10:
                        self.status("Can't see the hive buttons any more, moving on")
                        break
                else:
                    lost = 0
            elif bag and empty:
                done_checks += 1
                if done_checks >= 2:
                    break
            parts = []
            if pct is not None:
                parts.append("bag %d%% (was %d%%)" % (pct, start_pct if start_pct is not None else pct))
            if watch:
                parts.append("balloon %s" % ("still there" if balloon else "gone"))
            if not parts:
                parts.append("up to %ds left" % int(limit - (time.perf_counter() - t0)))
            self.status("Making honey... " + ", ".join(parts))
            self.wait(1)
        self.wait(1)

    def play_route(self, events):
        winio.activate_game()
        if any(d is None for _t, d, _k in events):
            r = winio.game_rect() or self.rect
            if r:
                winio.mouse_move(r[0] + r[2] // 2, r[1] + r[3] // 2)   # mouse over the game, away from other windows
        t0 = time.perf_counter()
        paused_extra = 0
        for t, down, key in events:
            while True:
                p0 = time.perf_counter()
                was_paused = self.paused
                self.check()
                if was_paused:
                    paused_extra += time.perf_counter() - p0
                left = t - (time.perf_counter() - t0 - paused_extra)
                if left <= 0:
                    break
                time.sleep(min(0.01, left))
            if down is None:
                self.mouse_event(key)
            else:
                (self.down if down else self.up)(key)
        self.release_all()
        self.wait(0.3)

    def mouse_event(self, ev):
        if ev[0] == "move":
            winio.mouse_nudge(ev[1], ev[2])
        elif ev[0] == "rdown":
            self.right_held = True
            winio.right_down()
        elif ev[0] == "rup":
            self.right_held = False
            winio.right_up()

    def gather(self, rnd):
        S = self.S
        self.update_rect()
        L, T, W, H = self.rect
        winio.mouse_move(L + W // 2, T + H // 2 + H // 8)
        self._end = time.perf_counter() + float(S["gather_minutes"]) * 60
        self._rnd = rnd
        self._tokens_on = bool(S["collect_tokens"] and self.lib.tokens)
        self._last_token_check = 0
        self._lost = False
        self._pollen_moved = False
        self._pollen_view = hive.pollen_view(self.grab()) if S.get("watch_pollen", True) else None
        self._pollen_t = self._pollen_check = time.perf_counter()
        steps = self.pattern_steps()
        turns = 0
        self.mouse(True)
        try:
            while time.perf_counter() < self._end:
                for kind, val in steps:
                    if kind == "walk":
                        self.walk_together(val)
                        if self.after_step():
                            return True
                    elif kind == "sleep":
                        self.wait(val)
                    elif kind == "key":
                        winio.tap(val)
                        turns += {",": 1, ".": -1}.get(val, 0)
                    if time.perf_counter() >= self._end:
                        break
            return False
        finally:
            self.mouse(False)
            if turns % 8:                  # stopped half-way through: turn the camera back
                self.turn_camera(-(turns % 8) if turns % 8 <= 4 else 8 - turns % 8)

    def pattern_steps(self):
        """The gather pattern as a list of steps: built-in shapes or a pattern file."""
        S = self.S
        files = patterns.list_patterns()
        if S["pattern"] in files:
            steps = []
            patterns.Runner(files[S["pattern"]], S["move_speed"], lambda *a: steps.append(a),
                            scale=float(S["pattern_scale"])).run()   # worked out fully before moving
            if steps:
                return steps
        size = max(1, min(10, int(S["pattern_size"]))) * 0.1
        legs = PATTERNS.get(S["pattern"], PATTERNS["Square"])
        return [("walk", [(k, size * mult) for k in keys.split()]) for keys, mult in legs]

    def walk_together(self, moves):
        """Hold several keys at once, letting go of each after its own time (diagonals)."""
        moves = sorted(moves, key=lambda m: m[1])
        for k, _ in moves:
            self.down(k)
        t0 = time.perf_counter()
        try:
            for k, secs in moves:
                while True:
                    left = secs - (time.perf_counter() - t0)
                    if left <= 0:
                        break
                    self.wait(min(left, 0.25))
                    if left > 0.3:
                        t0 += self.quick_token_check()     # grabbed tokens and came back: carry on
                self.up(k)
        finally:
            for k, _ in moves:
                if k in self.held:
                    self.up(k)

    def after_step(self):
        """Between steps: grab tokens now and then, check the bag. True = go home."""
        self.quick_token_check()
        if self.bag_ready() and self.bag_full():
            self.status("Bag is full! Heading home")
            return True
        if self.S.get("watch_pollen", True) and self.pollen_stuck():
            return True
        left = int(self._end - time.perf_counter())
        bag = (", bag %d%%" % self.last_bag) if self.bag_ready() and self.last_bag is not None else ""
        self.status_cb("Round %d: gathering (%s), %d:%02d left%s, %d tokens grabbed"
                       % (self._rnd, self.S["pattern"], max(0, left) // 60, max(0, left) % 60, bag,
                          self.tokens_collected))
        return False

    def pollen_stuck(self):
        """Watch the pollen counter at the top of the screen. If it never goes up, we aren't in
        the field (sets self._lost). If it went up and then stopped, the bag is full."""
        now = time.perf_counter()
        if now - self._pollen_check < 1.0:
            return False
        self._pollen_check = now
        view = hive.pollen_view(self.grab())
        if hive.pollen_changed(view, self._pollen_view):
            self._pollen_view, self._pollen_t = view, now
            self._pollen_moved = True
            return False
        if now - self._pollen_t < float(self.S.get("pollen_stall_seconds", 25)):
            return False
        if self._pollen_moved:
            log("pollen counter stopped changing -> bag full")
            self.status("Pollen stopped going up, bag must be full. Heading home")
        else:
            log("pollen counter never changed -> not in the field")
            self.status("Not collecting any pollen, so this isn't the field")
            self._lost = True
        return True

    # ------------------------------------------------ bag
    def bag_ready(self):
        S = self.S
        return bool(S["use_bag_detection"] and S["bag_left"] and S["bag_right"])

    def bag_percent(self, screen=None):
        """How full the bag is (0-100) from the pollen bar, or None if that isn't set up."""
        S = self.S
        if not S.get("bag_strip"):
            return None
        rect = winio.game_rect() or self.rect
        pts = bagmeter.points(S["bag_left"], S["bag_right"], rect[2], rect[3])
        bx, by, bw, bh = bagmeter.bbox(pts)
        img = (screen or self.screen).grab((rect[0] + bx, rect[1] + by, bw, bh))
        return bagmeter.percent(bagmeter.sample(img, pts, (bx, by)), S["bag_strip"], int(S["bag_tolerance"]))

    def _pixel(self, spot):
        rel_x, rel_y, _c = spot
        L, T, W, H = winio.game_rect() or self.rect
        x, y = int(L + rel_x * W), int(T + rel_y * H)
        px = self.screen.grab((x, y, 1, 1))[0, 0]
        return int(px[2]), int(px[1]), int(px[0])

    def _same(self, spot):
        c = self._pixel(spot)
        return max(abs(a - b) for a, b in zip(c, spot[2])) <= int(self.S["bag_tolerance"])

    def bag_full(self, pct="read"):
        pct = self.bag_percent() if pct == "read" else pct
        if pct is not None:
            self.last_bag = pct
            return pct >= float(self.S["bag_full_percent"])
        return not self._same(self.S["bag_right"])     # older two-dot setup

    def bag_empty(self, pct="read"):
        pct = self.bag_percent() if pct == "read" else pct
        if pct is not None:
            return pct <= 2
        return self._same(self.S["bag_left"])

    # ------------------------------------------------ tokens
    def player_px(self):
        W, H = self.rect[2], self.rect[3]
        return self.detector.player_spot[0] * W, self.detector.player_spot[1] * H

    def scan(self, near=None):
        frame = self.grab()
        dets = self.detector.detect(frame, near=near, save_seen=(near is None and self.S["save_seen"]))
        if near is None and self.S["collect_review"] and time.time() - self._last_review > 5:
            # every few seconds, keep the looser guesses too, for the review grid
            self._last_review = time.time()
            loose = self.detector.detect(frame, threshold=self.detector.threshold - 0.12, use_checker=False)
            classifier.save_for_review(frame, loose, vision.INNER)
        if self.preview_cb and self.preview_on and time.time() - self._last_preview > 0.5:
            self._last_preview = time.time()
            self.preview_cb(vision.draw(frame, dets, self.detector.player_spot))
        return dets

    def collect_tokens(self, dets=None, depth=0):
        """Grab the tokens in view one after another (nearest first), then walk back once
        to where the pattern left off. True if any token was picked up."""
        self.update_rect()
        if dets is None:
            dets = self.scan()
        disp = [0.0, 0.0]   # seconds walked sideways (+ = right) and forward/back (+ = back)
        tries = got_any = 0
        radius = float(self.S["token_field_radius"])
        while dets and tries < 8 and math.hypot(*disp) < radius:
            tries += 1
            px, py = self.player_px()
            target = min(dets, key=lambda d: math.hypot(d.x - px, (d.y - py) * 1.4))
            if not self.confirm(target):
                dets = [d for d in dets if d is not target]
                continue
            got = self.chase(target, disp)
            if not got:
                break              # couldn't reach it (or it isn't really a token)
            got_any += 1
            self.tokens_collected += 1
            self.stats.event("token")
            dets = self.scan()     # straight on to the next one in view
        if disp != [0.0, 0.0]:
            self.walk_back(disp)   # return to where the pattern left off, so you stay in the field
        if got_any and depth < 2:
            more = self.scan()     # tokens that were out of view while we were away
            if more:
                self.collect_tokens(more, depth + 1)
        return got_any > 0

    def quick_token_check(self):
        """Called while walking the pattern: a fast look, and grab whatever is there.
        Returns how many seconds the pattern was paused for (0 = nothing grabbed)."""
        if not self._tokens_on or time.perf_counter() - self._last_token_check < float(self.S["token_check_seconds"]):
            return 0.0
        self._last_token_check = time.perf_counter()
        dets = self.scan()
        if not dets:
            return 0.0
        t1 = time.perf_counter()
        keys = [k for k in ("w", "a", "s", "d") if k in self.held]
        for k in keys:
            self.up(k)
        try:
            self.collect_tokens(dets)
        finally:
            self._last_token_check = time.perf_counter()
            for k in keys:
                self.down(k)
        return time.perf_counter() - t1

    def confirm(self, target):
        """Look again a moment later: a real token is still there in the same spot on more pictures
        (1 more once the AI checker has learned, 2 before that)."""
        for _ in range(1 if self.checker.ready else 2):
            self.wait(0.05)
            again = self.scan(near=(target.x, target.y))
            if not any(math.hypot(d.x - target.x, d.y - target.y) < self.rect[3] * 0.04 for d in again):
                return False
        return True

    def chase(self, target, disp):
        """Walk towards a token, re-checking where it is several times a second."""
        H = self.rect[3]
        tx, ty = target.x, target.y
        t0 = last_seen = last_step = time.perf_counter()
        limit = float(self.S["token_max_walk_seconds"])
        radius = float(self.S["token_field_radius"])
        dead_zone = H * 0.012
        got = False
        self.status("Grabbing a token!")
        try:
            while True:
                self.check()
                now = time.perf_counter()
                self._account(disp, now - last_step)
                last_step = now
                if now - t0 > limit or math.hypot(*disp) > radius:
                    break
                dets = self.scan(near=(tx, ty))
                best = min(dets, key=lambda d: math.hypot(d.x - tx, d.y - ty), default=None)
                if best is not None and math.hypot(best.x - tx, best.y - ty) < H * 0.15:
                    tx, ty, last_seen = best.x, best.y, now
                elif now - last_seen > 0.35:
                    got = True       # it vanished: either we picked it up or it expired
                    break
                px, py = self.player_px()
                dx, dy = tx - px, ty - py
                want = set()
                if dx > dead_zone:
                    want.add("d")
                elif dx < -dead_zone:
                    want.add("a")
                if dy < -dead_zone:
                    want.add("w")
                elif dy > dead_zone:
                    want.add("s")
                self._set_keys(want)
                time.sleep(0.01)
        finally:
            now = time.perf_counter()
            self._account(disp, now - last_step)
            self._set_keys(set())
        return got

    def _set_keys(self, want):
        for k in ("w", "a", "s", "d"):
            if k in want and k not in self.held:
                self.down(k)
            elif k not in want and k in self.held:
                self.up(k)

    def _account(self, disp, dt):
        held = [k for k in ("w", "a", "s", "d") if k in self.held]
        if not held or dt <= 0:
            return
        f = dt / math.sqrt(len(held)) if len(held) > 1 else dt   # diagonal walking is slower per direction
        for k in held:
            if k == "d":
                disp[0] += f
            elif k == "a":
                disp[0] -= f
            elif k == "s":
                disp[1] += f
            elif k == "w":
                disp[1] -= f

    def walk_back(self, disp):
        if abs(disp[0]) > 0.05:
            self.move("a" if disp[0] > 0 else "d", abs(disp[0]))
        if abs(disp[1]) > 0.05:
            self.move("w" if disp[1] > 0 else "s", abs(disp[1]))
