"""The launcher that chooses which software starts at power-on, when gDeck was installed with one
(the installer's start script sets GDECK_LAUNCHER=1). gDeck doesn't know what else it offers.

- Setting "show_launcher" (Setup > General > Preferences, default on): off = the launcher starts
  gDeck straight away without showing anything. The launcher reads it from settings.json.
- Exit's "Show the launcher at the next start" (shown only while the setting is off, default off,
  not remembered): Shut down then writes ONCE_FILE; the launcher shows itself at the next start and
  removes it. The launcher uses the same two names (launcher/selector.py).
"""
import os

SETTING = "show_launcher"
ONCE_FILE = "show_launcher_once"


def present():
    """gDeck was started by a launcher that reads these."""
    return os.environ.get("GDECK_LAUNCHER") == "1"


def offer_once(store):
    """Exit should offer "Show the launcher at the next start"."""
    return present() and not store.get(SETTING)


def request_once(conf_dir):
    """Ask the launcher to show itself at the next start. False if the file can't be written."""
    try:
        os.makedirs(conf_dir, exist_ok=True)
        with open(os.path.join(conf_dir, ONCE_FILE), "w") as f:
            f.write("1\n")
        return True
    except OSError:
        return False
