"""A clip card's Convert… (choose the format and Replace / Make a Copy) and
Quick Convert (Settings > General's format and mode, MKV + replace by
default). The work runs in a thread (afterglow/convert.py); the Library
refreshes and shows a status line when it's done."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtWidgets import QApplication, QFormLayout, QWidget

from .. import convert as convert_mod, config as config_module, library
from .custom_combo_box import CustomComboBox
from .themed_dialogs import ThemedDialog


class ConvertDialog(ThemedDialog):
    def __init__(self, count: int, parent=None):
        super().__init__("Convert Clip" if count == 1 else f"Convert {count} Clips", parent)
        s = config_module.load_readonly()
        form = QFormLayout()
        self.format_combo = CustomComboBox()
        for key, label in convert_mod.FORMATS.items():
            self.format_combo.addItem(label, key)
        self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(
            getattr(s, "quick_convert_format", "mkv"))))
        form.addRow(self.label("Convert To:"), self.format_combo)
        self.mode_combo = CustomComboBox()
        for key, label in convert_mod.MODES.items():
            self.mode_combo.addItem(label, key)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(
            getattr(s, "quick_convert_mode", "replace"))))
        self.mode_combo.setToolTip("Replace the Clip: the clip becomes the new file (same filters, overlay, "
                                   "history).\nMake a Copy: a converted copy is added to the Library next to it.")
        form.addRow(self.label("Result:"), self.mode_combo)
        self.lay.addLayout(form)
        from .custom_checkbox import CustomCheckBox
        self.smaller_check = CustomCheckBox("Smaller File (re-encode)")
        self.smaller_check.setToolTip("Re-encode the video with OBS's encoder (Settings > Re-encode With) at OBS's "
                                      "bitrate, at most 60 % of the clip's own -- slower, a little quality lost.\n"
                                      "A clip that wouldn't get smaller is left as it is.")
        self.lay.addWidget(self.smaller_check)
        self.lay.addWidget(self.label("Without Smaller File, the video and audio are copied, not re-encoded "
                                      "(fast, no quality loss; about the same size).", dim=True))
        row, _ok = self.button_row("Convert")
        self.lay.addLayout(row)
        self.setMinimumWidth(380)

    def choice(self) -> tuple:
        return self.format_combo.currentData(), self.mode_combo.currentData()

    def smaller(self) -> bool:
        return self.smaller_check.isChecked()


class _Relay(QObject):
    finished = Signal(object, object)


_running: list = []


def _library_page(w: QWidget):
    while w is not None and not hasattr(w, "show_status_message"):
        w = w.parentWidget()
    return w   # (a QPointer isn't needed: finished() guards every use with RuntimeError)


def run(widget: QWidget, video_ids, fmt: str, mode: str, on_done=None, smaller: bool = False) -> None:
    """Convert in the background; `on_done()` runs on the GUI thread after."""
    ids = list(video_ids)
    if not ids:
        return
    page = _library_page(widget)
    label = convert_mod.FORMATS.get(fmt, fmt.upper())
    if page is not None:
        page.show_status_message(f"{'Re-encoding' if smaller else 'Converting'} {len(ids)} clip"
                                 f"{'s' if len(ids) != 1 else ''} to {label}{' (smaller)' if smaller else ''}…")
    relay = _Relay(QApplication.instance())
    _running.append(relay)

    def finished(done, failed):
        _running.remove(relay)
        relay.deleteLater()
        if page is not None:
            try:
                if failed:
                    page.show_status_message(f"Converted {len(done)} to {label}; couldn't convert "
                                             + ", ".join(t for t, _e in failed[:3])
                                             + (f" (+{len(failed) - 3} more)" if len(failed) > 3 else ""))
                else:
                    page.show_status_message(f"Converted {len(done)} clip{'s' if len(done) != 1 else ''} to {label}.")
                from PySide6.QtCore import QTimer
                QTimer.singleShot(6000, page.clear_status_message)
            except RuntimeError:
                pass
        if on_done is not None:
            try:
                on_done()
            except RuntimeError:     # the card went away meanwhile
                pass

    relay.finished.connect(finished, Qt.QueuedConnection)

    def work():
        done, failed = convert_mod.convert_clips(ids, fmt, mode, smaller)
        relay.finished.emit(done, failed)

    threading.Thread(target=work, daemon=True, name="afterglow-convert").start()


def quick_convert(widget: QWidget, video_ids, on_done=None) -> None:
    s = config_module.load_readonly()
    run(widget, video_ids, getattr(s, "quick_convert_format", "mkv") or "mkv",
        getattr(s, "quick_convert_mode", "replace") or "replace", on_done)


def convert_with_dialog(widget: QWidget, video_ids, on_done=None) -> None:
    ids = list(video_ids)
    # parented to the window, not the card: a Library refresh can replace the
    # card while the dialog is open
    dlg = ConvertDialog(len(ids), widget.window() if widget is not None else None)
    if dlg.exec() != ThemedDialog.Accepted:
        return
    fmt, mode = dlg.choice()
    run(widget, ids, fmt, mode, on_done, smaller=dlg.smaller())
