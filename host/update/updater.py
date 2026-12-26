"""What Setup > Updates does, without GTK. check(), prepare() and prepare_previous() are slow (network,
unpacking): the screen runs them on a thread. install() is quick and must be followed by gDeck's exit.

Nothing here runs by itself: every step follows a tap.
"""
import os
import shutil
import time

from . import install as I
from . import releases as R
from .install import InstallError
from .releases import UpdateError

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIRM_S = 20              # a new version that has run this long is kept
ERRORS = (UpdateError, InstallError)


class Updater:
    def __init__(self, settings_dir, root=ROOT):
        self.settings_dir, self.root = settings_dir, root
        self.release = None             # the last check()'s answer

    # ------------------------------------------------------------ what's here

    def installed(self):
        return I.installed(self.root)

    def version(self):
        return self.installed()["version"] or "Unknown"

    def previous(self):
        """The version "Go back" returns to, or ""."""
        return I.installed(I.work_dir(self.root, "previous"))["version"]

    def unavailable(self):
        """Why this copy of gDeck can't update itself, or None."""
        if os.path.exists(os.path.join(self.root, ".git")):
            return "This gDeck runs from its source code. Update it with git."
        if not self.installed()["version"]:
            return "This gDeck has no version file, so it can't update itself."
        if not os.access(self.root, os.W_OK):
            return "gDeck can't write to its own folder (%s)." % self.root
        return None

    # ------------------------------------------------------------ releases

    def check(self, channel):
        self.release = None
        self.release = R.fetch(channel)
        return self.release

    def compare(self, rel):
        """"same", "same code" (another name for the same commit: a release just made from the
        development version), "newer", "older" or "unknown" (the installed version's age isn't
        known)."""
        here = self.installed()
        if here["version"] == rel.version:
            return "same"
        if here["time"] is None:
            return "unknown"
        if here["commit"] == rel.commit:
            return "same code"
        return "older" if rel.time < here["time"] else "newer"

    def prepare(self, rel, progress=None):
        """Download, check and unpack. Changes nothing that's in use."""
        try:
            os.makedirs(I.work_dir(self.root), exist_ok=True)
            package = I.work_dir(self.root, "download.tar.gz")
            try:
                R.download(rel, package, progress)
                I.stage_package(self.root, package)
            finally:
                if os.path.exists(package):
                    os.remove(package)
            if I.installed(I.work_dir(self.root, "staged"))["version"] != rel.version:
                raise InstallError("The package isn't the version it should be.")
        except OSError as e:
            raise InstallError("Couldn't save the update: %s" % e)

    def prepare_previous(self):
        try:
            I.stage_previous(self.root)
        except OSError as e:
            raise InstallError("Couldn't get the previous version ready: %s" % e)

    # ------------------------------------------------------------ install

    def saved_settings(self, version):
        """(path, "2026-12-26") of the settings last used with `version`, or None."""
        path = I.settings_copy(self.settings_dir, version)
        try:
            return path, time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))
        except OSError:
            return None

    def install(self, use_settings=None):
        I.swap(self.root, self.settings_dir, use_settings)

    def discard(self):
        shutil.rmtree(I.work_dir(self.root, "staged"), ignore_errors=True)

    # ------------------------------------------------------------ the first start

    def on_trial(self):
        return os.path.exists(I.work_dir(self.root, "trial"))

    def confirm(self):
        I.confirm(self.root)

    def take_result(self):
        """The message after gDeck went back by itself, once; else ""."""
        path = I.work_dir(self.root, "result.json")
        d = I.read_json(path)
        if not d:
            return ""
        try:
            os.remove(path)
        except OSError:
            pass
        return ("gDeck %s didn't start properly, so gDeck went back to %s with the settings from "
                "before the update." % (d.get("failed") or "?", d.get("back") or "the version before it"))
