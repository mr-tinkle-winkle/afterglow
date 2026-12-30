"""
The Friends page (sidebar: under Library, shown once a friend's folder is in
the shared Friends folder -- afterglow/friends.py has the folder layout).

  list      every friend: picture (a gif animates), name, description, clip count
  library   one friend's edited clips, read-only: their filters to filter by
            (right-click one: Download Filter), search, and per clip Play
            (with their input overlay), Copy, Open Location, Save to My Library

Also here: FriendsSync, which keeps YOUR folder published (friends.publish on
a worker thread) -- at start, after library changes, after settings changes.
"""
from __future__ import annotations

import shutil
import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QSize, QTimer, QObject, QRectF, QPoint
from PySide6.QtGui import QPainter, QPainterPath, QPixmap, QMovie, QColor, QImage, QFont, QPalette
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QStackedWidget, QScrollArea, QGridLayout,
    QAbstractButton, QMenu, QDialog, QSlider, QSizePolicy, QFrame,
)

from .. import config as config_module, friends as friends_mod, library
from .custom_button import CustomButton
from .custom_line_edit import CustomLineEdit
from .custom_message_dialog import show_message
from .custom_checkbox import CustomCheckBox
from .themed_dialogs import ThemedDialog
from .theme import Theme, contrast_text
from . import theme_presets, thumb_loader

BASE_THUMB = QSize(320, 180)


def _thumb() -> QSize:
    """A friend's card thumbnail: follows the same Ctrl+scroll zoom as the Library."""
    from . import card_zoom
    z = card_zoom.zoom().value
    return QSize(max(80, round(BASE_THUMB.width() * z)), max(45, round(BASE_THUMB.height() * z)))


def _fmt_len(sec) -> str:
    try:
        s = int(round(float(sec)))
    except (TypeError, ValueError):
        return ""
    return f"{s // 60}:{s % 60:02d}"


def _text_color(widget: QWidget, on_card: bool, dim: bool = False) -> None:
    """Readable text: the card text colour on a card, else contrasting the page."""
    a = config_module.load_readonly().appearance
    c = QColor(a.card_text_color) if on_card else contrast_text(Theme(a).app_background())
    if dim:
        c.setAlpha(175)
    pal = widget.palette()
    for g in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
        pal.setColor(g, QPalette.WindowText, c)
    widget.setPalette(pal)


# ---------------------------------------------------------------- avatar

class Avatar(QWidget):
    """A round picture; a gif (or any animated image) plays."""

    def __init__(self, path: "Path | None", size: int, name: str = "", parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._name = name
        self._movie = None
        self._pix = None
        self.set_path(path)

    def set_path(self, path) -> None:
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        self._pix = None
        if path and Path(path).is_file():
            movie = QMovie(str(path))
            if movie.isValid() and movie.frameCount() > 1:
                self._movie = movie
                movie.setCacheMode(QMovie.CacheAll)
                movie.frameChanged.connect(lambda _i: self.update())
                movie.start()
            else:
                img = QImage(str(path))
                if not img.isNull():
                    self._pix = QPixmap.fromImage(img)
        self.update()

    def hideEvent(self, e) -> None:
        if self._movie is not None:
            self._movie.setPaused(True)
        super().hideEvent(e)

    def showEvent(self, e) -> None:
        if self._movie is not None:
            self._movie.setPaused(False)
        super().showEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addEllipse(r)
        p.setClipPath(clip)
        pix = self._movie.currentPixmap() if self._movie is not None else self._pix
        if pix is not None and not pix.isNull():
            scaled = pix.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            p.drawPixmap((self.width() - scaled.width()) // 2, (self.height() - scaled.height()) // 2, scaled)
        else:
            bg = Theme(config_module.load_readonly().appearance).accent()
            p.fillRect(self.rect(), bg)
            p.setPen(contrast_text(bg))
            f = p.font()
            f.setPixelSize(max(8, self.height() // 2))
            f.setBold(True)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, (self._name[:1] or "?").upper())
        p.setClipping(False)
        p.setPen(QColor(0, 0, 0, 90))
        p.drawEllipse(r)


# ---------------------------------------------------------------- the list of friends

class FriendRow(QAbstractButton):
    def __init__(self, friend, parent=None):
        super().__init__(parent)
        self.friend = friend
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(14)
        self.avatar = Avatar(friend.avatar, 72, friend.name)
        lay.addWidget(self.avatar)
        text = QVBoxLayout()
        medal = getattr(friend, "source", "") == "medal"
        self.name_label = QLabel(friend.name + ("  (you)" if friend.is_me else "") + ("   · Medal" if medal else ""))
        f = self.name_label.font()
        f.setPointSizeF(f.pointSizeF() * 1.35)
        f.setBold(True)
        self.name_label.setFont(f)
        self.desc_label = QLabel(friend.description)
        self.desc_label.setWordWrap(True)
        n = len(friend.clips)
        if medal:
            total = max(friend.medal_total, n)
            count = (f"{total} Medal clip{'s' if total != 1 else ''} (public)  ·  {n} loaded"
                     if getattr(config_module.load_readonly().friends, "medal_scroll", True)
                     else f"{n} newest of {total} Medal clip{'s' if total != 1 else ''} (public)")
            if friend.medal_error:
                count += f"  ·  couldn't refresh: {friend.medal_error}"
            self.count_label = QLabel(count)
        else:
            self.count_label = QLabel(f"{n} edited clip{'s' if n != 1 else ''}"
                                      + ("  ·  what your friends see" if friend.is_me else ""))
        for w in (self.name_label, self.desc_label, self.count_label):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            _text_color(w, True, dim=w is not self.name_label)
            text.addWidget(w)
        lay.addLayout(text, stretch=1)

    def paintEvent(self, _e) -> None:
        theme = Theme(config_module.load_readonly().appearance)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = theme.card_background()
        if self.underMouse():
            bg = bg.lighter(115)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        p.fillPath(path, bg)

    def enterEvent(self, e) -> None:
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self.update()
        super().leaveEvent(e)


# ---------------------------------------------------------------- a friend's clip

class FriendClipCard(QWidget):
    play_requested = Signal(object)

    def __init__(self, friend, clip, page: "FriendLibraryView", parent=None):
        super().__init__(parent)
        self.friend, self.clip, self._page = friend, clip, page
        self._size = THUMB = _thumb()
        self.setFixedWidth(THUMB.width() + 16)
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.thumb = QLabel()
        self.thumb.setFixedSize(THUMB)
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setText("…")
        lay.addWidget(self.thumb)
        from . import friend_card_text
        star = "★ " if (clip.favorite and not friend_card_text.simple()) else ""
        self.title = QLabel(star + clip.title)
        self.title.setWordWrap(True)
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        lay.addWidget(self.title)
        # length / size / date, then the filters (Settings > Friends > Simple Friend Cards: one short line)
        self.meta_lines = []
        for text in friend_card_text.lines(clip.duration, clip.size, clip.created_at, clip.tags):
            lab = QLabel(text)
            lab.setWordWrap(True)
            _text_color(lab, True, dim=True)
            lay.addWidget(lab)
            self.meta_lines.append(lab)
        # Settings > Friends > Show Filter Icons: the clip's filters' icons (their icons)
        self.icon_labels = []
        if getattr(config_module.load_readonly().friends, "show_filter_icons", False):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            for t in clip.tags:
                pm = _filter_icon(friend.filters.get(t) or {}, 28)
                if pm is None:
                    continue
                il = QLabel()
                il.setPixmap(pm)
                il.setToolTip(t)
                row.addWidget(il)
                self.icon_labels.append(il)
            if self.icon_labels:
                row.addStretch(1)
                lay.addLayout(row)
        if getattr(clip, "login", False):
            lab = QLabel("Plays on Medal only (sign-in needed)")
            lab.setWordWrap(True)
            _text_color(lab, True, dim=True)
            lay.addWidget(lab)
            self.meta_lines.append(lab)
        self.meta = self.meta_lines[-1] if self.meta_lines else QLabel("")
        _text_color(self.title, True)
        _text_color(self.thumb, True, dim=True)
        if clip.thumb is not None and clip.thumb.exists():
            key = ("friend", str(clip.thumb), clip.thumb.stat().st_mtime_ns)
            thumb_loader.loader().request(key + (THUMB.width(),), None, None, clip.thumb, THUMB, self._on_thumb)
        else:
            self.thumb.setText("No preview")

    def _on_thumb(self, _key, image) -> None:
        try:
            if image is None:
                self.thumb.setText("No preview")
                return
            THUMB = self._size
            pix = QPixmap.fromImage(image)
            out = QPixmap(THUMB)
            out.fill(Qt.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(QRectF(0, 0, THUMB.width(), THUMB.height()), 10, 10)
            p.setClipPath(path)
            p.drawPixmap(0, 0, pix)
            p.end()
            self.thumb.setPixmap(out)
        except RuntimeError:
            pass        # the card was closed meanwhile

    def paintEvent(self, _e) -> None:
        theme = Theme(config_module.load_readonly().appearance)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        p.fillPath(path, theme.card_background())

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.play_requested.emit(self.clip)
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e) -> None:
        if getattr(self.clip, "source", "") == "medal":
            self._medal_menu(e)
            return
        menu = QMenu(self)
        play = menu.addAction("Play")
        copy = menu.addAction("Copy")
        loc = menu.addAction("Open Location")
        save = menu.addAction("Save to My Library") if not self.friend.is_me else None
        yt = menu.addAction("Copy YouTube Link") if self.clip.youtube else None
        chosen = menu.exec(e.globalPos())
        if chosen is None:
            return
        if chosen == play:
            self.play_requested.emit(self.clip)
        elif chosen == copy:
            from .copy_actions import set_clipboard_files
            set_clipboard_files([self.clip.path])
        elif chosen == loc:
            from .open_location import show_in_file_manager
            show_in_file_manager([str(self.clip.path)])
        elif save is not None and chosen == save:
            self._page.save_to_library(self.clip)
        elif yt is not None and chosen == yt:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(self.clip.youtube)


    def _medal_menu(self, e) -> None:
        """A Medal clip: Play (inside afterglow), Open on Medal, Copy Link,
        Save to My Library (downloads it)."""
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        from PySide6.QtWidgets import QApplication
        menu = QMenu(self)
        play = menu.addAction("Play") if not self.clip.login else None
        open_ = menu.addAction("Open on Medal")
        link = menu.addAction("Copy Link")
        save = menu.addAction("Save to My Library") if not self.clip.login else None
        chosen = menu.exec(e.globalPos())
        if chosen is None:
            return
        if chosen == play:
            self.play_requested.emit(self.clip)
        elif chosen == open_:
            QDesktopServices.openUrl(QUrl(self.clip.page))
        elif chosen == link:
            QApplication.clipboard().setText(self.clip.page)
        elif save is not None and chosen == save:
            self._page.save_to_library(self.clip)


# ---------------------------------------------------------------- the filters menu (right-click: Download)

class _FiltersMenu(QMenu):
    download_requested = Signal(str)

    def contextMenuEvent(self, e) -> None:
        action = self.actionAt(e.pos())
        name = action.data() if action is not None else None
        if not name or getattr(self, "_is_me", False):     # your own filters: nothing to download
            return
        sub = QMenu(self)
        dl = sub.addAction("Download Filter")
        have = {n.lower() for n in library.all_known_tags()}
        if name.lower() in have:
            dl.setText("Download Filter (you have one by this name: fills in what yours lacks)")
        if sub.exec(e.globalPos()) == dl:
            self.download_requested.emit(name)


class DownloadFiltersDialog(ThemedDialog):
    """Download Filters: tick several of a friend's filters (Select All ticks
    every one) and download them in one go."""

    def __init__(self, friend, parent=None):
        super().__init__(f"Download Filters from {friend.name or 'Friend'}", parent)
        self.friend = friend
        have = {n.lower() for n in library.all_known_tags()}
        self.checks: dict = {}
        top = QHBoxLayout()
        self.select_all_btn = CustomButton("Select All")
        self.select_all_btn.clicked.connect(self._toggle_all)
        top.addWidget(self.select_all_btn)
        top.addStretch(1)
        self.lay.addLayout(top)
        box = QWidget()
        col = QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        names = sorted(friend.filters, key=lambda n: ((friend.filters[n].get("category") or "~").lower(), n.lower()))
        for name in names:
            info = friend.filters[name]
            r = QHBoxLayout()
            cb = CustomCheckBox()
            cb.toggled.connect(self._update)
            r.addWidget(cb)
            icon = QLabel()
            icon.setFixedSize(24, 24)
            pm = _filter_icon(info)
            if pm is not None:
                icon.setPixmap(pm)
            r.addWidget(icon)
            text = name + (f"   ·  {info['category']}" if info.get("category") else "")
            if name.lower() in have:
                text += "   (you have one by this name: fills in what yours lacks)"
            r.addWidget(self.label(text, dim=name.lower() in have), 1)
            col.addLayout(r)
            self.checks[name] = cb
        col.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(box)
        scroll.setStyleSheet("QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setMinimumHeight(min(420, 34 * max(1, len(names)) + 10))
        self.lay.addWidget(scroll, 1)
        row, self.download_btn = self.button_row("Download")
        self.lay.addLayout(row)
        self.setMinimumWidth(460)
        self._update()

    def selected(self) -> list:
        return [n for n, cb in self.checks.items() if cb.isChecked()]

    def _toggle_all(self) -> None:
        on = not (self.checks and all(cb.isChecked() for cb in self.checks.values()))
        for cb in self.checks.values():
            cb.setChecked(on)

    def _update(self) -> None:
        n = len(self.selected())
        self.download_btn.setText(f"Download {n}" if n else "Download")
        self.download_btn.setEnabled(n > 0)
        every = bool(self.checks) and n == len(self.checks)
        self.select_all_btn.setText("Select None" if every else "Select All")


_icon_cache: dict = {}


def _filter_icon(info: dict, size: int = 24) -> "QPixmap | None":
    p = info.get("icon_path") or ""
    if not p:
        return None
    try:
        key = (p, size, Path(p).stat().st_mtime_ns, info.get("color") or "", str(info.get("glow") or ""))
    except OSError:
        return None
    pm = _icon_cache.get(key)
    if pm is None:
        img = QImage(p)
        if img.isNull():
            return None
        if info.get("color"):
            from .filter_icons import tint_image
            img = tint_image(img, info["color"])
        img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if info.get("glow"):
            from .filter_icons import apply_glow
            img = apply_glow(img, info["glow"])
        pm = QPixmap.fromImage(img)
        if len(_icon_cache) > 400:
            _icon_cache.clear()
        _icon_cache[key] = pm
    return pm


# ---------------------------------------------------------------- one friend's library

class FriendLibraryView(QWidget):
    back_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.friend = None
        self._active: set = set()
        self._cards: list = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        head = QHBoxLayout()
        self.back_btn = CustomButton("◀  Friends")
        self.back_btn.clicked.connect(self.back_requested.emit)
        head.addWidget(self.back_btn)
        head.addSpacing(12)
        self.avatar = Avatar(None, 56)
        head.addWidget(self.avatar)
        names = QVBoxLayout()
        self.name_label = QLabel("")
        f = self.name_label.font()
        f.setPointSizeF(f.pointSizeF() * 1.5)
        f.setBold(True)
        self.name_label.setFont(f)
        self.desc_label = QLabel("")
        self.desc_label.setWordWrap(True)
        names.addWidget(self.name_label)
        names.addWidget(self.desc_label)
        _text_color(self.name_label, False)
        _text_color(self.desc_label, False, dim=True)
        head.addLayout(names, stretch=1)
        self.search_edit = CustomLineEdit()
        self.search_edit.setPlaceholderText(theme_presets.word("search_placeholder", "Search"))
        self.search_edit.setMaximumWidth(260)
        self.search_edit.textChanged.connect(lambda _t: self._apply())
        head.addWidget(self.search_edit)
        self.filters_btn = CustomButton("Filters")
        self.filters_btn.setToolTip("Their filters. Right-click one: Download Filter")
        self.filters_btn.clicked.connect(self._open_filters_menu)
        head.addWidget(self.filters_btn)
        # a Medal profile: its page on medal.tv
        self.medal_btn = CustomButton("Open on Medal")
        self.medal_btn.setToolTip("Their profile on medal.tv (afterglow shows their newest public clips)")
        self.medal_btn.clicked.connect(self._open_medal_profile)
        self.medal_btn.hide()
        head.addWidget(self.medal_btn)
        outer.addLayout(head)
        self.status = QLabel("")
        outer.addWidget(self.status)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setSpacing(14)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.grid_host)
        outer.addWidget(self.scroll, stretch=1)
        # Medal, Load as You Scroll: the next page when the bottom comes into view
        self._loading_more = False
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _v: self._maybe_load_more())
        self.scroll.verticalScrollBar().rangeChanged.connect(lambda *_a: self._maybe_load_more())
        from . import card_zoom
        card_zoom.install(self.scroll)
        card_zoom.zoom().changed.connect(self._on_card_zoom)
        self.empty = QLabel("No edited clips shared yet.")
        self.empty.setAlignment(Qt.AlignCenter)
        _text_color(self.empty, False, dim=True)
        _text_color(self.status, False)
        outer.addWidget(self.empty)
        self._columns = 0

    def show_friend(self, friend) -> None:
        self.friend = friend
        self._active = {t for t in self._active if t in friend.filters}
        medal = getattr(friend, "source", "") == "medal"
        self.name_label.setText(friend.name + ("  (you)" if friend.is_me else "") + ("   · Medal" if medal else ""))
        desc = friend.description
        if medal:
            n, total = len(friend.clips), max(friend.medal_total, len(friend.clips))
            scrolling = getattr(config_module.load_readonly().friends, "medal_scroll", True)
            desc = (desc + "\n" if desc else "") + (
                (f"{total} public Medal clips (more load as you scroll). " if scrolling
                 else f"Newest {n} of {total} public Medal clips. ")
                + "Unofficial: shown through medal.tv's own web API"
                + (f"  ·  couldn't refresh: {friend.medal_error}" if friend.medal_error else ""))
        self.desc_label.setText(desc)
        self.desc_label.setVisible(bool(desc))
        self.medal_btn.setVisible(medal)
        self.filters_btn.setVisible(not medal)
        self.empty.setText("No public Medal clips." if medal else "No edited clips shared yet.")
        self.avatar.set_path(friend.avatar)
        self.avatar._name = friend.name
        for c in self._cards:
            c.deleteLater()
        self._cards = []
        from . import friend_card_text
        self._built_simple = self._card_style()
        order = (friend.clips if getattr(friend, "source", "") == "medal"      # Medal's own order (newest first)
                 else sorted(friend.clips, key=lambda c: c.created_at, reverse=True))
        for clip in order:
            card = FriendClipCard(friend, clip, self)
            card.play_requested.connect(self.play)
            self._cards.append(card)
        self._apply()
        QTimer.singleShot(0, self._maybe_load_more)      # (a short first page may not fill the view)

    @staticmethod
    def _card_style() -> tuple:
        from . import friend_card_text
        return (friend_card_text.simple(),
                bool(getattr(config_module.load_readonly().friends, "show_filter_icons", False)))

    def _on_card_zoom(self, _z: float) -> None:
        if self.friend is not None:
            try:
                self.show_friend(self.friend)        # the cards again, at the new size
            except RuntimeError:
                pass

    def _visible_cards(self) -> list:
        q = self.search_edit.text().strip().lower()
        out = []
        for c in self._cards:
            if self._active and not self._active.issubset(set(c.clip.tags)):
                continue
            if q and q not in c.clip.title.lower() and q not in c.clip.description.lower():
                continue
            out.append(c)
        return out

    def _apply(self) -> None:
        while self.grid.count():
            self.grid.takeAt(0)
        shown = self._visible_cards()
        for c in self._cards:
            c.setVisible(c in shown)
        cols = max(1, (self.scroll.viewport().width() - 10) // (_thumb().width() + 30))
        self._columns = cols
        for i, c in enumerate(shown):
            self.grid.addWidget(c, i // cols, i % cols)
        self.empty.setVisible(not shown)
        self.empty.setText("No edited clips shared yet." if not self._cards else "No clips match.")
        n = len(self._active)
        self.filters_btn.setText(f"Filters ({n})" if n else "Filters")

    def showEvent(self, e) -> None:
        super().showEvent(e)
        from . import friend_card_text
        if self.friend is not None and getattr(self, "_built_simple", None) != self._card_style():
            self.show_friend(self.friend)          # Settings > Friends: Simple Friend Cards / Show Filter Icons changed
        QTimer.singleShot(0, self._apply)          # the grid's real width is known now

    def hideEvent(self, e) -> None:
        # leaving the page (another sidebar page) closes a playing clip too
        player = getattr(self, "_player", None)
        if player is not None:
            try:
                player.close_player()
            except RuntimeError:
                pass
            self._player = None
        super().hideEvent(e)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        cols = max(1, (self.scroll.viewport().width() - 10) // (_thumb().width() + 30))
        if cols != self._columns:
            self._apply()

    def _open_filters_menu(self) -> None:
        if self.friend is None:
            return
        menu = _FiltersMenu(self)
        menu._is_me = bool(self.friend.is_me)
        menu.setToolTipsVisible(True)
        if not self.friend.filters:
            a = menu.addAction("No filters")
            a.setEnabled(False)
        by_cat: dict = {}
        for name, info in sorted(self.friend.filters.items(), key=lambda kv: kv[0].lower()):
            by_cat.setdefault(info.get("category") or "", []).append((name, info))
        for cat in sorted(by_cat, key=lambda c: (c != "", c.lower())):
            if cat:
                menu.addSection(cat)
            for name, info in by_cat[cat]:
                used = sum(1 for c in self.friend.clips if name in c.tags)
                a = menu.addAction(f"{name}  ({used})")
                a.setData(name)
                a.setCheckable(True)
                a.setChecked(name in self._active)
                a.setToolTip("" if self.friend.is_me else "Right-click: Download Filter")
                pm = _filter_icon(info)
                if pm is not None:
                    a.setIcon(pm)
        multi = None
        if self._active or (self.friend.filters and not self.friend.is_me):
            menu.addSeparator()
        if self.friend.filters and not self.friend.is_me:
            multi = menu.addAction("Download Filters…")
            multi.setToolTip("Pick several of their filters (or Select All) and download them at once")
        if self._active:
            clear = menu.addAction("Clear")
            clear.setData("")
        menu.download_requested.connect(self.download_filter)
        chosen = menu.exec(self.filters_btn.mapToGlobal(QPoint(0, self.filters_btn.height())))
        if chosen is None:
            return
        if multi is not None and chosen is multi:
            self.download_many()
            return
        name = chosen.data()
        if name == "":
            self._active.clear()
        elif name:
            self._active.symmetric_difference_update({name})
        self._apply()

    def download_many(self) -> None:
        dlg = DownloadFiltersDialog(self.friend, self)
        if dlg.exec() != QDialog.Accepted:
            return
        names = dlg.selected()
        try:
            done = friends_mod.download_filters(self.friend, names)
        except Exception as e:  # noqa: BLE001
            show_message(self, "Download Filters", str(e))
            return
        self.status.setText(f"Downloaded {len(done)} filter{'s' if len(done) != 1 else ''} into your filters.")
        QTimer.singleShot(4000, lambda: self.status.setText(""))

    def download_filter(self, name: str) -> None:
        try:
            friends_mod.download_filter(self.friend, name)
        except Exception as e:  # noqa: BLE001
            show_message(self, "Download Filter", str(e))
            return
        self.status.setText(f"Downloaded “{name}” into your filters.")
        QTimer.singleShot(4000, lambda: self.status.setText(""))

    def _scroll_loading(self) -> bool:
        return (self.friend is not None and getattr(self.friend, "source", "") == "medal"
                and bool(getattr(config_module.load_readonly().friends, "medal_scroll", True)))

    def _maybe_load_more(self) -> None:
        """Near the bottom of a Medal library (or it doesn't fill the view yet):
        fetch the next page on a worker thread and add its cards."""
        if self._loading_more or not self._scroll_loading() or not self.isVisible():
            return
        if self.search_edit.text().strip():
            return                          # (searching what's loaded)
        from .. import medal
        rec = medal.cached(self.friend.medal_name or self.friend.id.split(":", 1)[-1])
        if rec is None or rec.get("complete"):
            return
        bar = self.scroll.verticalScrollBar()
        if bar.maximum() > 0 and bar.value() < bar.maximum() - self.scroll.viewport().height():
            return
        self._loading_more = True
        self.status.setText("Loading more clips from Medal…")
        friend = self.friend
        relay = _Relay(self)
        name = friend.medal_name or friend.id.split(":", 1)[-1]

        def work():
            try:
                relay.done.emit(str(medal.load_more(name)))
            except Exception as e:  # noqa: BLE001
                relay.done.emit("err:" + str(e))

        def finished(res: str) -> None:
            self._loading_more = False
            try:
                if res.startswith("err:"):
                    self.status.setText("Couldn't load more from Medal: " + res[4:])
                    return
                self.status.setText("")
                if self.friend is not friend:
                    return
                fresh = medal.load_friend(name, is_me=friend.is_me, error=friend.medal_error)
                if fresh is not None and int(res) > 0:
                    self._append_clips(fresh)
            except RuntimeError:
                pass
        relay.done.connect(finished)
        threading.Thread(target=work, daemon=True).start()

    def update_medal(self, fresh) -> None:
        """The open Medal profile refreshed: more clips at the end are just
        added; anything else rebuilds, keeping the scroll position."""
        old_ids = [c.clip.medal_id for c in self._cards]
        new_ids = [c.medal_id for c in fresh.clips]
        if new_ids[:len(old_ids)] == old_ids:
            # same clips (their links may be fresh): swap the clip objects, add the rest
            by_id = {c.medal_id: c for c in fresh.clips}
            for card in self._cards:
                card.clip = by_id.get(card.clip.medal_id, card.clip)
                card.friend = fresh
            self._append_clips(fresh)
            return
        bar = self.scroll.verticalScrollBar()
        pos = bar.value()
        self.show_friend(fresh)
        QTimer.singleShot(0, lambda: bar.setValue(min(pos, bar.maximum())))

    def _append_clips(self, fresh) -> None:
        """Cards for the clips of `fresh` (the same profile, more clips) that
        aren't shown yet, at the end."""
        have = {c.clip.medal_id for c in self._cards}
        self.friend = fresh
        for clip in fresh.clips:
            if clip.medal_id in have:
                continue
            card = FriendClipCard(fresh, clip, self)
            card.play_requested.connect(self.play)
            self._cards.append(card)
        self._apply()

    def _open_medal_profile(self) -> None:
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtCore import QUrl
        if self.friend is not None and getattr(self.friend, "medal_url", ""):
            QDesktopServices.openUrl(QUrl(self.friend.medal_url))

    def _medal_save(self, clip) -> None:
        """Download a Medal clip into your clips folder (worker thread), then
        ingest it with a "Medal" filter (and its game)."""
        from .. import medal
        clips_dir = config_module.load_readonly().clips_path()
        stem = library._sanitize_filename_stem(clip.title)
        dst = library._unique_path(clips_dir, stem, ".mp4")
        self.status.setText(f"Downloading “{clip.title}” from Medal…")
        relay = _Relay(self)

        def work():
            try:
                medal.download_clip(clip, dst)
                relay.done.emit("")
            except Exception as e:  # noqa: BLE001
                relay.done.emit(str(e))

        def finished(err: str) -> None:
            if err:
                self.status.setText("")
                show_message(self, "Save to My Library", err)
                return
            try:
                library.scan_and_ingest_new_videos()
                v = next((x for x in library.list_videos() if Path(x.path) == dst), None)
                if v is not None:
                    for t in ["Medal"] + list(clip.tags[:1]):
                        library.add_tag_to_video(v.id, t)
            except Exception as e:  # noqa: BLE001
                show_message(self, "Save to My Library", str(e))
                return
            self.status.setText(f"Saved “{clip.title}” to your Library.")
            QTimer.singleShot(4000, lambda: self.status.setText(""))
        relay.done.connect(finished)
        threading.Thread(target=work, daemon=True).start()

    def save_to_library(self, clip) -> None:
        """A copy of their clip (and its overlay) in your clips folder, with their
        filters (downloaded) applied."""
        if getattr(clip, "source", "") == "medal":
            self._medal_save(clip)
            return
        from .. import overlay_support
        clips_dir = config_module.load_readonly().clips_path()
        stem = library._sanitize_filename_stem(clip.title)
        dst = library._unique_path(clips_dir, stem, clip.path.suffix)
        try:
            shutil.copy2(clip.path, dst)
            if clip.overlay_dir is not None and clip.overlay_dir.is_dir():
                shutil.copytree(clip.overlay_dir, overlay_support.sidecar_dir(dst), dirs_exist_ok=True)
            library.scan_and_ingest_new_videos()
            v = next((x for x in library.list_videos() if Path(x.path) == dst), None)
            if v is not None:
                for t in clip.tags:
                    if t in self.friend.filters:
                        friends_mod.download_filter(self.friend, t)
                    library.add_tag_to_video(v.id, t)
        except Exception as e:  # noqa: BLE001
            show_message(self, "Save to My Library", str(e))
            return
        self.status.setText(f"Saved “{clip.title}” to your Library.")
        QTimer.singleShot(4000, lambda: self.status.setText(""))

    def play(self, clip) -> None:
        if getattr(clip, "source", "") == "medal":
            self._play_medal(clip)
            return
        self._open_player(clip)

    def _play_medal(self, clip) -> None:
        """A Medal clip plays from its video link -- fetched again first if it
        ran out (worker thread). Sign-in-only clips open on medal.tv."""
        import time
        from .. import medal
        if clip.login:
            from PySide6.QtGui import QDesktopServices
            from PySide6.QtCore import QUrl
            QDesktopServices.openUrl(QUrl(clip.page))
            return
        if clip.url and clip.expires / 1000 - time.time() > 60:
            self._open_player(clip)
            return
        self.status.setText("Refreshing the Medal link…")
        relay = _Relay(self)

        def work():
            try:
                relay.done.emit(medal.fresh_url(clip) or "")
            except Exception:  # noqa: BLE001
                relay.done.emit("")

        def finished(url: str) -> None:
            self.status.setText("")
            if not url:
                show_message(self, "Medal", "Couldn't get this clip from Medal right now.")
                return
            clip.url = url
            self._open_player(clip)
        relay.done.connect(finished)
        threading.Thread(target=work, daemon=True).start()

    def _open_player(self, clip) -> None:
        old = getattr(self, "_player", None)
        if old is not None:
            try:
                old.close_player()
            except RuntimeError:
                pass
        host = self.window().centralWidget() if hasattr(self.window(), "centralWidget") else self.window()
        self._player = FriendClipPlayer(clip, host or self)


# ---------------------------------------------------------------- player

class FriendClipPlayer(QWidget):
    """Plays a friend's clip (with their input overlay, toggleable) in a panel
    over the window, like the Library's previewer: a click outside the panel
    or Escape closes it."""
    closed = Signal()

    def __init__(self, clip, host: QWidget):
        super().__init__(host)
        from .. import overlay_support
        from .mpv_widget import MpvVideoWidget
        from .video_preview_dialog import _video_size_of
        self._host = host
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.StrongFocus)
        self.panel = QWidget(self)
        self.panel.setObjectName("friendPlayerPanel")
        theme = Theme(config_module.load_readonly().appearance)
        self.panel.setStyleSheet(f"#friendPlayerPanel {{ background: {theme.card_background().name()};"
                                 f" border-radius: 12px; }}")
        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(12, 12, 12, 12)
        head = QHBoxLayout()
        title = QLabel(clip.title)
        f = title.font()
        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() * 1.2)
        title.setFont(f)
        _text_color(title, True)
        head.addWidget(title, stretch=1)
        close_btn = CustomButton("✕")
        close_btn.setToolTip("Close (Esc, or click outside)")
        close_btn.clicked.connect(self.close_player)
        head.addWidget(close_btn)
        lay.addLayout(head)
        self.video = MpvVideoWidget()
        lay.addWidget(self.video, stretch=1)
        row = QHBoxLayout()
        self.play_btn = CustomButton("Pause")
        self.play_btn.clicked.connect(self._toggle)
        row.addWidget(self.play_btn)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, max(1, int((clip.duration or 1) * 100)))
        self.slider.sliderMoved.connect(lambda v: self.video.seek(v / 100))
        row.addWidget(self.slider, stretch=1)
        self.video.position_changed.connect(
            lambda t: (not self.slider.isSliderDown()) and self.slider.setValue(int(t * 100)))
        self._sidecar = overlay_support.load_sidecar(clip.path) if clip.overlay_dir is not None else None
        self._overlay_on = bool(config_module.load_readonly().preview_input_overlay)
        self.overlay_btn = None
        if self._sidecar is not None:
            self._size = _video_size_of(clip.path)
            self.overlay_btn = CustomButton("Input Overlay")
            self.overlay_btn.setCheckable(True)
            self.overlay_btn.setChecked(self._overlay_on)
            self.overlay_btn.toggled.connect(self._set_overlay)
            row.addWidget(self.overlay_btn)
        lay.addLayout(row)
        host.installEventFilter(self)
        self._fit()
        self.show()
        self.raise_()
        self.setFocus()
        files, graph = ([], "")
        if self._sidecar is not None:
            files, graph = overlay_support.preview_graph(self._sidecar, *self._size, self._overlay_on)
        source = clip.url if getattr(clip, "source", "") == "medal" else str(clip.path)
        self.video.load(source, files, graph)
        self.video.play()

    def _fit(self) -> None:
        self.setGeometry(self._host.rect())
        r = self.rect()
        w = int(min(r.width() * 0.82, (r.height() * 0.82 - 90) * 16 / 9))
        h = int(w * 9 / 16) + 90
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)

    def eventFilter(self, obj, e) -> bool:
        if obj is self._host and e.type() == e.Type.Resize:
            self._fit()
        return False

    def paintEvent(self, _e) -> None:
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 150))

    def mousePressEvent(self, e) -> None:
        # a click on the dimmed backdrop (anywhere outside the panel) closes
        if not self.panel.geometry().contains(e.position().toPoint()):
            self.close_player()
            return
        super().mousePressEvent(e)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.close_player()
            return
        if e.key() == Qt.Key_Space:
            self._toggle()
            return
        super().keyPressEvent(e)

    def _toggle(self) -> None:
        if self.video.is_paused:
            self.video.play()
            self.play_btn.setText("Pause")
        else:
            self.video.pause()
            self.play_btn.setText("Play")

    def _set_overlay(self, on: bool) -> None:
        from .. import overlay_support
        self._overlay_on = on
        self.video.set_overlay_graph(overlay_support.preview_graph(self._sidecar, *self._size, on)[1])

    def close_player(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._closing = True
        try:
            self._host.removeEventFilter(self)
        except RuntimeError:
            pass
        try:
            self.video.shutdown()
        except Exception:  # noqa: BLE001
            pass
        self.closed.emit()
        self.close()


# ---------------------------------------------------------------- the page

class FriendsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.stack = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.stack)

        self.list_page = QWidget()
        lp = QVBoxLayout(self.list_page)
        lp.setContentsMargins(16, 16, 16, 16)
        title = QLabel(theme_presets.word("nav_friends", "Friends"))
        f = title.font()
        f.setPointSizeF(f.pointSizeF() * 1.8)
        f.setBold(True)
        title.setFont(f)
        _text_color(title, False)
        lp.addWidget(title)
        self.list_scroll = QScrollArea()
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setFrameShape(QScrollArea.NoFrame)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setSpacing(10)
        self.list_layout.addStretch(1)
        self.list_scroll.setWidget(self.list_host)
        lp.addWidget(self.list_scroll, stretch=1)
        self.stack.addWidget(self.list_page)

        self.library_view = FriendLibraryView()
        self.library_view.back_requested.connect(lambda: self.stack.setCurrentWidget(self.list_page))
        self.stack.addWidget(self.library_view)
        self.rows: list = []
        self.friends: list = []
        self._signature = None

    def refresh(self) -> None:
        # you first (your own profile, as friends see it), then your friends
        mine = friends_mod.me()
        medal_me, medal_friends = medal_profiles()
        friends = (([mine] if mine is not None else []) + medal_me + friends_mod.list_friends() + medal_friends)
        sig = tuple((f.id, f.updated, f.name, f.description, str(f.avatar), len(f.clips), f.is_me,
                     getattr(f, "medal_error", "")) for f in friends)
        if sig == self._signature:
            return
        self._signature = sig
        self.friends = friends
        try:
            friends_mod.sync_downloaded_filters(friends)   # Sync Downloaded Filters (no-op if they match)
        except Exception:  # noqa: BLE001
            pass
        for r in self.rows:
            r.deleteLater()
        self.rows = []
        for f in friends:
            row = FriendRow(f)
            row.clicked.connect(lambda _c=False, fr=f: self.open_friend(fr))
            self.list_layout.insertWidget(self.list_layout.count() - 1, row)
            self.rows.append(row)
        # the open friend's library follows their latest
        cur = self.library_view.friend
        if cur is not None:
            again = next((f for f in friends if f.id == cur.id), None)
            if again is None:
                self.stack.setCurrentWidget(self.list_page)
                self.library_view.friend = None
            elif getattr(again, "source", "") == "medal":
                self.library_view.update_medal(again)
            else:
                self.library_view.show_friend(again)

    def open_friend(self, friend) -> None:
        self.library_view.show_friend(friend)
        self.stack.setCurrentWidget(self.library_view)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()
        medal_sync().refreshed.connect(self.refresh, Qt.UniqueConnection)
        medal_sync().refresh_stale()


class _Relay(QObject):
    """Carries a worker thread's result back to the GUI thread."""
    done = Signal(str)


# ---------------------------------------------------------------- Medal profiles

def medal_profiles() -> "tuple[list, list]":
    """(your Medal profile, your Medal friends) from the cache (afterglow/medal.py)."""
    from .. import medal
    me, others = [], []
    errors = medal_sync().errors
    for name, is_me in medal.profiles():
        key = medal.username_from(name).lower()
        f = medal.load_friend(name, is_me=is_me, error=errors.get(key, ""))
        if f is None:
            continue
        (me if is_me else others).append(f)
    others.sort(key=lambda f: f.name.lower())
    return me, others


class MedalSync(QObject):
    """Keeps the Medal profiles' caches fresh on a worker thread: at start, when
    the Friends page shows, every 30 minutes, and right after Settings changes."""
    refreshed = Signal()
    status = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.errors: dict = {}           # profile name (lowercase) -> last error
        self._busy = False
        self._again = False
        self._timer = QTimer(self)
        self._timer.setInterval(30 * 60 * 1000)
        self._timer.timeout.connect(self.refresh_stale)
        self._timer.start()
        self._relay = _Relay(self)
        self._relay.done.connect(self._finished)

    def refresh_stale(self, force: bool = False) -> None:
        from .. import medal
        todo = [(n, me) for n, me in medal.profiles()
                if force or medal.is_stale(medal.cached(n))]
        if not todo:
            return
        if self._busy:
            self._again = True
            return
        self._busy = True
        self.status.emit("Refreshing Medal profiles…")
        fs = config_module.load_readonly().friends
        scroll = bool(getattr(fs, "medal_scroll", True))
        # Load as You Scroll: refresh only the newest page (merged with what was scrolled in)
        limit = medal.PAGE if scroll else max(1, int(fs.medal_max_clips or 100))

        def run():
            ok = 0
            for name, _me in todo:
                key = medal.username_from(name).lower()
                try:
                    medal.sync_profile(name, limit, merge=scroll)
                    self.errors.pop(key, None)
                    ok += 1
                except Exception as e:  # noqa: BLE001
                    self.errors[key] = str(e)
            bad = len(todo) - ok
            self._relay.done.emit(f"Medal: {ok} profile{'s' if ok != 1 else ''} refreshed"
                                  + (f", {bad} failed" if bad else ""))
        threading.Thread(target=run, daemon=True).start()

    def _finished(self, msg: str) -> None:
        self._busy = False
        self.status.emit(msg)
        self.refreshed.emit()
        if self._again:
            self._again = False
            self.refresh_stale()


_medal_sync = None


def medal_sync() -> MedalSync:
    global _medal_sync
    if _medal_sync is None:
        _medal_sync = MedalSync()
    return _medal_sync


# ---------------------------------------------------------------- publishing your folder

class FriendsSync(QObject):
    """Keeps your folder in the shared Friends folder current: friends.publish()
    on a worker thread, at most one at a time (a request during a run runs
    once more after it), debounced. `status` reports results for Settings."""
    status = Signal(str)
    _done = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(8000)
        self._timer.timeout.connect(self.publish_now)
        self._running = False
        self._again = False
        self.last_status = ""
        self._done.connect(self._finished)

    def schedule(self, delay_ms: "int | None" = None) -> None:
        if not config_module.load_readonly().friends.folder:
            return
        if delay_ms is not None:
            self._timer.setInterval(delay_ms)
        self._timer.start()

    MIN_GAP = 60.0          # seconds between publishes (each one may hand Syncthing new files)

    def publish_now(self, force: bool = False) -> None:
        if self._running:
            self._again = True
            return
        import time
        wait = self.MIN_GAP - (time.monotonic() - getattr(self, "_last_run", -1e9))
        if not force and wait > 0:
            self._timer.setInterval(int(wait * 1000) + 50)
            self._timer.start()
            return
        self._last_run = time.monotonic()
        s = config_module.load()
        if not s.friends.folder:
            return
        if friends_mod.ensure_identity(s):
            config_module.save(s)
        self._running = True

        def run():
            try:
                r = friends_mod.publish(s)
                msg = (f"Shared {r['clips']} edited clip{'s' if r['clips'] != 1 else ''} and "
                       f"{r['filters']} filters.") if r else ""
            except Exception as e:  # noqa: BLE001
                msg = f"Couldn't update your Friends folder: {e}"
            self._done.emit(msg)
        threading.Thread(target=run, name="afterglow-friends", daemon=True).start()

    def _finished(self, msg: str) -> None:
        self._running = False
        self.last_status = msg
        self.status.emit(msg)
        if self._again:
            self._again = False
            self.publish_now()

    def wait_idle(self, timeout: float = 30.0) -> bool:
        import time
        from PySide6.QtWidgets import QApplication
        end = time.time() + timeout
        while (self._running or self._timer.isActive()) and time.time() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        return not self._running


_sync: "FriendsSync | None" = None


def sync() -> FriendsSync:
    global _sync
    if _sync is None:
        _sync = FriendsSync()
    return _sync
