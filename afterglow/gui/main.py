import locale
import os
import sys
from pathlib import Path

from PySide6.QtGui import QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

from .. import db
from .. import config as config_module
from .main_window import MainWindow


def _use_system_file_dialogs() -> None:
    """File pickers are the desktop's own (Plasma's on KDE), through the XDG
    desktop portal: Qt's "xdgdesktopportal" platform theme -- part of Qt
    itself, so it always loads -- sends file dialogs to the portal and keeps
    the desktop's normal theme (kde, gtk3...) for everything else. Without
    it Qt only shows Plasma's dialog if KDE's own Qt plugin loads, which it
    doesn't when the system's Plasma was built against a different Qt than
    afterglow, and then Qt's plain built-in dialog appears instead. A theme
    the user chose (qt6ct, ...) is left alone; AFTERGLOW_NATIVE_DIALOGS=0
    turns this off. With no portal running, Qt falls back by itself."""
    if not sys.platform.startswith("linux") or os.environ.get("AFTERGLOW_NATIVE_DIALOGS") == "0":
        return
    current = os.environ.get("QT_QPA_PLATFORMTHEME", "").strip().lower()
    if current in ("", "kde", "gnome", "gtk3", "xdgdesktopportal"):
        os.environ["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"


def main() -> None:
    db.init_db()
    # Random Theme on Launch: pick before anything reads the theme
    try:
        from .random_theme import pick_on_launch
        pick_on_launch()
    except Exception:  # noqa: BLE001
        pass

    # (No OpenGL surface format: nothing in the app uses OpenGL any more --
    # the video player renders in software, see gui/mpv_widget.py.)
    _use_system_file_dialogs()
    app = QApplication(sys.argv)

    # QApplication.setWindowIcon() only covers the title bar. The tray,
    # taskbar, and dock instead identify the app by WM_CLASS, which Qt
    # derives from the running binary's name unless told otherwise -- for
    # an app launched via a Python entry point that's the interpreter
    # (python3), not afterglow, which is why the tray showed the Python
    # icon/name, and why the icon lookup then failed and fell back to the
    # empty placeholder rather than resolving through the icon theme at
    # all. setDesktopFileName() tells Qt/the window manager which
    # installed .desktop entry (data/applications/afterglow.desktop) this
    # process corresponds to, so tray/taskbar/dock icon and name resolve
    # correctly instead of falling back to the interpreter's identity.
    app.setDesktopFileName("afterglow")

    # Defense in depth alongside the same call in mpv_widget.py: QApplication
    # construction is exactly where Qt changes the process's C library
    # locale based on the desktop environment's settings, which is what
    # broke libmpv (segfault, confirmed from a real crash report -- see
    # mpv_widget.py for the full explanation). Resetting immediately after
    # QApplication exists, in addition to right before mpv itself is
    # created, covers this regardless of exactly when in the widget
    # lifecycle Qt's locale change actually takes effect.
    locale.setlocale(locale.LC_NUMERIC, "C")

    # Look for the installed icon first (Nix package layout: share/icons/
    # hicolor/.../apps/afterglow.png, resolved via the icon theme by name),
    # falling back to the repo-relative path for `python -m afterglow.gui.main`
    # during development where no icon theme install exists.
    app.setWindowIcon(QIcon.fromTheme("afterglow"))
    if app.windowIcon().isNull():
        dev_icon = (
            Path(__file__).resolve().parent.parent.parent
            / "data" / "icons" / "hicolor" / "256x256" / "apps" / "afterglow.png"
        )
        if dev_icon.exists():
            app.setWindowIcon(QIcon(str(dev_icon)))

    window = MainWindow()

    # Resolve the screen actually under the cursor at launch, rather
    # than letting Qt pick one on its own (not necessarily the one in
    # use) -- fixes fullscreen/maximized opening on the wrong monitor.
    # setScreen() alone doesn't reliably relocate the window's actual
    # on-screen position ahead of a fullscreen/maximize request, so
    # move() to that screen's origin first.
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    if screen is not None:
        window.setScreen(screen)
        window.move(screen.availableGeometry().topLeft())

    startup_mode = config_module.load_readonly().appearance.startup_window_mode
    if startup_mode == "fullscreen":
        window.showFullScreen()
    elif startup_mode == "maximized":
        window.showMaximized()
    else:
        window.show()
    window.maybe_show_setup_guide()     # once, on a new install (Settings > Advanced reopens it)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
