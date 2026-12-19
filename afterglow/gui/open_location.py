"""
"Open Location" (a clip's right-click menu): show the clip's file in the
desktop's file manager, with the file selected.

Uses the freedesktop FileManager1 D-Bus interface (ShowItems), which Dolphin,
Nautilus, Nemo, Thunar and others implement -- it opens the folder AND
highlights the file. If nothing answers on the session bus (no file manager
registered, no D-Bus), it falls back to opening each containing folder with
QDesktopServices (xdg-open), which opens the folder without a selection.

The call is asynchronous: starting the file manager can take a moment and the
menu must not freeze the window meanwhile.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

SERVICE = "org.freedesktop.FileManager1"
OBJECT = "/org/freedesktop/FileManager1"
INTERFACE = "org.freedesktop.FileManager1"

_pending: list = []        # watchers kept alive until their reply arrives


def _open_folders(paths: list[Path]) -> None:
    seen = set()
    for p in paths:
        folder = p.parent
        if folder in seen:
            continue
        seen.add(folder)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def show_in_file_manager(paths) -> bool:
    """Reveal these files (that exist) in the file manager. Returns False when
    none of them exists."""
    files = [Path(p) for p in paths if p and Path(p).exists()]
    if not files:
        return False
    try:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage, QDBusPendingCallWatcher
        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            raise RuntimeError("no session bus")
        msg = QDBusMessage.createMethodCall(SERVICE, OBJECT, INTERFACE, "ShowItems")
        msg.setArguments([[QUrl.fromLocalFile(str(f)).toString(QUrl.FullyEncoded) for f in files], ""])
        watcher = QDBusPendingCallWatcher(bus.asyncCall(msg, 5000))

        def _done(w, files=files):
            try:
                if w.isError():
                    _open_folders(files)
            finally:
                if w in _pending:
                    _pending.remove(w)
                w.deleteLater()

        watcher.finished.connect(_done)
        _pending.append(watcher)
    except Exception:  # noqa: BLE001 -- no QtDBus / no bus: plain folder open
        _open_folders(files)
    return True
