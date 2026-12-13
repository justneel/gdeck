"""The Files screen: job files, USB stick and trash. GTK layout; file operations are logic.py.

Owner's request: big text and space between files (one finger mustn't cover two rows). Rows here are 104 px tall, 34 px names, with a gap between them. Tap a row to select it:
the card at the bottom shows its size, lines, run time and tools, and what you can do with it.

The list follows the folder while it's shown (files dropped on the Mac's network drive or sent from
the upload page appear within a second or so); a file still being copied shows "copying" and has
no Load button until it's complete.
"""
import os
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gdk, Gtk  # noqa: E402

from ui.controller import gcode_layer  # noqa: E402
from comm.gcode.toolpath import build, fmt_duration  # noqa: E402

from .. import widgets as W  # noqa: E402
from ..help import COMMON  # noqa: E402
from ..topbar import TopBar  # noqa: E402
from . import logic as F  # noqa: E402

CSS = b"""
list.files { background-color: #16191d; }
list.files row { background-color: #1f252b; border: 2px solid #2a3036; border-radius: 8px;
                 margin: 0 0 10px 0; min-height: 104px; padding: 6px 18px; }
list.files row:selected { background-color: #1f4b3e; border-color: #6fd58a; }
.fname { font-size: 34px; }
.fmeta { font-size: 24px; color: #9aa7b2; }
.ficon { font-size: 40px; color: #9aa7b2; }
.sharebanner { background-color: #1f4b3e; border: 2px solid #6fd58a; border-radius: 8px; }
.sharebanner .bicon { font-size: 44px; color: #6fd58a; }
.sharebanner .btitle { font-size: 30px; font-weight: bold; }
.sharebanner .baddr { font-size: 40px; font-weight: bold; color: #6fd58a; }
"""

SOURCE_HELP = {
    "jobs": "The G-code files on the touchscreen.",
    "usb": "Files on a plugged-in USB stick.",
    "trash": "Deleted job files. Empty it, or restore a file.",
}
SOURCES = (("jobs", "Job files"), ("usb", "USB stick"), ("trash", "Trash"))
MAX_INFO_LINES = 400000          # bigger files: no toolpath scan for the info card


def install_css():
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css,
                                             Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3)


class FilesScreen(Gtk.Box):
    def __init__(self, store, popups, panel, trash, on_load, tool_text=None, busy=None,
                 share_urls=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        install_css()
        W.style(self, "screen")
        self.store, self.popups, self.panel, self.trash = store, popups, panel, trash
        self.on_load = on_load            # on_load(path, rapids) -> None or message
        self.tool_text = tool_text or (lambda: "")
        self.busy = busy or (lambda: set())   # real paths the network share is still writing
        self.share_urls = share_urls or (lambda: [])   # Finder addresses while the share is on
        self.watch = F.FolderWatch()
        self._copying = set()
        self.source = "jobs"
        self.folder = None
        self.selected = None              # Entry or trash item dict
        self._info_for = None
        self.topbar = TopBar("Files")
        self.pack_start(self.topbar, False, False, 0)
        body = W.margins(W.vbox(12))
        self.pack_start(body, True, True, 0)

        # Job files only: a one-line banner at the top while the network drive is on, address on the right.
        inner = Gtk.Box(spacing=18)
        for m in ("top", "bottom", "start", "end"):
            getattr(inner, "set_margin_" + m)(14)
        inner.pack_start(W.label("⇄", "bicon"), False, False, 0)
        self.share_title = W.label("", "btitle")
        self.share_title.set_valign(Gtk.Align.CENTER)
        inner.pack_start(self.share_title, False, False, 0)
        self.share_addr = W.label("", "baddr", xalign=1.0)       # one line, right side
        self.share_addr.set_ellipsize(3)
        self.share_addr.set_valign(Gtk.Align.CENTER)
        inner.pack_start(self.share_addr, True, True, 0)
        self.share_note = W.style(Gtk.EventBox(), "sharebanner")
        self.share_note.add(inner)
        inner.show_all()
        self.share_note.set_no_show_all(True)
        body.pack_start(self.share_note, False, False, 0)

        seg = Gtk.Box(spacing=0, homogeneous=True)
        self.src_btns = {}
        for key, text in SOURCES:
            b = W.button(text, lambda k=key: self.set_source(k), "seg",
                         help=SOURCE_HELP[key])
            self.src_btns[key] = b
            seg.pack_start(b, True, True, 0)
        body.pack_start(seg, False, False, 0)

        nav = Gtk.Box(spacing=12)
        # "Cancel" back to the Run screen when Files was opened from its "Load file" (owner,
        # 2026-11-24: no way back out). Hidden when Files was opened from the bottom bar.
        self._return = None
        self.back_btn = W.button("Cancel", lambda: self._return and self._return(), "seg",
                                help="Goes back to the Run screen with the current file kept.")
        self.back_btn.set_no_show_all(True)
        nav.pack_start(self.back_btn, False, False, 0)
        self.up_btn = W.button("↑ Up", self._up, "seg", help="Goes up one folder.")
        nav.pack_start(self.up_btn, False, False, 0)
        self.where = W.label("", "hint")
        self.where.set_ellipsize(1)        # start
        self.where.set_hexpand(True)
        nav.pack_start(self.where, True, True, 0)
        self.sort_btn = W.button("", self._toggle_sort, "seg", help=(
            "Switches the list between newest first and A–Z."))
        nav.pack_end(self.sort_btn, False, False, 0)
        body.pack_start(nav, False, False, 0)

        sw = W.drag_scroll(Gtk.ScrolledWindow())
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_kinetic_scrolling(True)
        self.list = W.style(Gtk.ListBox(), "files")
        self.list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.list.connect("row-activated", lambda _l, row: self._pick(row))
        self.list.set_activate_on_single_click(True)
        sw.add(self.list)
        body.pack_start(sw, True, True, 0)
        self.empty = W.label("", "hint", xalign=0.5, wrap=True)
        body.pack_start(self.empty, False, False, 0)

        self.card = W.vbox(8)
        self.card_title = W.label("", "title")
        self.card_title.set_ellipsize(3)
        self.card.pack_start(self.card_title, False, False, 0)
        self.card_info = W.label("", "small", wrap=True)
        self.card.pack_start(self.card_info, False, False, 0)
        # Restore rapid moves (Setup > Preferences can hide it): starts at the last choice.
        self.rapids_box = Gtk.CheckButton(label="Restore rapid moves")
        self.rapids_box.set_tooltip_text(
            "For files whose rapids were written as slow feed moves (Fusion 360 for Personal "
            "Use): moves that can't be cutting run as rapids (G0). The Run screen shows, "
            "previews and runs the changed version; the file itself isn't changed.")
        self.rapids_box.set_no_show_all(True)
        self.card.pack_start(self.rapids_box, False, False, 0)
        self.actions = Gtk.Box(spacing=12, homogeneous=True)
        self.card.pack_start(self.actions, False, False, 0)
        self.card_box = W.section(self.card)
        body.pack_start(self.card_box, False, False, 0)
        body.set_margin_bottom(8)
        self.set_source("jobs")

    # ------------------------------------------------------------ navigation

    def set_return(self, fn):
        """fn(): go back without loading (shows Cancel), or None (no Cancel)."""
        self._return = fn
        self.back_btn.set_visible(fn is not None)

    def set_source(self, key):
        self.source = key
        for k, b in self.src_btns.items():
            W.set_class(b, "selected", k == key)
        if key == "jobs":
            self.folder = F.job_dir()
            os.makedirs(self.folder, exist_ok=True)
        elif key == "usb":
            dirs = F.usb_dirs()
            self.folder = dirs[0] if dirs else None
        else:
            self.folder = None
        self.selected = None
        self.reload()

    def _root(self):
        if self.source == "jobs":
            return F.job_dir()
        dirs = F.usb_dirs()
        return dirs[0] if dirs else None

    def _up(self):
        root = self._root()
        if self.folder and root and os.path.abspath(self.folder) != os.path.abspath(root):
            self.folder = os.path.dirname(self.folder)
            self.selected = None
            self.reload()

    def _toggle_sort(self):
        self.store.set("files_sort", "date" if self.store.get("files_sort") == "name" else "name")
        self.reload()

    # ------------------------------------------------------------ list

    def reload(self):
        for c in self.list.get_children():
            self.list.remove(c)
        sort = self.store.get("files_sort")
        self.sort_btn.set_label("Sort: newest" if sort == "date" else "Sort: A–Z")
        self.rows = []
        self._refresh_share_note()
        if self.source == "trash":
            items = self.trash.items()
            days = self.store.get("trash_days")
            self.where.set_text("Deleted files%s" % (" (emptied after %d days)" % days if days else ""))
            for it in items:
                when = time.strftime("%d %b %H:%M", time.localtime(it["deleted"]))
                self._add_row("✕", it["name"], "deleted %s · from %s · %s" % (
                    when, _short(it["from"]), F.human_size(it.get("size", 0))), it)
            self.empty.set_text("" if items else "The trash is empty.")
            self.up_btn.set_sensitive(False)
            self.sort_btn.set_visible(False)
        else:
            self.sort_btn.set_visible(True)
            if not self.folder:
                self.where.set_text("")
                self.empty.set_text("No USB stick found. Plug one in, then tap USB stick again.")
                self.up_btn.set_sensitive(False)
            else:
                root = self._root()
                rel = os.path.relpath(self.folder, root) if root else self.folder
                self.where.set_text(("Job files" if self.source == "jobs" else "USB") +
                                    ("" if rel == "." else " / " + rel.replace(os.sep, " / ")))
                entries = F.list_dir(self.folder, sort)
                busy, now = self.busy(), time.time()
                self._copying = {e.path for e in entries if F.copying(e, busy, now)}
                if isinstance(self.selected, F.Entry):        # same file, fresh size and date
                    self.selected = next((e for e in entries if e.path == self.selected.path), None)
                for e in entries:
                    if e.is_dir:
                        self._add_row("▣", e.name, "folder", e)
                    elif e.path in self._copying:
                        self._add_row("⧗", e.name, "copying… %s so far" % F.human_size(e.size), e)
                    else:
                        meta = "%s · %s" % (F.human_size(e.size),
                                            time.strftime("%d %b %Y %H:%M", time.localtime(e.mtime)))
                        self._add_row("▤", e.name, meta, e)
                self.watch.prime(self.folder, sort, busy)
                self.empty.set_text("" if entries else "No G-code files here.")
                self.up_btn.set_sensitive(bool(root) and os.path.abspath(self.folder) !=
                                          os.path.abspath(root))
        self.list.show_all()
        self._refresh_card()

    def _add_row(self, icon, name, meta, data):
        row = Gtk.ListBoxRow()
        box = Gtk.Box(spacing=18)
        box.pack_start(W.label(icon, "ficon"), False, False, 0)
        text = W.vbox(2)
        n = W.label(name, "fname")
        n.set_ellipsize(2)              # middle: keeps the extension visible
        text.pack_start(n, False, False, 0)
        text.pack_start(W.label(meta, "fmeta"), False, False, 0)
        box.pack_start(text, True, True, 0)
        row.add(box)
        row.data = data
        self.list.add(row)
        self.rows.append(row)

    def _pick(self, row):
        d = row.data
        if isinstance(d, F.Entry) and d.is_dir:
            self.folder = d.path
            self.selected = None
            self.reload()
            return
        self.selected = d
        self._refresh_card()

    # ------------------------------------------------------------ selection card

    def _refresh_card(self):
        for c in self.actions.get_children():
            self.actions.remove(c)
        d = self.selected
        loadable = self.source != "trash" and d is not None and d.path not in self._copying
        show = loadable and bool(self.store.get("rapids_enabled"))
        if show and not self.rapids_box.get_visible():
            self.rapids_box.set_active(bool(self.store.get("rapids_last")))
        self.rapids_box.set_visible(show)
        if self.source == "trash":
            if d is None:
                self.card_title.set_text("Trash")
                self.card_info.set_text("Tap a file to restore it or delete it for good.")
                if self.trash.items():
                    self._action("Empty trash", self._empty_trash, "abort",
                                 "Deletes everything in the trash for good.")
            else:
                self.card_title.set_text(d["name"])
                self.card_info.set_text("From %s" % d["from"])
                # primary on the right (owner, 2026-11-24)
                self._action("Delete forever", lambda: self._purge(d), "abort",
                             "Deletes this file for good. It can't be restored.")
                self._action("Restore", lambda: self._restore(d), "value",
                             "Puts this file back where it was deleted from.")
        elif d is None:
            self.card_title.set_text("No file selected")
            self.card_info.set_text("Tap a file to see its size and run time.")
        elif d.path in self._copying:
            self.card_title.set_text(d.name)
            self.card_info.set_text("Still being copied (%s so far). It can be loaded when the "
                                    "copy has finished." % F.human_size(d.size))
        else:
            self.card_title.set_text(d.name)
            self.card_info.set_text("%s · reading…" % F.human_size(d.size))
            self._load_info(d)
            # primary (Load) on the right, Delete / Copy on the left (owner, 2026-11-24)
            if self.source == "usb":
                self._action("Copy to job files", lambda: self._copy(d), "value",
                             "Copies this file from the USB stick to the touchscreen's job files.")
            else:
                self._action("Delete", lambda: self._delete(d), "abort",
                             "Moves this file to the trash. You can restore it from there.")
            self._action("Load", lambda: self._load(d), "go",
                         "Loads this file on the Run screen.")
        self.actions.show_all()

    def _action(self, text, fn, style, help=None):
        b = W.button(text, fn, "big", style, help=help)
        b.set_size_request(-1, 96)
        self.actions.pack_start(b, True, True, 0)

    def _load_info(self, e):
        """File size, lines, toolpath size and time, in a thread (big files take a while)."""
        self._info_for = e.path
        vel = self.store.get("axis_velocity")
        imperial = self.panel.units() == "in"

        def work():
            try:
                with open(e.path, errors="replace") as f:
                    lines = f.read().splitlines()
                parts = ["%s" % F.human_size(e.size), "%d lines" % len(lines)]
                if len(lines) <= MAX_INFO_LINES:
                    layer = gcode_layer(self.store)       # the selected controller's
                    tp = build(layer.expand(lines), rapid_mm_min=min(vel[0], vel[1]),
                               total=len(lines))          # drill cycles / G52 drawn as they run
                    if tp.has_cuts:
                        k, u = (25.4, "in") if imperial else (1.0, "mm")
                        sx, sy, sz = tp.size()
                        parts.append("%.*f x %.*f x %.*f %s" % (3 if imperial else 1, sx / k,
                                     3 if imperial else 1, sy / k, 3 if imperial else 1, sz / k, u))
                    parts.append("about %s" % fmt_duration(tp.seconds))
                    if tp.tools:
                        parts.append("tools " + ", ".join("T%d" % t for t in tp.tools))
                text = " · ".join(parts)
            except OSError as err:
                text = "Can't read: %s" % err
            GLib.idle_add(self._show_info, e.path, text)
        threading.Thread(target=work, daemon=True).start()

    def _show_info(self, path, text):
        if self._info_for == path and isinstance(self.selected, F.Entry) and \
                self.selected.path == path:
            self.card_info.set_text(text)
        return False

    # ------------------------------------------------------------ actions

    def _load(self, e):
        try:
            fresh = F.Entry(e.name, e.path, False, os.path.getsize(e.path), os.path.getmtime(e.path))
        except OSError:
            self.popups.message("Can't load", "%s is gone." % e.name)
            self.reload()
            return
        if F.copying(fresh, self.busy()):
            self.popups.message("Can't load", "%s is still being copied." % e.name)
            self.reload()
            return
        rapids = self.rapids_box.get_active() if self.store.get("rapids_enabled") else False
        msg = self.on_load(e.path, rapids)
        if msg:
            self.popups.message("Can't load", msg)

    def _copy(self, e):
        try:
            dst = F.copy_to_jobs(e.path)
        except OSError as err:
            self.popups.message("Copy failed", str(err))
            return
        self.popups.message("Copied", "%s is in the job files." % os.path.basename(dst))

    def _delete(self, e):
        def go():
            try:
                self.trash.put(e.path)
            except OSError as err:
                self.popups.message("Delete failed", str(err))
                return
            self.selected = None
            self.reload()
        if self.store.get("delete_prompt"):
            days = self.store.get("trash_days")
            self.popups.confirm("Delete", "Move %s to the trash?%s" % (
                e.name, " It is deleted for good after %d days." % days if days else ""),
                go, yes="Delete")
        else:
            go()

    def _restore(self, item):
        try:
            dst = self.trash.restore(item["id"])
        except (OSError, StopIteration) as err:
            self.popups.message("Restore failed", str(err))
            return
        self.selected = None
        self.reload()
        self.popups.message("Restored", "%s is back in %s." % (os.path.basename(dst),
                                                                _short(os.path.dirname(dst))))

    def _purge(self, item):
        self.popups.confirm("Delete forever", "Delete %s for good? This can't be undone."
                            % item["name"], lambda: (self.trash.purge(item["id"]),
                                                     setattr(self, "selected", None),
                                                     self.reload()), yes="Delete")

    def _empty_trash(self):
        n = len(self.trash.items())
        self.popups.confirm("Empty trash", "Delete all %d file(s) in the trash for good? This "
                            "can't be undone." % n, lambda: (self.trash.empty(), self.reload()),
                            yes="Empty")

    def _refresh_share_note(self):
        urls = self.share_urls() if self.source == "jobs" else []
        b = F.share_banner(urls)
        if b:
            self.share_title.set_text(b[0])
            self.share_addr.set_text(b[1])
        self.share_note.set_visible(b is not None)

    # ------------------------------------------------------------ refresh

    def refresh(self):
        self.topbar.refresh(self.panel.view(), self.tool_text())
        if self.source != "trash" and self.folder and \
                self.watch.changed(self.folder, self.store.get("files_sort"), self.busy()):
            self.reload()


def _short(path):
    home = os.path.expanduser("~")
    return path.replace(home, "~", 1) if path.startswith(home) else path


def pick_file(popups, title, on_path, folder=None):
    """A simple file chooser popup over the job files (macros)."""
    folder = folder or F.job_dir()
    v = W.vbox(12)
    v.pack_start(W.label(title, "title"), False, False, 0)
    sw = W.drag_scroll(Gtk.ScrolledWindow())
    sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    sw.set_min_content_height(900)
    lst = W.style(Gtk.ListBox(), "files")
    install_css()
    paths = []
    for base in (folder, os.path.join(folder, "macros")):
        for e in F.list_dir(base):
            if not e.is_dir:
                paths.append(e.path)
    for p in paths:
        row = Gtk.ListBoxRow()
        row.add(W.label(os.path.relpath(p, folder), "fname"))
        row.data = p
        lst.add(row)

    def chosen(_l, row):
        popups.close()
        on_path(row.data)
    lst.connect("row-activated", chosen)
    sw.add(lst)
    v.pack_start(sw, True, True, 0)
    if not paths:
        v.pack_start(W.label("No G-code files in the job files yet.", "hint"), False, False, 0)
    v.pack_start(W.button("Cancel", popups.close, "big", help=COMMON["cancel"]), False, False, 0)
    popups._show(v)
