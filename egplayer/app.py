"""Application bootstrap."""
from __future__ import annotations

import ctypes
import locale
import os
import sys
import traceback

from . import paths

paths.setup_dll_search_path()

from PySide6.QtCore import QCoreApplication, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from . import appicon, theme  # noqa: E402


def _excepthook(exc_type, exc, tb):
    msg = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        log = paths.cache_dir().parent / "error.log"
        with open(log, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass
    sys.__stderr__ and sys.__stderr__.write(msg)
    app = QApplication.instance()
    if app is not None:
        QMessageBox.critical(None, paths.APP_NAME, f"Unexpected error:\n\n{exc}\n\nDetails were written to error.log")


def main() -> int:
    sys.excepthook = _excepthook
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EGPlayer.EGPlayer")
    except Exception:
        pass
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

    files = [os.path.abspath(a) for a in sys.argv[1:] if not a.startswith("-")]
    w = MainWindow(files)
    w.show()
    if "--make-default" in sys.argv[1:]:  # the installer's "Make EG Player the default" checkbox
        QTimer.singleShot(800, lambda: w.show_default_dialog(auto=True))
    return app.exec()
