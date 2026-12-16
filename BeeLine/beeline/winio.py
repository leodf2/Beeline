"""Windows-only helpers: find the Roblox window, press keys, click, and listen to the keyboard.

Roblox reads keyboard *scan codes*, so keys are sent with SendInput + KEYEVENTF_SCANCODE.
"""
import ctypes
import os
import threading
import time

IS_WIN = os.name == "nt"

if IS_WIN:
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Precise timing: Windows normally wakes sleeping programs only every ~16 ms,
    # which makes replayed routes drift. Ask for 1 ms.
    try:
        ctypes.WinDLL("winmm").timeBeginPeriod(1)
    except Exception:
        pass
    # Make screen coordinates match real pixels on scaled (125%, 150%) displays.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

# Scan codes (set 1) and virtual-key codes for every key the macro uses.
KEYS = {
    #  name     scan  vk     extended
    "w":       (0x11, 0x57, False),
    "a":       (0x1E, 0x41, False),
    "s":       (0x1F, 0x53, False),
    "d":       (0x20, 0x44, False),
    "e":       (0x12, 0x45, False),
    "r":       (0x13, 0x52, False),
    "space":   (0x39, 0x20, False),
    ",":       (0x33, 0xBC, False),
    ".":       (0x34, 0xBE, False),
    "i":       (0x17, 0x49, False),
    "o":       (0x18, 0x4F, False),
    "shift":   (0x2A, 0xA0, False),
    "esc":     (0x01, 0x1B, False),
    "enter":   (0x1C, 0x0D, False),
    "left":    (0x4B, 0x25, True),
    "right":   (0x4D, 0x27, True),
    "up":      (0x48, 0x26, True),
    "down":    (0x50, 0x28, True),
}
# Keys that get recorded into a route.
ROUTE_KEYS = ("w", "a", "s", "d", "space", ",", ".", "e", "shift", "left", "right")
VK_TO_NAME = {v[1]: k for k, v in KEYS.items()}
VK_TO_NAME[0xA1] = "shift"  # right shift
VK_TO_NAME[0x10] = "shift"
# Old AutoHotkey macro route files use these names.
AHK_NAMES = {"Space": "space", "space": "space", "w": "w", "a": "a", "s": "s", "d": "d",
             "e": "e", ",": ",", ".": ".", "Shift": "shift", "LShift": "shift",
             "Left": "left", "Right": "right"}

VK_F = {f"F{i}": 0x6F + i for i in range(1, 13)}

if IS_WIN:
    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    LowLevelKeyboardProc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]
    user32.SetWindowsHookExW.argtypes = (ctypes.c_int, LowLevelKeyboardProc, wintypes.HINSTANCE, wintypes.DWORD)
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
    user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
    user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x1, 0x2, 0x8
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
MOUSEEVENTF_MOVE = 0x1


def _send(inp):
    if IS_WIN:
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


def key_down(name):
    scan, _vk, ext = KEYS[name]
    flags = KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if ext else 0)
    if IS_WIN:
        _send(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, scan, flags, 0, 0)))


def key_up(name):
    scan, _vk, ext = KEYS[name]
    flags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if ext else 0)
    if IS_WIN:
        _send(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, scan, flags, 0, 0)))


def tap(name, hold=0.05):
    key_down(name)
    time.sleep(hold)
    key_up(name)


def mouse_down():
    if IS_WIN:
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)))


def mouse_up():
    if IS_WIN:
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)))


def right_down():
    if IS_WIN:
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_RIGHTDOWN, 0, 0)))


def right_up():
    if IS_WIN:
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_RIGHTUP, 0, 0)))


def mouse_nudge(dx, dy):
    """Move the mouse by (dx, dy), the way a real mouse does (this is what turns the camera)."""
    if IS_WIN and (dx or dy):
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(int(dx), int(dy), 0, MOUSEEVENTF_MOVE, 0, 0)))


def mouse_move(x, y):
    if IS_WIN:
        user32.SetCursorPos(int(x), int(y))
        # a tiny relative nudge so Roblox notices the cursor moved
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(1, 0, 0, MOUSEEVENTF_MOVE, 0, 0)))
        _send(INPUT(type=INPUT_MOUSE, mi=MOUSEINPUT(-1, 0, 0, MOUSEEVENTF_MOVE, 0, 0)))


def cursor_pos():
    if not IS_WIN:
        return 0, 0
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


# ---------------------------------------------------------------- window
def _exe_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def find_game():
    """Return the Roblox window handle, or None."""
    if not IS_WIN:
        return None
    found = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, title, n + 1)
        exe = _exe_of(hwnd)
        if exe in ("robloxplayerbeta.exe", "windows10universal.exe") or \
                (title.value == "Roblox" and exe != "beeline.exe"):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else None


def game_rect(hwnd=None):
    """Screen rectangle (left, top, width, height) of the game's drawing area."""
    hwnd = hwnd or find_game()
    if not hwnd:
        return None
    r = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    p = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    if r.right < 100 or r.bottom < 100:
        return None
    return p.x, p.y, r.right, r.bottom


def activate_game():
    hwnd = find_game()
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if user32.GetForegroundWindow() != hwnd:
        # Windows only lets the foreground app switch windows; a harmless Alt tap unlocks it.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 2, 0)
        time.sleep(0.25)
    return True


def game_is_focused():
    return IS_WIN and find_game() == user32.GetForegroundWindow()


# ---------------------------------------------------------------- keyboard listener
class KeyboardListener:
    """Watches the real keyboard (ignores keys this program sends).

    on_key(name_or_vk, is_down) is called from a background thread.
    name is a KEYS name when known, else "F1".."F12", else the raw vk number.
    """

    def __init__(self, on_key, on_mouse=None):
        self.on_key = on_key
        self.on_mouse = on_mouse      # on_mouse(kind, dx, dy): kind = "move", "rdown" or "rup"
        self._mproc = None
        self._thread = None
        self._tid = None
        self._proc = None

    def start(self):
        if not IS_WIN or self._thread:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT

    def _run(self):
        self._tid = kernel32.GetCurrentThreadId()
        f_names = {v: k for k, v in VK_F.items()}

        def proc(code, wparam, lparam):
            if code == 0:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                injected = kb.flags & 0x10
                if not injected:
                    down = wparam in (0x100, 0x104)   # WM_KEYDOWN, WM_SYSKEYDOWN
                    vk = kb.vkCode
                    name = f_names.get(vk) or VK_TO_NAME.get(vk) or vk
                    try:
                        self.on_key(name, down)
                    except Exception:
                        pass
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = LowLevelKeyboardProc(proc)
        hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        mhook = None
        if self.on_mouse:
            cur = wintypes.POINT()

            def mproc(code, wparam, lparam):
                if code == 0:
                    ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    if not (ms.flags & 0x1):              # ignore moves BeeLine itself makes
                        try:
                            if wparam == 0x200:           # WM_MOUSEMOVE: compare with where the cursor is now
                                user32.GetCursorPos(ctypes.byref(cur))
                                dx, dy = ms.pt.x - cur.x, ms.pt.y - cur.y
                                if dx or dy:
                                    self.on_mouse("move", dx, dy)
                            elif wparam == 0x204:
                                self.on_mouse("rdown", 0, 0)
                            elif wparam == 0x205:
                                self.on_mouse("rup", 0, 0)
                        except Exception:
                            pass
                return user32.CallNextHookEx(None, code, wparam, lparam)

            self._mproc = LowLevelKeyboardProc(mproc)
            mhook = user32.SetWindowsHookExW(14, self._mproc, kernel32.GetModuleHandleW(None), 0)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hook)
        if mhook:
            user32.UnhookWindowsHookEx(mhook)
