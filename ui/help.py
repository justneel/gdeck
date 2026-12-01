"""Long-press help: what a button does, in a sentence or three (owner, 2026-11-24: "long pressing
any button should show a longer explanation").

The text belongs to the button, not its label (owner, 2026-12-01: two buttons with the same label
showed the wrong help). Each screen defines its own texts and passes `help=` to `W.button(...)`
(or calls `W.set_help(button, text)` when it creates the button another way). A button given no
help shows GENERIC. COMMON holds the few texts that really are the same everywhere (a dialog's
Cancel / Close / OK). No GTK here.
"""
import re

GENERIC = ("No extra help for this button yet. Tap it to use it; anything that moves the machine "
           "or changes a setting asks first or says what it did.")

COMMON = {
    "cancel": "Closes this without doing anything.",
    "close": "Closes this.",
    "ok": "Closes this message.",
    "ok_value": "Accepts what you entered and closes this.",
    "yes": "Goes ahead with what this question asks.",
    "no": "Closes this without doing anything.",
    "choice": "Picks this option and closes the list.",
    "key": "Types this character.",
    "backspace": "Deletes the last character.",
    "clear": "Clears the number.",
}


def clean(label):
    """Drop icons and extra spaces: "▶  Start" -> "Start", "⌂  Home all" -> "Home all"."""
    return re.sub(r"^[▶❚■⌂\s]+", "", label or "").strip()
