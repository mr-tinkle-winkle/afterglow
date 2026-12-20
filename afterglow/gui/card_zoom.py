"""
Ctrl+scroll card size, shared by the Library (both tabs) and a friend's
library: `appearance.card_zoom` (1.0 = normal, 0.5 - 2.0, 10% a notch).
`install(scroll_area)` makes Ctrl+wheel over it change the zoom; `zoom().changed`
fires once the wheel settles (debounced), and each grid rebuilds its cards at
the new size then.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QEvent, Qt, QTimer, Signal

from .. import config as config_module

MIN_ZOOM, MAX_ZOOM, STEP = 0.5, 2.0, 0.1


class CardZoom(QObject):
    changed = Signal(float)

    def __init__(self):
        super().__init__()
        self.value = self._clamp(getattr(config_module.load_readonly().appearance, "card_zoom", 1.0))
        from . import video_card
        video_card.set_card_zoom(self.value)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(140)
        self._timer.timeout.connect(self._commit)

    @staticmethod
    def _clamp(z) -> float:
        try:
            z = float(z)
        except (TypeError, ValueError):
            z = 1.0
        return round(max(MIN_ZOOM, min(MAX_ZOOM, z)), 2)

    def step(self, notches: float) -> None:
        new = self._clamp(self.value + STEP * notches)
        if new == self.value:
            return
        self.value = new
        self._timer.start()

    def set(self, value: float) -> None:
        self.value = self._clamp(value)
        self._commit()

    def _commit(self) -> None:
        from . import video_card
        video_card.set_card_zoom(self.value)
        s = config_module.load()
        if abs(s.appearance.card_zoom - self.value) > 1e-6:
            s.appearance.card_zoom = self.value
            config_module.save(s)
        self.changed.emit(self.value)

    def eventFilter(self, obj, e) -> bool:
        if e.type() == QEvent.Wheel and e.modifiers() & Qt.ControlModifier:
            dy = e.angleDelta().y() or e.angleDelta().x()
            if dy:
                self.step(dy / 120.0)
            return True            # never scroll while Ctrl is held
        if e.type() == QEvent.KeyPress and e.modifiers() & Qt.ControlModifier and e.key() == Qt.Key_0:
            self.set(1.0)          # Ctrl+0: normal size
            return True
        return False


_zoom: "CardZoom | None" = None


def zoom() -> CardZoom:
    global _zoom
    if _zoom is None:
        _zoom = CardZoom()
    return _zoom


def install(scroll_area) -> None:
    z = zoom()
    scroll_area.viewport().installEventFilter(z)
    scroll_area.installEventFilter(z)
