"""Application bootstrap."""
from __future__ import annotations

import ctypes
import locale
import os
import sys
import threading
import traceback

from . import paths

paths.setup_dll_search_path()

from PySide6.QtCore import QCoreApplication, QSettings, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from . import access, appicon, sources, theme  # noqa: E402


_told: set[tuple] = set()
_telling = False


def _excepthook(exc_type, exc, tb):
    last = traceback.extract_tb(tb)[-1:]
    where = (exc_type.__name__, *((f.filename, f.lineno) for f in last))
    if where in _told:  # one that comes back with every picture would fill the disk, and the screen with messages
        return
    _told.add(where)
    msg = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        log = paths.cache_dir().parent / "error.log"
        with open(log, "w" if log.exists() and log.stat().st_size > 1 << 20 else "a", encoding="utf-8", errors="replace") as f:
            f.write(msg + "\n")
    except OSError:
        pass
    try:
        sys.__stderr__ and sys.__stderr__.write(msg)
    except (OSError, ValueError):
        pass
    app = QApplication.instance()
    if app is not None and threading.current_thread() is threading.main_thread():
        QTimer.singleShot(0, app, lambda text=str(exc): _tell(text))  # not now: this may be in the middle of drawing


def _tell(text: str):
    global _telling
    if _telling:
        return
    _telling = True
    try:
        QMessageBox.critical(None, paths.APP_NAME, f"Unexpected error:\n\n{text}\n\nDetails were written to error.log")
    finally:
        _telling = False


def main() -> int:
    sys.excepthook = _excepthook
    threading.excepthook = lambda a: a.exc_value is not None and _excepthook(a.exc_type, a.exc_value, a.exc_traceback)
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EGPlayer.EGPlayer")
    except Exception:
        pass
    access.set_scale(QSettings(paths.APP_ID, paths.APP_ID))
    QCoreApplication.setAttribute(Qt.AA_UseDesktopOpenGL)
    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    fmt = QSurfaceFormat()
    fmt.setSwapInterval(1)
    fmt.setDepthBufferSize(0)
    fmt.setStencilBufferSize(0)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(sys.argv)
    app.setApplicationName(paths.APP_NAME)
    app.setOrganizationName(paths.APP_ID)
    app.setApplicationVersion(paths.APP_VERSION)
    appicon.IconSwitcher(app)
    theme.apply_theme(app)
    locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv requirement

    if not (paths.bin_dir() / "libmpv-2.dll").exists():
        QMessageBox.critical(None, paths.APP_NAME,
                             f"libmpv-2.dll was not found in:\n{paths.bin_dir()}\n\nRun setup.ps1 first.")
        return 1

    from .mainwindow import MainWindow

    files = [sources.clean_link(a) if sources.is_link(a) else os.path.abspath(a) for a in sys.argv[1:] if not a.startswith("-")]
    w = MainWindow(files)
    if not files and not any(a.startswith("--") for a in sys.argv[1:]):     # on its own: with its title
        w.saver.intro()
    w.show()
    if "--make-default" in sys.argv[1:]:  # the installer's "Make Lyrelight the default" checkbox
        QTimer.singleShot(800, lambda: w.show_default_dialog(auto=True))
    return app.exec()
