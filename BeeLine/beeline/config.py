"""Settings and file locations."""
import json
import os
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pick_data_dir():
    for d in (os.path.join(APP_DIR, "data"),
              os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "BeeLine")):
        try:
            os.makedirs(d, exist_ok=True)
            t = os.path.join(d, "_write_test.tmp")
            with open(t, "w") as f:
                f.write("ok")
            os.remove(t)
            return d
        except OSError:
            continue
    return APP_DIR


DATA_DIR = _pick_data_dir()
ROUTES_DIR = os.path.join(DATA_DIR, "routes")
TOKENS_DIR = os.path.join(DATA_DIR, "tokens")          # pictures of real tokens
NOT_TOKENS_DIR = os.path.join(DATA_DIR, "not_tokens")  # things that look like tokens but aren't
SEEN_DIR = os.path.join(DATA_DIR, "seen")              # auto-saved detections (for future training)
LOG_FILE = os.path.join(DATA_DIR, "beeline_log.txt")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

for _d in (ROUTES_DIR, TOKENS_DIR, NOT_TOKENS_DIR, SEEN_DIR):
    os.makedirs(_d, exist_ok=True)

DEFAULTS = {
    "field": "",
    "pattern": "Square",          # Square, Lines, Diamond, Zigzag
    "pattern_size": 5,            # 1-10
    "gather_minutes": 8,
    "hive_slot": 1,
    "convert_seconds": 90,
    "watch_pollen": True,
    "pollen_stall_seconds": 25,
    "convert_first_round": False,
    "respawn_seconds": 8,
    "use_bag_detection": False,
    "bag_tolerance": 40,
    "bag_right": None,            # [x, y, [r, g, b]] relative to the game window
    "bag_left": None,
    "bag_strip": None,            # what the EMPTY pollen bar looks like, 60 colours from left to right
    "bag_full_percent": 95,       # go home when the bag is this full
    "collect_tokens": True,
    "token_sensitivity": 6,       # 1 (strict) .. 10 (catches more)
    "token_check_seconds": 0.6,   # how often to look for tokens while walking the pattern
    "token_max_walk_seconds": 4,  # give up on a token after this long
    "token_field_radius": 3,      # seconds of walking allowed away from the pattern spot
    "token_capture_size": 44,
    "save_seen": True,            # keep detections so the detector can be trained later
    "player_spot": [0.5, 0.56],
    "move_speed": 28,             # your Movement Speed stat (studs per second), used by pattern files
    "pattern_scale": 1.0,         # make pattern files bigger/smaller
    "pattern_auto_picked": False,
    "check_arrival": True,        # compare the view after walking with the one saved when recording
    "arrival_level": 0.5,         # how alike the view must be to the recorded field view (0-1)
    "route_retries": 2,           # reset and try again this many times if the field wasn't reached
    "webhook_url": "",
    "update_repo": "leodf2/beeline",  # GitHub page BeeLine checks for new versions
    "online_updates": True,
    "collect_review": True,       # keep token guesses while farming, to sort in the review grid
    "webhook_screenshots": True,
    "hourly_reports": True,       # hourly summary with a chart
    "report_minutes": 60,   # where your character stands on screen (fractions)
}


class Settings(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                if k in DEFAULTS:
                    self[k] = v
        except (OSError, ValueError):
            pass

    def save(self):
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(self), f, indent=2)
        os.replace(tmp, SETTINGS_FILE)


def log(msg):
    import time
    line = time.strftime("%H:%M:%S ") + str(msg)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if sys.stdout:
        try:
            print(line)
        except Exception:
            pass
