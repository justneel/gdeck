"""Job files, the USB stick and the trash, without GTK (unit-tested).

Where things are (same places as RTS-X, so both UIs see the same files):
  job files   ~/gcode               (RTS-X FileManagerWidget / WebSocketServer)
  USB stick   /media/usb            (autofs on the Pi; other /media/* mounts are listed too)
  trash       ~/.local/share/gdeck/trash  (ours; RTS-X has no trash and never looks here)
GDECK_JOB_DIR / GDECK_USB_DIRS / GDECK_TRASH_DIR override them (tests, desktop runs).

Files can also arrive while the screen is open (upload page, the Mac's network drive, ui/web/dav.py):
FolderWatch notices, and `copying()` keeps a file that is still being written from being loaded.

Deleting moves a file to the trash (with when and where from); the trash empties itself after
`trash_days` (Setup > Preferences, default 7; 0 = never).
"""
import json
import os
import shutil
import time

GCODE_EXT = (".nc", ".gcode", ".ngc", ".tap", ".cnc", ".gc", ".txt", ".nc1", ".gco")
DAY = 86400.0


def job_dir():
    return os.environ.get("GDECK_JOB_DIR") or os.path.join(os.path.expanduser("~"), "gcode")


def usb_dirs():
    env = os.environ.get("GDECK_USB_DIRS")
    if env is not None:
        return [d for d in env.split(os.pathsep) if d and os.path.isdir(d)]
    out = []
    if os.path.isdir("/media/usb") and os.listdir("/media/usb"):
        out.append("/media/usb")
    for base in ("/media",):
        try:
            for name in sorted(os.listdir(base)):
                p = os.path.join(base, name)
                if p == "/media/usb" or not os.path.isdir(p):
                    continue
                subs = [os.path.join(p, s) for s in os.listdir(p)] if os.access(p, os.R_OK) else []
                mounts = [s for s in subs if os.path.ismount(s)]
                out.extend(mounts or ([p] if os.path.ismount(p) else []))
        except OSError:
            pass
    return out


def trash_dir():
    return os.environ.get("GDECK_TRASH_DIR") or os.path.join(
        os.path.expanduser("~"), ".local", "share", "gdeck", "trash")


def share_meta_dir():
    """Where the network share keeps the Mac's dot files (._name, .DS_Store), not in ~/gcode."""
    return os.environ.get("GDECK_SHARE_META") or os.path.join(
        os.path.expanduser("~"), ".local", "share", "gdeck", "share-meta")


def is_gcode(name):
    return name.lower().endswith(GCODE_EXT)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


class Entry:
    __slots__ = ("name", "path", "is_dir", "size", "mtime")

    def __init__(self, name, path, is_dir, size, mtime):
        self.name, self.path, self.is_dir, self.size, self.mtime = name, path, is_dir, size, mtime

    def __repr__(self):
        return "Entry(%r%s)" % (self.name, "/" if self.is_dir else "")


def list_dir(path, sort="name"):
    """Folders first, then G-code files; hidden files skipped. sort: 'name' | 'date' (newest first)."""
    dirs, files = [], []
    try:
        names = os.listdir(path)
    except OSError:
        return []
    for name in names:
        if name.startswith("."):
            continue
        p = os.path.join(path, name)
        try:
            st = os.stat(p)
        except OSError:
            continue
        if os.path.isdir(p):
            dirs.append(Entry(name, p, True, 0, st.st_mtime))
        elif is_gcode(name):
            files.append(Entry(name, p, False, st.st_size, st.st_mtime))
    key = (lambda e: -e.mtime) if sort == "date" else (lambda e: e.name.lower())
    return sorted(dirs, key=lambda e: e.name.lower()) + sorted(files, key=key)


SETTLE_S = 3.0          # a file changed less than this long ago may still be being written


def copying(entry, busy=(), now=None):
    """True while a file is still arriving: the share says so (`busy`: real paths being written or
    locked by the Mac), or it changed in the last SETTLE_S seconds (any other writer). A file
    dated in the future (Pi clock not set yet) doesn't count as changing."""
    if entry.is_dir:
        return False
    if busy and os.path.realpath(entry.path) in busy:
        return True
    age = (time.time() if now is None else now) - entry.mtime
    return 0 <= age < SETTLE_S


class FolderWatch:
    """Has the listing (names, sizes, dates, copying state) changed since last look?
    Polled from the screen's refresh tick; looks at most every `interval` seconds."""

    def __init__(self, interval=1.0, clock=time.time):
        self.interval, self.clock = interval, clock
        self._sig = None
        self._last = -1e18

    def signature(self, folder, sort="name", busy=()):
        now = self.clock()
        return (folder, tuple((e.name, e.size, e.mtime, copying(e, busy, now))
                              for e in list_dir(folder, sort)))

    def prime(self, folder, sort="name", busy=()):
        """Call after a reload so the same listing isn't reported as a change."""
        self._last = self.clock()
        self._sig = self.signature(folder, sort, busy) if folder else None

    def changed(self, folder, sort="name", busy=()):
        now = self.clock()
        if not folder or now - self._last < self.interval:
            return False
        self._last = now
        sig = self.signature(folder, sort, busy)
        if sig == self._sig:
            return False
        self._sig = sig
        return True


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    p, n = os.path.join(folder, name), 1
    while os.path.exists(p):
        p = os.path.join(folder, "%s (%d)%s" % (base, n, ext))
        n += 1
    return p


def safe_name(name):
    """A file name from a browser upload: no folders, no hidden files."""
    name = os.path.basename(name.replace("\\", "/")).strip().lstrip(".")
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*')
    return name or "upload.nc"


def copy_to_jobs(path, folder=None):
    """USB -> job files (keeps both if the name exists). Returns the new path."""
    folder = folder or job_dir()
    os.makedirs(folder, exist_ok=True)
    dst = unique_path(folder, os.path.basename(path))
    shutil.copy2(path, dst)
    return dst


def save_upload(name, data, folder=None, overwrite=True):
    """Write an uploaded file into the job files. Returns the path."""
    folder = folder or job_dir()
    os.makedirs(folder, exist_ok=True)
    name = safe_name(name)
    if not is_gcode(name):
        raise ValueError("%s isn't a G-code file (%s)" % (name, ", ".join(GCODE_EXT[:4])))
    dst = os.path.join(folder, name) if overwrite else unique_path(folder, name)
    tmp = dst + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dst)
    return dst


class Trash:
    """Deleted files with where they came from: trash/<id>_<name> + trash/index.json."""

    def __init__(self, folder=None, clock=time.time):
        self.dir = folder or trash_dir()
        self.clock = clock
        self.index_path = os.path.join(self.dir, "index.json")

    def _load(self):
        try:
            with open(self.index_path) as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.index_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(items, f, indent=1)
        os.replace(tmp, self.index_path)

    def items(self):
        """[{id, name, from, deleted, size}] newest first, only those whose file still exists."""
        out = [i for i in self._load() if os.path.exists(os.path.join(self.dir, i["id"]))]
        return sorted(out, key=lambda i: -i["deleted"])

    def put(self, path):
        """Move `path` into the trash. Returns the item."""
        os.makedirs(self.dir, exist_ok=True)
        now = self.clock()
        name = os.path.basename(path)
        ident = "%d_%s" % (int(now * 1000), name)
        size = os.path.getsize(path) if os.path.exists(path) else 0
        shutil.move(path, os.path.join(self.dir, ident))
        item = {"id": ident, "name": name, "from": os.path.dirname(os.path.abspath(path)),
                "deleted": now, "size": size}
        items = self._load()
        items.append(item)
        self._save(items)
        return item

    def restore(self, ident):
        """Back where it came from (renamed if that name is taken again). Returns the path."""
        items = self._load()
        item = next(i for i in items if i["id"] == ident)
        folder = item["from"] if os.path.isdir(item["from"]) else job_dir()
        dst = unique_path(folder, item["name"])
        shutil.move(os.path.join(self.dir, ident), dst)
        self._save([i for i in items if i["id"] != ident])
        return dst

    def purge(self, ident):
        items = self._load()
        try:
            os.remove(os.path.join(self.dir, ident))
        except OSError:
            pass
        self._save([i for i in items if i["id"] != ident])

    def empty(self):
        for i in self._load():
            self.purge(i["id"])

    def auto_empty(self, days):
        """Delete what has been in the trash longer than `days` (0 or less = keep). Returns count."""
        if not days or days <= 0:
            return 0
        cutoff = self.clock() - days * DAY
        old = [i["id"] for i in self._load() if i["deleted"] < cutoff]
        for ident in old:
            self.purge(ident)
        return len(old)


def share_banner(urls):
    """The Files screen's network-drive banner: (title, address), or None while the share is off
    or can't be reached."""
    if not urls:
        return None
    return ("Network drive is on", "   ".join(urls))
