"""What the G-code layer produces. The selected controller's Machine (comm/controllers/<name>/)
carries these out.

The executor never looks at G-code text except to put a Line on the wire; all G-code
knowledge stays in comm.gcode.
"""
from dataclasses import dataclass
from typing import Callable, Union


@dataclass(frozen=True)
class Line:
    """Native G-code: an MDI or streamed program line, exactly this text."""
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


@dataclass(frozen=True)
class Deferred:
    """A line only known while the job runs (#parameters reading the machine, comm/gcode/ngc.py).
    When the queue reaches it: if `sync`, wait until everything before has finished and read the
    controller afresh (position, active work offset); then resolve(runtime) -> [Action] (raises
    GcodeError), which replace it in the queue. runtime needs machine_mm, work_offset_mm and
    tool_offset_mm (mm, from the controller)."""
    describe: str
    resolve: Callable
    sync: bool = True


Action = Union[Line, Sync, Command, Deferred]
