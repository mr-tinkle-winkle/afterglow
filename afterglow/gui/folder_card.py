"""
A Clip Folder in the Library grid (library.folder_names): one card standing
for every clip in the folder -- up to four of their thumbnails in a 2x2
mosaic, the folder's name and how many clips it holds. Click: open it (the
grid shows just its clips, with a back bar). Right-click: Open, Rename,
Turn Back into a Filter, Remove Folder (the clips stay, loose).

Same size as a clip card (the grid is made of one cell size).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, QRectF, QSize, QPointF
from PySide6.QtGui import QPainter, QPainterPath, QPixmap, QColor, QFont, QFontMetricsF, QPen
from PySide6.QtWidgets import QWidget, QMenu

from .. import config as config_module, library, thumbnails
from . import thumb_loader, video_card as _vc
from .theme import Theme, contrast_text


class FolderCard(QWidget):
    open_requested = Signal(str)
    changed = Signal()

    def __init__(self, name: str, videos: list, size: QSize, parent=None):
        super().__init__(parent)
        self.name = name
        self.videos = list(videos)
        self.video_id = None            # (not a clip: selection / neighbours skip it)
        self.setFixedSize(size)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self._thumbs: dict = {}
        thumb = _vc.THUMB_SIZE
        self._tile = QSize(max(40, thumb.width() // 2 - 2), max(24, thumb.height() // 2 - 2))
        for v in self.videos[:4]:
            explicit = thumbnails.custom_thumbnail(v)
            key = ("folder", v.id, v.path, str(explicit), self._tile.width())
            thumb_loader.loader().request(key, v.id, v.path, explicit, self._tile,
                                          lambda _k, img, vid=v.id: self._on_thumb(vid, img))

    def _on_thumb(self, vid, image) -> None:
        try:
            if image is not None:
                self._thumbs[vid] = QPixmap.fromImage(image)
                self.update()
        except RuntimeError:
            pass

    # ---- painting
    def paintEvent(self, _e) -> None:
        a = config_module.load_readonly().appearance
        theme = Theme(a)
        from . import theme_presets
        p = theme_presets.active()
        radius = float(p.radius if p is not None else (a.rounded_corner_radius if a.rounded_corners_enabled else 0))
        pad = float(a.ui_padding)
        g = QPainter(self)
        g.setRenderHint(QPainter.Antialiasing)
        g.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = theme.card_background()
        if self.underMouse():
            bg = bg.lighter(112) if bg.lightness() < 128 else bg.darker(104)
        tab_h = 18.0
        # the folder shape: a tab at the top left, the body under it
        body = QRectF(r.left(), r.top() + tab_h * 0.6, r.width(), r.height() - tab_h * 0.6)
        path = QPainterPath()
        rr = min(radius, 18.0)
        path.addRoundedRect(body, rr, rr)
        tab = QPainterPath()
        tw = min(r.width() * 0.38, 160.0)
        tab.addRoundedRect(QRectF(r.left(), r.top(), tw, tab_h + rr), min(rr, 8), min(rr, 8))
        shape = path.united(tab)
        accent = theme.accent()
        from . import theme_fx
        if theme_fx.sketch_cards():
            # Newspaper: the folder sketched in ink like the clip cards
            import zlib
            theme_fx.paint_sketch_card(g, self.rect(), None, self.underMouse(), False, False,
                                       zlib.crc32(self.name.encode()))
            bg = QColor(bg)
            bg.setAlpha(0)
        else:
            g.fillPath(shape, bg)
            g.setPen(QPen(accent.lighter(130) if accent.lightness() < 128 else accent.darker(115), 2))
            g.drawPath(shape)
        # the mosaic, where a clip card has its thumbnail
        full = _vc.THUMB_SIZE
        # mosaic + name + count, centred in the body; the mosaic shrinks to fit a short card
        _np = max(13, int(full.height() * 0.085))
        text_h = pad + _np * 1.6 + max(11, int(_np * 0.75)) * 1.8
        scale = min(1.0, (body.height() - 2 * pad - text_h) / max(1, full.height()),
                    (r.width() - 2 * pad) / max(1, full.width()))
        scale = max(0.3, scale)
        thumb = QSize(int(full.width() * scale), int(full.height() * scale))
        mx = r.left() + (r.width() - thumb.width()) / 2
        block = thumb.height() + text_h
        my = max(body.top() + pad * 0.5, body.top() + (body.height() - block) / 2)
        area = QRectF(mx, my, thumb.width(), thumb.height())
        clip = QPainterPath()
        clip.addRoundedRect(area, min(rr, 12), min(rr, 12))
        g.save()
        g.setClipPath(clip)
        g.fillRect(area, theme.library_background())
        cw, ch = (area.width() - 3) / 2, (area.height() - 3) / 2
        for i, v in enumerate(self.videos[:4]):
            cell = QRectF(area.left() + (i % 2) * (cw + 3), area.top() + (i // 2) * (ch + 3), cw, ch)
            pm = self._thumbs.get(v.id)
            if pm is not None and not pm.isNull():
                src = pm.scaled(int(cell.width()), int(cell.height()), Qt.KeepAspectRatioByExpanding,
                                Qt.SmoothTransformation)
                g.drawPixmap(cell.topLeft(), src, QRectF((src.width() - cell.width()) / 2,
                                                         (src.height() - cell.height()) / 2, cell.width(), cell.height()))
            else:
                g.fillRect(cell, bg.darker(115))
        g.restore()
        # the name and the count
        fg = QColor(a.card_text_color) if p is None else theme_presets._qcolor(p.text)
        f = QFont(self.font())
        f.setBold(True)
        f.setPixelSize(_np)
        g.setFont(f)
        g.setPen(fg)
        ty = area.bottom() + pad
        name = QFontMetricsF(f).elidedText("▸ " + self.name, Qt.ElideRight, r.width() - 2 * pad)
        g.drawText(QRectF(r.left() + pad, ty, r.width() - 2 * pad, f.pixelSize() * 1.6), Qt.AlignCenter, name)
        f2 = QFont(self.font())
        f2.setPixelSize(max(11, int(f.pixelSize() * 0.75)))
        g.setFont(f2)
        muted = QColor(fg)
        muted.setAlpha(170)
        g.setPen(muted)
        n = len(self.videos)
        g.drawText(QRectF(r.left() + pad, ty + f.pixelSize() * 1.6, r.width() - 2 * pad, f2.pixelSize() * 1.8),
                   Qt.AlignCenter, f"Clip Folder · {n} clip{'s' if n != 1 else ''}")
        g.end()

    def enterEvent(self, e) -> None:
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self.update()
        super().leaveEvent(e)

    # ---- input
    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.open_requested.emit(self.name)
            return
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e) -> None:
        menu = QMenu(self)
        open_a = menu.addAction("Open")
        rename_a = menu.addAction("Rename Folder…")
        unfold_a = menu.addAction("Turn Back into a Filter")
        menu.addSeparator()
        remove_a = menu.addAction("Remove Folder (keep the clips)")
        chosen = menu.exec(e.globalPos())
        if chosen is None:
            return
        if chosen == open_a:
            self.open_requested.emit(self.name)
        elif chosen == rename_a:
            from .themed_dialogs import get_text
            text, ok = get_text(self, "Rename Folder", "Folder name:", self.name)
            if ok and text.strip() and text.strip() != self.name:
                try:
                    library.rename_folder(self.name, text.strip())
                except Exception as ex:  # noqa: BLE001
                    from .custom_message_dialog import show_message
                    show_message(self, "Rename Folder", str(ex))
                    return
                self.changed.emit()
        elif chosen == unfold_a:
            tid = next((i for i, n in library.all_tags_with_ids() if n == self.name), None)
            if tid is not None:
                library.set_tag_folder(tid, False)
                self.changed.emit()
        elif chosen == remove_a:
            library.remove_folder(self.name)
            self.changed.emit()
