"""The machine lock: the controller is polled on its own thread, the screen runs on GTK's.

Why (2026-12-03): G-code lines went out from the GTK main loop, one per loop pass. While the screen
was busy (the 3D preview redrawing the whole job 10 times a second) the controller got about 8
lines a second when the job needed 15, ran out (STARVED) and the machine paused every few seconds.

How it works:
- One lock, MachineLock. Whoever holds it may touch the Machine, its routines and the link.
- The poll thread (PollThread) takes it, calls machine.poll(), lets it go, waits POLL_S, repeats.
- The GTK thread holds it while it runs callbacks (run_main_loop). It lets go only while GTK has
  nothing to do and while the preview draws (`released()`), the one slow thing the screen does.
  So screen code needs no locking of its own: it never runs at the same time as a poll.
- Machine events (on_event) fire inside poll(). Their handlers are screen code, so they run on the
  GTK thread: the poll thread hands the handler over and waits until it has run (`deliver`). For
  the handler that is the same as before (called from inside poll, the machine stopped right
  there); the poll thread meanwhile does nothing. Events no handler waits for (ASYNC_EVENTS) are
  queued and run in order the next time the GTK thread holds the lock, without the wait.
- The lock is made on the GTK thread and held by it from the start, so nothing is polled until
  the main loop first goes idle. Called from the GTK thread, deliver() / post() run at once.

The GTK loop wakes every IDLE_WAIT_S to see whether GTK has work (GLib can't wait for its own
events without also running them, and running them needs the lock).

Never idle is not enough (2026-12-17, owner's machine): with the stock-rotation checkbox shown, the
Machine screen relaid itself out every refresh, the slow X server kept GTK from ever running out of
work, and the poll thread waited for the lock for minutes. Step jogs stayed "queued", nothing showed
an error. So a thread waiting for the lock goes first: the GTK loop hands it over after every GTK
event (run_main_loop), and the GTK thread's acquire() waits while another thread is waiting.
"""
import collections
import threading
import time

POLL_S = 0.002          # poll thread: wait between polls (the GTK loop used 10 ms)
IDLE_WAIT_S = 0.002     # GTK thread: how often an idle loop looks for GTK work
ASYNC_EVENTS = frozenset({"mpos"})   # fired on every status reply; no handler acts on it


class MachineLock:
    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._owner = None              # thread ident holding the lock
        self._queue = collections.deque()   # [fn, done] items for the GTK thread, in order
        self._waiting = 0               # other threads waiting in acquire(): they go first
        self.main_ident = threading.get_ident()   # the GTK thread: made there, held there from the start
        self.acquire()

    # ------------------------------------------------------------ lock

    def owned(self):
        return self._owner == threading.get_ident()

    def acquire(self):
        me = threading.get_ident()
        main = me == self.main_ident
        with self._cond:
            if not main:
                self._waiting += 1
            try:
                while True:
                    if main and self._queue:
                        self._run_queue_locked()      # the poll thread may be waiting for these
                        continue
                    if self._owner is None and not (main and self._waiting):
                        self._owner = me
                        break
                    self._cond.wait()
            finally:
                if not main:
                    self._waiting -= 1
            if main:
                while self._queue:
                    self._run_queue_locked()

    def others_waiting(self):
        """Another thread (the poll thread, remote control) is waiting for the lock."""
        return self._waiting > 0

    def release(self):
        with self._cond:
            self._owner = None
            self._cond.notify_all()

    def idle(self, seconds):
        """GTK thread, lock not held: wait up to `seconds`, running handed-over events meanwhile."""
        end = time.monotonic() + seconds
        with self._cond:
            while True:
                if self._queue:
                    self._run_queue_locked()
                    continue
                left = end - time.monotonic()
                if left <= 0:
                    return
                self._cond.wait(left)

    class _Released:
        def __init__(self, lock):
            self.lock, self.held = lock, False

        def __enter__(self):
            self.held = self.lock is not None and self.lock.owned()
            if self.held:
                self.lock.release()

        def __exit__(self, *exc):
            if self.held:
                self.lock.acquire()
            return False

    # ------------------------------------------------------------ events

    def deliver(self, fn):
        """Run fn on the GTK thread and return once it ran. From the GTK thread, or with no poll
        thread, it runs here and now."""
        if self.main_ident is None or threading.get_ident() == self.main_ident:
            fn()
            return
        item = [fn, False]
        with self._cond:
            self._queue.append(item)
            self._cond.notify_all()
            while not item[1]:
                self._cond.wait()

    def post(self, fn):
        """Run fn on the GTK thread, in order with deliver(), without waiting for it."""
        if self.main_ident is None or threading.get_ident() == self.main_ident:
            fn()
            return
        with self._cond:
            self._queue.append([fn, False])
            self._cond.notify_all()

    def _run_queue_locked(self):
        """GTK thread, with self._cond held: run the first queued item (outside the condition, so
        it can take its time), then mark it done."""
        item = self._queue.popleft()
        self._cond.release()
        try:
            item[0]()
        except Exception:                 # a handler's bug must not kill the loop or the poll thread
            import traceback
            traceback.print_exc()
        finally:
            self._cond.acquire()
            item[1] = True
            self._cond.notify_all()


LOCK = None             # the app's MachineLock once threaded (set by Connection)


def released():
    """`with released():` around slow screen work that doesn't touch the machine (the preview's
    drawing), so the poll thread can run meanwhile. No-op when not threaded or not holding it."""
    return MachineLock._Released(LOCK)


class PollThread:
    """Calls poll() on the machine get_machine() returns, with the lock held, every POLL_S.
    on_error(exc) runs on the GTK thread (posted) when poll() raises OSError."""

    def __init__(self, lock, get_machine, on_error):
        self.lock, self.get_machine, self.on_error = lock, get_machine, on_error
        self._stop = threading.Event()
        self._failed = None             # the machine whose port failed: not polled again
        self.thread = threading.Thread(target=self._loop, name="gdeck-poll", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()                # no join: it may be waiting for the GTK thread (daemon)

    def _loop(self):
        while not self._stop.is_set():
            self.lock.acquire()
            try:
                m = self.get_machine()
                if m is not None and m is not self._failed:
                    m.poll()
            except OSError as e:
                self._failed = m
                self.lock.post(lambda e=e: self.on_error(e))
            except Exception:
                import traceback
                traceback.print_exc()
            finally:
                self.lock.release()
            self._stop.wait(POLL_S)


def run_main_loop(lock, done):
    """Instead of Gtk.main(): GTK work runs with the lock held; done() -> True ends the loop."""
    from gi.repository import GLib
    ctx = GLib.MainContext.default()
    assert lock.main_ident == threading.get_ident(), "run it on the thread that made the lock"
    if not lock.owned():
        lock.acquire()
    try:
        while not done():
            if ctx.pending():
                ctx.iteration(False)
                if lock.others_waiting():     # a screen that's never idle must not starve the poll
                    lock.release()
                    lock.acquire()            # waits until they've had their turn
                continue
            lock.release()
            lock.idle(IDLE_WAIT_S)
            lock.acquire()
    finally:
        lock.release()
