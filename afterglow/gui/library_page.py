"""
The Library page: two sub-tabs (Local / Uploaded), each with a search bar,
a Filters dropdown (multi-select over all known tags, ANDed), and a
thumbnail grid of matching videos.

Local and Uploaded share almost all of their behavior (same search/filter/
grid mechanics), differing only in which videos they show (local_only vs
uploaded_only; Uploaded cards act on the YouTube copy -- see
uploaded_actions.py) -- so both are built from one reusable
_VideoGridTab, parameterized by that filter, rather than duplicating the
grid/search/filter wiring twice.
"""
from __future__ import annotations

import os
import time
import traceback

from pathlib import Path
from .filter_icons import IconStyles, filter_icon
from PySide6.QtCore import Qt, Signal, QSize, QFileSystemWatcher, QTimer, QRectF, QRect
from PySide6.QtGui import QPainter, QPixmap, QColor, QPen, QPalette
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLineEdit, QLayout, QWidgetItem,
    QScrollArea, QLabel, QStackedWidget,
    QStyle, QDialog,
    QButtonGroup, QAbstractButton, QApplication,
)

from .press_pulse import PressPulse, scaled_cached
from .. import library
from .. import config as config_module
from .. import db as db_module
from .video_card import VideoCard, FAVORITE_STAR
from . import video_card as _video_card_mod
from .resources import resource_qpixmap
from . import theme_fx, theme_presets
from .theme import Theme, contrast_text
from .rounded_rect import rounded_rect_path
from .custom_button import CustomButton
from .custom_message_dialog import show_message
from .smooth_scroll_area import SmoothScrollArea
from .sort_popover import SortPopover
from .search_bubble import SearchBubble
from .pixmap_effects import tint_pixmap_cached
from .custom_group_box import CustomGroupBox
from .custom_radio_button import CustomRadioButton
from .scale_reveal import crossfade_to_index
from .page_outline import paint_page_outline, BORDER_WIDTH
from .custom_checkbox import CustomCheckBox

# Approximate on-screen width of one card (thumbnail + its own internal
# margins + the grid's inter-column spacing) -- used only to decide how
# many columns currently fit, not as an exact pixel layout.
def _approx_card_width() -> int:
    return _video_card_mod.THUMB_SIZE.width() + 24     # follows the card zoom (Ctrl+scroll)

FILTER_STATE_NONE = "none"
FILTER_STATE_INCLUDE = "include"
FILTER_STATE_EXCLUDE = "exclude"


class LibraryTabButton(QAbstractButton):
    """Local/Uploaded's own custom page-switch button -- replaces
    QTabWidget's default page-header behavior (asked to be replaced
    several times; see HANDOFF.md). Two independent icon sizes are now
    trivial (each button just gets its own set_icon_target_size() call)
    since there's no more QTabBar single-shared-iconSize limitation to
    work around via the old canvas-compositing trick.

    Also reused (unchanged) for the main sidebar's Library/Editor/
    Settings buttons -- see main_window.py -- per the direct request
    to replace those with "the same custom button type" as this one,
    dropping the old border-gradient/hue-shift/icon-darkening system
    entirely in favor of this simpler turquoise fill.

    Rounding matches the same "don't round a corner that's touching
    another element" rule used everywhere else: position='left' rounds
    only the left corners, 'right' only the right corners (for a pair
    that touch, like Local/Uploaded), and 'full' rounds all four (for
    a button that doesn't touch its neighbors, like the sidebar's three
    now that real padding sits between them)."""

    def __init__(self, icon_pixmap: QPixmap, position: str = "full", parent=None):
        super().__init__(parent)
        self._pulse = PressPulse(self)  # shared hover/press pulse, see press_pulse.py
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self._icon_pixmap = icon_pixmap
        self._position = position  # 'left' | 'right' | 'full'
        self._icon_target_size = 32
        self._loading = False
        self._theme_word = ""
        appearance = config_module.load_readonly().appearance
        self._appearance = appearance
        self._theme = Theme(appearance)

    def set_loading(self, loading: bool) -> None:
        """Darken the button while a load it represents is in progress
        (currently only used for the sidebar's Library button, while
        LibraryPage.refresh() is actually running -- see its own
        comment for why this replaced a fixed-time debounce)."""
        if self._loading == loading:
            return
        self._loading = loading
        self.update()

    def set_icon_target_size(self, size: int) -> None:
        self._icon_target_size = max(1, size)
        self.updateGeometry()
        self.update()

    def set_theme_word(self, word: str) -> None:
        """The theme's word for this button (gui/theme_presets.py), drawn
        beside / below its glyph. Empty (classic theme) = icon only."""
        self._theme_word = word or ""
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        pad = 16
        side = self._icon_target_size + pad
        if self._theme_word and self._position != "full":
            from .theme_fx import nav_word_width
            return QSize(side + nav_word_width(self._theme_word, side), side)
        return QSize(side, side)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        self._pulse.apply(painter)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        rect = QRectF(self.rect())
        radius = self._appearance.rounded_corner_radius if self._appearance.rounded_corners_enabled else 0
        is_left = self._position == "left"
        is_right = self._position == "right"
        round_left = is_left or self._position == "full"
        round_right = is_right or self._position == "full"
        # Keep a TOUCHING (square) side flush with the widget edge at
        # rest despite the pulse headroom -- see PressPulse.apply /
        # touching_extension. Local sits flush against Uploaded.
        ext_x, _ = self._pulse.touching_extension(rect)
        rect = rect.adjusted(0 if round_left else -ext_x, 0, 0 if round_right else ext_x, 0)

        from . import theme_presets
        p = theme_presets.active()
        if p is not None and p.tab_style == "ink":
            # Newspaper: a hollow inked box on the paper instead of a filled one
            from .theme_fx import paint_ink_box
            ink = theme_presets._qcolor(p.tab_fg or p.icon)
            paint_ink_box(painter, QRectF(self.rect()), ink, self.isChecked(), self.underMouse() or self.isDown(),
                          seed=__import__("zlib").crc32((self._theme_word or self._position or "").encode()), dim=self._loading)
            self._paint_icon_or_word(painter, p)
            painter.end()
            return
        bg = self._theme.turquoise()
        if not self.isChecked():
            bg = bg.darker(140)
        if self.isDown():
            bg = bg.darker(125)
        elif self.underMouse():
            bg = bg.lighter(112)
        if self._loading:
            bg = bg.darker(150)

        if radius:
            path = rounded_rect_path(
                rect, radius,
                top_left=round_left, bottom_left=round_left,
                top_right=round_right, bottom_right=round_right,
            )
            painter.fillPath(path, bg)
        else:
            painter.fillRect(rect, bg)

        if p is not None and p.btn_line and p.btn_line_w > 0:
            w2 = p.btn_line_w / 2
            inner = rect.adjusted(w2, w2, -w2, -w2)
            painter.setPen(QPen(theme_presets._qcolor(p.btn_line), p.btn_line_w))
            painter.setBrush(Qt.NoBrush)
            if radius:
                painter.drawPath(rounded_rect_path(inner, max(0.0, radius - w2), top_left=round_left,
                                                   bottom_left=round_left, top_right=round_right,
                                                   bottom_right=round_right))
            else:
                painter.drawRect(inner)
        self._paint_icon_or_word(painter, p)
        painter.end()

    def _paint_icon_or_word(self, painter, p) -> None:
        from . import theme_presets
        if self._theme_word and p is not None and (self._position != "full" or self.height() > self.width() * 1.8):
            from .theme_fx import paint_nav_label
            paint_nav_label(painter, QRectF(self.rect()), self._icon_pixmap, self._theme_word,
                            theme_presets._qcolor(p.tab_fg or p.icon), self._icon_target_size)
            return
        scaled = scaled_cached(self._icon_pixmap, self._icon_target_size, self._icon_target_size)
        x = (self.width() - scaled.width()) // 2
        y = (self.height() - scaled.height()) // 2
        painter.drawPixmap(x, y, scaled)

    def enterEvent(self, event) -> None:
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.update()
        super().leaveEvent(event)


class FilterCheckBox(CustomCheckBox):
    """A checkbox for one tag in the Filters page that also supports a
    third "block" state: right-clicking it (instead of left-clicking to
    include) excludes any clip carrying that tag. Custom-painted (see
    CustomCheckBox) rather than a native QCheckBox -- checkmark icon for
    "include", the x icon (Max: "for blocked in library filters and not
    anywhere else") for "block", empty box for neither. This is the ONE
    place the x icon is used; every other CustomCheckBox in the app only
    ever shows the checkmark or nothing."""

    state_changed = Signal(str, str)  # tag_name, new state

    def __init__(self, tag_name: str, parent=None, leading_icon=None):
        super().__init__(tag_name, parent, leading_icon=leading_icon)
        self._tag_name = tag_name
        self._state = FILTER_STATE_NONE
        self._x_icon = resource_qpixmap("x_icon.png")
        self.toggled.connect(self._on_toggled)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_right_click)

    def _icon_for_state(self):
        if self._state == FILTER_STATE_EXCLUDE:
            return self._x_icon
        if self._state == FILTER_STATE_INCLUDE:
            return self._checkmark
        return None

    def set_state(self, state: str) -> None:
        self._state = state
        self.blockSignals(True)
        self.setChecked(state == FILTER_STATE_INCLUDE)
        self.blockSignals(False)
        self._refresh_label()

    def _refresh_label(self) -> None:
        if self._state == FILTER_STATE_EXCLUDE:
            self.setText(f"{self._tag_name} (blocked)")
        else:
            self.setText(self._tag_name)
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        self._state = FILTER_STATE_INCLUDE if checked else FILTER_STATE_NONE
        self._refresh_label()
        self.state_changed.emit(self._tag_name, self._state)

    def _on_right_click(self, _pos) -> None:
        self._state = (
            FILTER_STATE_NONE if self._state == FILTER_STATE_EXCLUDE else FILTER_STATE_EXCLUDE
        )
        self.blockSignals(True)
        self.setChecked(False)
        self.blockSignals(False)
        self._refresh_label()
        self.state_changed.emit(self._tag_name, self._state)


class _SelectionClearingContainer(QWidget):
    """The grid's own container widget (holding the QGridLayout of
    cards) -- a left-click that lands on it directly, rather than on a
    card, means empty space was clicked (gaps between rows/columns,
    or below the last row), which conventionally clears the current
    multi-selection."""

    background_clicked = Signal()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.background_clicked.emit()
        super().mousePressEvent(event)


class _CardGrid(QLayout):
    """The Library grid: cards at (row, column) cells of one size. A drop-in for
    the QGridLayout it replaces (addWidget(w, row, col, align), removeWidget,
    takeAt, indexOf, getItemPosition, spacing / margins; setRowStretch is
    accepted and unneeded). QGridLayout re-measured every card and ran its
    row/column distribution for every change: adding cards to a 300-card grid
    cost more each time (60 -> 360 ms per batch), and showing them all at once
    froze the window for ~2 s. Here a cell is one card's size hint and every
    card is simply placed at its cell -- O(cards), no per-card measuring."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list = []          # [QLayoutItem]
        self._pos: list = []            # [(row, col)] alongside
        self._hs = 0
        self._vs = 0
        self._cell = None

    # -- QGridLayout's API, as used
    def setHorizontalSpacing(self, v: int) -> None:
        self._hs = int(v)
        self.invalidate()

    def setVerticalSpacing(self, v: int) -> None:
        self._vs = int(v)
        self.invalidate()

    def setRowStretch(self, _row: int, _stretch: int) -> None:
        pass

    def addWidget(self, w, row: int = 0, col: int = 0, *_align) -> None:
        self.addChildWidget(w)
        self._items.append(QWidgetItem(w))
        self._pos.append((int(row), int(col)))
        self.invalidate()

    def getItemPosition(self, index: int):
        r, c = self._pos[index]
        return r, c, 1, 1

    # -- QLayout
    def addItem(self, item) -> None:
        self._items.append(item)
        self._pos.append((len(self._items) - 1, 0))

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):
        if 0 <= i < len(self._items):
            self._pos.pop(i)
            item = self._items.pop(i)
            self.invalidate()
            return item
        return None

    def invalidate(self) -> None:
        self._cell = None
        super().invalidate()

    def _cell_size(self) -> QSize:
        if self._cell is None:
            cell = QSize(0, 0)
            for item in self._items[:4]:        # cards are made one size; a few is plenty
                cell = cell.expandedTo(item.sizeHint())
            self._cell = cell
        return self._cell

    def _extent(self) -> QSize:
        cell = self._cell_size()
        m = self.contentsMargins()
        if not self._items:
            return QSize(m.left() + m.right(), m.top() + m.bottom())
        rows = max(r for r, _c in self._pos) + 1
        cols = max(c for _r, c in self._pos) + 1
        return QSize(m.left() + m.right() + cols * cell.width() + (cols - 1) * self._hs,
                     m.top() + m.bottom() + rows * cell.height() + (rows - 1) * self._vs)

    def sizeHint(self) -> QSize:
        return self._extent()

    def minimumSize(self) -> QSize:
        e = self._extent()
        m = self.contentsMargins()
        return QSize(m.left() + m.right() + self._cell_size().width(), e.height())

    def expandingDirections(self):
        return Qt.Orientations(0)

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        cell = self._cell_size()
        m = self.contentsMargins()
        x0, y0 = rect.x() + m.left(), rect.y() + m.top()
        # like QGridLayout did: spare width is shared out between the columns
        # (each card sits at the left of its column's share)
        cols = (max(c for _r, c in self._pos) + 1) if self._pos else 1
        avail = rect.width() - m.left() - m.right() - (cols - 1) * self._hs
        col_w = max(cell.width(), avail // max(1, cols))
        for item, (r, c) in zip(self._items, self._pos):
            hint = item.sizeHint()
            item.setGeometry(QRect(x0 + c * (col_w + self._hs), y0 + r * (cell.height() + self._vs),
                                   hint.width(), hint.height()))


class _VideoGridTab(QWidget):
    edit_requested = Signal(int)
    preview_requested = Signal(object, object)  # video, neighbor_provider
    loading_changed = Signal(bool)  # True while refresh() is actually rebuilding this tab's grid
    count_changed = Signal(int)     # how many cards the grid shows (the theme header's count)

    def __init__(self, uploaded_only: bool, local_only: bool, parent=None):
        super().__init__(parent)
        self._uploaded_only = uploaded_only
        self._local_only = local_only
        self._active_tags: set[str] = set()
        self._excluded_tags: set[str] = set()
        self._favorite_only: bool = False
        self._only_ids: "frozenset[int] | None" = None    # a clicked stat's clips (LibraryPage.show_filtered)
        self._sort_by: str = library.DEFAULT_SORT
        self._highlight_unedited: bool = True
        self._font_scale: float = 1.0
        # Persisted across resizes so a window resize can just re-flow
        # the existing cards into a new column count instead of
        # re-querying the DB and rebuilding every VideoCard from scratch
        # (which refresh() -- called on actual data changes -- still
        # does).
        self._cards: list[VideoCard] = []
        self._current_columns = 1
        # Multi-select state: which video ids are selected, and the
        # "anchor" index (position in self._cards) that shift-click
        # range-selects from -- standard file-manager convention: plain
        # click replaces the selection and moves the anchor here;
        # ctrl-click toggles just this one and also moves the anchor;
        # shift-click selects the contiguous range from the anchor to
        # here, replacing the selection, without moving the anchor
        # (so repeated shift-clicks keep extending/shrinking from the
        # same starting point).
        self._selected_ids: set[int] = set()
        self._selection_order: list = []    # the order clips were selected in (Combine Videos)
        self._selection_anchor_index: int | None = None

        # Leading-edge guard for refresh() -- see refresh()'s own comment
        # for why this is a plain "is one actually running right now"
        # flag rather than the fixed 750ms cooldown timer it used to be.
        # _refresh_pending records that a further refresh was asked for
        # while one was already in flight, so it can run exactly once
        # more the moment the current one finishes (or raises) instead
        # of being silently dropped.
        self._refresh_in_progress = False
        self._refresh_pending = False
        # Signature of what the grid currently shows -- see refresh().
        self._last_signature = None
        self._card_rows: dict = {}          # video id -> the signature row its current card was built from
        self._refresh_held = False          # a refresh asked for while a card was being renamed
        self._pool: dict = {}               # video id -> (hidden card, its row): see _plan_cards
        self._pending_signature = None
        # Clip Folders (gui/folder_card.py): the folder open in this tab (None =
        # the top level, where each folder is one card), and those cards
        self._folder: "str | None" = None
        self._folder_cards: list = []
        self._folder_sig = None
        self._pending_groups: dict = {}

        outer = QVBoxLayout(self)

        # Explicit margin reserving room for the 3px page outline
        # painted below -- NOT relying on whatever the ambient QStyle's
        # own default QLayout margin happens to be (often nonzero, but
        # not guaranteed, and can differ between this sandbox's default
        # offscreen-platform style and the real one). If a style ever
        # left zero margin here, child content would sit flush against
        # this widget's own edge and completely paint over the border
        # drawn beneath it in paintEvent -- exactly matching "the page
        # outlines don't seem to appear," reported directly. Top is 0
        # since this tab's own outline skips that edge anyway (flush
        # against the Library header above it).
        outer.setContentsMargins(BORDER_WIDTH, 0, BORDER_WIDTH, BORDER_WIDTH)

        # ---- grid ----
        # Search/Refresh/Sort now live once, shared, in LibraryPage's own
        # header row (alongside the Local/Uploaded page buttons) instead
        # of each tab having its own copy taking a whole separate row --
        # per the direct instruction that the old per-tab row was
        # "encroaching on the videos." This tab still owns all the
        # underlying STATE (search text, active/excluded tags, sort
        # order, highlight toggle) and the three popover-page builder
        # methods below -- LibraryPage just calls into whichever tab is
        # currently active rather than each tab having its own buttons.
        # self.search_edit is a plain, never-shown QLineEdit purely for
        # text storage + its existing textChanged wiring -- LibraryPage's
        # single shared SearchBubble syncs its own visible line edit's
        # text into whichever tab is currently active.
        self.search_edit = QLineEdit()
        self.search_edit.textChanged.connect(self._do_refresh)

        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        # A horizontal scrollbar should never legitimately appear here --
        # the column count is computed to fit the available width (see
        # _relayout) -- but a one-off rounding difference between that
        # calculation and the grid's own actual spacing/margins could
        # still leave content a pixel or two wider than the viewport,
        # which is enough to trigger Qt's default ScrollBarAsNeeded
        # policy. Reported directly as appearing "sometimes." Turning it
        # off outright is simpler and more robust than chasing an exact
        # rounding fix: there's nothing meant to be reachable by
        # scrolling horizontally in this grid regardless.
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_container = _SelectionClearingContainer()
        self.grid_container.background_clicked.connect(self._clear_selection)
        self.grid_layout = _CardGrid(self.grid_container)
        # Both driven by the shared "Padding" setting now (previously a
        # hardcoded 2px vertical-only value) -- "adjusts the pixels of
        # padding used everywhere ... such as between video cards", per
        # how this was actually asked for. Independent of the row-
        # stretch-absorption trick in _relayout() below, which handles
        # a completely different problem (leftover scroll-area slack),
        # so changing this doesn't risk reintroducing that.
        appearance = config_module.load_readonly().appearance
        self.grid_layout.setVerticalSpacing(appearance.ui_padding)
        self.grid_layout.setHorizontalSpacing(appearance.ui_padding)
        # Same padding value on the grid's own OUTER edges too, not just
        # between cards -- per the direct follow-up ("the padding
        # between videos should be applied to videos and the edges of
        # the library 'container'"). Previously this used whatever
        # QGridLayout's own default contentsMargins happened to be,
        # unrelated to the Padding setting at all.
        self.grid_layout.setContentsMargins(
            appearance.ui_padding, appearance.ui_padding, appearance.ui_padding, appearance.ui_padding
        )
        # The grid's own background -- a shade darker than the app-wide
        # background (Theme itself decides whether these are Afterglow's
        # fixed colors or a live KDE-palette equivalent, so this call
        # doesn't need its own separate on/off check).
        #
        # QPalette, not an unscoped setStyleSheet("background-color: ...")
        # -- an unscoped CSS property on a widget's stylesheet is a
        # well-known Qt gotcha: Qt's style engine treats it as applying
        # to the WHOLE subtree (effectively "* { ... }"), which can
        # bleed into descendant widgets' own painting, INCLUDING ones
        # with a fully custom paintEvent like VideoCard, on a real
        # compositor -- and this sandbox's offscreen platform plugin
        # doesn't reliably reproduce that same cascading behavior, so a
        # test here passing is not proof it's safe on a real display.
        # Setting the palette directly instead affects only this one
        # widget, with no cascading path at all.
        theme = Theme(appearance)
        library_bg = theme.library_background()
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        for widget in (self.scroll, self.scroll.viewport(), self.grid_container):
            widget.setAutoFillBackground(True)
            palette = widget.palette()
            palette.setColor(widget.backgroundRole(), library_bg)
            widget.setPalette(palette)
        self.scroll.setWidget(self.grid_container)
        # The columns follow the scroll area's VIEWPORT, which can change size
        # without this tab resizing: the window settling to its real size after
        # the first cards were laid out, the vertical scroll bar appearing... --
        # a non-maximized window opened with one squeezed column until resized.
        self.scroll.viewport().installEventFilter(self)
        # an open Clip Folder: "◀ All Clips   ▸ <name> · N clips"
        self.folder_bar = QWidget()
        fb = QHBoxLayout(self.folder_bar)
        fb.setContentsMargins(appearance.ui_padding, 6, appearance.ui_padding, 2)
        from .custom_button import CustomButton as _CB
        self.folder_back_btn = _CB("◀  All Clips")
        self.folder_back_btn.clicked.connect(lambda: self.open_folder(None))
        fb.addWidget(self.folder_back_btn)
        self.folder_label = QLabel("")
        _f = self.folder_label.font()
        _f.setBold(True)
        _f.setPointSizeF(_f.pointSizeF() * 1.15)
        self.folder_label.setFont(_f)
        _pal = self.folder_label.palette()
        _pal.setColor(QPalette.WindowText, contrast_text(library_bg))
        self.folder_label.setPalette(_pal)
        fb.addWidget(self.folder_label, stretch=1)
        self.folder_bar.setVisible(False)
        outer.addWidget(self.folder_bar)
        outer.addWidget(self.scroll, stretch=1)
        # the theme's backdrop (static texture + moving layer) under the cards
        self._backdrop = theme_fx.install_backdrop(self.grid_container, self.scroll.viewport())
        # Ctrl+scroll: card size (gui/card_zoom.py); the grid rebuilds at the new size
        from . import card_zoom
        card_zoom.install(self.scroll)
        card_zoom.zoom().changed.connect(self._on_card_zoom)

        self.empty_label = QLabel(
            theme_presets.word("empty_uploaded", "Nothing uploaded yet -- right-click a clip in Local and choose Upload.")
            if uploaded_only else theme_presets.word("empty_local", "No clips yet."))
        self.empty_label.setAlignment(Qt.AlignCenter)
        outer.addWidget(self.empty_label)

        # Debounces refreshes triggered by a card's own signals
        # (tags_changed, renamed) -- these used to call self.refresh()
        # DIRECTLY, meaning every single filter toggle (or an inline
        # title-edit's own commit) rebuilt every card in the grid from
        # scratch, immediately, reported directly as real, noticeable
        # lag on every toggle "wherever you do it." A single toggle
        # still refreshes (this doesn't skip work, only coalesces
        # BURSTS of them -- e.g. toggling several filters in a row
        # while a menu stays open) into one rebuild shortly after the
        # last one, rather than one rebuild per individual toggle.
        self._card_signal_debounce = QTimer(self)
        self._card_signal_debounce.setSingleShot(True)
        self._card_signal_debounce.setInterval(150)
        self._card_signal_debounce.timeout.connect(self._on_card_signal_debounce_timeout)
        # Counts how many cards currently have a context menu open --
        # this is the actual root cause finally found for "the context
        # menu still closes when checking a box," after two earlier
        # fixes (both aimed at QMenu's OWN closing behavior) didn't
        # hold up: menu.exec() runs its own nested event loop, which
        # STILL processes timers -- so this debounce firing WHILE a
        # menu is open would rebuild the whole grid (destroying the
        # VideoCard the open menu is parented to), closing the menu as
        # a side effect of its own parent being destroyed, completely
        # independent of anything QMenu itself does. Rescheduling
        # instead of firing while any menu is open avoids that
        # entirely.
        self._menu_open_count = 0

        self.refresh()

    # ------------------------------------------------------------ filters menu

    def paintEvent(self, event) -> None:
        # super().paintEvent() FIRST, border SECOND -- reported as not
        # visible at all on a real machine despite passing every pixel
        # check in this sandbox. Likely cause: a real KDE/Plasma-
        # integrated Qt style can have WA_StyledBackground effectively
        # active (this sandbox's offscreen platform doesn't), in which
        # case QWidget's own base paintEvent() actually paints an
        # OPAQUE background via the current style -- if that ran AFTER
        # this border (the previous order), it would silently paint
        # right over it. Calling the base class first and drawing the
        # border on top guarantees the border is always the last thing
        # painted here, regardless of what the base class does on any
        # given platform/style.
        super().paintEvent(event)
        # 3px, 15%-darker-than-itself outline -- per the direct
        # request for every "page" (Local/Uploaded/Library/Editor/
        # Settings). Skips the TOP edge specifically: this tab's own
        # content area sits flush against the Library header (the
        # search/refresh/sort row and the Local/Uploaded page-switch
        # buttons) with no gap, so a full outline would visibly
        # double up or bleed into that seam -- "make sure this
        # doesn't bleed into the middle where they combine."
        theme = Theme(config_module.load_readonly().appearance)
        paint_page_outline(self, theme.library_background(), skip_top=True)

    def rebuild_sort_popover_pages(self, popover: SortPopover) -> None:
        """Fills `popover`'s three pages with THIS tab's current
        Filters/Sort By/Info state. Called lazily by LibraryPage right
        before showing its one shared SortPopover -- not automatically
        on every refresh() the way the old per-tab QMenu version was,
        since the popover only needs to reflect reality at the moment
        it's actually opened, and rebuilding it on every background
        refresh (e.g. from the DB file watcher) would just be wasted
        work most of the time nobody's even looking at it."""
        popover.set_page_widget(0, self._build_filters_page())
        popover.set_page_widget(1, self._build_sort_page())
        popover.set_page_widget(2, self._build_info_page())

    def _build_filters_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)

        favorite_checkbox = CustomCheckBox(f"{FAVORITE_STAR} Favorite")
        favorite_checkbox.setChecked(self._favorite_only)
        favorite_checkbox.toggled.connect(self._toggle_favorite_filter)
        layout.addWidget(favorite_checkbox)

        all_tags = library.all_known_tags()
        grouped, uncategorized = library.tags_grouped_by_category()
        tag_icon_paths = library.tag_icons()
        icon_styles = IconStyles.load()  # {tag_name: icon_path}, only for tags that have one set

        def _make_checkbox(tag: str, target_layout: QVBoxLayout) -> None:
            leading_icon = None
            leading_icon = filter_icon(tag, tag_icon_paths.get(tag), 64, icon_styles)
            checkbox = FilterCheckBox(tag, leading_icon=leading_icon)
            if tag in self._excluded_tags:
                checkbox.set_state(FILTER_STATE_EXCLUDE)
            elif tag in self._active_tags:
                checkbox.set_state(FILTER_STATE_INCLUDE)
            checkbox.state_changed.connect(self._on_filter_state_changed)
            target_layout.addWidget(checkbox)

        if not all_tags:
            no_tags_label = QLabel("(no tags yet)")
            no_tags_label.setStyleSheet("color: gray;")
            layout.addWidget(no_tags_label)

        # Categories render as their own group box (was a side-opening
        # submenu in the old QMenu version -- a fixed page has nowhere
        # for a submenu to open TO, so each category is just its own
        # labeled group instead, in the same vertical flow).
        for category_name, tag_names in grouped.items():
            group = CustomGroupBox(category_name)
            group_layout = group.make_layout(QVBoxLayout)
            for tag in tag_names:
                _make_checkbox(tag, group_layout)
            layout.addWidget(group)

        for tag in uncategorized:
            _make_checkbox(tag, layout)

        add_filter_btn = CustomButton("+ Add Filter")
        add_filter_btn.clicked.connect(self._add_new_filter)
        layout.addWidget(add_filter_btn)

        highlight_checkbox = CustomCheckBox("Highlight Unedited")
        highlight_checkbox.setChecked(self._highlight_unedited)
        highlight_checkbox.toggled.connect(self._toggle_highlight_unedited)
        layout.addWidget(highlight_checkbox)

        layout.addStretch(1)
        return self._wrap_scrollable(page)

    def _build_sort_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)

        group = QButtonGroup(page)
        # (label, sort_by constant) pairs, each immediately followed by
        # its inverse -- matches the requested ordering of each mode
        # next to its opposite.
        sort_options = [
            ("Creation date (newest first)", library.SORT_CREATED_NEWEST),
            ("Creation date (oldest first)", library.SORT_CREATED_OLDEST),
            ("Last modified (newest first)", library.SORT_MODIFIED_NEWEST),
            ("Last modified (oldest first)", library.SORT_MODIFIED_OLDEST),
            ("Name (A to Z)", library.SORT_NAME_A_TO_Z),
            ("Name (Z to A)", library.SORT_NAME_Z_TO_A),
            ("Video length (short to long)", library.SORT_LENGTH_SHORT_TO_LONG),
            ("Video length (long to short)", library.SORT_LENGTH_LONG_TO_SHORT),
        ]
        for label, sort_by in sort_options:
            radio = CustomRadioButton(label)
            radio.setChecked(sort_by == self._sort_by)
            radio.toggled.connect(lambda checked, s=sort_by: self._set_sort_by(s) if checked else None)
            group.addButton(radio)
            layout.addWidget(radio)

        layout.addStretch(1)
        return self._wrap_scrollable(page)

    def _build_info_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)

        card_info = config_module.load_readonly().card_info
        info_options = [
            ("Show Filters", "show_filters", card_info.show_filters),
            ("Show Video Length", "show_length", card_info.show_length),
            ("Show File Size", "show_file_size", card_info.show_file_size),
            ("Show Creation Date", "show_creation_date", card_info.show_creation_date),
            ("Show Action Buttons", "show_action_buttons", card_info.show_action_buttons),
        ]
        _a = config_module.load_readonly().appearance
        overridden = {"show_filters": getattr(_a, "hide_card_filters", False),
                      "show_action_buttons": getattr(_a, "hide_card_actions", False)}
        for label, field_name, checked in info_options:
            checkbox = CustomCheckBox(label)
            if overridden.get(field_name):
                checkbox.setToolTip("Hidden by Settings > Appearance (Hide Filters / Hide Quick Action Buttons)")
            checkbox.setChecked(checked)
            checkbox.toggled.connect(lambda is_checked, f=field_name: self._set_card_info_field(f, is_checked))
            layout.addWidget(checkbox)

        layout.addStretch(1)
        return self._wrap_scrollable(page)

    @staticmethod
    def _wrap_scrollable(page: QWidget) -> QWidget:
        """Used to bound each SortPopover page to a fixed, capped
        height inside a scrolling viewport -- removed entirely per
        the initial direct suggestion after the padding/cutoff issue
        this was involved in persisted even after the previous fix to
        it (computing each page's own actual content height instead of
        forcing a fixed 320px). The popover itself now simply grows to
        fit however tall a given page's content actually is, with no
        cap and no scrolling at all -- trading "a very long tag list
        could push the popover past the screen" for "there is no
        scrolling-related sizing bug left to have," which is the
        simpler, more reliable trade given the number of attempts the
        capped/scrolling version needed and still didn't fully
        resolve. Kept as a no-op passthrough (not deleted, and every
        call site unchanged) so a future session could reintroduce a
        cap here specifically if a genuinely huge tag list turns out
        to need one."""
        page.setAttribute(Qt.WA_TranslucentBackground, True)
        return page

    def _toggle_favorite_filter(self, checked: bool) -> None:
        self._favorite_only = checked
        self.refresh()

    def _on_filter_state_changed(self, tag: str, state: str) -> None:
        self._active_tags.discard(tag)
        self._excluded_tags.discard(tag)
        if state == FILTER_STATE_INCLUDE:
            self._active_tags.add(tag)
        elif state == FILTER_STATE_EXCLUDE:
            self._excluded_tags.add(tag)
        self.refresh()

    def _on_icon_left_clicked(self, tag: str) -> None:
        # Toggle: clicking a filter icon that's already an active
        # include-filter clears it, same as unchecking it in the
        # dropdown would.
        new_state = FILTER_STATE_NONE if tag in self._active_tags else FILTER_STATE_INCLUDE
        self._on_filter_state_changed(tag, new_state)

    def _on_icon_right_clicked(self, tag: str) -> None:
        new_state = FILTER_STATE_NONE if tag in self._excluded_tags else FILTER_STATE_EXCLUDE
        self._on_filter_state_changed(tag, new_state)

    def _add_new_filter(self) -> None:
        from .add_filter_dialog import AddFilterDialog
        dialog = AddFilterDialog(library.all_categories(), parent=self)
        if dialog.exec() == QDialog.Accepted:
            name, category_id = dialog.result_values()
            if name:
                library.create_tag(name)
                if category_id is not None:
                    tag_id = next((tid for tid, tname in library.all_tags_with_ids() if tname == name), None)
                    if tag_id is not None:
                        library.set_tag_category(tag_id, category_id)
                self.refresh()

    def _toggle_highlight_unedited(self, checked: bool) -> None:
        self._highlight_unedited = checked
        # Live-updates existing cards in place rather than rebuilding the
        # grid -- there's nothing else that needs to change.
        for card in self._cards:
            card.set_highlight_enabled(checked)

    def apply_scale(self, factor: float) -> None:
        # Cheap live update (font-only, no thumbnail regen/DB requery) --
        # thumbnails stay a fixed size for now to avoid touching the
        # thumbnail cache's own sizing assumptions.
        self._font_scale = factor
        # Include cards from a time-sliced rebuild still in progress --
        # they were constructed with the old scale and aren't in
        # self._cards until the swap.
        for card in list(self._cards) + list(getattr(self, "_build_cards", [])):
            card.set_font_scale(factor)

    def _set_card_info_field(self, field_name: str, checked: bool) -> None:
        settings = config_module.load()
        setattr(settings.card_info, field_name, checked)
        config_module.save(settings)
        self.refresh()

    def _set_sort_by(self, sort_by: str) -> None:
        self._sort_by = sort_by
        self.refresh()

    # ------------------------------------------------------------ grid rendering

    def _on_context_menu_opened(self) -> None:
        self._menu_open_count += 1

    def _on_context_menu_closed(self) -> None:
        self._menu_open_count = max(0, self._menu_open_count - 1)
        # A toggle made just before the menu closed may have queued a
        # refresh that got rescheduled below while the menu was still
        # open -- fire it now rather than waiting out another full
        # interval for something the user is already done with.
        if self._menu_open_count == 0 and self._card_signal_debounce.isActive():
            self._card_signal_debounce.stop()
            self.refresh()

    def _on_card_signal_debounce_timeout(self) -> None:
        if self._menu_open_count > 0:
            # Don't rebuild the grid (destroying every VideoCard,
            # including whichever one a currently-open context menu is
            # parented to) while that menu is still open -- reschedule
            # instead of refreshing right now; _on_context_menu_closed
            # picks this up the moment the menu actually closes instead
            # of waiting out a full extra interval.
            self._card_signal_debounce.start()
            return
        self.refresh()

    # Per-event-loop-tick time budget for building cards. Keeps each
    # slice short enough that input/paint events get processed between
    # slices (the UI never freezes), while still finishing a normal
    # library in a handful of ticks.
    _BUILD_SLICE_SECONDS = 0.012

    def _query_videos(self) -> list:
        """The videos this tab shows right now: its search / filters / sort,
        then -- when a stat was clicked on Settings > Stats -- only that
        stat's own clips (_only_ids; see LibraryPage.show_filtered)."""
        videos = library.list_videos(
            tag_filter=list(self._active_tags) or None,
            tag_exclude=list(self._excluded_tags) or None,
            favorite_only=self._favorite_only,
            uploaded_only=self._uploaded_only,
            local_only=self._local_only,
            search=self.search_edit.text().strip() or None,
            sort_by=self._sort_by,
        )
        only = self._only_ids
        if only is not None:
            videos = [v for v in videos if v.id in only]
        return self._fold(videos)

    def _fold(self, videos: list) -> list:
        """Clip Folders: inside an open folder, just its clips; at the top level
        (no search, no filter picked, no stat being shown) each folder's clips
        are taken out of the list and grouped for its folder card."""
        self._pending_groups = {}
        try:
            folders = {f.lower(): f for f in library.folder_names()}
        except Exception:  # noqa: BLE001
            folders = {}
        if self._folder is not None:
            key = self._folder.lower()
            if key not in folders:              # the folder went away
                self._folder = None
                self._sync_folder_bar(0)
            else:
                inside = [v for v in videos if any(t.lower() == key for t in v.tags)]
                self._sync_folder_bar(len(inside))
                return inside
        if not folders or self.search_edit.text().strip() or self._active_tags or self._only_ids is not None:
            return videos
        loose = []
        groups: dict = {}
        for v in videos:
            f = next((folders[t.lower()] for t in v.tags if t.lower() in folders), None)
            if f is None:
                loose.append(v)
            else:
                groups.setdefault(f, []).append(v)
        self._pending_groups = dict(sorted(groups.items(), key=lambda kv: kv[0].lower()))
        return loose

    def open_folder(self, name: "str | None") -> None:
        """Show one Clip Folder's clips (None: back to all clips)."""
        self._folder = name
        self._sync_folder_bar(None)
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def _sync_folder_bar(self, count) -> None:
        if self._folder is None:
            self.folder_bar.setVisible(False)
            return
        n = "" if count is None else f"   ·   {count} clip{'s' if count != 1 else ''}"
        self.folder_label.setText(f"▸ {self._folder}{n}")
        self.folder_bar.setVisible(True)

    def _sync_folder_cards(self) -> None:
        """(Re)make the folder cards when the folders or what's in them changed."""
        groups = self._pending_groups
        sig = (tuple((name, len(vs), tuple(v.id for v in vs[:4])) for name, vs in groups.items()),
               _video_card_mod.THUMB_SIZE.width(), config_module._stat_key())
        if sig == self._folder_sig:
            return
        self._folder_sig = sig
        for fc in self._folder_cards:
            self.grid_layout.removeWidget(fc)
            fc.hide()
            fc.deleteLater()
        self._folder_cards = []
        self._folders_moved = True
        if not groups:
            return
        from .folder_card import FolderCard
        size = self._card_size_hint(next(iter(groups.values()))[0])
        for name, vs in groups.items():
            fc = FolderCard(name, vs, size, self.grid_container)
            fc.open_requested.connect(self.open_folder)
            fc.changed.connect(self.refresh)
            self._folder_cards.append(fc)

    def _card_size_hint(self, sample_video) -> QSize:
        """A clip card's size (folder cards are the same size: one grid cell)."""
        for c in self._cards:
            return c.sizeHint()
        probe = self._make_card(sample_video)
        size = probe.sizeHint()
        probe.hide()
        probe.deleteLater()
        return size

    def refresh(self) -> None:
        """Rebuild this tab's cards from a fresh DB query.

        Asynchronous and coalescing:
        - The first call while idle starts a rebuild immediately.
        - The rebuild is TIME-SLICED across event-loop ticks (see
          _build_step), so the app stays responsive while it runs.
          That's what actually fixes spam-click freezing: the previous
          version rebuilt synchronously, which blocked the event loop,
          so spam clicks couldn't arrive DURING a rebuild at all -- they
          piled up in the OS queue and were each delivered AFTER the
          previous rebuild finished, each starting a whole new rebuild
          (N clicks = N back-to-back rebuilds = frozen app). The "is one
          in flight" flag never got a chance to see them.
        - Any call while a rebuild is in flight just sets a pending flag
          (coalesced -- 20 clicks become ONE follow-up rebuild), which
          runs once the current one finishes or fails.
        - New cards are built off-screen and swapped in all at once at
          the end, so the old grid stays visible (no half-built flash).
        loading_changed(True/False) brackets the whole thing, driving the
        sidebar Library icon's darkening."""
        if any(c.is_renaming() for c in self._cards):
            # A card is being renamed: rebuilding it would close the box mid-word.
            # Held until the rename ends (the card's `renamed` signal refreshes).
            self._refresh_held = True
            return
        self._refresh_held = False
        if self._refresh_in_progress:
            self._refresh_pending = True
            return
        self._refresh_in_progress = True
        self._build_generation = getattr(self, "_build_generation", 0) + 1
        self.loading_changed.emit(True)
        try:
            videos = self._query_videos()
            self._sync_folder_cards()
        except Exception:
            traceback.print_exc()
            self._finish_refresh()
            return
        # Skip the whole rebuild when what we'd show is identical to what's
        # already on screen -- the usual case for a sidebar Library click
        # or a Refresh with nothing new. Rebuilding anyway was pure waste,
        # and it's what made every button's release animation stutter:
        # the click fires on mouse-UP, so the rebuild's time slices (and
        # the big layout+paint when the new grid swaps in) landed right on
        # top of the release bounce, freezing it for ~70ms at a time.
        try:
            signature = self._display_signature(videos)
        except Exception:
            traceback.print_exc()
            signature = None
        if signature is not None and signature == self._last_signature and (self._cards or not videos):
            self._finish_refresh()
            return
        self._pending_signature = signature
        self._build_cards: list[VideoCard] = []
        # Which cards actually have to be made. A card depends on its own
        # video's row and on the grid-wide part of the signature (filter
        # icons / colours, the highlight option, the settings file). When only
        # rows changed -- a clip was edited, renamed, tagged, favourited,
        # deleted, uploaded, or a new one was captured -- every card whose row
        # is unchanged is KEPT (same widget, same thumbnail, same scroll
        # position, same selection) and only the changed / new ones are built.
        # This used to rebuild every card of the library for any change at all.
        rows, keep, incremental = self._plan_cards(videos, signature)
        self._build_plan = [(v, keep.get(v.id)) for v in videos]
        self._build_rows = rows
        self._build_incremental = incremental
        # An EMPTY grid (the app just opened, or the tab had nothing) fills
        # progressively: the first screenful is shown as soon as it is built,
        # with its thumbnails already in, and the rest is added underneath as
        # it gets built. A grid that already shows cards keeps them until the
        # new set is complete (no half-built flash).
        self._build_progressive = not incremental and not self._cards
        self._build_shown = 0
        self._build_queue = [v for v, card in self._build_plan if card is None]
        self._build_step(self._build_generation)

    # How many cards the first, immediately shown batch of an empty grid has:
    # enough to fill the viewport on a large monitor (5 columns x 3 rows + 1).
    _FIRST_BATCH = 16
    _SHOW_BATCH = 6

    def _build_step(self, generation: int) -> None:
        if generation != getattr(self, "_build_generation", 0) or not self._refresh_in_progress:
            return  # superseded (shouldn't normally happen, but never double-build)
        try:
            deadline = time.perf_counter() + self._BUILD_SLICE_SECONDS
            progressive = getattr(self, "_build_progressive", False)
            while self._build_queue:
                first_batch = progressive and len(self._build_cards) < self._FIRST_BATCH
                # the first screenful's thumbnails are read right here when they are
                # cached on disk (~2 ms each): the grid appears complete, no pop-in
                self._build_cards.append(self._make_card(self._build_queue.pop(0), eager_thumbnail=first_batch))
                if first_batch:
                    if len(self._build_cards) >= self._FIRST_BATCH:
                        break           # show the first screenful now; the rest in later slices
                    continue            # no deadline until the first screenful exists
                if time.perf_counter() >= deadline:
                    break
            # progressive: the first screenful at once; after that, built cards go
            # into the grid in batches as they're made. (They used to all go in at
            # the end in ONE step: with 300 clips that single step -- Qt showing,
            # polishing and laying out ~7,000 widgets -- froze the window for ~2 s.
            # A batch per slice keeps every step short; the batch is big enough,
            # SHOW_BATCH, that the grid isn't re-laid-out for every few cards.)
            if progressive and len(self._build_cards) > self._build_shown \
                    and (self._build_shown == 0 or not self._build_queue
                         or len(self._build_cards) - self._build_shown >= self._SHOW_BATCH):
                self._show_built_so_far()
            if self._build_queue:
                # once the first screenful is up, a short gap between steps: clicks,
                # scrolling and painting get their turn while a big library fills in
                gap = 8 if (progressive and self._build_shown) else 0
                QTimer.singleShot(gap, lambda: self._build_step(generation))
                return
            if progressive:
                if not self._build_cards:
                    self._swap_in_cards([])     # nothing to show: the empty state
            elif getattr(self, "_build_incremental", False):
                built = iter(self._build_cards)
                self._apply_cards([card if card is not None else next(built) for _v, card in self._build_plan])
            else:
                self._swap_in_cards(self._build_cards)
            self._card_rows = dict(getattr(self, "_build_rows", {}))
            self._last_signature = getattr(self, "_pending_signature", None)
        except Exception:
            # Don't leave the tab wedged in "loading" forever if one card
            # blows up -- discard the partial build, keep the old grid.
            traceback.print_exc()
            shown = set(map(id, self._cards))
            for card in getattr(self, "_build_cards", []):
                if id(card) not in shown:
                    card.deleteLater()
            self._last_signature = None
            self._card_rows = {}
        self._build_cards = []
        self._build_queue = []
        self._build_plan = []
        self._finish_refresh()

    # Cards that a search / filter / sort took out of view are kept, hidden, for
    # as long as their clip doesn't change: clearing a search brings them back
    # instead of building them again (93 cards: 560 ms -> a few ms).
    _POOL_MAX = 400

    def _plan_cards(self, videos, signature) -> "tuple[dict, dict, bool]":
        """For a refresh that will show `videos`: (rows, reuse, incremental).
        rows: video id -> its signature row. reuse: video id -> an existing
        card (on screen or in the pool) whose row is unchanged. incremental:
        False when every card has to be rebuilt (the grid-wide part of the
        signature changed, or nothing is known about the current cards)."""
        rows = dict(zip((v.id for v in videos), signature[0])) if signature is not None else {}
        last = self._last_signature
        if signature is None or last is None or signature[1:] != last[1:]:
            self._drop_pool()
            return rows, {}, False
        reuse: dict = {}
        current = {c.video_id: c for c in self._cards}
        for v in videos:
            card = current.get(v.id)
            if card is not None and self._card_rows.get(v.id) == rows.get(v.id):
                reuse[v.id] = card
                continue
            pooled = self._pool.get(v.id)
            if pooled is not None and pooled[1] == rows.get(v.id):
                reuse[v.id] = pooled[0]
        return rows, reuse, True

    def _drop_pool(self) -> None:
        for card, _row in self._pool.values():
            try:
                card.deleteLater()
            except RuntimeError:
                pass
        self._pool = {}

    def _show_built_so_far(self) -> None:
        """Progressive fill of an empty grid: put the cards built since the
        last call into the grid, after the ones already there."""
        new = self._build_cards[self._build_shown:]
        if not new:
            return
        self.grid_container.setUpdatesEnabled(False)
        try:
            if self._build_shown == 0:
                # the first batch: clear whatever the layout still holds, like a full swap
                keep = set(map(id, self._folder_cards))
                while self.grid_layout.count():
                    item = self.grid_layout.takeAt(0)
                    widget = item.widget()
                    if widget and id(widget) not in keep:
                        widget.hide()
                        widget.deleteLater()
                self._cards = []
                _cols = self._columns_for_width(self.scroll.viewport().width())
                for i, fc in enumerate(self._folder_cards):
                    self.grid_layout.addWidget(fc, *divmod(i, _cols), Qt.AlignLeft | Qt.AlignTop)
                    fc.show()
                self._selected_ids = set()
                self._selection_order = []
                self._selection_anchor_index = None
                self._current_columns = self._columns_for_width(self.scroll.viewport().width())
                self.empty_label.setVisible(False)
                self.scroll.setVisible(True)
            columns = self._current_columns or 1
            start = len(self._folder_cards) + len(self._cards)
            for offset, card in enumerate(new):
                row, col = divmod(start + offset, columns)
                self.grid_layout.addWidget(card, row, col, Qt.AlignLeft | Qt.AlignTop)
            self._cards.extend(new)
            self._build_shown = len(self._build_cards)
            self._set_row_stretch(columns)
        finally:
            self.grid_container.setUpdatesEnabled(True)
        QTimer.singleShot(0, self._check_columns)
        self.count_changed.emit(len(self._cards))

    def _apply_cards(self, cards: "list[VideoCard]") -> None:
        """Incremental refresh: `cards` (cards kept on screen, cards taken back
        from the pool and newly built ones, in the new order) becomes the grid.
        Cards no longer shown go to the pool, hidden; kept ones are not touched
        beyond their position. The selection survives for every clip that is
        still shown."""
        keep_ids = set(map(id, cards))
        self.grid_container.setUpdatesEnabled(False)
        try:
            anchor_id = None
            if self._selection_anchor_index is not None and 0 <= self._selection_anchor_index < len(self._cards):
                anchor_id = self._cards[self._selection_anchor_index].video_id
            for old in self._cards:
                if id(old) not in keep_ids:
                    self.grid_layout.removeWidget(old)
                    old.hide()                 # (out of the layout alone leaves it visible)
                    row = self._card_rows.get(old.video_id)
                    stale = self._pool.pop(old.video_id, None)
                    if stale is not None and stale[0] is not old:
                        stale[0].deleteLater()
                    if row is not None:
                        self._pool[old.video_id] = (old, row)
                    else:
                        old.deleteLater()
            # cards coming back from the pool, and pooled cards replaced by a newly built one
            returning = []
            for card in cards:
                pooled = self._pool.get(card.video_id)
                if pooled is None:
                    continue
                del self._pool[card.video_id]
                if pooled[0] is card:
                    returning.append(card)
                else:
                    pooled[0].deleteLater()
            while len(self._pool) > self._POOL_MAX:
                _vid, (card, _row) = next(iter(self._pool.items()))
                del self._pool[_vid]
                card.deleteLater()
            unchanged_order = len(cards) == len(self._cards) and all(a is b for a, b in zip(cards, self._cards))
            self._cards = list(cards)
            present = {c.video_id for c in cards}
            self._selected_ids = {i for i in self._selected_ids if i in present}
            self._selection_anchor_index = next(
                (i for i, c in enumerate(cards) if c.video_id == anchor_id), None) if anchor_id is not None else None
            self.empty_label.setVisible(len(cards) == 0 and not self._folder_cards)
            self.scroll.setVisible(len(cards) > 0 or bool(self._folder_cards))
            if not unchanged_order:
                self._relayout(self._current_columns or self._columns_for_width(self.scroll.viewport().width()))
            for card in returning:
                card.show()
            self._apply_selection_visuals()
        finally:
            self.grid_container.setUpdatesEnabled(True)
        self.count_changed.emit(len(self._cards))

    def _display_signature(self, videos) -> tuple:
        """Everything a rebuilt grid would depend on. If this matches the
        grid currently on screen, a rebuild would produce identical cards.
        Covers: every Video field shown on a card (and order), each video
        file's mtime (a re-edit rewrites the file without necessarily
        changing its row), per-tag icons/outline colors (Settings >
        Filters, stored outside the video rows), this tab's own display
        options, and the settings file itself (appearance changes). Costs
        one stat per video plus two small queries -- ~1-2ms for 80 clips
        vs ~150ms+ for a real rebuild. Font scale is deliberately excluded --
        see the return value's own comment."""
        rows = []
        for v in videos:
            try:
                mtime = os.stat(v.path).st_mtime_ns
            except OSError:
                mtime = None
            rows.append((v.id, v.path, mtime, v.title, v.description, v.duration_sec, v.created_at,
                         v.has_edit, v.backup_path, v.youtube_video_id, v.youtube_privacy,
                         tuple(v.tags), v.favorite, v.clip_config_id, v.upload_state, v.upload_error,
                         v.thumb_cache_path, v.local_deleted, v.youtube_title, v.custom_thumb))
        return (
            tuple(rows),
            tuple(sorted(library.tag_icons().items())),
            tuple(sorted(library.tag_outline_colors().items())),
            tuple(sorted(library.tag_icon_styles().items())),
            tuple(sorted(library.tag_icon_tints().items())),
            tuple(sorted(library.tag_icon_glows().items())),
            # NOT self._font_scale: apply_scale() already updates existing
            # cards in place on resize, so it never needs a rebuild (it
            # was here briefly and made the first click after every
            # window resize rebuild the whole grid for nothing).
            self._highlight_unedited,
            config_module._stat_key(),
            _video_card_mod.THUMB_SIZE.width(),       # the card zoom (Ctrl+scroll)
        )

    def _finish_refresh(self) -> None:
        if getattr(self, "_folders_moved", False) or (self._folder_cards and any(
                self.grid_layout.indexOf(fc) < 0 for fc in self._folder_cards)):
            self._folders_moved = False
            self._relayout(self._current_columns or self._columns_for_width(self.scroll.viewport().width()))
        if self._folder_cards and self._cards:
            cell = self._cards[0].sizeHint()          # folder cards match the clip cards exactly
            for fc in self._folder_cards:
                if fc.size() != cell:
                    fc.setFixedSize(cell)
        if self._folder_cards:
            self.empty_label.setVisible(False)
            self.scroll.setVisible(True)
            for fc in self._folder_cards:
                fc.show()
        self._refresh_in_progress = False
        self.loading_changed.emit(False)
        if self._refresh_pending:
            self._refresh_pending = False
            # Next tick rather than immediately, so listeners (e.g. the
            # sidebar icon) actually see the False before the next True.
            QTimer.singleShot(0, self.refresh)

    def _do_refresh(self) -> None:
        """Synchronous refresh (query + build + show in one go): search-as-
        you-type, and any caller/test that needs the grid up to date before it
        returns. Incremental like refresh(): cards whose clip is unchanged are
        kept, only the others are built -- typing in the search box hides and
        brings back cards instead of rebuilding the matches on every key."""
        in_flight = self._refresh_in_progress
        if in_flight:
            # a time-sliced refresh is under way: this one replaces it
            self._build_generation = getattr(self, "_build_generation", 0) + 1
            shown = set(map(id, self._cards))
            for card in getattr(self, "_build_cards", []):
                if id(card) not in shown:
                    card.deleteLater()
            self._build_cards, self._build_queue, self._build_plan = [], [], []
            if getattr(self, "_build_progressive", False):
                self._card_rows = {}            # a half-filled grid: rebuild it whole
                self._last_signature = None
        try:
            videos = self._query_videos()
            try:
                signature = self._display_signature(videos)
            except Exception:
                traceback.print_exc()
                signature = None
            rows, keep, incremental = self._plan_cards(videos, signature)
            cards = [keep.get(v.id) or self._make_card(v) for v in videos]
            if incremental:
                self._apply_cards(cards)
            else:
                self._swap_in_cards(cards)
            self._card_rows = rows
            self._last_signature = signature
        finally:
            if in_flight:
                self._finish_refresh()

    def _swap_in_cards(self, cards: "list[VideoCard]") -> None:
        # hide() before deleteLater(): removing a widget from a layout
        # via takeAt() stops the LAYOUT from managing it, but doesn't
        # hide it -- it stays visible at its last position until the
        # deferred deletion actually runs, which is what used to leave
        # stale "duplicate" cards on screen during spam-clicking.
        self.grid_container.setUpdatesEnabled(False)
        try:
            self._drop_pool()       # a full rebuild: the hidden cards are as out of date as the shown ones
            keep = set(map(id, self._folder_cards))
            while self.grid_layout.count():
                item = self.grid_layout.takeAt(0)
                widget = item.widget()
                if widget and id(widget) not in keep:
                    widget.hide()
                    widget.deleteLater()
            self._cards = list(cards)
            # The list was requeried (new order, possibly different ids),
            # so the old selection has no reliable meaning -- start clean.
            self._selected_ids = set()
            self._selection_order = []
            self._selection_anchor_index = None

            self.empty_label.setVisible(len(cards) == 0 and not self._folder_cards)
            self.scroll.setVisible(len(cards) > 0 or bool(self._folder_cards))
            self._relayout(self._columns_for_width(self.scroll.viewport().width()))
        finally:
            self.grid_container.setUpdatesEnabled(True)
        self.count_changed.emit(len(self._cards))

    def _make_card(self, video, eager_thumbnail: bool = False) -> "VideoCard":
        card = VideoCard(
            video, highlight_enabled=self._highlight_unedited, font_scale=self._font_scale,
            eager_thumbnail=eager_thumbnail,
            get_selected_ids=lambda: self._selected_ids,
            get_selection_order=self.selection_order,
            ensure_selected=self._ensure_selected_for_context_menu,
            neighbor_provider=self.neighbors,
            uploaded_view=self._uploaded_only or (not self._local_only and bool(video.local_deleted)),
        )
        card.edit_requested.connect(self.edit_requested.emit)
        card.preview_requested.connect(self.preview_requested.emit)
        card.deleted.connect(lambda _vid: self.refresh())
        card.tags_changed.connect(self._card_signal_debounce.start)
        card.renamed.connect(self._card_signal_debounce.start)
        card.context_menu_opened.connect(self._on_context_menu_opened)
        card.context_menu_closed.connect(self._on_context_menu_closed)
        card.upload_requested.connect(self._handle_upload_request)
        card.upload_many_requested.connect(self._handle_upload_many)
        card.filter_left_clicked.connect(self._on_icon_left_clicked)
        card.filter_right_clicked.connect(self._on_icon_right_clicked)
        card.clicked.connect(self._on_card_clicked)
        return card

    # ------------------------------------------------------------ selection

    def _on_card_clicked(self, video_id: int, modifiers) -> None:
        try:
            index = next(i for i, c in enumerate(self._cards) if c.video_id == video_id)
        except StopIteration:
            return  # card was clicked but is no longer in _cards (shouldn't happen)

        if modifiers & Qt.ShiftModifier and self._selection_anchor_index is not None:
            lo, hi = sorted((self._selection_anchor_index, index))
            self._selected_ids = {self._cards[i].video_id for i in range(lo, hi + 1)}
            step = 1 if index >= self._selection_anchor_index else -1      # from the anchor to the click
            self._selection_order = [self._cards[i].video_id
                                     for i in range(self._selection_anchor_index, index + step, step)]
            # Anchor deliberately NOT moved -- lets a further shift-click
            # extend/shrink the range from the same starting point.
        elif modifiers & Qt.ControlModifier:
            if video_id in self._selected_ids:
                self._selected_ids.discard(video_id)
                self._selection_order = [i for i in self._selection_order if i != video_id]
            else:
                self._selected_ids.add(video_id)
                self._selection_order = [i for i in self._selection_order if i != video_id] + [video_id]
            self._selection_anchor_index = index
        else:
            self._selected_ids = {video_id}
            self._selection_order = [video_id]
            self._selection_anchor_index = index
        self._apply_selection_visuals()

    def selection_order(self) -> list:
        """The selected clips in the order they were selected (any selected
        some other way follow, in Library order)."""
        order = [i for i in dict.fromkeys(self._selection_order) if i in self._selected_ids]
        rest = [c.video_id for c in self._cards if c.video_id in self._selected_ids and c.video_id not in order]
        return order + rest

    def _clear_selection(self) -> None:
        if self._selected_ids:
            self._selected_ids = set()
            self._selection_order = []
            self._selection_anchor_index = None
            self._apply_selection_visuals()

    def _ensure_selected_for_context_menu(self, video_id: int) -> None:
        """Called by a VideoCard right before it builds its context
        menu. Standard file-manager convention: right-clicking a card
        that's already part of the current multi-selection leaves that
        selection intact (so the menu acts on all of it); right-clicking
        one that ISN'T replaces the selection with just that card (so
        the menu doesn't act on some unrelated older selection)."""
        if video_id not in self._selected_ids:
            try:
                index = next(i for i, c in enumerate(self._cards) if c.video_id == video_id)
            except StopIteration:
                index = None
            self._selected_ids = {video_id}
            self._selection_order = [video_id]
            self._selection_anchor_index = index
            self._apply_selection_visuals()

    def _apply_selection_visuals(self) -> None:
        for card in self._cards:
            card.set_selected(card.video_id in self._selected_ids)

    def neighbors(self, video_id: int) -> tuple["library.Video | None", "library.Video | None"]:
        """(previous, next) video relative to video_id in this tab's
        CURRENT card order -- i.e. whatever this tab is presently
        sorted/filtered/searched by, since self._cards is exactly that
        (rebuilt by refresh() from the same library.list_videos() call
        that order comes from). Used by the Editor's Prev/Next arrows.
        Returns (None, None) if video_id isn't currently in this tab at
        all (e.g. it was deleted, or a filter/search since applied
        excludes it)."""
        ids = [c.video_id for c in self._cards]
        if video_id not in ids:
            return None, None
        index = ids.index(video_id)
        prev_video = self._cards[index - 1]._video if index > 0 else None
        next_video = self._cards[index + 1]._video if index < len(ids) - 1 else None
        return prev_video, next_video

    def _on_card_zoom(self, _z: float) -> None:
        self._current_columns = 0
        if self.isVisible():
            self.refresh()          # the settings file changed: the display signature differs
        else:
            self._zoom_stale = True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if getattr(self, "_zoom_stale", False):
            self._zoom_stale = False
            self.refresh()

    def _columns_for_width(self, width: int) -> int:
        """How many cards fit across `width`: the real card width + the grid's
        spacing and margins once there are cards (Deep Appearance paddings
        change it), the approximate width before."""
        cards = self._cards or getattr(self, "_build_cards", None) or []
        if cards:
            cell = cards[0].sizeHint().width()
            if cell > 0:
                m = self.grid_layout.contentsMargins()
                hs = max(0, self.grid_layout._hs)
                return max(1, (width - m.left() - m.right() + hs) // (cell + hs))
        return max(1, width // _approx_card_width())

    def _check_columns(self) -> None:
        """Re-flow if the viewport's width now fits a different column count."""
        if not (self._cards or self._folder_cards):
            return
        columns = self._columns_for_width(self.scroll.viewport().width())
        if columns != self._current_columns:
            self._relayout(columns)

    def eventFilter(self, obj, event) -> bool:
        from PySide6.QtCore import QEvent
        try:
            if event.type() == QEvent.Resize and obj is self.scroll.viewport():
                QTimer.singleShot(0, self._check_columns)
        except RuntimeError:
            pass
        return super().eventFilter(obj, event)

    def _relayout(self, columns: int) -> None:
        """Re-flow the existing card widgets into `columns` columns,
        without recreating or re-querying them. Cheap enough to call on
        every resize that actually changes the column count."""
        if self._folder_cards and self._cards:
            cell = self._cards[0].sizeHint()          # folder cards match the clip cards exactly
            for fc in self._folder_cards:
                if fc.size() != cell:
                    fc.setFixedSize(cell)
        for w in list(self._folder_cards) + list(self._cards):
            self.grid_layout.removeWidget(w)
        # Clip Folders first, then the clips
        for index, card in enumerate(list(self._folder_cards) + list(self._cards)):
            row, col = divmod(index, columns)
            # Qt.AlignLeft, not just Qt.AlignTop -- without a horizontal
            # constraint too, a card with nothing else sharing its row
            # (most visibly with a library of exactly one video, where
            # there's only a single cell in the whole grid) could get
            # STRETCHED to fill its entire column's width rather than
            # staying at its own fixed natural size -- reported directly
            # as "if you only have 1 clip it resizes it to match the
            # library." AlignLeft pins it to its own natural width
            # regardless of how much column space happens to be
            # available, exactly like every other populated row already
            # looks once there's more than one card to share space with.
            self.grid_layout.addWidget(card, row, col, Qt.AlignLeft | Qt.AlignTop)
        self._current_columns = columns

        # Without an absorbing row after the real content, QGridLayout
        # splits any leftover vertical space (the scroll area's viewport
        # is usually much taller than a row or two of cards) PROPORTION-
        # ALLY ACROSS the actual content rows -- stretching them apart
        # with large gaps between rows instead of packing them together.
        # Reset a generous range first (a previous, larger row count may
        # have left a stretch factor on a row index that's no longer the
        # last one), then give exactly the row just past the real content
        # all the stretch, so it absorbs 100% of the slack and the real
        # rows stay packed at their natural height.
        self._set_row_stretch(columns)

    def _set_row_stretch(self, columns: int) -> None:
        row_count = -(-len(self._cards) // columns) if self._cards else 0  # ceiling division
        for stale_row in range(max(row_count + 2, 8)):
            self.grid_layout.setRowStretch(stale_row, 0)
        self.grid_layout.setRowStretch(row_count, 1)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._check_columns()

    def _handle_upload_request(self, video_id: int) -> None:
        self._handle_upload_many([video_id])

    def _handle_upload_many(self, video_ids: list) -> None:
        """Library right-click "Upload" (one clip or the whole multi-selection): ONE quick dialog,
        then the uploads run one after another in the background (gui/upload_queue.py)."""
        from .upload_dialog import start_upload
        videos = []
        for vid in video_ids:
            try:
                videos.append(library.get_video(vid))
            except library.LibraryError:
                pass
        if start_upload(videos, self.window()):
            self.refresh()

    def refresh_upload_badges(self) -> None:
        """Live upload progress on the cards (the queue's changed signal) -- no grid rebuild."""
        for card in self._cards:
            try:
                card.refresh_upload_badge()
            except RuntimeError:
                pass


class LibraryPage(QWidget):
    edit_requested = Signal(int)  # bubbled up from either tab, for MainWindow to route to Editor
    preview_requested = Signal(object, object)  # video, neighbor_provider -- ditto, for the preview overlay
    loading_changed = Signal(bool)  # True while either tab is actually rebuilding its grid

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(BORDER_WIDTH, BORDER_WIDTH, BORDER_WIDTH, BORDER_WIDTH)

        # Ingest/prune before the tabs build their initial grids, so the
        # very first render already reflects reality (manually-dropped-in
        # clips included) rather than showing stale/incomplete entries
        # until the next refresh. Skipped when offload_library_scan_to_
        # daemon is on -- the daemon does this continuously in the
        # background instead (see daemon.py), and the DB already
        # reflects reality by the time this GUI queries it, without
        # this process ALSO walking the filesystem redundantly.
        if not config_module.load_readonly().offload_library_scan_to_daemon:
            library.scan_and_ingest_new_videos()
            library.prune_missing_videos()
            library.remove_stray_orig_entries()
        # Repairs any video whose date got corrupted by the mass-
        # false-positive prune bug (see prune_missing_videos' and
        # repair_incorrect_creation_dates' own docstrings) -- once here
        # at startup regardless of the daemon-offload setting above
        # (this repairs EXISTING bad data already sitting in the DB,
        # it isn't part of the ongoing scan/prune/ingest cycle that
        # setting controls), and cheap/safe to call unconditionally --
        # already-correct videos are a no-op.
        library.repair_incorrect_creation_dates()

        self._merged = bool(getattr(config_module.load_readonly().appearance, "merge_library_tabs", False))
        self.local_tab = _VideoGridTab(uploaded_only=False, local_only=not self._merged)
        self.uploaded_tab = _VideoGridTab(uploaded_only=True, local_only=False)
        # Tracks which tab most recently asked to open a video in the
        # Editor -- neighbors_for() below uses it to answer "prev/next
        # relative to THIS tab's current order", since a video could in
        # principle appear reachable from either tab's own edit_requested
        # depending on which one the person actually clicked from.
        self._last_edit_tab: "_VideoGridTab | None" = None
        self.local_tab.edit_requested.connect(
            lambda vid: self._on_tab_edit_requested(self.local_tab, vid)
        )
        self.uploaded_tab.edit_requested.connect(
            lambda vid: self._on_tab_edit_requested(self.uploaded_tab, vid)
        )
        self.local_tab.preview_requested.connect(self.preview_requested.emit)
        self.uploaded_tab.preview_requested.connect(self.preview_requested.emit)
        self.local_tab.loading_changed.connect(self._on_tab_loading_changed)
        self.uploaded_tab.loading_changed.connect(self._on_tab_loading_changed)
        for _tab in (self.local_tab, self.uploaded_tab):
            _tab.count_changed.connect(lambda n, t=_tab: self._on_tab_count(t, n))
        # Either tab loading counts as "the library is loading" for the
        # sidebar icon's purposes -- tracked per-tab rather than just
        # forwarding raw signals through, since both tabs can in
        # principle be mid-refresh at once (e.g. the DB file watcher
        # kicking off a refresh on the tab you're not currently looking
        # at) and the icon should stay darkened until BOTH are done, not
        # un-darken the moment whichever one finishes first.
        self._loading_tabs: set[object] = set()
        # Each tab starts its first fill inside its own constructor -- before the
        # connections above exist -- so that first loading_changed(True) was never
        # seen here: the sidebar icon didn't show the startup load and a refresh
        # arriving during it wasn't coalesced. Pick the state up directly.
        for _tab in (self.local_tab, self.uploaded_tab):
            if getattr(_tab, "_refresh_in_progress", False):
                self._loading_tabs.add(_tab)
        self._page_refresh_pending = False

        self._stack = QStackedWidget()
        self._stack.addWidget(self.local_tab)
        self._stack.addWidget(self.uploaded_tab)

        appearance = config_module.load_readonly().appearance

        # ---- header row: Local/Uploaded's own custom page buttons, the
        # empty space next to them, then the shared Search/Refresh/Sort
        # toolbar -- replaces BOTH the old QTabWidget default page-header
        # behavior (asked to be replaced with real custom headers several
        # times -- see HANDOFF.md) AND the old per-tab search/refresh/sort
        # row that took its own separate space above the grid, per Max's
        # direct instruction to put them "up top... in the empty space"
        # instead of "having their own little space that encroaches on
        # the videos."
        header = QHBoxLayout()
        header.setSpacing(0)

        self.local_btn = LibraryTabButton(resource_qpixmap("local_videos.png"), "left")
        self.local_btn.setToolTip(theme_presets.word("tab_local", "Local"))
        self.local_btn.set_theme_word(theme_presets.word("tab_local"))
        self.uploaded_btn = LibraryTabButton(resource_qpixmap("uploaded_videos.png"), "right")
        self.uploaded_btn.setToolTip(theme_presets.word("tab_uploaded", "Uploaded"))
        self.uploaded_btn.set_theme_word(theme_presets.word("tab_uploaded"))
        self._page_button_group = QButtonGroup(self)
        self._page_button_group.setExclusive(True)
        self._page_button_group.addButton(self.local_btn, 0)
        self._page_button_group.addButton(self.uploaded_btn, 1)
        self.local_btn.setChecked(True)
        self._page_button_group.idClicked.connect(self._switch_page)
        header.addWidget(self.local_btn)
        header.addWidget(self.uploaded_btn)
        self.local_btn.setVisible(not self._merged)
        self.uploaded_btn.setVisible(not self._merged)
        # the theme's page title in the free space (gui/theme_fx.py); classic: just space
        self.theme_header = None
        if theme_presets.active() is not None:
            self.theme_header = theme_fx.ThemeHeader()
            header.addWidget(self.theme_header, stretch=1)
            # the first screen may already be built (before the header existed)
            self.theme_header.set_count(len(getattr(self.local_tab, "_cards", [])))
        else:
            header.addStretch(1)

        # Search/Refresh/Sort are shared across both tabs now (one row,
        # not one per tab) -- each acts on whichever tab is CURRENTLY
        # showing (self._stack.currentWidget()), since Filters/Sort/Info
        # state, and the search text itself, still live per-tab (see
        # _VideoGridTab) even though the buttons/popups that control them
        # are shared UI. Icon-only (per the provided icon set) rather
        # than text-labeled placeholders now.
        #
        # Circular and 2x the previous implicit size, with real padding
        # between them, per the direct request -- these three (only
        # these three) use CustomButton.set_circular() rather than the
        # theme's normal rounded-corner-radius shape. TOOLBAR_BUTTON_
        # DIAMETER doubles what a default un-styled QToolButton's own
        # sizeHint() was landing on here before (roughly 36px for an
        # icon-sized button with no explicit size set at all).
        TOOLBAR_BUTTON_DIAMETER = 72
        TOOLBAR_BUTTON_SPACING = 16
        # Icons are retinted to the card text color (darkened 15%,
        # i.e. .darker(115) in Qt's own inverse-percentage convention
        # -- same idiom as every other "N% darker" spot in this
        # codebase) rather than shown in their own original artwork
        # colors, per the direct instruction. tint_pixmap_cached
        # preserves each icon's alpha/shape and just recolors it, so
        # they read as part of the same text system as everything else
        # on a card instead of standing out as separately-colored art.
        icon_tint = QColor(appearance.card_text_color).darker(115)
        self._search_icon = tint_pixmap_cached("search_icon", resource_qpixmap("search_icon.png"), icon_tint)
        self._search_icon_active = tint_pixmap_cached(
            "search_icon_active", resource_qpixmap("search_icon_active.png"), icon_tint
        )
        self.search_btn = CustomButton("Search")
        self.search_btn.setToolTip("Search")
        self.search_btn.set_icon_pixmap(self._search_icon)
        self.search_btn.set_circular(TOOLBAR_BUTTON_DIAMETER)
        self.search_btn.clicked.connect(self._toggle_search_bubble)
        header.addWidget(self.search_btn)
        header.addSpacing(TOOLBAR_BUTTON_SPACING)

        self.refresh_btn = CustomButton("Refresh")
        self.refresh_btn.setToolTip("Refresh")
        self.refresh_btn.set_icon_pixmap(
            tint_pixmap_cached("refresh_icon", resource_qpixmap("refresh_icon.png"), icon_tint)
        )
        self.refresh_btn.set_circular(TOOLBAR_BUTTON_DIAMETER)
        self.refresh_btn.clicked.connect(lambda: self._active_tab().refresh())
        header.addWidget(self.refresh_btn)
        header.addSpacing(TOOLBAR_BUTTON_SPACING)

        self.sort_btn = CustomButton("Sort")
        self.sort_btn.setToolTip("Sort")
        self.sort_btn.set_icon_pixmap(
            tint_pixmap_cached("sort_icon", resource_qpixmap("sort_icon.png"), icon_tint)
        )
        self.sort_btn.set_circular(TOOLBAR_BUTTON_DIAMETER)
        self.sort_btn.clicked.connect(self._open_sort_popover)
        header.addWidget(self.sort_btn)

        layout.addLayout(header)

        # "Showing: <what a clicked stat stands for>   [Show all]" -- only while a view
        # opened from Settings > Stats is active (show_filtered / clear_stat_view)
        self.stat_banner = QWidget()
        banner_layout = QHBoxLayout(self.stat_banner)
        banner_layout.setContentsMargins(8, 2, 8, 2)
        self.stat_banner_label = QLabel("")
        _banner_theme = Theme(appearance)
        if _banner_theme.afterglow_enabled:
            _pal = self.stat_banner_label.palette()
            _pal.setColor(QPalette.WindowText, contrast_text(_banner_theme.library_background()))
            self.stat_banner_label.setPalette(_pal)
        banner_layout.addWidget(self.stat_banner_label, stretch=1)
        self.stat_banner_clear = CustomButton("Show all")
        self.stat_banner_clear.setToolTip("Back to the whole Library")
        self.stat_banner_clear.clicked.connect(lambda _checked=False: self.clear_stat_view())
        banner_layout.addWidget(self.stat_banner_clear)
        self.stat_banner.setVisible(False)
        self._stat_view: "dict | None" = None
        layout.addWidget(self.stat_banner)

        layout.addWidget(self._stack, stretch=1)

        # Shared popups -- one instance each, re-pointed at whichever tab
        # is currently active rather than one per tab (see module-level
        # comments on _VideoGridTab's own search_edit/rebuild_sort_
        # popover_pages for why this is safe: only one tab is ever
        # visible/interactive at a time).
        self.search_bubble = SearchBubble(self)
        self.search_bubble.line_edit.textChanged.connect(self._on_search_text_typed)
        self.search_bubble.search_confirmed.connect(self._on_search_confirmed)
        self.sort_popover = SortPopover(self)

        # Base size for the two page buttons' icons -- same "4.5x the
        # style's own default tab-bar icon size" starting point as
        # before, just no longer read off a QTabWidget's own style()
        # since there isn't one anymore.
        self._base_tab_icon_size = round(
            QApplication.style().pixelMetric(QStyle.PM_TabBarIconSize) * 4.5
        )
        self._current_tab_icon_size = self._base_tab_icon_size
        self._rebuild_tab_icon_sizes()

        # Shown when the Editor is opened with no video ever having been
        # selected -- MainWindow redirects here and calls
        # show_status_message() instead of leaving the Editor on its own
        # empty state.
        self.status_bar = QLabel("")
        self.status_bar.setAlignment(Qt.AlignCenter)
        self.status_bar.setStyleSheet("QLabel { background: palette(midlight); padding: 6px; }")
        self.status_bar.setVisible(False)
        layout.addWidget(self.status_bar)

        # Once an actual video is picked to edit, any "Select a video."
        # prompt no longer applies.
        self.edit_requested.connect(lambda _video_id: self.clear_status_message())

        # Live refresh: the hotkey-triggered clip pipeline (trim + Auto
        # Add Filter tagging) runs in a completely separate daemon
        # process (see daemon.py), not this GUI -- so there's no
        # in-process signal to connect to when a new clip finishes.
        # Watching the DB file itself for changes is the cross-process
        # signal instead: the daemon's LAST write for a given clip is
        # always its tag inserts (after the video row itself), so by
        # the time this fires, the clip's filters are already applied
        # too, matching "refresh once it's fully done" rather than
        # refreshing the moment the file appears but before it's
        # tagged. Requires the default rollback-journal mode (not WAL,
        # which this app doesn't use) -- WAL writes go to a separate
        # -wal sidecar file most of the time, which a watch on the main
        # .db file alone would largely miss.
        self._db_watcher = QFileSystemWatcher(self)
        if db_module.DB_PATH.exists():
            self._db_watcher.addPath(str(db_module.DB_PATH))
        self._db_watcher.fileChanged.connect(self._on_db_file_changed)
        # Debounced rather than refreshing on every individual fileChanged
        # signal: one clip capture is actually several writes in quick
        # succession (the video row, then one insert per applied auto-tag),
        # each of which would otherwise trigger its own separate refresh.
        self._refresh_debounce = QTimer(self)
        self._refresh_debounce.setSingleShot(True)
        self._refresh_debounce.setInterval(400)
        self._refresh_debounce.timeout.connect(self.refresh)

        # Upload progress on the cards: the queue's changed signal updates the badges in place.
        from .upload_queue import upload_queue
        self._badge_timer = QTimer(self)
        self._badge_timer.setSingleShot(True)
        self._badge_timer.setInterval(150)
        self._badge_timer.timeout.connect(self._refresh_badges)
        upload_queue().changed.connect(self._badge_timer.start)

    def _refresh_badges(self) -> None:
        self.local_tab.refresh_upload_badges()
        self.uploaded_tab.refresh_upload_badges()

    # ------------------------------------------------------------ page switching

    def paintEvent(self, event) -> None:
        # super() first, border second -- see _VideoGridTab's own
        # paintEvent comment for why this order matters.
        super().paintEvent(event)
        theme = Theme(config_module.load_readonly().appearance)
        paint_page_outline(self, theme.library_background())

    def _active_tab(self) -> "_VideoGridTab":
        return self._stack.currentWidget()

    def apply_merge_setting(self) -> None:
        """Settings > Appearance "Merge Local and Uploaded": one grid with every
        clip. The Local tab simply stops filtering to local files (cards of clips
        whose file is gone act on the YouTube copy -- _make_card) and the page
        buttons hide. Read whenever the Library is shown; a change rebuilds once."""
        merged = bool(getattr(config_module.load_readonly().appearance, "merge_library_tabs", False))
        if merged == getattr(self, "_merged", False):
            return
        self._merged = merged
        self.local_tab._local_only = not merged
        self.local_btn.setVisible(not merged)
        self.uploaded_btn.setVisible(not merged)
        if merged and self._stack.currentWidget() is not self.local_tab:
            self.local_btn.setChecked(True)
            self._stack.setCurrentWidget(self.local_tab)
            self._sync_search_bubble_for_active_tab()
        self.local_tab.refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.apply_merge_setting()

    def _switch_page(self, index: int) -> None:
        crossfade_to_index(self._stack, index)
        self._sync_search_bubble_for_active_tab()

    # ------------------------------------------------------------ shared search bubble

    def _toggle_search_bubble(self) -> None:
        """Opens the comic-bubble-style search popup attached under the
        Search button (see SearchBubble). Qt.Popup already closes it on
        an outside click, so a second click on this same button (which
        counts as "outside" the popup, per Qt's own popup-grab
        handling) will typically be seen as already-hidden by the time
        this runs and just reopen it -- text isn't cleared either way,
        so repeated toggling picks up right where it left off."""
        if self.search_bubble.isVisible():
            self.search_bubble.hide()
        else:
            self._sync_search_bubble_for_active_tab()
            self.search_bubble.show_below(self.search_btn)

    def _on_search_text_typed(self, text: str) -> None:
        """Typing alone no longer runs the search (see SearchBubble's
        own docstring) -- this only updates the Search button's icon so
        it reflects what's currently TYPED, even before it's actually
        been confirmed. The active tab's own search text (and therefore
        the actual filtering) is only updated in _on_search_confirmed."""
        self._update_search_icon(text)

    def _on_search_confirmed(self) -> None:
        """Fired by SearchBubble.search_confirmed -- Enter pressed, or
        its confirm checkbox clicked. This is the ONE place that writes
        into the active tab's own search_edit, which is what actually
        drives that tab's existing textChanged -> _do_refresh wiring."""
        text = self.search_bubble.line_edit.text()
        self._active_tab().search_edit.setText(text)
        self._update_search_icon(text)

    def _sync_search_bubble_for_active_tab(self) -> None:
        text = self._active_tab().search_edit.text()
        self.search_bubble.line_edit.blockSignals(True)
        self.search_bubble.line_edit.setText(text)
        self.search_bubble.line_edit.blockSignals(False)
        self._update_search_icon(text)

    def _update_search_icon(self, text: str) -> None:
        """Swap the Search button's own icon for the "active search"
        variant provided whenever the active tab's search box holds
        actual text, per his direct instruction -- back to the plain
        icon once it's empty again."""
        self.search_btn.set_icon_pixmap(self._search_icon_active if text.strip() else self._search_icon)

    # ------------------------------------------------------------ shared sort popover

    def _open_sort_popover(self) -> None:
        self._active_tab().rebuild_sort_popover_pages(self.sort_popover)
        self.sort_popover.show_below(self.sort_btn)

    # ------------------------------------------------------------ misc

    def _on_db_file_changed(self, path: str) -> None:
        # Some editors/writers replace rather than modify a watched file,
        # which silently drops it from QFileSystemWatcher's internal list
        # -- re-adding it defensively after every change keeps the watch
        # alive even if SQLite's actual on-disk write pattern ever changes
        # (e.g. a future switch to WAL mode's checkpoint-and-replace).
        if path not in self._db_watcher.files() and db_module.DB_PATH.exists():
            self._db_watcher.addPath(path)
        self._refresh_debounce.start()  # (re)start -- coalesces a burst of writes into one refresh

    def show_status_message(self, text: str) -> None:
        self.status_bar.setText(text)
        self.status_bar.setVisible(True)

    def clear_status_message(self) -> None:
        self.status_bar.setVisible(False)

    def _on_tab_edit_requested(self, tab: "_VideoGridTab", video_id: int) -> None:
        self._last_edit_tab = tab
        self.edit_requested.emit(video_id)

    def _on_tab_count(self, tab, n: int) -> None:
        if getattr(self, "theme_header", None) is not None and self._stack.currentWidget() is tab:
            self.theme_header.set_count(n)

    def _on_tab_loading_changed(self, loading: bool) -> None:
        sender = self.sender()
        if loading:
            self._loading_tabs.add(sender)
        else:
            self._loading_tabs.discard(sender)
        # Only reports "not loading" once every tab that was loading has
        # actually finished (or failed) -- see __init__'s comment.
        self.loading_changed.emit(bool(self._loading_tabs))
        if not self._loading_tabs and self.theme_header is not None:
            self.theme_header.set_count(len(self._stack.currentWidget()._cards))
        if not self._loading_tabs and self._page_refresh_pending:
            self._page_refresh_pending = False
            QTimer.singleShot(0, self.refresh)

    # ---- views opened from Settings > Stats --------------------------------

    def show_filtered(self, request: dict) -> None:
        """Show exactly the clips a clicked stat stands for. `request`:
        {"label": text for the banner, "ids": [video ids] or None,
        "tags": [filter names] or None, "tab": "local" (default) / "uploaded"}.
        The tab's own search / filters / favorites are reset first so the
        count on screen matches the stat; "Show all" (clear_stat_view) puts
        the tab back to showing everything."""
        self.clear_stat_view(refresh=False)
        tab = self.uploaded_tab if request.get("tab") == "uploaded" else self.local_tab
        button = self.uploaded_btn if tab is self.uploaded_tab else self.local_btn
        if not button.isChecked():
            button.click()
        tab.search_edit.blockSignals(True)
        tab.search_edit.clear()
        tab.search_edit.blockSignals(False)
        self._sync_search_bubble_for_active_tab()
        tab._favorite_only = False
        tab._excluded_tags = set()
        tab._active_tags = set(request.get("tags") or [])
        ids = request.get("ids")
        tab._only_ids = frozenset(ids) if ids is not None else None
        self._stat_view = {"tab": tab, "label": request.get("label") or "Selected clips"}
        self.stat_banner_label.setText(f"Showing: <b>{self._stat_view['label']}</b>")
        self.stat_banner.setVisible(True)
        tab.refresh()

    def clear_stat_view(self, refresh: bool = True) -> None:
        view, self._stat_view = self._stat_view, None
        self.stat_banner.setVisible(False)
        if view is None:
            return
        tab = view["tab"]
        tab._only_ids = None
        tab._active_tags = set()
        if refresh:
            tab.refresh()

    def neighbors_for(self, video_id: int) -> tuple["library.Video | None", "library.Video | None"]:
        """(previous, next) video relative to video_id, according to
        whichever tab's edit_requested most recently fired for it -- see
        _VideoGridTab.neighbors() for what "relative to" actually means.
        Passed to EditorPage as its neighbor_provider (see main_window.py)
        and queried fresh on every Editor refresh, not just once when
        Edit was first clicked."""
        if self._last_edit_tab is None:
            return None, None
        return self._last_edit_tab.neighbors(video_id)

    def refresh(self) -> None:
        """Called by MainWindow whenever the Library page becomes visible,
        so edits/deletes made from the Editor page are reflected, and any
        clip files removed outside the app (deleted manually, etc.) drop
        out of the list instead of lingering as broken entries forever.
        Skipped when offload_library_scan_to_daemon is on -- see this
        class's __init__ for the full reasoning; the tabs' own
        refresh() below still runs either way, since that's just a DB
        re-query (cheap, no filesystem walk) that needs to happen
        regardless of who's doing the scanning."""
        # Coalesce with any tab rebuild still in flight -- a sidebar
        # Library click (or 20 of them) while loading just queues ONE
        # follow-up refresh, rather than re-running the filesystem scan
        # and restarting both tabs each time.
        if self._loading_tabs:
            self._page_refresh_pending = True
            return
        if not config_module.load_readonly().offload_library_scan_to_daemon:
            newly_added = library.scan_and_ingest_new_videos()
            if newly_added:
                print(f"Picked up {len(newly_added)} video{'s' if len(newly_added) != 1 else ''} "
                      f"found in the clips folder that weren't in the library yet.")
            removed_ids = library.prune_missing_videos()
            if removed_ids:
                print(f"Removed {len(removed_ids)} library entr{'y' if len(removed_ids) == 1 else 'ies'} "
                      f"whose file no longer exists on disk.")
            stray_orig_ids = library.remove_stray_orig_entries()
            if stray_orig_ids:
                print(f"Removed {len(stray_orig_ids)} .orig backup file{'s' if len(stray_orig_ids) != 1 else ''} "
                      f"that had been mistakenly listed as library entries.")
        self.local_tab.refresh()
        self.uploaded_tab.refresh()

    def _rebuild_tab_icon_sizes(self) -> None:
        """(Re)size the Local/Uploaded page buttons' own icons at their
        independent sizes (Saved Videos Icon Size / Uploaded Videos Icon
        Size in Settings > General), against self._current_tab_icon_size
        as the 100% baseline. Called at construction and from
        apply_scale() whenever the baseline changes. No more shared-
        iconSize limitation to work around (see LibraryTabButton) --
        each button just gets its own target size directly."""
        appearance = config_module.load_readonly().appearance
        base = self._current_tab_icon_size
        local_target = max(1, round(base * appearance.saved_videos_icon_size / 100))
        uploaded_target = max(1, round(base * appearance.uploaded_videos_icon_size / 100))
        self.local_btn.set_icon_target_size(local_target)
        self.uploaded_btn.set_icon_target_size(uploaded_target)

    def apply_scale(self, factor: float) -> None:
        self.local_tab.apply_scale(factor)
        self.uploaded_tab.apply_scale(factor)
        # Was previously set once at construction and never touched
        # again, so it stayed fixed regardless of window size while
        # everything else scaled -- now rescaled live alongside them.
        size = max(round(self._base_tab_icon_size * factor), 8)
        self._current_tab_icon_size = size
        self._rebuild_tab_icon_sizes()
