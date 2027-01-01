"""Combine Videos (a clip card's menu, 2+ clips selected): shows the order
(the order they were selected -- the first one becomes the combined clip)
and whether to delete the others, then joins them in a thread
(afterglow/combine.py)."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal, Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from .. import combine as combine_mod, library
from .custom_checkbox import CustomCheckBox
from .custom_message_dialog import show_message
from .themed_dialogs import ThemedDialog


class CombineDialog(ThemedDialog):
    def __init__(self, videos: list, parent=None):
        super().__init__(f"Combine {len(videos)} Videos", parent)
        self.lay.addWidget(self.label("In the order you selected them, into the first one:"))
        for n, v in enumerate(videos, 1):
            self.lay.addWidget(self.label(f"{n}.  {v.title}" + ("   (becomes the combined clip)" if n == 1 else ""),
                                          dim=n != 1))
        self.delete_check = CustomCheckBox("Delete the other clips afterwards")
        self.delete_check.setToolTip("Off: the other clips stay in the Library as they are")
        self.lay.addWidget(self.delete_check)
        self.lay.addWidget(self.label("The first clip's original is kept in Edit Backups (Undo Edits brings it "
                                      "back). It also gets the others' filters.", dim=True))
        row, _ok = self.button_row("Combine")
        self.lay.addLayout(row)
        self.setMinimumWidth(420)


class _Relay(QObject):
    finished = Signal(object, object)


_running: list = []


def _library_page(w):
    while w is not None and not hasattr(w, "show_status_message"):
        w = w.parentWidget()
    return w   # (a QPointer isn't needed: finished() guards every use with RuntimeError)


def run(widget: QWidget, ids: list, delete_others: bool, on_done=None) -> None:
    page = _library_page(widget)
    if page is not None:
        page.show_status_message(f"Combining {len(ids)} videos…")
    relay = _Relay(QApplication.instance())
    _running.append(relay)
    top = widget.window() if widget is not None else None

    def finished(video, error):
        _running.remove(relay)
        relay.deleteLater()
        try:
            if page is not None:
                page.show_status_message(f"Combined {len(ids)} videos into \"{video.title}\"." if video
                                         else "Couldn't combine the videos.")
                QTimer.singleShot(6000, page.clear_status_message)
        except RuntimeError:
            pass
        if error:
            try:
                show_message(top, "Combine Videos", error)
            except RuntimeError:
                pass
        if on_done is not None:
            try:
                on_done()
            except RuntimeError:
                pass

    relay.finished.connect(finished, Qt.QueuedConnection)

    def work():
        try:
            relay.finished.emit(combine_mod.combine_into_first(ids, delete_others), None)
        except Exception as e:  # noqa: BLE001
            relay.finished.emit(None, str(e))

    threading.Thread(target=work, daemon=True, name="afterglow-combine").start()


def combine_with_dialog(widget: QWidget, ids: list, on_done=None) -> None:
    videos = [library.get_video(i) for i in ids]
    dlg = CombineDialog(videos, widget.window() if widget is not None else None)   # not the card (see convert_dialog)
    if dlg.exec() != ThemedDialog.Accepted:
        return
    run(widget, ids, dlg.delete_check.isChecked(), on_done)
