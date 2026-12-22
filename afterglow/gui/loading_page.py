"""
The stand-in shown in a page's slot until the page is built: a spinner and
"Loading <page>…". The click switches to it at once; the real page is built
right after its first frame is on screen (MainWindow._on_nav_clicked) and
swapped in.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QRectF, Signal
from PySide6.QtGui import QPainter, QPen, QColor
from PySide6.QtWidgets import QWidget

from .. import config as config_module


class LoadingPage(QWidget):
    first_painted = Signal()

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.name = name
        self._angle = 0
        self._painted = False
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._spin)

    def host(self, page: QWidget) -> None:
        """The real page has been built: it fills this slot from now on (the
        spinner stops for good)."""
        from PySide6.QtWidgets import QVBoxLayout
        prev = getattr(self, "_hosted", None)
        self._hosted = page
        self._timer.stop()
        lay = self.layout() or QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if prev is not None and prev is not page:
            lay.removeWidget(prev)          # (the caller deletes it)
        lay.addWidget(page)
        page.show()
        self.update()

    def hosted(self):
        return getattr(self, "_hosted", None)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        if getattr(self, "_hosted", None) is None:
            self._timer.start()

    def hideEvent(self, e) -> None:
        self._timer.stop()
        super().hideEvent(e)

    def _spin(self) -> None:
        self._angle = (self._angle + 9) % 360
        self.update()

    def paintEvent(self, _e) -> None:
        if getattr(self, "_hosted", None) is not None:
            return
        from .theme import Theme, contrast_text
        theme = Theme(config_module.load_readonly().appearance)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        fg = contrast_text(theme.app_background())
        c = self.rect().center()
        r = 22
        ring = QColor(fg)
        ring.setAlpha(50)
        p.setPen(QPen(ring, 5))
        p.drawEllipse(c, r, r)
        p.setPen(QPen(fg, 5, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), -self._angle * 16, 100 * 16)
        p.setPen(fg)
        f = p.font()
        f.setPointSizeF(f.pointSizeF() * 1.2)
        p.setFont(f)
        p.drawText(QRectF(0, c.y() + r + 14, self.width(), 30), Qt.AlignHCenter | Qt.AlignTop,
                   f"Loading {self.name}…")
        p.end()
        if not self._painted:
            self._painted = True
            self.first_painted.emit()
