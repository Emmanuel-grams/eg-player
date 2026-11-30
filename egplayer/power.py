"""Stops Windows from dimming the screen or going to sleep while a video plays or a long job runs."""
from __future__ import annotations

import ctypes

CONTINUOUS, SYSTEM, DISPLAY = 0x80000000, 0x1, 0x2

_reasons: dict[str, int] = {}
_current = 0


def keep_awake(reason: str, system: bool = False, display: bool = False) -> None:
    """What `reason` needs from now on; both off withdraws it. Windows ties the request to the calling thread, so
    this must only be used from the GUI thread."""
    global _current
    need = (DISPLAY if display else 0) | (SYSTEM if system or display else 0)
    if need:
        _reasons[reason] = need
    else:
        _reasons.pop(reason, None)
    total = 0
    for flags in _reasons.values():
        total |= flags
    if total != _current:
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(CONTINUOUS | total))
        _current = total
