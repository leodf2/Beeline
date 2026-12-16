"""Gather pattern files.

BeeLine reads community pattern files written as simple scripts, for example:

    SetName("Kettle")
    l = 6.25 * 4
    Walk(Left, l / 2)
    WalkAsync(Right, l)     -- starts walking right...
    Walk(Forward, l)        -- ...while also walking forward (a diagonal)
    Sleep(20)               -- milliseconds
    KeyPress(Key.RotLeft)   -- turn the camera

Only this small set of commands is understood. The file is *interpreted* by
BeeLine (nothing in it is run as real code), so a pattern file can't do
anything except walk, wait and turn the camera.

Distances are in studs (one flower = 4 studs). They are turned into walking
time using your movement speed from the Settings tab.
"""
import glob
import json
import os
import re
import shutil

from . import config

BUILTIN_DIR = os.path.join(config.APP_DIR, "patterns")
USER_DIR = os.path.join(config.DATA_DIR, "patterns")
os.makedirs(USER_DIR, exist_ok=True)

DIRECTIONS = {
    "forward": ("w",), "backward": ("s",), "back": ("s",), "left": ("a",), "right": ("d",),
    "forwardleft": ("w", "a"), "forwardright": ("w", "d"),
    "backwardleft": ("s", "a"), "backwardright": ("s", "d"),
    "fwdleft": ("w", "a"), "fwdright": ("w", "d"), "backleft": ("s", "a"), "backright": ("s", "d"),
}
KEYS = {
    "rotleft": ",", "rotright": ".", "zoomin": "i", "zoomout": "o",
    "space": "space", "jump": "space", "shift": "shift",
}
MAX_STEPS = 20000


class PatternError(Exception):
    pass


# ------------------------------------------------------------------ reading files
def read_header(text):
    info = {"name": None, "description": "", "author": "", "modifier": "", "version": "", "settings": {}}
    m = re.search(r"--\[\[(.*?)\]\]", text, re.S)
    head = m.group(1) if m else ""
    for key in ("description", "author", "modifier", "version"):
        mm = re.search(r"@%s\s+(.*)" % key, head, re.I)
        if mm:
            info[key] = mm.group(1).strip()
    mm = re.search(r"@settings\s+(\{.*\})", head, re.I)
    if mm:
        try:
            info["settings"] = json.loads(mm.group(1))
        except ValueError:
            pass
    mm = re.search(r'SetName\(\s*"([^"]+)"\s*\)', text)
    if mm:
        info["name"] = mm.group(1)
    return info


class PatternFile:
    def __init__(self, path):
        self.path = path
        with open(path, encoding="utf-8", errors="ignore") as f:
            self.text = f.read()
        self.info = read_header(self.text)
        self.name = self.info["name"] or os.path.splitext(os.path.basename(path))[0]
        self.program = Parser(tokenize(self.text)).parse_block(top=True)

    @property
    def credit(self):
        parts = []
        if self.info["author"]:
            parts.append("by " + self.info["author"])
        if self.info["modifier"]:
            parts.append("modified by " + self.info["modifier"])
        return ", ".join(parts)

    @property
    def field(self):
        return str(self.info["settings"].get("field", ""))


def list_patterns():
    """All pattern files: the ones shipped with BeeLine plus ones you imported."""
    out = {}
    for folder in (BUILTIN_DIR, USER_DIR):
        for f in sorted(glob.glob(os.path.join(folder, "*.lua"))):
            try:
                p = PatternFile(f)
            except Exception as e:      # a broken file shouldn't break the app
                config.log("pattern %s skipped: %s" % (f, e))
                continue
            out[p.name] = p
    return out


def import_pattern(src):
    p = PatternFile(src)          # check it can be read first
    dest = os.path.join(USER_DIR, os.path.basename(src))
    shutil.copy2(src, dest)
    return p


def field_matches(pattern_field, field_name):
    a = re.sub(r"[^a-z]", "", pattern_field.lower())
    b = re.sub(r"[^a-z]", "", (field_name or "").lower())
    return bool(a) and (a == b or a in b or b in a)


# ------------------------------------------------------------------ tiny parser
TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<comment>--\[\[.*?\]\]|--[^\n]*)
  | (?P<num>\d+\.\d*|\.\d+|\d+)
  | (?P<str>"[^"\n]*"|'[^'\n]*')
  | (?P<op>==|~=|<=|>=|[-+*/%^(),<>=.\#])
  | (?P<name>[A-Za-z_][A-Za-z_0-9]*)
""", re.S | re.X)


def tokenize(text):
    toks, pos = [], 0
    while pos < len(text):
        m = TOKEN_RE.match(text, pos)
        if not m:
            line = text.count("\n", 0, pos) + 1
            raise PatternError("can't read line %d" % line)
        pos = m.end()
        kind = m.lastgroup
        if kind in ("ws", "comment"):
            continue
        val = m.group(kind)
        if kind == "num":
            val = float(val)
        elif kind == "str":
            val = val[1:-1]
        toks.append((kind, val))
    toks.append(("eof", None))
    return toks


class Parser:
    def __init__(self, toks):
        self.t = toks
        self.i = 0

    def peek(self, k=0):
        return self.t[self.i + k]

    def take(self, kind=None, val=None):
        tk = self.t[self.i]
        if (kind and tk[0] != kind) or (val is not None and tk[1] != val):
            raise PatternError("unexpected '%s'" % (tk[1],))
        self.i += 1
        return tk

    def is_(self, kind, val=None):
        tk = self.t[self.i]
        return tk[0] == kind and (val is None or tk[1] == val)

    def parse_block(self, top=False, ends=("end",)):
        stmts = []
        while True:
            if self.is_("eof"):
                if top:
                    return stmts
                raise PatternError("missing 'end'")
            if self.is_("name") and self.peek()[1] in ends:
                return stmts
            stmts.append(self.statement())

    def statement(self):
        kind, val = self.peek()
        if kind == "name" and val == "local":
            self.take()
            kind, val = self.peek()
        if kind == "name" and val == "if":
            return self.if_stmt()
        if kind == "name" and val == "for":
            return self.for_stmt()
        if kind == "name" and val == "while":
            self.take()
            cond = self.expr()
            self.take("name", "do")
            body = self.parse_block()
            self.take("name", "end")
            return ("while", cond, body)
        if kind == "name" and self.peek(1) == ("op", "="):
            self.take()
            self.take("op", "=")
            return ("set", val, self.expr())
        if kind == "name" and self.peek(1) == ("op", "("):
            return ("call",) + self.call()
        raise PatternError("don't understand '%s'" % (val,))

    def if_stmt(self):
        self.take("name", "if")
        branches = []
        cond = self.expr()
        self.take("name", "then")
        body = self.parse_block(ends=("end", "else", "elseif"))
        branches.append((cond, body))
        while True:
            _, w = self.take("name")
            if w == "elseif":
                cond = self.expr()
                self.take("name", "then")
                branches.append((cond, self.parse_block(ends=("end", "else", "elseif"))))
            elif w == "else":
                branches.append((("num", 1.0), self.parse_block()))
                self.take("name", "end")
                break
            else:
                break
        return ("if", branches)

    def for_stmt(self):
        self.take("name", "for")
        _, var = self.take("name")
        self.take("op", "=")
        a = self.expr()
        self.take("op", ",")
        b = self.expr()
        step = ("num", 1.0)
        if self.is_("op", ","):
            self.take()
            step = self.expr()
        self.take("name", "do")
        body = self.parse_block()
        self.take("name", "end")
        return ("for", var, a, b, step, body)

    def call(self):
        _, name = self.take("name")
        self.take("op", "(")
        args = []
        if not self.is_("op", ")"):
            args.append(self.expr())
            while self.is_("op", ","):
                self.take()
                args.append(self.expr())
        self.take("op", ")")
        return name, args

    # expressions: or / and / comparison / + - / * / % / unary / power / atom
    BIN = [("or",), ("and",), ("<", ">", "<=", ">=", "==", "~="), ("+", "-"), ("*", "/", "%")]

    def expr(self, level=0):
        if level == len(self.BIN):
            return self.unary()
        left = self.expr(level + 1)
        while True:
            kind, val = self.peek()
            if val in self.BIN[level] and kind in ("op", "name"):
                self.take()
                left = ("bin", val, left, self.expr(level + 1))
            else:
                return left

    def unary(self):
        if self.is_("op", "-"):
            self.take()
            return ("neg", self.unary())
        if self.is_("name", "not"):
            self.take()
            return ("not", self.unary())
        base = self.atom()
        if self.is_("op", "^"):
            self.take()
            return ("bin", "^", base, self.unary())
        return base

    def atom(self):
        kind, val = self.peek()
        if kind == "num":
            self.take()
            return ("num", val)
        if kind == "str":
            self.take()
            return ("str", val)
        if self.is_("op", "("):
            self.take()
            e = self.expr()
            self.take("op", ")")
            return e
        if kind == "name":
            if val in ("true", "false"):
                self.take()
                return ("num", 1.0 if val == "true" else 0.0)
            if self.peek(1) == ("op", "("):
                return ("callexpr",) + self.call()
            self.take()
            parts = [val]
            while self.is_("op", "."):
                self.take()
                parts.append(self.take("name")[1])
            return ("var", ".".join(parts))
        raise PatternError("unexpected '%s'" % (val,))


# ------------------------------------------------------------------ running
class Runner:
    """Turns a pattern into actions. `act` gets ("walk", keys_with_seconds), ("sleep", s) or ("key", name)."""

    def __init__(self, pattern, studs_per_second, act, scale=1.0, alignment=0.0):
        self.p = pattern
        self.speed = max(1.0, float(studs_per_second))
        self.act = act
        self.scale = scale
        self.vars = {"Pattern.Alignment": alignment, "Pattern.Length": 1.0, "Pattern.Width": 1.0,
                     "Pattern.Distance": 1.0, "math.pi": 3.14159265}
        st = pattern.info["settings"]
        for k in ("length", "width", "distance"):
            if k in st:
                try:
                    self.vars["Pattern." + k.capitalize()] = float(st[k])
                except (TypeError, ValueError):
                    pass
        self.pending = []       # WalkAsync moves waiting to run with the next Walk
        self.steps = 0

    def run(self):
        self.block(self.p.program)
        self.flush()

    def block(self, stmts):
        for s in stmts:
            self.steps += 1
            if self.steps > MAX_STEPS:
                raise PatternError("pattern is too long or never ends")
            kind = s[0]
            if kind == "set":
                self.vars[s[1]] = self.ev(s[2])
            elif kind == "call":
                self.call(s[1], s[2])
            elif kind == "if":
                for cond, body in s[1]:
                    if self.truthy(self.ev(cond)):
                        self.block(body)
                        break
            elif kind == "for":
                _, var, a, b, step, body = s
                i, end, st = self.ev(a), self.ev(b), self.ev(step) or 1
                while (i <= end) if st > 0 else (i >= end):
                    self.vars[var] = i
                    self.block(body)
                    i += st
            elif kind == "while":
                while self.truthy(self.ev(s[1])):
                    self.block(s[2])
                    self.steps += 1
                    if self.steps > MAX_STEPS:
                        raise PatternError("pattern never ends")

    @staticmethod
    def truthy(v):
        return v not in (0, 0.0, None, False, "")

    def ev(self, e):
        k = e[0]
        if k == "num" or k == "str":
            return e[1]
        if k == "var":
            name = e[1]
            if name in self.vars:
                return self.vars[name]
            return name           # direction / key names like Left or Key.RotLeft
        if k == "neg":
            return -self.ev(e[1])
        if k == "not":
            return 0.0 if self.truthy(self.ev(e[1])) else 1.0
        if k == "callexpr":
            name, args = e[1], [self.ev(a) for a in e[2]]
            fn = {"math.max": max, "math.min": min, "math.abs": abs, "math.floor": lambda x: float(int(x // 1)),
                  "max": max, "min": min, "abs": abs}.get(name)
            if fn is None:
                raise PatternError("unknown function %s" % name)
            return fn(*args)
        if k == "bin":
            op = e[1]
            if op == "and":
                a = self.ev(e[2])
                return self.ev(e[3]) if self.truthy(a) else a
            if op == "or":
                a = self.ev(e[2])
                return a if self.truthy(a) else self.ev(e[3])
            a, b = self.ev(e[2]), self.ev(e[3])
            if op == "+": return a + b
            if op == "-": return a - b
            if op == "*": return a * b
            if op == "/": return a / b if b else 0.0
            if op == "%": return a % b if b else 0.0
            if op == "^": return a ** b
            if op == "<": return float(a < b)
            if op == ">": return float(a > b)
            if op == "<=": return float(a <= b)
            if op == ">=": return float(a >= b)
            if op == "==": return float(a == b)
            if op == "~=": return float(a != b)
        raise PatternError("can't work out %r" % (e,))

    def seconds(self, studs):
        return max(0.0, float(studs)) * self.scale / self.speed

    def call(self, name, args):
        n = name.lower()
        vals = [self.ev(a) for a in args]
        if n == "setname" or n == "print":
            return
        if n in ("walk", "walkasync", "move", "moveasync"):
            if len(vals) < 2:
                raise PatternError("%s needs a direction and a distance" % name)
            d = str(vals[0]).split(".")[-1].lower()
            if d not in DIRECTIONS:
                raise PatternError("unknown direction %s" % vals[0])
            secs = self.seconds(vals[1])
            moves = [(k, secs) for k in DIRECTIONS[d]]
            if n.endswith("async"):
                self.pending += moves
            else:
                self.act("walk", self.pending + moves)
                self.pending = []
            return
        if n in ("sleep", "wait"):
            self.flush()
            ms = float(vals[0]) if vals else 0
            self.act("sleep", ms / 1000.0)
            return
        if n in ("keypress", "press", "presskey"):
            self.flush()
            key = str(vals[0]).split(".")[-1].lower() if vals else ""
            if key not in KEYS:
                raise PatternError("unknown key %s" % (vals[0] if vals else ""))
            self.act("key", KEYS[key])
            return
        raise PatternError("unknown command %s" % name)

    def flush(self):
        if self.pending:
            self.act("walk", self.pending)
            self.pending = []
