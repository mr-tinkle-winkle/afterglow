"""
The previewer's trim bar: the SAME interaction model as TrimTimeline
(left-click/drag seeks, right-click grabs the nearest trim handle, same
signals, same coordinate math) drawn in the current UI style instead of
the old textured-image look.

Subclasses TrimTimeline rather than copying it, so drag/seek behavior
stays a single implementation -- only paintEvent (and the colors it
needs) differ. The Editor keeps using plain TrimTimeline untouched; it
is being rebuilt separately.

Look, all from Theme/appearance so it follows the palette settings:
- track: rounded pill in library_background() (darker than the
  card_background() box it sits in), so it reads as an inset groove
- selected range: accent() pill on top of the track
- handles: rounded grips in the card text color with a text-outline
  ring and two small grip lines, so they match on-card OutlinedLabels
- playhead: a round dot in the same text/outline colors, drawn above
  the track
Corner rounding follows the app's Rounded Corners setting (pill shapes
when on, small fixed radius when off, never fully square).

Quick Trim (afterglow/quick_trim.py has the section logic): instead of one
start/end range the bar holds kept/cut SECTIONS (`keeps`).
- middle-drag: flips everything under the drag (cut what's kept, restore
  what's cut), previewed as a band while dragging
- middle-tap: flips the one section under the cursor, melding it with
  same-state neighbours
- right-drag: moves the nearest section edge (the old start/end handles
  are just the outer edges)
- undo()/redo(): every change above is one step (Ctrl+Z / Ctrl+Y in the
  previewer)
`start` / `end` are the first kept start and the last kept end, so code
that only knows one range still works.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QPainter, QColor, QPen

from PySide6.QtCore import Signal

from .. import config as config_module, quick_trim
from .rounded_rect import rounded_rect_path
from .theme import Theme
from .trim_timeline import TrimTimeline

_BASE_TRACK_HEIGHT = 10
_BASE_HANDLE_WIDTH = 14
_BASE_PLAYHEAD_DIAMETER = 18
_BASE_HEIGHT = 40
_OFF_RADIUS = 3.0


class PreviewTrimBar(TrimTimeline):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._scale = 1.0
        self._appearance = config_module.load_readonly().appearance
        self._theme = Theme(self._appearance)
        self.setCursor(Qt.PointingHandCursor)
        self._keeps: list = []
        self._undo: list = []
        self._redo: list = []
        self._edge = -1               # right-drag: the edge being moved
        self._drag_base: list = []    # the sections when that drag started
        self._mmb_from = None         # middle-button press: (x, t)
        self._mmb_to = None
        self.set_scale(1.0)

    sections_changed = Signal()       # after any Quick Trim change (and undo/redo)

    # ------------------------------------------------------------ sections

    def set_duration(self, duration: float) -> None:
        super().set_duration(duration)
        self._keeps = [(0.0, self._duration)]
        self._undo, self._redo = [], []

    def set_range(self, start: float, end: float) -> None:
        super().set_range(start, end)
        self._keeps = quick_trim.normalize([(self._start, self._end)], self._duration) or [(0.0, self._duration)]

    def keeps(self) -> list:
        return list(self._keeps)

    def set_keeps(self, keeps, record: bool = True) -> None:
        new = quick_trim.normalize(keeps, self._duration)
        if not new or new == self._keeps:
            return
        if record:
            self._undo.append(list(self._keeps))
            self._redo.clear()
        self._keeps = new
        self._sync_range()
        self.sections_changed.emit()

    def _sync_range(self) -> None:
        if self._keeps:
            self._start, self._end = self._keeps[0][0], self._keeps[-1][1]
        self.update()

    def is_whole(self) -> bool:
        return quick_trim.is_whole(self._keeps, self._duration)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(list(self._keeps))
        self._keeps = self._undo.pop()
        self._sync_range()
        self.range_changed.emit(self._start, self._end)
        self.drag_finished.emit(self._start, self._end)
        self.sections_changed.emit()
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(list(self._keeps))
        self._keeps = self._redo.pop()
        self._sync_range()
        self.range_changed.emit(self._start, self._end)
        self.drag_finished.emit(self._start, self._end)
        self.sections_changed.emit()
        return True

    @property
    def dragging_time(self) -> "float | None":
        """The edge being right-dragged, where it is now (the previewer seeks there)."""
        if self._edge < 0:
            return None
        flat = quick_trim.edges(self._keeps, self._duration)
        return flat[self._edge] if self._edge < len(flat) else None

    # right-drag: an edge close to the click, else the section's edge on the
    # click's side of the playhead
    def _press_at(self, x: float) -> None:
        if not self._keeps:
            return super()._press_at(x)
        t = self._x_to_time(x)
        self._drag_base = list(self._keeps)
        near = self._handle_width * 1.5 / max(self._usable_width(), 1) * self._duration
        self._edge = quick_trim.grab_edge(self._keeps, t, self._playhead, self._duration, near)
        self._dragging = "start" if self._edge % 2 == 0 else "end"
        self.drag_started.emit()
        self._drag_to(t)

    def _drag_to(self, t: float) -> None:
        if self._edge < 0:
            return super()._drag_to(t)
        self._keeps = quick_trim.move_edge(self._drag_base, self._edge, t, self._duration)
        self._sync_range()
        self.range_changed.emit(self._start, self._end)

    def _release(self) -> None:
        if self._edge >= 0:
            moved = quick_trim.normalize(self._keeps, self._duration) or self._drag_base
            self._keeps = self._drag_base
            self._edge = -1
            self._dragging = None
            self._left_seeking = False
            self.set_keeps(moved)
            self._sync_range()
            self.drag_finished.emit(self._start, self._end)
            return
        super()._release()

    # middle: drag = flip a range, tap = flip a section
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MiddleButton and self._duration > 0:
            x = event.position().x()
            self._mmb_from = (x, self._x_to_time(x))
            self._mmb_to = self._mmb_from
            self.drag_started.emit()
            self.update()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._mmb_from is not None:
            x = event.position().x()
            self._mmb_to = (x, self._x_to_time(x))
            self.update()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._mmb_from is not None and event.button() == Qt.MiddleButton:
            x = event.position().x()
            self.middle_release(self._mmb_from[0], x)
            return
        super().mouseReleaseEvent(event)

    def middle_release(self, x0: float, x1: float) -> None:
        """A middle-button gesture from x0 to x1 (tests call this directly)."""
        self._mmb_from = self._mmb_to = None
        t0, t1 = self._x_to_time(x0), self._x_to_time(x1)
        if abs(x1 - x0) < 4:
            new = quick_trim.invert_section(self._keeps, t0, self._duration)
        else:
            new = quick_trim.invert_range(self._keeps, t0, t1, self._duration)
        self.set_keeps(new)
        self.range_changed.emit(self._start, self._end)
        self.drag_finished.emit(self._start, self._end)
        self.update()

    def set_scale(self, factor: float) -> None:
        self._scale = factor
        self._handle_width = max(round(_BASE_HANDLE_WIDTH * factor), 6)
        self.setMinimumHeight(max(round(_BASE_HEIGHT * factor), 24))
        self.update()

    def _corner(self, height: float) -> float:
        if self._appearance.rounded_corners_enabled:
            return height / 2  # full pill; rounded_rect_path clamps anyway
        return min(_OFF_RADIUS, height / 2)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        theme = self._theme
        text_color = QColor(self._appearance.card_text_color)
        outline_color = QColor(self._appearance.card_text_outline_color)
        s = self._scale

        cy = self.height() / 2
        track_h = max(_BASE_TRACK_HEIGHT * s, 4)
        left = float(self._handle_width)
        width = float(self._usable_width())

        # Track
        track = QRectF(left, cy - track_h / 2, width, track_h)
        painter.fillPath(rounded_rect_path(track, self._corner(track_h)), theme.library_background())

        # Kept sections (cut ones show the bare track, with a hatch)
        keeps = self._keeps or [(self._start, self._end)]
        prev_end = None
        for a, b in keeps:
            ax, bx = self._time_to_x(a), self._time_to_x(b)
            if bx - ax > 0.5:
                sel = QRectF(ax, cy - track_h / 2, bx - ax, track_h)
                painter.fillPath(rounded_rect_path(sel, self._corner(track_h)), theme.accent())
        hatch = QColor(text_color)
        hatch.setAlpha(70)
        painter.setPen(QPen(hatch, max(1.0 * s, 1.0)))
        for a, b, kept in quick_trim.sections(keeps, self._duration):
            if kept:
                continue
            ax, bx = self._time_to_x(a), self._time_to_x(b)
            painter.save()
            painter.setClipRect(QRectF(ax, cy - track_h / 2, bx - ax, track_h))
            step = max(6 * s, 4.0)
            xx = ax - track_h
            while xx < bx:
                painter.drawLine(QPointF(xx, cy + track_h / 2), QPointF(xx + track_h, cy - track_h / 2))
                xx += step
            painter.restore()
        # a middle-drag in progress: the band it will flip
        if self._mmb_from is not None and self._mmb_to is not None and abs(self._mmb_to[0] - self._mmb_from[0]) >= 4:
            x0, x1 = sorted((self._mmb_from[0], self._mmb_to[0]))
            band = QColor(text_color)
            band.setAlpha(90)
            painter.fillRect(QRectF(x0, 2, x1 - x0, self.height() - 4), band)

        # Handles: rounded grips on every section edge
        start_x = self._time_to_x(self._start)
        end_x = self._time_to_x(self._end)
        handle_h = self.height() - 6
        edge_xs = [self._time_to_x(t) for t in quick_trim.edges(keeps, self._duration)] or [start_x, end_x]
        for x in edge_xs:
            rect = QRectF(x - self._handle_width / 2, (self.height() - handle_h) / 2,
                          self._handle_width, handle_h)
            path = rounded_rect_path(rect, self._corner(self._handle_width) if
                                     self._appearance.rounded_corners_enabled else _OFF_RADIUS)
            painter.fillPath(path, text_color)
            painter.setPen(QPen(outline_color, max(1.5 * s, 1.0)))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)
            # two grip lines
            painter.setPen(QPen(theme.accent().darker(150), max(1.5 * s, 1.0), Qt.SolidLine, Qt.RoundCap))
            gap = max(3 * s, 2.0)
            line_h = handle_h * 0.32
            for dx in (-gap / 2, gap / 2):
                painter.drawLine(QPointF(x + dx, cy - line_h / 2), QPointF(x + dx, cy + line_h / 2))

        # Playhead: a dot above everything, clamped inside the widget
        d = max(_BASE_PLAYHEAD_DIAMETER * s, 8)
        px = min(max(self._time_to_x(self._playhead), d / 2), self.width() - d / 2)
        painter.setPen(QPen(outline_color, max(2 * s, 1.0)))
        painter.setBrush(text_color)
        painter.drawEllipse(QPointF(px, cy), d / 2 - 1, d / 2 - 1)
        painter.end()
