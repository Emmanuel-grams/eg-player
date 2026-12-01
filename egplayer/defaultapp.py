"""Which video types open with Lyrelight, and the way to change that.

Windows 8 and later don't let an app make itself the default: an existing choice is stored in a protected key
that only Windows' own Settings / Open-with screens may change, and without one Windows uses the only
registered app or asks (a class default set by an app is ignored - tested on Windows 11 25H2). So Lyrelight
shows where each type stands and opens its page in Settings.
"""
from __future__ import annotations

import ctypes
import os
import winreg
from ctypes import wintypes
from urllib.parse import quote

from . import paths
from .fileassoc import PROG_ID

APP_PROG_IDS = {PROG_ID.lower(), r"applications\lyrelight.exe", r"applications\egplayer.exe"}

# Shown first: the types almost every video is
COMMON = ("mp4", "mkv", "mov", "avi", "webm", "wmv", "m4v", "mpg", "mpeg", "ts", "m2ts", "flv", "3gp")
# Playable, but usually something else (pictures, audio, 3D models, recordings of other programs…)
NOT_DEFAULT = {"gif", "apng", "swf", "ogg", "drc", "rec", "mcf"}
VIDEO_TYPES = COMMON + tuple(sorted(paths.VIDEO_EXTS - set(COMMON) - NOT_DEFAULT))

_ASSOCF_INIT_IGNOREUNKNOWN = 0x400
_ASSOCSTR_FRIENDLYAPPNAME = 4
_ASSOCSTR_PROGID = 20


def _assoc(ext: str, what: int) -> str:
    fn = ctypes.windll.shlwapi.AssocQueryStringW
    fn.argtypes = [wintypes.DWORD, ctypes.c_int, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
                   ctypes.POINTER(wintypes.DWORD)]
    n = wintypes.DWORD(1024)
    buf = ctypes.create_unicode_buffer(n.value)
    return buf.value if fn(_ASSOCF_INIT_IGNOREUNKNOWN, what, f".{ext}", None, buf, ctypes.byref(n)) == 0 else ""


def is_ours(ext: str) -> bool:
    return _assoc(ext, _ASSOCSTR_PROGID).lower() in APP_PROG_IDS


def app_name(ext: str) -> str:
    """Display name of the app that opens this type, '' when there is none."""
    return _assoc(ext, _ASSOCSTR_FRIENDLYAPPNAME)


def settings_uri() -> str:
    """Lyrelight's own page in Settings > Apps > Default apps (the general page on older Windows)."""
    scope = "registeredAppMachine"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\RegisteredApplications") as k:
            winreg.QueryValueEx(k, paths.APP_NAME)
            scope = "registeredAppUser"
    except OSError:
        pass
    return f"ms-settings:defaultapps?{scope}={quote(paths.APP_NAME)}"


def open_settings() -> None:
    try:
        os.startfile(settings_uri())
    except OSError:
        os.startfile("ms-settings:defaultapps")
