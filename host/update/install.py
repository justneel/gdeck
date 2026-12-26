"""Putting a release's files in place, and going back. No network, no GTK.

In gDeck's folder (root):

    ui/ comm/ host/                  the running version
    VERSION  release.json            what it is (release.json: version, commit, time)
    .update/staged/                  a checked version, ready to swap in
    .update/previous/                the version before this one, complete, with settings.json
    .update/trial                    there from just before a swap until the new version has run for a
                                     while: "swapping", then "new", then "started" (ui/run.sh)
    .update/result.json              why gDeck went back by itself (shown once)

ui/run.sh reads the trial file. A version that doesn't get through its first start is replaced by the
previous one, with the previous one's own copy of this file:

    cd .update/previous && python3 -m host.update.install restore <root>

A power cut must not leave a folder missing, ui/ above all (it holds run.sh): folders are swapped with
the kernel's atomic exchange, and an unfinished swap is undone at the next start.
"""
import ctypes
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile

DIRS = ("comm", "host", "ui")
INFO = ("VERSION", "release.json", "LICENSE")
MAX_UNPACKED = 200 << 20
MAX_FILES = 5000
CHECK_TIMEOUT_S = 120


class InstallError(Exception):
    """Something the user can read."""


def work_dir(root, *names):
    return os.path.join(root, ".update", *names)


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _remove(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.remove(path)


def read_json(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def installed(root):
    """{"version", "commit", "time"} of the version in `root`; time None when it isn't known.
    release.json counts only while it matches VERSION, which every way of installing writes."""
    try:
        with open(os.path.join(root, "VERSION")) as f:
            version = f.read().strip()
    except OSError:
        version = ""
    d = read_json(os.path.join(root, "release.json"))
    if version and d.get("version") == version and type(d.get("time")) is int:
        return {"version": version, "commit": str(d.get("commit") or ""), "time": d["time"]}
    return {"version": version, "commit": "", "time": None}


# ---------------------------------------------------------------- a package -> .update/staged

def unpack(package, dest):
    """Only plain files, only under ui/ comm/ host/ (and INFO): anything else refuses the package."""
    total, seen = 0, set()
    try:
        with tarfile.open(package, "r:gz") as tar:
            for m in tar:
                parts = m.name.split("/")
                inside = (parts[0] in DIRS and len(parts) > 1) or m.name in INFO
                if (not m.isreg() or not inside or m.name in seen
                        or any(p in ("", ".", "..") for p in parts)):
                    raise InstallError("The package holds something unexpected (%s)." % m.name)
                seen.add(m.name)
                total += m.size
                if total > MAX_UNPACKED or len(seen) > MAX_FILES:
                    raise InstallError("The package is larger than it should be.")
                path = os.path.join(dest, *parts)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with tar.extractfile(m) as src, open(path, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(path, 0o755 if m.mode & 0o100 else 0o644)
    except (tarfile.TarError, EOFError, OSError) as e:
        raise InstallError("Couldn't unpack the package: %s" % e)


def check(tree, python=sys.executable):
    """Would this version start? Run before the swap, on this computer, with its own Python."""
    run_sh = os.path.join(tree, "ui", "run.sh")
    if not all(os.path.isdir(os.path.join(tree, d)) for d in DIRS) or \
            not os.path.isfile(os.path.join(tree, "VERSION")) or not os.access(run_sh, os.X_OK):
        raise InstallError("The package isn't complete.")
    for what, cmd in (("start script", ["bash", "-n", run_sh]),
                      ("code", [python, "-m", "compileall", "-q", *DIRS]),
                      ("app", [python, "-c", "import ui.app, host.update.updater"])):
        try:
            p = subprocess.run(cmd, cwd=tree, stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=CHECK_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise InstallError("Couldn't check the new version's %s: %s" % (what, e))
        if p.returncode:
            last = (p.stderr or p.stdout).strip().splitlines()[-1:] or ["no message"]
            raise InstallError("The new version's %s doesn't work on this touchscreen: %s"
                               % (what, last[0]))


def _fresh(root, name):
    path = work_dir(root, name)
    _remove(path)
    os.makedirs(path)
    return path


def stage_package(root, package):
    staged = _fresh(root, "staged")
    try:
        unpack(package, staged)
        check(staged)
        os.sync()
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise


def _copy_version(src, dest):
    for d in DIRS:
        shutil.copytree(os.path.join(src, d), os.path.join(dest, d),
                        ignore=shutil.ignore_patterns("__pycache__"))
    for name in INFO:
        if os.path.exists(os.path.join(src, name)):
            shutil.copy2(os.path.join(src, name), dest)


def stage_previous(root):
    """Get the previous version ready to go back to."""
    if not os.path.isfile(work_dir(root, "previous", "VERSION")):
        raise InstallError("There's no previous version here.")
    staged = _fresh(root, "staged")
    try:
        _copy_version(work_dir(root, "previous"), staged)
        check(staged)
        os.sync()
    except BaseException as e:
        shutil.rmtree(staged, ignore_errors=True)
        if isinstance(e, OSError):
            raise InstallError("Couldn't copy the previous version: %s" % e)
        raise


# ---------------------------------------------------------------- the swap

def _exchange(a, b):
    """Swap two folders. Atomic on Linux (ext4 and most others); elsewhere three renames."""
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        at_fdcwd, rename_exchange = -100, 2
        if libc.renameat2(at_fdcwd, os.fsencode(a), at_fdcwd, os.fsencode(b), rename_exchange) == 0:
            return
        err = ctypes.get_errno()
        if err not in (errno.EINVAL, errno.ENOSYS):         # else: a file system without it
            raise OSError(err, os.strerror(err), a)
    tmp = b + ".swap"
    os.rename(a, tmp)
    os.rename(b, a)
    os.rename(tmp, b)


def _swap_in(root, tree):
    """Every folder and info file of `tree` into root. What was there ends up in `tree`."""
    for d in DIRS:
        new, live = os.path.join(tree, d), os.path.join(root, d)
        if os.path.isdir(live):
            _exchange(new, live)
        else:
            os.rename(new, live)
    for name in INFO:
        src, dst = os.path.join(tree, name), os.path.join(root, name)
        if os.path.exists(src):
            os.replace(src, dst)
        else:
            _remove(dst)


def settings_copy(settings_dir, version):
    """Where the settings last used with `version` are kept."""
    safe = re.sub(r"[^A-Za-z0-9.-]+", "_", version) or "unknown"
    return os.path.join(settings_dir, "versions", safe + ".json")


def swap(root, settings_dir, use_settings=None):
    """The staged version replaces the running one, which becomes `previous`. The caller must stop
    writing settings.json and exit gDeck right after. use_settings: a settings copy to go back to."""
    staged, settings = work_dir(root, "staged"), os.path.join(settings_dir, "settings.json")
    old, new = installed(root)["version"], installed(staged)["version"]
    trial = work_dir(root, "trial")
    try:
        keep = _fresh(root, "previous.new")
        _copy_version(root, keep)
        if os.path.exists(settings):
            shutil.copy2(settings, os.path.join(keep, "settings.json"))
            copy = settings_copy(settings_dir, old)
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            shutil.copy2(settings, copy + ".tmp")
            os.replace(copy + ".tmp", copy)
        _write(os.path.join(keep, "update.json"),
               json.dumps({"settings": settings, "from": old, "to": new}))
        os.sync()
        _remove(work_dir(root, "previous"))
        os.rename(keep, work_dir(root, "previous"))
        os.sync()
    except OSError as e:
        raise InstallError("Couldn't keep a copy of this version: %s" % e)
    try:
        _write(trial, "swapping\n")
        os.sync()
        _swap_in(root, staged)
        if use_settings:
            shutil.copy2(use_settings, settings + ".tmp")
            os.replace(settings + ".tmp", settings)
        os.sync()
        _write(trial, "new\n")
        os.sync()
    except OSError as e:
        restore(root)
        raise InstallError("Couldn't install the new version: %s" % e)
    shutil.rmtree(staged, ignore_errors=True)


def restore(root, reason=None):
    """Put `previous` back with its settings. The trial file goes last, so an interrupted restore
    runs again at the next start."""
    prev = work_dir(root, "previous")
    info = read_json(os.path.join(prev, "update.json"))
    back = _fresh(root, "restore")
    _copy_version(prev, back)
    os.sync()
    _swap_in(root, back)
    kept, settings = os.path.join(prev, "settings.json"), info.get("settings")
    if settings and os.path.exists(kept):
        shutil.copy2(kept, settings + ".tmp")
        os.replace(settings + ".tmp", settings)
    if reason:
        _write(work_dir(root, "result.json"),
               json.dumps({"failed": info.get("to", ""), "back": info.get("from", "")}))
    os.sync()
    _remove(work_dir(root, "trial"))
    shutil.rmtree(back, ignore_errors=True)
    shutil.rmtree(work_dir(root, "staged"), ignore_errors=True)


def confirm(root):
    """The new version runs: keep it."""
    _remove(work_dir(root, "trial"))


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "restore":
        sys.exit("usage: python3 -m host.update.install restore <gDeck folder>")
    restore(sys.argv[2], reason="start")
