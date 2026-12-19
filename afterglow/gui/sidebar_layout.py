"""
The sidebar's buttons: their order and each one's share of the height
(AppearanceSettings.sidebar_layout, "id:weight,..."). Weight 0 = just tall
enough for the icon (Settings, by default). Edited with SidebarEditorDialog
(Settings > Appearance > Edit Sidebar Buttons): drag the gap between two
buttons to move height from one to the other, drag a button onto another to
swap them.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPen
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QDialog

from .. import config as config_module

IDS = ("library", "friends", "editor", "settings")
DEFAULT = (("library", 1.0), ("friends", 1.0), ("editor", 1.0), ("settings", 0.0))
ICONS = {"library": "library.png", "friends": "friends.png", "editor": "editor.png", "settings": "settings.png"}
NAMES = {"library": "Library", "friends": "Friends", "editor": "Editor", "settings": "Settings"}


def parse(text: str) -> list:
    """[(id, weight), ...] -- every id exactly once, unknown ones dropped,
    missing ones added where the default has them."""
    out, seen = [], set()
    for part in (text or "").split(","):
        if ":" not in part:
            continue
        k, _, w = part.partition(":")
        k = k.strip()
        if k not in IDS or k in seen:
            continue
        try:
            wf = max(0.0, float(w))
        except ValueError:
            wf = 1.0
        out.append((k, wf))
        seen.add(k)
    # missing ones (an older layout from before a button existed): Friends goes
    # under Library, anything else at the bottom
    for k, w in DEFAULT:
        if k in seen:
            continue
        if k == "friends":
            idx = next((n for n, (kk, _w) in enumerate(out) if kk == "library"), len(out) - 1)
            out.insert(idx + 1, (k, w))
        else:
            out.append((k, w))
        seen.add(k)
    return out


def dump(items) -> str:
    return ",".join(f"{k}:{round(w, 3):g}" for k, w in items)


def current() -> list:
    return parse(getattr(config_module.load_readonly().appearance, "sidebar_layout", ""))


class SidebarEditor(QWidget):
    """A tall preview of the sidebar. Drag a gap: resize the two buttons on
    either side. Drag a button onto another: swap them."""
    changed = Signal()

    GAP = 10
    COMPACT = 46            # a weight-0 button's height in the preview

    def __init__(self, items, show_friends: bool = True, parent=None):
        super().__init__(parent)
        self.items = [list(x) for x in items]
        self.show_friends = show_friends
        self.setMinimumSize(170, 460)
        self.setMouseTracking(True)
        self._drag_gap = None       # (index above, start y, start heights)
        self._drag_btn = None       # (index, start pos)
        self._drop_target = None
        self._icons = {}
        from .resources import resource_qpixmap
        for k, f in ICONS.items():
            self._icons[k] = resource_qpixmap(f)

    def visible(self) -> list:
        return [i for i, (k, _w) in enumerate(self.items) if k != "friends" or self.show_friends]

    def _rects(self) -> dict:
        vis = self.visible()
        m = 8
        avail = self.height() - 2 * m - self.GAP * (len(vis) - 1)
        compact = sum(self.COMPACT for i in vis if self.items[i][1] <= 0)
        total_w = sum(self.items[i][1] for i in vis if self.items[i][1] > 0) or 1.0
        flex = max(0, avail - compact)
        y = m
        out = {}
        for i in vis:
            w = self.items[i][1]
            h = self.COMPACT if w <= 0 else flex * w / total_w
            out[i] = QRectF(m, y, self.width() - 2 * m, h)
            y += h + self.GAP
        return out

    def _gap_at(self, y: float):
        rects = self._rects()
        vis = self.visible()
        for a, b in zip(vis, vis[1:]):
            top, bot = rects[a].bottom(), rects[b].top()
            if top - 4 <= y <= bot + 4:
                return a, b
        return None

    def _btn_at(self, pos: QPointF):
        for i, r in self._rects().items():
            if r.contains(pos):
                return i
        return None

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        bgp = QPainterPath()
        bgp.addRoundedRect(QRectF(self.rect()), 12, 12)
        p.fillPath(bgp, QColor(0, 0, 0, 70))
        rects = self._rects()
        hover_gap = getattr(self, "_hover_gap", None)
        for i, r in rects.items():
            k, w = self.items[i]
            path = QPainterPath()
            path.addRoundedRect(r, 10, 10)
            fill = QColor(70, 90, 120) if self._drop_target != i else QColor(110, 150, 210)
            if self._drag_btn is not None and self._drag_btn[0] == i:
                fill = QColor(90, 110, 150, 140)
            p.fillPath(path, fill)
            icon = self._icons.get(k)
            small = r.height() < 80
            if icon is not None and not icon.isNull():
                s = int(min(r.width() - 16, r.height() - (10 if small else 30), 72))
                if s > 8:
                    pm = icon.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    x = r.left() + 10 if small else r.center().x() - pm.width() / 2
                    p.drawPixmap(int(x), int(r.center().y() - pm.height() / 2 - (0 if small else 8)), pm)
            p.setPen(QColor(255, 255, 255, 210))
            if small:
                p.drawText(r.adjusted(r.height(), 0, -6, 0), Qt.AlignVCenter | Qt.AlignRight,
                           NAMES[k] + ("" if w > 0 else " (small)"))
            else:
                p.drawText(r.adjusted(4, 2, -4, -6), Qt.AlignHCenter | Qt.AlignBottom, NAMES[k])
        vis = self.visible()
        for a, b in zip(vis, vis[1:]):
            y = (rects[a].bottom() + rects[b].top()) / 2
            on = hover_gap == (a, b) or (self._drag_gap is not None and self._drag_gap[0] == (a, b))
            p.setPen(QPen(QColor(255, 255, 255, 230 if on else 90), 3 if on else 1.5, Qt.DashLine))
            p.drawLine(QPointF(rects[a].left() + 10, y), QPointF(rects[a].right() - 10, y))

    def mouseMoveEvent(self, e) -> None:
        pos = e.position()
        if self._drag_gap is not None:
            (a, b), y0, ha, hb = self._drag_gap
            dy = pos.y() - y0
            min_h = 30
            na = max(min_h, min(ha + hb - min_h, ha + dy))
            nb = ha + hb - na
            # heights -> weights: both stay flexible now, in proportion to the rest
            rects = self._rects()
            flex_px = sum(rects[i].height() for i in self.visible() if self.items[i][1] > 0)
            flex_w = sum(self.items[i][1] for i in self.visible() if self.items[i][1] > 0)
            per_px = (flex_w / flex_px) if flex_px > 0 and flex_w > 0 else 0.01
            self.items[a][1] = max(0.02, na * per_px)
            self.items[b][1] = max(0.02, nb * per_px)
            self._drag_gap = ((a, b), pos.y(), na, nb)
            self.update()
            self.changed.emit()
            return
        if self._drag_btn is not None:
            t = self._btn_at(pos)
            self._drop_target = t if t != self._drag_btn[0] else None
            self.update()
            return
        g = self._gap_at(pos.y())
        if g != getattr(self, "_hover_gap", None):
            self._hover_gap = g
            self.setCursor(Qt.SizeVerCursor if g else Qt.OpenHandCursor if self._btn_at(pos) is not None
                           else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, e) -> None:
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        g = self._gap_at(pos.y())
        if g is not None:
            rects = self._rects()
            a, b = g
            # a small (weight-0) button becomes resizable: give it its current share
            flex_px = sum(rects[i].height() for i in self.visible() if self.items[i][1] > 0)
            flex_w = sum(self.items[i][1] for i in self.visible() if self.items[i][1] > 0) or 1.0
            per_px = flex_w / flex_px if flex_px > 0 else 0.01
            for i in (a, b):
                if self.items[i][1] <= 0:
                    self.items[i][1] = max(0.02, rects[i].height() * per_px)
            rects = self._rects()
            self._drag_gap = (g, pos.y(), rects[a].height(), rects[b].height())
            return
        i = self._btn_at(pos)
        if i is not None:
            self._drag_btn = (i, pos)
            self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, e) -> None:
        if self._drag_btn is not None:
            i = self._drag_btn[0]
            t = self._drop_target
            if t is not None:
                self.items[i], self.items[t] = self.items[t], self.items[i]
                self.changed.emit()
        self._drag_gap = None
        self._drag_btn = None
        self._drop_target = None
        self.setCursor(Qt.ArrowCursor)
        self.update()

    def mouseDoubleClickEvent(self, e) -> None:
        """Double-click a button: toggle it between small (icon-sized) and a share of the height."""
        i = self._btn_at(e.position())
        if i is None:
            return
        self.items[i][1] = 1.0 if self.items[i][1] <= 0 else 0.0
        self.update()
        self.changed.emit()


from .themed_dialogs import ThemedDialog


class SidebarEditorDialog(ThemedDialog):
    def __init__(self, parent=None, show_friends: bool = True):
        super().__init__("Edit Sidebar Buttons", parent)
        from .custom_button import CustomButton
        lay = self.lay
        lay.addWidget(self.label("Drag a line between two buttons to resize them. "
                                 "Drag a button onto another to swap them. "
                                 "Double-click a button: small / full size.", dim=True))
        self.editor = SidebarEditor(current(), show_friends)
        lay.addWidget(self.editor, stretch=1, alignment=Qt.AlignHCenter)
        row = QHBoxLayout()
        reset = CustomButton("Reset")
        reset.clicked.connect(self._reset)
        row.addWidget(reset)
        row.addStretch(1)
        cancel = CustomButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = CustomButton("Apply")
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        self.resize(320, 620)

    def _reset(self) -> None:
        self.editor.items = [list(x) for x in DEFAULT]
        self.editor.update()

    def result_text(self) -> str:
        return dump([tuple(x) for x in self.editor.items])
