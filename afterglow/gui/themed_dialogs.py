"""
App-styled replacements for the stock Qt/KDE dialogs: a text prompt
(QInputDialog.getText), and a colour picker (QColorDialog.getColor).
Each has a function with the same shape and return value as the static Qt
call it replaces, so call sites only change the name. File pickers are the
system's own dialog (see "file pickers" at the end).

All of them are frameless rounded dialogs on the library background
with an accent outline (the same look as the Add Filter, Export and
message dialogs), use CustomButton / CustomLineEdit / CustomComboBox /
CustomCheckBox for their controls, and can be dragged by any empty spot.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QPointF, Signal, QSize, QTimer
from PySide6.QtGui import (
    QColor, QPainter, QPen, QLinearGradient, QBrush, QConicalGradient, QPainterPath,
)
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QWidget, QGridLayout, QListWidgetItem,
    QAbstractItemView, QSizePolicy,
)

from .. import config as config_module
from .custom_button import CustomButton
from .custom_checkbox import CustomCheckBox
from .custom_combo_box import CustomComboBox
from .custom_line_edit import CustomLineEdit
from .rounded_rect import rounded_rect_path
from .theme import Theme, contrast_text
from .themed_list import ThemedListWidget, ROLE_GLYPH, ROLE_SECONDARY, draw_glyph


# ---------------------------------------------------------------------------
# Base dialog
# ---------------------------------------------------------------------------

class ThemedDialog(QDialog):
    def __init__(self, title: str, parent=None, margins: int = 20):
        super().__init__(parent)
        self.setWindowTitle(title)
        a = config_module.load_readonly().appearance
        self._appearance = a
        self._theme = Theme(a)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(margins + 2, margins, margins + 2, margins)
        self.lay.setSpacing(10)
        self.title_label = QLabel(title)
        self.title_label.setStyleSheet(f"QLabel {{ color: {a.card_text_color}; font-size: 16px; font-weight: bold; }}")
        if title:
            self.lay.addWidget(self.title_label)

    def label(self, text: str, dim: bool = False) -> QLabel:
        lab = QLabel(text)
        lab.setTextFormat(Qt.PlainText)
        lab.setWordWrap(True)
        color = QColor(self._appearance.card_text_color)
        if dim:
            color.setAlphaF(0.7)
        lab.setStyleSheet(f"QLabel {{ color: {color.name(QColor.HexArgb)}; }}")
        return lab

    def button_row(self, ok_label: str, cancel_label: str = "Cancel") -> tuple[QHBoxLayout, CustomButton]:
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = CustomButton(cancel_label)
        cancel.clicked.connect(self.reject)
        ok = CustomButton(ok_label)
        ok.clicked.connect(self.accept)
        for b in (cancel, ok):
            b.setMinimumWidth(90)
            b.setMinimumHeight(30)
            row.addWidget(b)
        self.ok_button = ok
        return row, ok

    def mousePressEvent(self, event) -> None:
        # Frameless: drag the dialog by any empty spot. startSystemMove()
        # is what works on Wayland, where a window can't place itself.
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            if self.windowHandle().startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = self._appearance.rounded_corner_radius if self._appearance.rounded_corners_enabled else 12
        path = rounded_rect_path(r, radius)
        p.fillPath(path, self._theme.library_background())
        p.setPen(QPen(self._theme.accent(), 2))
        p.drawPath(path)
        p.end()


# ---------------------------------------------------------------------------
# Text prompt
# ---------------------------------------------------------------------------

class TextInputDialog(ThemedDialog):
    def __init__(self, title: str, text: str, default: str = "", parent=None,
                 ok_label: str = "OK", placeholder: str = ""):
        super().__init__(title, parent)
        if text:
            self.lay.addWidget(self.label(text))
        self.edit = CustomLineEdit(default)
        self.edit.setMinimumHeight(30)
        if placeholder:
            self.edit.setPlaceholderText(placeholder)
        self.edit.selectAll()
        self.edit.returnPressed.connect(self.accept)
        self.lay.addWidget(self.edit)
        row, _ok = self.button_row(ok_label)
        self.lay.addLayout(row)
        self.setMinimumWidth(380)
        self.edit.setFocus()

    def value(self) -> str:
        return self.edit.text().strip()


def ask_text(parent, title: str, text: str, default: str = "", ok_label: str = "OK",
             placeholder: str = "") -> "str | None":
    """Themed QInputDialog.getText: the stripped text, or None when
    cancelled or left empty."""
    dlg = TextInputDialog(title, text, default, parent, ok_label, placeholder)
    if dlg.exec() == QDialog.Accepted and dlg.value():
        return dlg.value()
    return None


def get_text(parent, title: str, label: str, text: str = "") -> tuple[str, bool]:
    """Same return shape as QInputDialog.getText: (text, ok)."""
    dlg = TextInputDialog(title, label, text, parent)
    ok = dlg.exec() == QDialog.Accepted
    return (dlg.edit.text() if ok else "", ok)


# ---------------------------------------------------------------------------
# Colour picker
# ---------------------------------------------------------------------------

_RECENT_FILE = config_module.CONFIG_DIR / "recent_colors.json"
_PRESETS = [
    "#000000", "#ffffff", "#7f7f7f", "#ff3b30", "#ff9500", "#ffcc00", "#34c759",
    "#00c7be", "#32ade6", "#007aff", "#5856d6", "#af52de", "#ff2d55", "#a2845e",
]


def _load_recent() -> list[str]:
    try:
        data = json.loads(_RECENT_FILE.read_text())
        return [c for c in data if isinstance(c, str) and QColor(c).isValid()][:14]
    except Exception:
        return []


def _save_recent(color: QColor) -> None:
    name = color.name(QColor.HexArgb) if color.alpha() < 255 else color.name()
    recent = [c for c in _load_recent() if c.lower() != name.lower()]
    recent.insert(0, name)
    try:
        _RECENT_FILE.parent.mkdir(parents=True, exist_ok=True)
        _RECENT_FILE.write_text(json.dumps(recent[:14]))
    except OSError:
        pass


def _checker(p: QPainter, rect: QRectF, size: int = 6) -> None:
    p.save()
    p.setClipRect(rect)
    p.fillRect(rect, QColor("#d8d8d8"))
    y = rect.top()
    row = 0
    while y < rect.bottom():
        x = rect.left() + (size if row % 2 else 0)
        while x < rect.right():
            p.fillRect(QRectF(x, y, size, size), QColor("#a8a8a8"))
            x += size * 2
        y += size
        row += 1
    p.restore()


class _SVSquare(QWidget):
    changed = Signal()

    def __init__(self, picker: "ColorPickerDialog"):
        super().__init__()
        self._picker = picker
        self.setMinimumSize(240, 180)
        self.setCursor(Qt.CrossCursor)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = rounded_rect_path(r, 8)
        p.setClipPath(path)
        hue = QColor.fromHsvF(max(0.0, self._picker.h), 1, 1)
        g = QLinearGradient(r.topLeft(), r.topRight())
        g.setColorAt(0, QColor(255, 255, 255))
        g.setColorAt(1, hue)
        p.fillRect(r, g)
        g2 = QLinearGradient(r.topLeft(), r.bottomLeft())
        g2.setColorAt(0, QColor(0, 0, 0, 0))
        g2.setColorAt(1, QColor(0, 0, 0, 255))
        p.fillRect(r, g2)
        p.setClipping(False)
        x = r.left() + self._picker.s * r.width()
        y = r.top() + (1 - self._picker.v) * r.height()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 160), 3))
        p.drawEllipse(QPointF(x, y), 7, 7)
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawEllipse(QPointF(x, y), 7, 7)
        p.end()

    def _set(self, pos) -> None:
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        self._picker.s = min(1.0, max(0.0, (pos.x() - r.left()) / r.width()))
        self._picker.v = min(1.0, max(0.0, 1 - (pos.y() - r.top()) / r.height()))
        self.changed.emit()

    def mousePressEvent(self, e) -> None:
        self._set(e.position())

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() & Qt.LeftButton:
            self._set(e.position())


class _Strip(QWidget):
    """Horizontal hue or alpha slider."""
    changed = Signal()

    def __init__(self, picker: "ColorPickerDialog", kind: str):
        super().__init__()
        self._picker = picker
        self.kind = kind
        self.setFixedHeight(18)
        self.setMinimumWidth(200)
        self.setCursor(Qt.PointingHandCursor)

    def _value(self) -> float:
        return self._picker.h if self.kind == "hue" else self._picker.a

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(7, 2, -7, -2)
        path = rounded_rect_path(r, r.height() / 2)
        p.setClipPath(path)
        g = QLinearGradient(r.topLeft(), r.topRight())
        if self.kind == "hue":
            for i in range(7):
                g.setColorAt(i / 6, QColor.fromHsvF((i / 6) % 1.0, 1, 1))
        else:
            _checker(p, r, 5)
            c = self._picker.current_color()
            c0 = QColor(c)
            c0.setAlpha(0)
            c.setAlpha(255)
            g.setColorAt(0, c0)
            g.setColorAt(1, c)
        p.fillRect(r, g)
        p.setClipping(False)
        x = r.left() + self._value() * r.width()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 160), 3))
        p.drawEllipse(QPointF(x, r.center().y()), 7, 7)
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawEllipse(QPointF(x, r.center().y()), 7, 7)
        p.end()

    def _set(self, pos) -> None:
        r = QRectF(self.rect()).adjusted(7, 2, -7, -2)
        v = min(1.0, max(0.0, (pos.x() - r.left()) / r.width()))
        if self.kind == "hue":
            self._picker.h = min(v, 0.9999)
        else:
            self._picker.a = v
        self.changed.emit()

    def mousePressEvent(self, e) -> None:
        self._set(e.position())

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() & Qt.LeftButton:
            self._set(e.position())


class _Swatch(QWidget):
    clicked = Signal(QColor)

    def __init__(self, color: QColor, size: int = 22):
        super().__init__()
        self.color = QColor(color)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(self.color.name(QColor.HexArgb) if self.color.alpha() < 255 else self.color.name())

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        path = rounded_rect_path(r, 5)
        p.setClipPath(path)
        if self.color.alpha() < 255:
            _checker(p, r, 4)
        p.fillRect(r, self.color)
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 90), 1))
        p.drawPath(path)
        p.end()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.clicked.emit(QColor(self.color))


class _Preview(QWidget):
    """Old colour on the left, new on the right."""

    def __init__(self, picker: "ColorPickerDialog"):
        super().__init__()
        self._picker = picker
        self.setFixedSize(84, 40)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = rounded_rect_path(r, 8)
        p.setClipPath(path)
        _checker(p, r, 5)
        half = QRectF(r.left(), r.top(), r.width() / 2, r.height())
        p.fillRect(half, self._picker.initial)
        p.fillRect(half.translated(r.width() / 2, 0), self._picker.current_color())
        p.setClipping(False)
        p.setPen(QPen(self._picker._theme.accent(), 1.5))
        p.drawPath(path)
        p.end()


class ColorPickerDialog(ThemedDialog):
    def __init__(self, initial: QColor, parent=None, title: str = "Choose Color", alpha: bool = False):
        super().__init__(title, parent)
        initial = QColor(initial) if initial is not None and QColor(initial).isValid() else QColor("#ffffff")
        if not alpha:
            initial.setAlpha(255)
        self.initial = QColor(initial)
        self.alpha_enabled = alpha
        h, s, v, a = initial.getHsvF()
        self.h = h if h >= 0 else 0.0
        self.s, self.v, self.a = s, v, a
        self._syncing = False

        self.square = _SVSquare(self)
        self.square.changed.connect(self._changed)
        self.lay.addWidget(self.square, 1)
        self.hue = _Strip(self, "hue")
        self.hue.changed.connect(self._changed)
        self.lay.addWidget(self.hue)
        self.alpha_strip = None
        if alpha:
            self.alpha_strip = _Strip(self, "alpha")
            self.alpha_strip.changed.connect(self._changed)
            self.lay.addWidget(self.alpha_strip)

        row = QHBoxLayout()
        self.preview = _Preview(self)
        row.addWidget(self.preview)
        row.addSpacing(6)
        self.hex_edit = CustomLineEdit()
        self.hex_edit.setMinimumHeight(30)
        self.hex_edit.setPlaceholderText("#rrggbbaa" if alpha else "#rrggbb")
        self.hex_edit.editingFinished.connect(self._hex_entered)
        self.hex_edit.returnPressed.connect(self._hex_entered)
        row.addWidget(self.hex_edit, 1)
        self.lay.addLayout(row)

        self.lay.addWidget(self.label("Swatches", dim=True))
        self.lay.addLayout(self._swatch_grid(_PRESETS))
        recent = _load_recent()
        if recent:
            self.lay.addWidget(self.label("Recent", dim=True))
            self.lay.addLayout(self._swatch_grid(recent))

        buttons, _ok = self.button_row("Select")
        self.lay.addLayout(buttons)
        self.setMinimumWidth(340)
        self._changed()

    def _swatch_grid(self, colors) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(5)
        for i, c in enumerate(colors):
            sw = _Swatch(QColor(c))
            sw.clicked.connect(self.set_color)
            grid.addWidget(sw, i // 7, i % 7)
        grid.setColumnStretch(7, 1)
        return grid

    def current_color(self) -> QColor:
        return QColor.fromHsvF(self.h, self.s, self.v, self.a if self.alpha_enabled else 1.0)

    def set_color(self, c: QColor) -> None:
        h, s, v, a = QColor(c).getHsvF()
        if h >= 0:
            self.h = h
        self.s, self.v = s, v
        self.a = a if self.alpha_enabled else 1.0
        self._changed()

    @staticmethod
    def _hex_of(c: QColor, alpha: bool) -> str:
        if alpha and c.alpha() < 255:
            return "#%02x%02x%02x%02x" % (c.red(), c.green(), c.blue(), c.alpha())
        return c.name()

    def _changed(self) -> None:
        self._syncing = True
        self.hex_edit.setText(self._hex_of(self.current_color(), self.alpha_enabled))
        self._syncing = False
        for w in (self.square, self.hue, self.alpha_strip, self.preview):
            if w is not None:
                w.update()

    def _hex_entered(self) -> None:
        if self._syncing:
            return
        t = self.hex_edit.text().strip().lstrip("#")
        if re.fullmatch(r"[0-9a-fA-F]{3}", t):
            t = "".join(ch * 2 for ch in t)
        if re.fullmatch(r"[0-9a-fA-F]{6}", t):
            c = QColor("#" + t)
            c.setAlphaF(self.a if self.alpha_enabled else 1.0)
            self.set_color(c)
        elif self.alpha_enabled and re.fullmatch(r"[0-9a-fA-F]{8}", t):
            c = QColor("#" + t[:6])
            c.setAlpha(int(t[6:], 16))
            self.set_color(c)
        else:
            self._changed()   # put the valid value back

    def accept(self) -> None:
        _save_recent(self.current_color())
        super().accept()


def get_color(initial=None, parent=None, title: str = "Choose Color", alpha: bool = False) -> QColor:
    """Themed QColorDialog.getColor: an invalid QColor when cancelled."""
    dlg = ColorPickerDialog(initial, parent, title, alpha)
    if dlg.exec() == QDialog.Accepted:
        return dlg.current_color()
    return QColor()


# ---------------------------------------------------------------------------
# File picker
# ---------------------------------------------------------------------------

_VIDEO = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".m4v", ".ts", ".wmv"}
_AUDIO = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".wma"}
_IMAGE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff"}
_TEXT = {".txt", ".toml", ".json", ".md", ".ini", ".cfg", ".log", ".srt", ".ass", ".vtt"}
_last_dir: "str | None" = None


# ---------------------------------------------------------------- file pickers
#
# The system's own file dialog (on KDE Plasma: Plasma's, with its places,
# previews and search). Qt picks the platform's native dialog when the
# DontUseNativeDialog option is not set; under a desktop portal it goes
# through org.freedesktop.portal.FileChooser. These used to open an
# app-drawn picker (FilePickerDialog), replaced by request. Same shapes and
# return values as the static QFileDialog calls.

def _start_dir(directory: str) -> str:
    """A start folder (or folder/suggested-name) that exists: the dialog
    would otherwise open in the process's working directory."""
    if not directory:
        return str(Path.home())
    p = Path(directory).expanduser()
    if p.is_dir() or p.parent.is_dir() and p.parent != Path("."):
        return str(p)
    if not p.is_absolute():
        return str(Path.home() / p)            # a bare suggested name: in the home folder
    return str(Path.home())


def _native_parent(parent):
    # the dialog needs a window to be modal to (and, on Wayland, to be attached to)
    return parent.window() if parent is not None else None


def get_open_file_name(parent=None, caption: str = "", directory: str = "", filter: str = "",
                       selected_filter: str = "") -> tuple[str, str]:
    from PySide6.QtWidgets import QFileDialog
    path, chosen = QFileDialog.getOpenFileName(_native_parent(parent), caption, _start_dir(directory),
                                               filter, selected_filter)
    return (path, chosen) if path else ("", "")


def get_open_file_names(parent=None, caption: str = "", directory: str = "", filter: str = "",
                        selected_filter: str = "") -> tuple[list[str], str]:
    from PySide6.QtWidgets import QFileDialog
    paths, chosen = QFileDialog.getOpenFileNames(_native_parent(parent), caption, _start_dir(directory),
                                                 filter, selected_filter)
    return (list(paths), chosen) if paths else ([], "")


def get_save_file_name(parent=None, caption: str = "", directory: str = "", filter: str = "",
                       selected_filter: str = "") -> tuple[str, str]:
    from PySide6.QtWidgets import QFileDialog
    path, chosen = QFileDialog.getSaveFileName(_native_parent(parent), caption, _start_dir(directory),
                                               filter, selected_filter)
    return (path, chosen) if path else ("", "")


def get_existing_directory(parent=None, caption: str = "", directory: str = "") -> str:
    from PySide6.QtWidgets import QFileDialog
    return QFileDialog.getExistingDirectory(_native_parent(parent), caption, _start_dir(directory)) or ""
