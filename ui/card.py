"""The full-screen step card's content (shown by ui/prompt.PromptCover). No GTK here."""
from dataclasses import dataclass, field


@dataclass
class Prompt:
    kind: str                     # 'toolchange' | 'spindle' | 'complete' | 'error' | 'confirm'
    title: str
    text: str
    buttons: list = field(default_factory=list)    # [(id, label, style)]
    steps: list = field(default_factory=list)      # tool change: [(text, 'done'|'now'|'todo')]
