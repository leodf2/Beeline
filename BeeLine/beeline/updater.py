"""One-click updates from a downloaded BeeLine zip.

Looks for BeeLine*.zip in your Downloads (and Desktop) folder. If one holds a
newer version, its program files are copied over this folder. Your "data"
folder (settings, routes, token pictures, AI checker) is never touched.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from . import VERSION, config


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "0"))


def _known_folder(guid):
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
    import uuid
    u = uuid.UUID(guid)
    g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    p = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
            path = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            return path
    except Exception:
        pass
    return None


def search_folders():
    home = os.path.expanduser("~")
    folders = [_known_folder("374DE290-123F-4565-9164-39C4925E467B"),     # Downloads
               os.path.join(home, "Downloads"),
               _known_folder("B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),     # Desktop
               os.path.join(home, "Desktop"), os.path.join(home, "OneDrive", "Desktop")]
    out = []
    for f in folders:
        if f and os.path.isdir(f) and f not in out:
            out.append(f)
    return out


def zip_version(path):
    """Version inside a BeeLine zip, or None if it isn't a BeeLine zip."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if any(n.startswith(("/", "\\")) or ".." in n.replace("\\", "/").split("/") or ":" in n for n in names):
                return None          # not a normal BeeLine zip
            init = [n for n in names if n.replace("\\", "/").endswith("beeline/__init__.py")]
            if not init or not any(n.endswith("BeeLine.pyw") for n in names):
                return None
            m = re.search(r'VERSION\s*=\s*"([^"]+)"', z.read(init[0]).decode("utf-8", "ignore"))
            return m.group(1) if m else None
    except (zipfile.BadZipFile, OSError, KeyError):
        return None


def find_update():
    """(path, version) of the newest BeeLine zip newer than this one, else None."""
    best = None
    for folder in search_folders():
        for f in glob.glob(os.path.join(folder, "BeeLine*.zip")):
            v = zip_version(f)
            if not v or _vtuple(v) <= _vtuple(VERSION):
                continue
            key = (_vtuple(v), os.path.getmtime(f))
            if best is None or key > best[0]:
                best = (key, f, v)
    return (best[1], best[2]) if best else None


def apply_update(zip_path):
    """Copy the program files from the zip over this BeeLine folder. Keeps the data folder."""
    app_dir = os.path.abspath(config.APP_DIR)
    tmp = tempfile.mkdtemp(prefix="beeline_update_")
    try:
        with zipfile.ZipFile(zip_path) as z:
            for n in z.namelist():                     # refuse anything that would land outside
                target = os.path.abspath(os.path.join(tmp, n))
                if not target.startswith(os.path.abspath(tmp) + os.sep):
                    raise ValueError("unsafe file name in zip: %s" % n)
            z.extractall(tmp)
        roots = glob.glob(os.path.join(tmp, "**", "BeeLine.pyw"), recursive=True)
        if not roots:
            raise ValueError("that zip doesn't contain BeeLine")
        src = os.path.dirname(min(roots, key=len))
        copied = 0
        for dirpath, dirnames, filenames in os.walk(src):
            rel = os.path.relpath(dirpath, src)
            top = rel.split(os.sep)[0]
            if top in ("data", "__pycache__") or "__pycache__" in rel:
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in ("data", "__pycache__")]
            dest_dir = os.path.join(app_dir, rel) if rel != "." else app_dir
            os.makedirs(dest_dir, exist_ok=True)
            for fn in filenames:
                shutil.copy2(os.path.join(dirpath, fn), os.path.join(dest_dir, fn))
                copied += 1
        config.log("updated from %s (%d files)" % (zip_path, copied))
        return copied
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def restart():
    """Start BeeLine again (the caller then closes this window)."""
    pyw = os.path.join(config.APP_DIR, "BeeLine.pyw")
    exe = sys.executable
    if os.name == "nt" and exe.lower().endswith("python.exe"):
        w = exe[:-10] + "pythonw.exe"
        if os.path.exists(w):
            exe = w
    subprocess.Popen([exe, pyw], cwd=config.APP_DIR, close_fds=True)


# ---------------------------------------------------------------- online (GitHub)
def _get(url, timeout=10):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "BeeLine/%s" % VERSION})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def online_version(repo):
    """Newest version on the BeeLine GitHub page, or None if it can't be reached."""
    try:
        txt = _get("https://raw.githubusercontent.com/%s/main/BeeLine/beeline/__init__.py" % repo).decode("utf-8", "ignore")
    except Exception as e:
        config.log("online update check failed: %s" % e)
        return None
    m = re.search(r'VERSION\s*=\s*"([^"]+)"', txt)
    if m and _vtuple(m.group(1)) > _vtuple(VERSION):
        return m.group(1)
    return None


def download(repo):
    """Download the newest BeeLine from GitHub into a temporary zip and return its path."""
    data = _get("https://codeload.github.com/%s/zip/refs/heads/main" % repo, timeout=60)
    fd, path = tempfile.mkstemp(prefix="BeeLine_", suffix=".zip")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    if not zip_version(path):
        os.remove(path)
        raise ValueError("the download isn't a BeeLine zip")
    return path
