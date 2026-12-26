"""Setup > Updates: the installed version, the channel, checking for a release, installing it and going
back. Only the page: the work is in host/update/. Nothing installs without a tap, and only while the
machine is idle.
"""
import threading

from gi.repository import GLib, Gtk

from host.update import releases as R
from host.update.updater import ERRORS

from .. import widgets as W

MAX_NOTES = 4000
NAMES = {R.STABLE: "Stable", R.DEVELOPMENT: "Development"}
NOT_IDLE = "The machine is busy. Install the update when it's idle and no job is running."


def in_background(work, done):
    """work() on a thread, then done(result, error) on the GTK thread. error: one of ERRORS."""
    def run():
        try:
            out = (work(), None)
        except ERRORS as e:
            out = (None, e)
        GLib.idle_add(lambda: done(*out) and False)
    threading.Thread(target=run, daemon=True).start()


class UpdatesPage:
    """screen: the SettingsScreen (its row / section / choice helpers)."""

    def __init__(self, screen, updater, busy, restart, run=in_background):
        self.screen, self.pop, self.store = screen, screen.pop, screen.store
        self.updater, self.busy, self.restart, self.run = updater, busy, restart, run
        self.working = False
        self.release = None
        self._cancelled = False

    def build(self):
        s = self.screen
        self.version = W.label("", "small")
        self.channel = s.choice([(NAMES[c], c) for c in R.CHANNELS],
                                lambda: self.store.get("update_channel"), self._set_channel)
        self.check_btn = W.button("Check for updates", self.check, "seg", help=(
            "Asks GitHub for the newest version of the chosen kind. Installs nothing."))
        self.status = W.label("", wrap=True)
        self.status.set_margin_top(14)
        self.status.set_margin_bottom(14)
        self.notes = W.label("", "hint", wrap=True)
        self.install_btn = W.button("Install", self.install, "seg", "yes", help=(
            "Downloads and checks this version, installs it and restarts gDeck. Only while the "
            "machine is idle. Nothing moves."))
        self.back_btn = W.button("Go back", self.go_back, "seg", help=(
            "Puts the version from before the last update back and restarts gDeck. Nothing moves."))
        self.back_row = s.row("Previous version", self.back_btn, " ")
        self.available = s.section("Available version", self.status, self.notes, head=self.install_btn)
        s._refreshers.append(self.refresh)
        self._say("Not checked yet.")
        return s.page(
            s.section("gDeck", s.row("Installed version", self.version),
                      s.row("Versions to install", self.channel,
                            "Stable: finished releases. Development: the newest changes, which had "
                            "less use."), self.back_row, head=self.check_btn),
            self.available)

    # ------------------------------------------------------------ what's shown

    def _say(self, text, notes=""):
        self.status.set_text(text)
        self.notes.set_text(notes if len(notes) <= MAX_NOTES else notes[:MAX_NOTES] + "…")

    def refresh(self):
        why = self.updater.unavailable()
        self.version.set_text(self.updater.version())
        prev = self.updater.previous()
        self.back_row.hint.set_text(prev or "None yet: it's kept when you install an update.")
        self.back_btn.set_sensitive(bool(prev) and not why and not self.working)
        self.check_btn.set_sensitive(not why and not self.working)
        self.install_btn.set_sensitive(not why and not self.working and self.release is not None
                                       and self.updater.compare(self.release) != "same")
        if why:
            self._say(why)

    def _set_channel(self, channel):
        if channel != self.store.get("update_channel"):
            self.release = None
            self._say("Not checked yet.")
            self.store.set("update_channel", channel)

    def check(self):
        channel = self.store.get("update_channel")
        self.release, self.working = None, True
        self._say("Checking…")
        self.refresh()

        def done(rel, err):
            self.working = False
            if channel != self.store.get("update_channel"):
                pass                                    # switched meanwhile: not the answer to that
            elif err:
                self._say(str(err))
            else:
                self.release = rel
                self._say({"same": "%s is installed. You're up to date.",
                           "same code": "%s has the same code as the installed version.",
                           "newer": "%s is newer than the installed version.",
                           "older": "%s is older than the installed version.",
                           "unknown": "%s is available."}[self.updater.compare(rel)] % rel.version,
                          rel.notes)
            self.refresh()
        self.run(lambda: self.updater.check(channel), done)

    # ------------------------------------------------------------ install / go back

    def install(self):
        rel = self.release
        if rel is None:
            return
        older = self.updater.compare(rel) == "older"
        text = "Install %s? gDeck restarts when it's done. Nothing moves." % rel.version
        if older:
            text = ("%s is older than the installed version. " % rel.version) + text
        self._ask(rel.version, text, older, "Install", lambda progress:
                  self.updater.prepare(rel, progress), rel.size)

    def go_back(self):
        prev = self.updater.previous()
        self._ask(prev, "Go back to %s? gDeck restarts when it's done. Nothing moves." % prev, True,
                  "Go back", lambda _progress: self.updater.prepare_previous())

    def _ask(self, version, text, older, yes, prepare, size=0):
        """older: offer the settings last used with that version. An older gDeck drops the settings
        it doesn't know, so its own copy can be the better one."""
        if self.busy():
            self.pop.message("Updates", NOT_IDLE)
            return
        saved = self.updater.saved_settings(version) if older else None
        box = None
        if saved:
            box = Gtk.CheckButton(label="Also go back to its settings from %s" % saved[1])
            box.set_active(True)
            text += (" Going back to its settings undoes every change made in gDeck since then: "
                     "machine setup, tools and saved zeros too.")
        self.pop.confirm("Updates", text, lambda: self._start(
            version, prepare, size, saved[0] if box is not None and box.get_active() else None),
            yes=yes, no="Cancel", extra=box)

    def _start(self, version, prepare, size, settings):
        self.working, self._cancelled = True, False
        self.refresh()
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(W.label("Updates", "title"), False, False, 0)
        text = W.label("Getting %s ready…" % version, wrap=True)
        v.pack_start(text, False, False, 0)

        def cancel():
            self._cancelled = True
            self.pop.close()
        v.pack_start(self.pop._buttons(("Cancel", cancel, (), "Stops the update. The installed "
                                        "version stays.")), False, False, 0)
        self.pop._show(v)
        card = self.pop.current

        def show(n):
            if self.pop.current is card:
                text.set_text("Downloading %s: %d%%" % (version, 100 * n // size) if n < size
                              else "Checking %s…" % version)
            return False

        def done(_out, err):
            self.working = False
            shown = self.pop.current is card
            if shown:
                self.pop.close()
            if self._cancelled or err or self.busy() or not shown:
                self.updater.discard()
                if err and not self._cancelled:
                    self.pop.message("Updates", str(err))
                elif not self._cancelled and shown:
                    self.pop.message("Updates", NOT_IDLE)
                elif not self._cancelled:              # another message took this one's place
                    self._say("The update was interrupted. Tap Install to try again.")
                self.refresh()
                return
            self._finish(settings)
        self.run(lambda: prepare(lambda n: GLib.idle_add(show, n)), done)

    def _finish(self, settings):
        self.store.frozen = True             # settings.json now belongs to the next start
        try:
            self.updater.install(settings)
        except ERRORS as e:
            self.store.frozen = False
            self.pop.message("Updates", str(e))
            self.refresh()
            return
        self.restart()
