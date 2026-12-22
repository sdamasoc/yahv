"""Application start-up and command line handling."""
import ctypes
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import APP_NAME, __version__, shell


def resource_path(relative: str) -> Path:
    """Locate a bundled file, from source or from a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)
    return Path(base) / relative


def main() -> int:
    args = sys.argv[1:]

    # Silent integration switches, handy for scripts. No window is opened.
    switches = {
        "--register": shell.register,
        "--unregister": shell.unregister,
        "--register-thumbnails": shell.register_thumbnails,
        "--unregister-thumbnails": shell.unregister_thumbnails,
    }
    requested = [switches[a] for a in args if a in switches]
    if requested:
        try:
            for function in requested:
                function()
        except (OSError, RuntimeError):
            return 1
        return 0

    # Gives the app its own taskbar group and icon.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YAHV.App")

    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("YAHV")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(str(resource_path("assets/icon.ico"))))

    from .window import MainWindow

    window = MainWindow()
    window.show()
    if args:
        window.open_path(Path(args[0]))
    return app.exec()
