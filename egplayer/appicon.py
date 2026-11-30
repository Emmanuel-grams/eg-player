"""The window / taskbar icon: dark normally, the orange one while Windows is in light mode.

The .exe, its shortcuts and file types can only have one icon, so those are always the dark one.
The artwork is drawn by tools/draw_icon.py.
"""
from __future__ import annotations

import winreg

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QIcon

from . import paths

_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def light_mode() -> bool:
    """True while Windows' taskbar and Start menu are light."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE) as k:
            return bool(winreg.QueryValueEx(k, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def load(light: bool) -> QIcon:
    folder = paths.assets_dir()
    light_ico = folder / "egplayer-light.ico"
    return QIcon(str(light_ico if light and light_ico.exists() else folder / "egplayer.ico"))


class IconSwitcher(QObject):
    """Keeps the app's icon in step with Windows' light / dark setting."""

    def __init__(self, app):
        super().__init__(app)
        self._app = app
        self._light: bool | None = None
        self.update()
        app.styleHints().colorSchemeChanged.connect(self.update)  # "Light" / "Dark"
        app.applicationStateChanged.connect(self._on_state)       # "Custom", which may change the taskbar only

    def _on_state(self, state):
        if state == Qt.ApplicationActive:
            self.update()

    def update(self, *_):
        light = light_mode()
        if light != self._light:
            self._light = light
            self._app.setWindowIcon(load(light))
