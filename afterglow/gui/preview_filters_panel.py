"""
An in-window Filters panel for the previewer -- the Editor's "change this
clip's filters" feature, brought into the previewer.

Deliberately a plain CHILD widget of the previewer (shown/hidden by the
Filters button), not a Qt.Popup and not a QMenu: both of those were
tried elsewhere in this app for the same checkbox list and never stayed
open reliably while toggling several boxes (the card's Filters popup,
filters_popup.py, removed in Dec 2026, was the last of them). A child widget has no auto-close behavior at all, so toggling
any number of checkboxes just works.

Content matches the Library's Filters list: categories as group boxes,
uncategorized tags below, tag icons as leading icons, and a "+ Add
Filter" button that opens the shared AddFilterDialog. A search box and a
sort choice sit on top: Default (that layout), Recently Used (last added to
a clip first, library.tag_usage) or Most Common (on the most clips first) --
the sorted orders are one flat list; the choice is remembered
(FilterDisplaySettings.add_menu_sort). Enter in the search box ticks the
first filter shown. Tag changes are
written straight to the library and reported via `tags_changed`.

It is the ONE filters selector for a clip: the previewer's Filters
button, a Library card's Filters button and the card's right-click
Filters entry all open it (open_filters_panel()). The card's two used to
be a QMenu submenu and a Qt.Popup, and both closed when "+ Add Filter"
opened its dialog. It works on several clips at once (a multi-selection's
right-click menu): a filter is ticked when every one of them has it.
"""
from __future__ import annotations

from pathlib import Path

from .filter_icons import IconStyles, filter_icon
from PySide6.QtCore import Qt, QRectF, Signal, QObject, QEvent, QPoint
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QScrollArea, QLabel, QDialog

from .. import library
from .. import config as config_module
from .theme import Theme
from .rounded_rect import rounded_rect_path
from .custom_checkbox import CustomCheckBox
from .custom_group_box import CustomGroupBox
from .custom_button import CustomButton
from .smooth_scroll_area import SmoothScrollArea
from .custom_line_edit import CustomLineEdit
from .custom_combo_box import CustomComboBox
from .custom_combo_style import combo_box_stylesheet

PANEL_WIDTH = 300
MAX_BODY_HEIGHT = 420


class PreviewFiltersPanel(QWidget):
    tags_changed = Signal()
    close_requested = Signal()

    def __init__(self, video_id, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        appearance = config_module.load_readonly().appearance
        self._appearance = appearance
        self._theme = Theme(appearance)
        self._video_ids: list[int] = sorted(video_id) if isinstance(video_id, (set, frozenset, list, tuple)) \
            else [video_id]
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(8, 8, 8, 8)
        self.setFixedWidth(PANEL_WIDTH)
        self._scroll = None
        self._build()

    @property
    def _video_id(self) -> int:
        return self._video_ids[0]

    def set_video(self, video_id: int) -> None:
        self._video_ids = [video_id]
        self._build()

    def _clear(self) -> None:
        while self._outer.count():
            item = self._outer.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    SORTS = (("Default", ""), ("Recently Used", "recent"), ("Most Common", "common"))

    def _build(self) -> None:
        self._clear()
        self._videos = [library.get_video(v) for v in self._video_ids]
        self._tag_icon_paths = library.tag_icons()
        self._icon_styles = IconStyles.load()
        if not hasattr(self, "_search"):
            self._search = ""
            sort = getattr(config_module.load_readonly().filter_display, "add_menu_sort", "")
            self._sort = sort if sort in ("", "recent", "common") else ""

        # search + sort, above the list
        top = QHBoxLayout()
        self.search_edit = CustomLineEdit(self._search)
        self.search_edit.setPlaceholderText("Search filters...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search)
        self.search_edit.returnPressed.connect(self._toggle_first_match)
        top.addWidget(self.search_edit, stretch=1)
        self.sort_combo = CustomComboBox()
        self.sort_combo.setStyleSheet(combo_box_stylesheet(self._appearance))
        for label, value in self.SORTS:
            self.sort_combo.addItem(label, value)
        self.sort_combo.setCurrentIndex(max(0, self.sort_combo.findData(self._sort)))
        self.sort_combo.setToolTip("Order: Default (by category), Recently Used, Most Common")
        self.sort_combo.currentIndexChanged.connect(self._on_sort)
        top.addWidget(self.sort_combo)
        self._outer.addLayout(top)

        self._content = QWidget()
        self._body = QVBoxLayout(self._content)
        self._body.setContentsMargins(6, 6, 6, 6)
        self._fill_body(apply_search=False)
        # the list's height is that of the WHOLE list, so the panel doesn't
        # shrink and jump while typing a search
        full_height = min(self._content.sizeHint().height() + 12, MAX_BODY_HEIGHT)
        if self._search:
            self._fill_body()

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setAttribute(Qt.WA_TranslucentBackground, True)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(self._content)
        scroll.setFixedHeight(full_height)
        self._outer.addWidget(scroll)
        self._scroll = scroll

        row = QHBoxLayout()
        add_btn = CustomButton("+ Add Filter")
        add_btn.clicked.connect(self._create_new_filter)
        row.addWidget(add_btn)
        done_btn = CustomButton("Done")
        done_btn.clicked.connect(self.close_requested.emit)
        row.addWidget(done_btn)
        self._outer.addLayout(row)
        self.adjustSize()
        self.search_edit.setFocus()

    def _ordered_tags(self) -> "list[tuple[str | None, list[str]]]":
        """[(group title or None, tags)] in the chosen order."""
        all_tags = library.all_known_tags()
        if self._sort in ("recent", "common"):
            usage = library.tag_usage()
            pos = {t: i for i, t in enumerate(all_tags)}
            if self._sort == "recent":
                key = lambda t: (-usage.get(t, (0, 0))[1], -usage.get(t, (0, 0))[0], pos[t])
            else:
                key = lambda t: (-usage.get(t, (0, 0))[0], -usage.get(t, (0, 0))[1], pos[t])
            return [(None, sorted(all_tags, key=key))]
        grouped, uncategorized = library.tags_grouped_by_category()
        return [(name, tags) for name, tags in grouped.items()] + [(None, list(uncategorized))]

    def _fill_body(self, apply_search: bool = True) -> None:
        while self._body.count():
            item = self._body.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._checkboxes: dict = {}
        needle = self._search.strip().casefold() if apply_search else ""
        sections = [(title, [t for t in tags if needle in t.casefold()]) for title, tags in self._ordered_tags()]
        if not any(tags for _t, tags in sections):
            label = QLabel("(no filters yet)" if not needle else "(no matching filters)")
            label.setStyleSheet("color: gray;")
            self._body.addWidget(label)

        def make_checkbox(tag: str, target_layout: QVBoxLayout) -> None:
            leading_icon = filter_icon(tag, self._tag_icon_paths.get(tag), 64, self._icon_styles)
            checkbox = CustomCheckBox(tag, leading_icon=leading_icon)
            checkbox.setChecked(all(tag in v.tags for v in self._videos))
            checkbox.toggled.connect(lambda checked, t=tag: self._toggle(t, checked))
            target_layout.addWidget(checkbox)
            self._checkboxes[tag] = checkbox

        for title, tags in sections:
            if not tags:
                continue
            if title is None:
                for tag in tags:
                    make_checkbox(tag, self._body)
            else:
                group = CustomGroupBox(title)
                group_layout = group.make_layout(QVBoxLayout)
                for tag in tags:
                    make_checkbox(tag, group_layout)
                self._body.addWidget(group)
        self._body.addStretch(1)

    def _on_search(self, text: str) -> None:
        self._search = text
        self._fill_body()

    def _on_sort(self, _index: int) -> None:
        self._sort = self.sort_combo.currentData() or ""
        self._fill_body()
        try:                                   # remembered for next time
            settings = config_module.load()
            settings.filter_display.add_menu_sort = self._sort
            config_module.save(settings)
        except Exception:  # noqa: BLE001
            pass

    def _toggle_first_match(self) -> None:
        """Enter in the search box ticks / unticks the first filter shown."""
        if self._checkboxes:
            box = next(iter(self._checkboxes.values()))
            box.setChecked(not box.isChecked())

    def _toggle(self, tag: str, checked: bool) -> None:
        for vid in self._video_ids:
            if checked:
                library.add_tag_to_video(vid, tag, user_edit=True)
            else:
                library.remove_tag_from_video(vid, tag, user_edit=True)
        self._videos = [library.get_video(v) for v in self._video_ids]
        self.tags_changed.emit()

    def _create_new_filter(self) -> None:
        from .add_filter_dialog import AddFilterDialog
        dialog = AddFilterDialog(library.all_categories(), parent=self.window())
        if dialog.exec() != QDialog.Accepted:
            return
        name, category_id = dialog.result_values()
        if not name:
            return
        # Same as the Editor's Add Filter: create it and apply it to the
        # clip being viewed (the Editor asks; the previewer applies,
        # since adding a filter from a clip's own panel almost always
        # means "this clip needs it").
        for vid in self._video_ids:
            library.add_tag_to_video(vid, name, user_edit=True)
        if category_id is not None:
            tag_id = next((tid for tid, tname in library.all_tags_with_ids() if tname == name), None)
            if tag_id is not None:
                library.set_tag_category(tag_id, category_id)
        self._build()
        self.tags_changed.emit()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = self._appearance.rounded_corner_radius if self._appearance.rounded_corners_enabled else 12
        pen = painter.pen()
        pen.setColor(self._theme.accent())
        pen.setWidthF(2)
        painter.setPen(pen)
        path = rounded_rect_path(rect, radius) if radius else None
        if path is not None:
            painter.fillPath(path, self._theme.library_background())
            painter.drawPath(path)
        else:
            painter.fillRect(rect, self._theme.library_background())
            painter.drawRect(rect)
        painter.end()


# ---------------------------------------------------------------- anywhere in the app

class _OutsideClickCloser(QObject):
    """Closes an open panel on a click outside it (in its own window -- a
    dialog it opened, such as Add Filter, is another window and doesn't
    count) or on Escape. A click on the button that opened it just closes it
    (instead of closing and opening again)."""

    def __init__(self, panel: PreviewFiltersPanel, anchor):
        super().__init__(panel)
        self.panel, self.anchor = panel, anchor

    def eventFilter(self, obj, event) -> bool:
        t = event.type()
        panel = self.panel
        if t == QEvent.KeyPress and event.key() == Qt.Key_Escape and panel.isVisible():
            close_filters_panel()
            return True
        if t != QEvent.MouseButtonPress or not isinstance(obj, QWidget):
            return False
        try:
            if obj.window() is not panel.window():
                return False
            if obj is panel or panel.isAncestorOf(obj):
                return False
            on_anchor = self.anchor is not None and (obj is self.anchor or self.anchor.isAncestorOf(obj))
        except RuntimeError:
            on_anchor = False
        close_filters_panel()
        return on_anchor


_open: "dict" = {}


def close_filters_panel() -> None:
    panel = _open.pop("panel", None)
    closer = _open.pop("closer", None)
    from PySide6.QtWidgets import QApplication
    if closer is not None:
        QApplication.instance().removeEventFilter(closer)
    if panel is not None:
        try:
            panel.hide()
            panel.deleteLater()
        except RuntimeError:
            pass


def open_filters_panel(anchor: QWidget, video_ids, on_changed=None, at: "QPoint | None" = None) -> PreviewFiltersPanel:
    """The filters panel for `video_ids`, inside `anchor`'s window, under
    `anchor` (or at the global point `at`). One at a time. `on_changed` runs
    after every change (the Library page's refresh, typically)."""
    from PySide6.QtWidgets import QApplication
    close_filters_panel()
    host = anchor.window()
    panel = PreviewFiltersPanel(set(video_ids), parent=host)
    if on_changed is not None:
        panel.tags_changed.connect(on_changed)
    panel.close_requested.connect(close_filters_panel)
    panel.adjustSize()
    if at is not None:
        pos = host.mapFromGlobal(at)
    else:
        bottom_left = anchor.mapTo(host, QPoint(0, anchor.height()))
        pos = QPoint(bottom_left.x(), bottom_left.y() + 6)
        if pos.y() + panel.height() > host.height() - 8:          # no room below: above it
            pos.setY(anchor.mapTo(host, QPoint(0, 0)).y() - panel.height() - 6)
    x = max(8, min(pos.x(), host.width() - panel.width() - 8))
    y = max(8, min(pos.y(), host.height() - panel.height() - 8))
    panel.move(x, y)
    panel.show()
    panel.raise_()
    closer = _OutsideClickCloser(panel, anchor if at is None else None)
    QApplication.instance().installEventFilter(closer)
    _open.update(panel=panel, closer=closer)
    return panel


def open_panel() -> "PreviewFiltersPanel | None":
    panel = _open.get("panel")
    try:
        return panel if panel is not None and panel.isVisible() else None
    except RuntimeError:
        return None
