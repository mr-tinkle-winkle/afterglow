"""
The theme picker (Settings > General > Theme): a window of live previews --
one tile per theme, each a small drawing of the Library in that theme (its
backdrop, sidebar, header and a few cards) -- instead of a dropdown of names.

paint_theme_preview() draws one preview; ThemePickerDialog lays them out.
Clicking a tile picks that theme and closes the window.
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QDialog, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget)

from .. import config as config_module
from . import theme_presets as tp
from .rounded_rect import rounded_rect_path

TILE = QSize(232, 150)

# three little scenes for the preview cards' thumbnails (sky top, sky bottom, ground)
_SCENES = (("#ff9a5a", "#ffd27a", "#3b2a4a"), ("#6ec6ff", "#c9ecff", "#3f7d3a"), ("#2b1f5c", "#7b4fd1", "#141024"),
           ("#ff6f91", "#ffc3a0", "#4a2e3f"))


def _classic_preset():
    """A stand-in Preset for the classic look, from the user's own colours."""
    a = config_module.load_raw_appearance()
    base = tp.PRESETS["fjord"]
    return replace(base, id="classic", name=tp.NAMES["classic"],
                   app_bg=a.afterglow_color_app_background, library_bg=a.afterglow_color_library,
                   card_bg=a.afterglow_color_card_background, accent=a.afterglow_color_accent,
                   tab=a.afterglow_color_turquoise, text=a.card_text_color or "#9bcbff", muted="#7fa6cc",
                   border="", shadow="", radius=12, font_body="Montserrat AG", font_display="Montserrat AG",
                   backdrop="flat", title_style="plain", words=dict(header_title="Library"), decor="")


def preset_for(theme_id: str, dark: bool):
    if theme_id == "classic":
        return _classic_preset()
    return tp.resolve(theme_id, dark)


def paint_theme_preview(g: QPainter, rect: QRectF, p) -> None:
    """A miniature Library in theme `p`: backdrop, sidebar, header, 2 x 2 cards."""
    from . import theme_fx
    g.save()
    g.setRenderHint(QPainter.Antialiasing)
    g.setClipPath(rounded_rect_path(rect, 8))
    side_w = rect.width() * 0.16
    lib = QRectF(rect.left() + side_w, rect.top(), rect.width() - side_w, rect.height())
    if p.id == "classic":
        g.fillRect(lib, QColor(p.library_bg))
    else:
        g.drawPixmap(lib.topLeft(), theme_fx._static_layer(p, QSize(int(lib.width()) + 1, int(lib.height()) + 1)))
    # sidebar: three buttons
    g.fillRect(QRectF(rect.left(), rect.top(), side_w, rect.height()), QColor(p.app_bg))
    for i in range(3):
        b = QRectF(rect.left() + 5, rect.top() + 8 + i * (rect.height() * 0.27), side_w - 10, rect.height() * 0.22)
        g.fillPath(rounded_rect_path(b, min(6, p.radius * 0.3)), QColor(p.tab) if i == 0 else QColor(p.tab).darker(140)
                   if p.tab.lower() not in ("#ffffff", "#c0c0c0") else QColor(p.tab))
    # header title
    words = tp.words_of(p) if p.id != "classic" else p.words
    title = words.get("header_title", "Library").replace("{count}", "8")
    if p.title_style == "masthead" and p.font_masthead:
        f = QFont(p.font_masthead)
    else:
        f = tp.display_font(12, p)
    f.setPixelSize(int(rect.height() * 0.11))
    fm = QFontMetricsF(f)
    while fm.horizontalAdvance(title) > lib.width() - 16 and f.pixelSize() > 6:
        f.setPixelSize(f.pixelSize() - 1)
        fm = QFontMetricsF(f)
    head = QRectF(lib.left() + 8, lib.top() + 4, lib.width() - 16, rect.height() * 0.17)
    if p.title_style == "titlebar":
        lg = QLinearGradient(head.left(), 0, head.right(), 0)
        lg.setColorAt(0, QColor("#000080"))
        lg.setColorAt(1, QColor("#1084d0"))
        g.fillRect(head.adjusted(0, 2, 0, -2), lg)
        g.setPen(QColor("#ffffff"))
    elif p.title_style == "leather":
        g.fillPath(rounded_rect_path(head, 3), QColor("#6a4527"))
        g.setPen(QColor("#f6e7d4"))
    else:
        g.setPen(QColor(p.text) if not tp._dark(p.library_bg) or tp._dark(p.text) is False else QColor(p.text))
    g.setFont(f)
    align = Qt.AlignCenter if p.title_style in ("masthead", "leather") else (Qt.AlignVCenter | Qt.AlignLeft)
    g.drawText(head.adjusted(4, 0, -4, 0), align, title)
    # 2 x 2 cards
    top = head.bottom() + 6
    cw = (lib.width() - 8 * 3) / 2
    ch = (rect.bottom() - top - 8 * 2) / 2
    rad = min(10.0, p.radius * 0.35)
    for i in range(4):
        r, c = divmod(i, 2)
        card = QRectF(lib.left() + 8 + c * (cw + 8), top + r * (ch + 8), cw, ch)
        if p.shadow and p.shadow_offset:
            g.fillPath(rounded_rect_path(card.translated(3, 3), rad), tp._qcolor(p.shadow))
        g.fillPath(rounded_rect_path(card, rad), QColor(p.card_bg))
        if p.border and p.border_width:
            g.setPen(QPen(tp._qcolor(p.border), max(1.0, p.border_width * 0.4)))
            g.setBrush(Qt.NoBrush)
            g.drawPath(rounded_rect_path(card.adjusted(0.5, 0.5, -0.5, -0.5), rad))
        if p.decor == "window":
            g.fillRect(QRectF(card.left() + 2, card.top() + 2, card.width() - 4, 5), QColor("#000080" if i == 0 else "#808080"))
        thumb = QRectF(card.left() + 5, card.top() + 8, card.width() - 10, ch * 0.58)
        a, b, ground = _SCENES[i]
        sky = QLinearGradient(0, thumb.top(), 0, thumb.bottom())
        if p.thumb == "halftone" and not getattr(config_module.load_readonly().appearance, "theme_color_thumbs", False):
            a, b, ground = "#9a9a9a", "#d8d8d8", "#3a3a3a"
        sky.setColorAt(0, QColor(a))
        sky.setColorAt(1, QColor(b))
        g.fillPath(rounded_rect_path(thumb, max(0.0, rad - 3)), sky)
        g.fillRect(QRectF(thumb.left(), thumb.top() + thumb.height() * 0.68, thumb.width(), thumb.height() * 0.32),
                   QColor(ground))
        g.fillRect(QRectF(card.left() + 6, thumb.bottom() + 5, card.width() * 0.6, 3), QColor(p.text))
        g.fillRect(QRectF(card.left() + 6, thumb.bottom() + 11, card.width() * 0.35, 2), QColor(p.muted))
    g.restore()


class ThemeTile(QAbstractButton):
    def __init__(self, theme_id: str, dark: bool, current: bool, parent=None):
        super().__init__(parent)
        self.theme_id = theme_id
        self._p = preset_for(theme_id, dark)
        self._current = current
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(TILE.width(), TILE.height() + 26)
        self.setToolTip(tp.PRESETS[theme_id].blurb if theme_id in tp.PRESETS else
                        "afterglow's own look, with every colour editable in Settings.")
        self.setAccessibleName(tp.NAMES.get(theme_id, theme_id))
        self._hover = False

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, _e):
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        r = QRectF(3, 3, TILE.width() - 6, TILE.height() - 6)
        paint_theme_preview(g, r, self._p)
        ring = QColor("#4aa8ff") if self._current else (QColor("#ffffff") if self._hover else QColor(0, 0, 0, 70))
        g.setPen(QPen(ring, 3 if (self._current or self._hover) else 1))
        g.setBrush(Qt.NoBrush)
        g.drawPath(rounded_rect_path(r, 8))
        f = QFont()
        f.setPixelSize(13)
        f.setBold(self._current)
        g.setFont(f)
        g.setPen(self.palette().windowText().color())
        g.drawText(QRectF(0, TILE.height(), self.width(), 24), Qt.AlignCenter,
                   tp.NAMES.get(self.theme_id, self.theme_id) + ("  ✓" if self._current else ""))
        g.end()


class ThemePickerDialog(QDialog):
    """Every theme as a preview tile; clicking one picks it (`chosen`)."""
    chosen = Signal(str)

    def __init__(self, current: str, dark: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose a Theme")
        self.setModal(True)
        self.selected = current
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        head = QLabel("Choose a theme" + ("  (dark mode previews)" if dark else ""))
        hf = head.font()
        hf.setPixelSize(18)
        hf.setBold(True)
        head.setFont(hf)
        root.addWidget(head)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.tiles: "dict[str, ThemeTile]" = {}
        cols = 4
        for i, tid in enumerate(tp.ORDER):
            p = tp.PRESETS.get(tid)
            tile = ThemeTile(tid, dark and bool(p and p.dark), tid == current)
            tile.clicked.connect(lambda _=False, t=tid: self._pick(t))
            grid.addWidget(tile, i // cols, i % cols)
            self.tiles[tid] = tile
        holder = QWidget()
        holder.setLayout(grid)
        from .smooth_scroll_area import SmoothScrollArea
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(holder)
        scroll.setMinimumSize(cols * (TILE.width() + 14) + 24, min(3, (len(tp.ORDER) + cols - 1) // cols) * (TILE.height() + 36) + 10)
        root.addWidget(scroll, stretch=1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        from .custom_button import CustomButton
        cancel = CustomButton("Cancel")
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        root.addLayout(foot)

    def _pick(self, theme_id: str) -> None:
        self.selected = theme_id
        self.chosen.emit(theme_id)
        self.accept()
