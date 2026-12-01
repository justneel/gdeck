"""What the G-code layer produces. The machine executor (comm.controllers.rts.machine) carries these out.

The executor never looks at G-code text except to put a Line on the wire; all G-code
knowledge stays in comm.gcode.
"""
from dataclasses import dataclass
from typing import Callable, Union


@dataclass(frozen=True)
class Line:
    """Native G-code: MDI (0x40) or streamed program line (0x41), exactly this text."""
    text: str


@dataclass(frozen=True)
class Sync:
    """Wait until everything sent before has finished executing (LinuxCNC: queue buster)."""
    reason: str


@dataclass(frozen=True)
class Command:
    """A controller opcode. `frame` is bytes, or a function(runtime) -> bytes evaluated at
    execution time for values only known then (e.g. current machine position)."""
    describe: str
    frame: Union[bytes, Callable]
    refresh_offsets: bool = False

    def build(self, runtime):
        return self.frame(runtime) if callable(self.frame) else self.frame


Action = Union[Line, Sync, Command]
