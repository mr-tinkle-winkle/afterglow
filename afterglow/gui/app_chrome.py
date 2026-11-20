"""
App-wide catch-alls for the bits of native/KDE chrome that no single
widget owns, installed once from MainWindow:

- Tooltips: every tooltip (a widget's setToolTip(), or an item's
  ToolTipRole in a list) is shown in an app-styled bubble instead of
  the Breeze tooltip. The native tooltip is also given theme colours as
  a fallback for anything this doesn't catch.
- Menus: any QMenu that shows up without a stylesheet of its own -- the
  Cut/Copy/Paste menu Qt builds for every text field and spin box, a
  submenu someone forgot to style -- gets the same menu styling the
  right-click menus use.
- Scroll bars: any scroll area still using the native scroll bar (a
  text box, a list) gets a slim CustomScrollBar.
"""
from __future__ import annotations

import atexit

from PySide6.QtCore import QObject, QEvent, Qt, QRectF, QPoint, QTimer
from PySide6.QtGui import QPainter, QPen, QPalette, QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QAbstractScrollArea, QLabel, QMenu, QToolTip, QWidget,
    QVBoxLayout,
)

from .. import config as config_module
from .custom_scrollbar import CustomScrollBar
from .rounded_rect import rounded_rect_path
from .theme import Theme, contrast_text


class ToolTipBubble(QWidget):
    """The tooltip, drawn INSIDE the window it belongs to (a child widget
    raised above everything else), not as a window of its own.

    It used to be a parentless top-level Qt.ToolTip window. Wayland has no
    such thing: a popup surface needs a parent window, and Qt logs "Failed
    to create popup ... has no transientParent" -- on KDE Wayland every
    hover over something with a tooltip (every button) made the compositor
    deal with a broken popup surface, which is the "really ugly bug whenever
    hovering over something clickable". A child widget needs no surface at
    all: it looks the same on X11 and Wayland, and showing it costs a
    repaint of a small rectangle instead of creating a window."""

    def __init__(self):
        super().__init__(None)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.NoFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        self.label = QLabel()
        self.label.setWordWrap(False)
        self.label.setTextFormat(Qt.AutoText)
        lay.addWidget(self.label)
        self.source: "QWidget | None" = None
        self.text = ""
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self._restyle()

    def _restyle(self) -> None:
        a = config_module.load_readonly().appearance
        self._appearance = a
        self._theme = Theme(a)
        color = contrast_text(self._theme.card_background()).name()
        self.label.setStyleSheet(f"QLabel {{ color: {color}; background: transparent; }}")

    def show_text(self, global_pos: QPoint, text: str, source: QWidget) -> None:
        if not text:
            self.hide()
            return
        if text != self.text or not self.isVisible():
            self._restyle()
            self.text = text
            self.label.setText(text)
            # Long plain-text tooltips wrap instead of running off the screen.
            self.label.setWordWrap(len(text) > 70 and "\n" not in text)
            if self.label.wordWrap():
                self.label.setFixedWidth(360)
            else:
                self.label.setMinimumWidth(0)
                self.label.setMaximumWidth(16777215)
            self.adjustSize()
        self.source = source
        host = source.window()
        if self.parentWidget() is not host:
            self.setParent(host)               # (hides it; shown again below)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        area = host.rect()
        anchor = host.mapFromGlobal(global_pos)
        x = anchor.x() + 14
        y = anchor.y() + 20
        if x + self.width() > area.right() - 4:
            x = area.right() - 4 - self.width()
        if y + self.height() > area.bottom() - 4:
            y = anchor.y() - self.height() - 8
        self.move(max(area.left() + 4, x), max(area.top() + 4, y))
        self.show()
        self.raise_()
        self._hide_timer.start(max(4000, min(15000, len(text) * 90)))

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = min(8, r.height() / 2) if self._appearance.rounded_corners_enabled else 3
        path = rounded_rect_path(r, radius)
        bg = QColor(self._theme.card_background())
        bg.setAlphaF(0.97)
        p.fillPath(path, bg)
        p.setPen(QPen(self._theme.accent(), 1.2))
        p.drawPath(path)
        p.end()


_MENU_TYPES = (QEvent.Polish,)
_HIDE_TYPES = {QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.KeyPress,
               QEvent.WindowDeactivate}


class _ChromeFilter(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.bubble: "ToolTipBubble | None" = None

    def _tip_for(self, obj, event) -> "tuple[str, QWidget] | None":
        parent = obj.parentWidget() if isinstance(obj, QWidget) else None
        if isinstance(parent, QAbstractItemView) and obj is parent.viewport():
            idx = parent.indexAt(event.pos())
            if idx.isValid():
                t = idx.data(Qt.ToolTipRole)
                if t:
                    return str(t), obj
            return ("", obj) if not parent.toolTip() else (parent.toolTip(), obj)
        if isinstance(obj, QMenu):
            return None   # QMenu's own action tooltips stay with QMenu
        w = obj
        while isinstance(w, QWidget):
            if w.toolTip():
                return w.toolTip(), w
            if w.isWindow():
                break
            w = w.parentWidget()
        return ("", obj)

    def eventFilter(self, obj, event) -> bool:
        t = event.type()
        if t == QEvent.ToolTip and isinstance(obj, QWidget):
            found = self._tip_for(obj, event)
            if found is None:
                return False
            text, src = found
            bubble = self._bubble()
            if text:
                bubble.show_text(event.globalPos(), text, src)
            else:
                bubble.hide()
            return True
        if t == QEvent.Polish:
            if isinstance(obj, QWidget):
                from . import wheel_guard
                wheel_guard.guard_widget(obj)
            if isinstance(obj, QMenu) and not obj.styleSheet():
                from .video_card import _menu_stylesheet
                obj.setStyleSheet(_menu_stylesheet(config_module.load_readonly().appearance))
            elif isinstance(obj, QAbstractScrollArea) and not obj.property("_afterglow_native_bars"):
                if not isinstance(obj.verticalScrollBar(), CustomScrollBar):
                    obj.setVerticalScrollBar(CustomScrollBar(Qt.Vertical, extent=10))
                if not isinstance(obj.horizontalScrollBar(), CustomScrollBar):
                    obj.setHorizontalScrollBar(CustomScrollBar(Qt.Horizontal, extent=10))
            return False
        b = self.bubble
        try:
            if b is not None and b.isVisible():
                if t in _HIDE_TYPES or (t == QEvent.Leave and obj is b.source) or \
                        (t == QEvent.Hide and obj is b.source):
                    b.hide()
        except RuntimeError:        # its window was closed (and the bubble with it)
            self.bubble = None
        return False

    def bubble_host(self):
        try:
            return self.bubble.parentWidget() if self.bubble is not None else None
        except RuntimeError:
            self.bubble = None
            return None

    def _bubble(self) -> ToolTipBubble:
        """The bubble, made again if the window it lived in was closed."""
        try:
            if self.bubble is not None:
                self.bubble.isVisible()
                return self.bubble
        except RuntimeError:
            pass
        self.bubble = ToolTipBubble()
        return self.bubble


_filter = None


def uninstall() -> None:
    global _filter
    app = QApplication.instance()
    if _filter is None:
        return
    if app is not None:
        app.removeEventFilter(_filter)
    if _filter.bubble is not None:
        try:
            _filter.bubble.hide()
        except RuntimeError:
            pass
    _filter = None


def install() -> None:
    global _filter
    app = QApplication.instance()
    if app is None or _filter is not None:
        return
    _filter = _ChromeFilter(app)
    app.installEventFilter(_filter)
    # Take the Python filter out before the interpreter starts tearing
    # down: Qt keeps delivering events while QApplication is destroyed,
    # and a Python filter called at that point crashes the process.
    app.aboutToQuit.connect(uninstall)
    atexit.register(uninstall)
    # Fallback colours for any native tooltip that still slips through.
    theme = Theme(config_module.load_readonly().appearance)
    pal = QToolTip.palette()
    pal.setColor(QPalette.ToolTipBase, theme.card_background())
    pal.setColor(QPalette.ToolTipText, contrast_text(theme.card_background()))
    QToolTip.setPalette(pal)
