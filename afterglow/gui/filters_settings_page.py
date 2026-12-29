"""
Settings > Filters: everything about how tags/filters are displayed and
auto-applied, split from the main SettingsPage (settings_page.py) since
it's a self-contained cluster of controls with its own save/load needs.

Three groups:
  - Tag icons: assign/clear an icon per tag, and rename a tag (moved
    here from a right-click-in-the-dropdown interaction -- see this
    module's note on FilterCheckBox in library_page.py for why).
  - Display: the three global display toggles/dropdown that control how
    those icons (and filter names) show up above library thumbnails.
  - Auto Add Filter: rules that auto-tag newly captured clips based on
    which application is open/focused at capture time (see
    autofilter.py for the detection side; this page only edits the
    rule list itself).
  - Storage: Storage Filters -- which folder clips with a given filter are
    kept in (see storage.py for the moving side).
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QComboBox, QScrollArea, QFrame, QLineEdit,
    QFormLayout, QToolButton,
    QMenu, QWidgetAction, QDialog, QButtonGroup, QStackedWidget,
)
from PySide6.QtCore import Qt, QObject, Signal
from PySide6.QtGui import QColor, QPixmap, QPainter, QPen
from pathlib import Path

from .. import library
from .. import config as config_module
from .. import autofilter
from .custom_line_edit import CustomLineEdit
from .custom_group_box import CustomGroupBox
from .custom_combo_style import combo_box_stylesheet
from .smooth_scroll_area import SmoothScrollArea
from .custom_button import CustomButton
from .custom_combo_box import CustomComboBox, paint_dropdown_field
from .custom_checkbox import CustomCheckBox
from .themed_dialogs import get_color, get_open_file_name, get_text, get_existing_directory
from .custom_message_dialog import ask_confirm
from .themed_frame import ThemedFrame
from .filter_icons import (IconStyles, SHAPE_LABELS, default_background, filter_icon, parse_tint, tint_text,
                           parse_glow, glow_key)
from .themed_dialogs import ThemedDialog
from .custom_spinbox import CustomSpinBox
from .custom_message_dialog import show_message

_ICON_LOCATIONS = [
    ("Above", "above"),
    ("Below", "below"),
    ("Vertical Tiling Left", "vtile_left"),
    ("Vertical Tiling Right", "vtile_right"),
]

_NEW_CATEGORY_DATA = "__new_category__"


def _notify_filter_display_changed(widget) -> None:
    """Ask the Library to redraw its cards: a filter's icon / outline colour
    is part of every card that has the filter."""
    win = widget.window()
    page = getattr(win, "library_page", None)
    if page is not None:
        try:
            page.refresh()
        except Exception:  # noqa: BLE001
            pass


class GlowDialog(ThemedDialog):
    """A filter icon's Glow (bright parts glow in their own colours) and
    Backglow (a blurred, single-colour silhouette behind it), with a live preview."""

    def __init__(self, row: "_TagIconRow", parent=None):
        super().__init__(f"Glow: {row.tag_name}", parent)
        self._row = row
        g = parse_glow(row.icon_glow)
        self.preview = QLabel()
        self.preview.setFixedSize(112, 112)
        self.preview.setAlignment(Qt.AlignCenter)
        self.lay.addWidget(self.preview, alignment=Qt.AlignHCenter)
        form = QFormLayout()
        self.glow_spin = CustomSpinBox()
        self.glow_spin.setRange(0, 100)
        self.glow_spin.setSuffix(" %")
        self.glow_spin.setValue(g["glow"])
        self.glow_spin.setToolTip("The bright parts of the icon (after its Color) glow in their own colours. 0 = off")
        form.addRow(self.label("Glow:"), self.glow_spin)
        self.over_check = CustomCheckBox()
        self.over_check.setChecked(g["over"])
        self.over_check.setToolTip("The glow spreads across the icon itself too (off: mostly around it, "
                                   "keeping the icon's own colours)")
        form.addRow(self.label("Glow Over the Icon:"), self.over_check)
        back_row = QHBoxLayout()
        self.back_edit = CustomLineEdit(tint_text(g["back"]))
        self.back_edit.setPlaceholderText("off")
        self.back_edit.setToolTip("Backglow: the icon's shape in this colour, blurred, behind it. "
                                  "R, G, B (0-255) or a hex code; empty = off")
        back_row.addWidget(self.back_edit, 1)
        pick = CustomButton("Color...")
        pick.clicked.connect(self._pick_back)
        back_row.addWidget(pick)
        form.addRow(self.label("Backglow Color:"), back_row)
        self.back_spin = CustomSpinBox()
        self.back_spin.setRange(0, 100)
        self.back_spin.setSuffix(" %")
        self.back_spin.setValue(g["back_amt"])
        form.addRow(self.label("Backglow Strength:"), self.back_spin)
        self.lay.addLayout(form)
        row_l, _ok = self.button_row("OK")
        self.lay.addLayout(row_l)
        self.glow_spin.valueChanged.connect(self._update)
        self.back_spin.valueChanged.connect(self._update)
        self.back_edit.textChanged.connect(self._update)
        self.over_check.toggled.connect(self._update)
        self.setMinimumWidth(360)
        self._update()

    def value(self) -> dict:
        back = parse_tint(self.back_edit.text()) or ""
        return {"glow": self.glow_spin.value(), "back": back, "back_amt": self.back_spin.value(),
                "over": self.over_check.isChecked()}

    def _pick_back(self) -> None:
        current = QColor(parse_tint(self.back_edit.text()) or "#ffffff")
        color = get_color(current, self, "Choose Backglow Color")
        if color.isValid():
            self.back_edit.setText(tint_text(color.name()))

    def _update(self) -> None:
        r = self._row
        styles = IconStyles(r.crop_all, {r.tag_name: (r.icon_shape, r.icon_bg)},
                            {r.tag_name: r.icon_tint} if r.icon_tint else {}, {r.tag_name: self.value()})
        pm = filter_icon(r.tag_name, r.icon_path, 104, styles)
        if pm is not None:
            self.preview.setPixmap(pm)
        else:
            self.preview.setText("(no icon)")


class _TagIconRow(QFrame):
    def __init__(self, tag_id: int, tag_name: str, icon_path: str | None,
                 category_id: int | None, categories: list[tuple[int, str]],
                 outline_color: str | None = None, icon_shape: str = "", icon_bg: str = "",
                 crop_all: str = "", is_folder: bool = False, icon_tint: str = "", icon_glow: str = "",
                 parent=None):
        super().__init__(parent)
        self.tag_id = tag_id
        self.tag_name = tag_name
        self.icon_path = icon_path or ""
        self.outline_color = outline_color or ""
        self.icon_shape = icon_shape or ""
        self.icon_bg = icon_bg or ""
        self.crop_all = crop_all or ""
        self.icon_tint = icon_tint or ""
        self.icon_glow = icon_glow or ""

        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        self._row = row

        self.name_label = QLabel(tag_name)
        row.addWidget(self.name_label, stretch=1)

        self.category_combo = CustomComboBox()
        self.category_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        self._populate_category_combo(categories, category_id)
        self.category_combo.currentIndexChanged.connect(self._on_category_changed)
        row.addWidget(self.category_combo)

        self.icon_thumb = QLabel()
        self.icon_thumb.setToolTip("How this filter's icon shows on clips")
        self.icon_thumb.setFixedSize(28, 28)
        self.icon_thumb.setAlignment(Qt.AlignCenter)
        row.addWidget(self.icon_thumb)

        self.icon_preview = QLabel(self._icon_summary())
        self.icon_preview.setStyleSheet("color: gray;")
        row.addWidget(self.icon_preview)
        self._update_icon_thumb()

        set_icon_btn = CustomButton("Set Icon...")
        set_icon_btn.clicked.connect(self._browse_icon)
        row.addWidget(set_icon_btn)

        clear_btn = CustomButton("Clear Icon")
        clear_btn.clicked.connect(self._clear_icon)
        row.addWidget(clear_btn)

        # Filter Outline's per-tag color override (Settings > General
        # for the global default/toggle) -- empty means "use the
        # global default", same convention as icon_path above.
        self.outline_color_edit = CustomLineEdit(self.outline_color)
        self.outline_color_edit.setPlaceholderText("(default)")
        self.outline_color_edit.setMaxLength(9)
        self.outline_color_edit.setFixedWidth(80)
        self.outline_color_edit.editingFinished.connect(self._store_outline_color)
        row.addWidget(self.outline_color_edit)
        outline_pick_btn = CustomButton("Outline...")
        outline_pick_btn.clicked.connect(self._pick_outline_color)
        row.addWidget(outline_pick_btn)

        # Color: the icon's red / green / blue multiplied by these (0-255 each):
        # 0, 0, 125 keeps only blue, at about half its brightness
        self.tint_edit = CustomLineEdit(tint_text(self.icon_tint))
        self.tint_edit.setPlaceholderText("Color: off")
        self.tint_edit.setFixedWidth(100)
        self.tint_edit.setToolTip("Color: each pixel's red, green and blue are multiplied by these (0-255 each).\n"
                                  "255, 255, 255 = unchanged; 0, 0, 125 = only blue, at half brightness.\n"
                                  "Empty = off. A hex code works too.")
        self.tint_edit.editingFinished.connect(self._store_tint)
        row.addWidget(self.tint_edit)
        tint_pick_btn = CustomButton("Color...")
        tint_pick_btn.clicked.connect(self._pick_tint)
        row.addWidget(tint_pick_btn)
        self.glow_btn = CustomButton("Glow...")
        self.glow_btn.setToolTip("Glow (bright parts glow) and Backglow (a blurred colour halo behind the icon)")
        self.glow_btn.clicked.connect(self._edit_glow)
        row.addWidget(self.glow_btn)
        self._update_glow_button()

        # Auto-crop the icon to a shape (gui/filter_icons.py). With "Crop All
        # Filter Icons" on, that shape wins and this box shows it, disabled --
        # and the background controls appear instead.
        self.shape_combo = CustomComboBox()
        self.shape_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        for label, value in SHAPE_LABELS:
            self.shape_combo.addItem(f"Crop: {label}", value)
        self.shape_combo.setToolTip("Auto-crop this filter's icon to a shape")
        self.shape_combo.currentIndexChanged.connect(self._store_shape)
        row.addWidget(self.shape_combo)

        self.bg_edit = CustomLineEdit(self.icon_bg)
        self.bg_edit.setMaxLength(9)
        self.bg_edit.setFixedWidth(80)
        self.bg_edit.setToolTip("Background inside the shape (empty = the opposite of the icon's most common colour)")
        self.bg_edit.editingFinished.connect(self._store_background)
        row.addWidget(self.bg_edit)
        self.bg_pick_btn = CustomButton("Background...")
        self.bg_pick_btn.clicked.connect(self._pick_background)
        row.addWidget(self.bg_pick_btn)
        self.set_crop_all(self.crop_all, refresh=False)
        self._update_bg_placeholder()

        # Clip Folder: the Library bundles this filter's clips into one folder card
        self.folder_check = CustomCheckBox("Clip Folder")
        self.folder_check.setChecked(bool(is_folder))
        self.folder_check.setToolTip("Bundle every clip with this filter into one folder in the Library")
        self.folder_check.toggled.connect(self._store_folder)
        row.addWidget(self.folder_check)

        rename_btn = CustomButton("Rename")
        rename_btn.clicked.connect(self._rename)
        row.addWidget(rename_btn)
        row.addStretch(0)   # takes the spare width instead of the name with Controls on the Left

    def set_controls_left(self, on: bool, name_width: int = 0) -> None:
        """Controls on the Left: the name gets a fixed column (the longest name, so
        every row's controls line up) and the spare width goes after the controls."""
        last = self._row.count() - 1
        self._row.setStretch(0, 0 if on else 1)
        self._row.setStretch(last, 1 if on else 0)
        self.name_label.setFixedWidth(name_width) if on and name_width > 0 else (
            self.name_label.setMinimumWidth(0), self.name_label.setMaximumWidth(16777215))

    def _store_folder(self, on: bool) -> None:
        library.set_tag_folder(self.tag_id, on)
        _notify_filter_display_changed(self)

    def _populate_category_combo(self, categories: list[tuple[int, str]], selected_id: int | None) -> None:
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem("(no category)", None)
        for cat_id, cat_name in categories:
            self.category_combo.addItem(cat_name, cat_id)
        self.category_combo.addItem("+ New Category...", _NEW_CATEGORY_DATA)
        index = self.category_combo.findData(selected_id)
        self.category_combo.setCurrentIndex(index if index >= 0 else 0)
        self.category_combo.blockSignals(False)

    def _on_category_changed(self, _index: int) -> None:
        data = self.category_combo.currentData()
        if data == _NEW_CATEGORY_DATA:
            name, ok = get_text(self, "New Category", "Category name:")
            name = name.strip()
            if not ok or not name:
                # Revert to "(no category)" rather than leaving the
                # "+ New Category..." entry selected.
                self.category_combo.setCurrentIndex(0)
                return
            new_id = library.create_category(name)
            library.set_tag_category(self.tag_id, new_id)
            self._populate_category_combo(library.all_categories(), new_id)
        else:
            library.set_tag_category(self.tag_id, data)

    def _icon_summary(self) -> str:
        return self.icon_path.rsplit("/", 1)[-1] if self.icon_path else "(no icon)"

    def _styles(self) -> IconStyles:
        return IconStyles(self.crop_all, {self.tag_name: (self.icon_shape, self.icon_bg)},
                          {self.tag_name: self.icon_tint} if self.icon_tint else {},
                          {self.tag_name: self.icon_glow} if self.icon_glow else {})

    def _update_glow_button(self) -> None:
        self.glow_btn.setText("Glow: On" if glow_key(self.icon_glow) else "Glow...")

    def _edit_glow(self) -> None:
        dlg = GlowDialog(self, self)
        if dlg.exec() != QDialog.Accepted:
            return
        g = dlg.value()
        self.store_glow(g)

    def store_glow(self, g: dict) -> None:
        library.set_tag_icon_glow(self.tag_id, g)
        self.icon_glow = library.tag_icon_glows().get(self.tag_name, "")
        self._update_glow_button()
        self._update_icon_thumb()
        _notify_filter_display_changed(self)

    def _store_tint(self) -> None:
        value = parse_tint(self.tint_edit.text())
        if value is None:
            return                       # not a colour (yet): kept in the box, not stored
        self.icon_tint = value
        self.tint_edit.setText(tint_text(value))
        library.set_tag_icon_tint(self.tag_id, value or None)
        self._update_icon_thumb()
        _notify_filter_display_changed(self)

    def _pick_tint(self) -> None:
        current = QColor(self.icon_tint) if self.icon_tint else QColor("#ffffff")
        color = get_color(current, self, "Choose Icon Color")
        if color.isValid():
            self.tint_edit.setText(tint_text(color.name()))
            self._store_tint()

    def _update_icon_thumb(self) -> None:
        """A real preview of the icon as cards show it (cropped to its shape,
        on its background) -- the filename alone doesn't show what it looks like."""
        pixmap = filter_icon(self.tag_name, self.icon_path, 28, self._styles())
        if pixmap is not None:
            self.icon_thumb.setPixmap(pixmap)
        else:
            self.icon_thumb.clear()
        self._update_bg_placeholder()

    def _update_bg_placeholder(self) -> None:
        if hasattr(self, "bg_edit"):
            if self.icon_path and Path(self.icon_path).exists():
                self.bg_edit.setPlaceholderText(f"auto {default_background(self.icon_path).name()}")
            else:
                self.bg_edit.setPlaceholderText("(auto)")

    def set_crop_all(self, shape: str, refresh: bool = True) -> None:
        """Settings > Filters > Display > Crop All Filter Icons changed."""
        self.crop_all = shape or ""
        self.shape_combo.blockSignals(True)
        index = self.shape_combo.findData(self.crop_all or self.icon_shape)
        self.shape_combo.setCurrentIndex(index if index >= 0 else 0)
        self.shape_combo.blockSignals(False)
        self.shape_combo.setEnabled(not self.crop_all)
        self.shape_combo.setToolTip("Set for every filter by Crop All Filter Icons" if self.crop_all
                                    else "Auto-crop this filter's icon to a shape")
        self.bg_edit.setVisible(bool(self.crop_all))
        self.bg_pick_btn.setVisible(bool(self.crop_all))
        if refresh:
            self._update_icon_thumb()

    def _store_shape(self) -> None:
        if self.crop_all:
            return
        self.icon_shape = self.shape_combo.currentData() or ""
        library.set_tag_icon_shape(self.tag_id, self.icon_shape or None)
        self._update_icon_thumb()
        _notify_filter_display_changed(self)

    def _store_background(self) -> None:
        text = self.bg_edit.text().strip()
        if text and not QColor(text).isValid():
            return
        self.icon_bg = text
        library.set_tag_icon_background(self.tag_id, text or None)
        self._update_icon_thumb()
        _notify_filter_display_changed(self)

    def _pick_background(self) -> None:
        current = QColor(self.bg_edit.text().strip())
        if not current.isValid():
            current = default_background(self.icon_path) if self.icon_path else QColor("#808080")
        color = get_color(current, self, "Choose Icon Background")
        if color.isValid():
            self.bg_edit.setText(color.name())
            self._store_background()

    def paintEvent(self, event) -> None:
        # A dividing line under each filter, so one filter's controls are
        # easy to follow across the row.
        super().paintEvent(event)
        a = config_module.load_readonly().appearance
        color = QColor(a.card_text_color) if QColor(a.card_text_color).isValid() else QColor("#888888")
        color.setAlpha(90)
        p = QPainter(self)
        p.setPen(QPen(color, 1))
        y = self.height() - 1
        p.drawLine(2, y, self.width() - 2, y)
        p.end()

    def _browse_icon(self) -> None:
        path, _ = get_open_file_name(
            self, "Choose Icon", "", "Images (*.png *.jpg *.jpeg *.svg *.ico);;All Files (*)"
        )
        if path:
            self.icon_path = path
            self.icon_preview.setText(self._icon_summary())
            self._update_icon_thumb()
            self._store_icon()

    def _clear_icon(self) -> None:
        self.icon_path = ""
        self.icon_preview.setText(self._icon_summary())
        self._update_icon_thumb()
        self._store_icon()

    # Each row writes its own changes to the library straight away. They used
    # to be written only by the Settings page's auto-save -- but this page
    # rebuilds its rows every time Settings is opened (refresh_dynamic_lists),
    # and the rebuilt rows' buttons were never connected to the auto-save, so
    # an icon picked after the first visit showed in the row and was then lost
    # ("adding filter pictures doesn't save anymore").
    def _store_icon(self) -> None:
        library.set_tag_icon(self.tag_id, self.icon_path or None)
        _notify_filter_display_changed(self)

    def _store_outline_color(self) -> None:
        text = self.outline_color_edit.text().strip()
        if text and not QColor(text).isValid():
            return                       # an unfinished / invalid colour: kept in the box, not stored
        library.set_tag_outline_color(self.tag_id, text or None)
        _notify_filter_display_changed(self)

    def _pick_outline_color(self) -> None:
        current = QColor(self.outline_color_edit.text().strip())
        if not current.isValid():
            current = QColor("#3669a0")
        color = get_color(current, self, "Choose Outline Color")
        if color.isValid():
            self.outline_color_edit.setText(color.name())
            self._store_outline_color()

    def _rename(self) -> None:
        new_name, ok = get_text(self, "Rename Filter", "Filter name:", text=self.tag_name)
        new_name = new_name.strip()
        if not ok or not new_name or new_name == self.tag_name:
            return
        try:
            library.rename_tag(self.tag_id, new_name)
        except library.LibraryError as e:
            show_message(self, "Rename Failed", str(e))
            return
        self.tag_name = new_name
        self.name_label.setText(new_name)
        page = self.parent()
        while page is not None and not hasattr(page, "_apply_controls_left"):
            page = page.parent()
        if page is not None:
            page._apply_controls_left()   # a longer name widens the name column


class _MultiFilterSelectButton(QToolButton):
    """A dropdown of every existing filter, each with its own checkbox,
    letting an Auto Add Filter rule apply several filters at once (the
    "filter(s) of choice" for that rule) -- replaces a single free-text
    filter-name field."""

    def __init__(self, selected: list[str], parent=None):
        super().__init__(parent)
        self.setPopupMode(QToolButton.InstantPopup)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False
        self._selected: list[str] = list(selected)
        self.refresh_options()

    def refresh_options(self) -> None:
        from .video_card import _menu_stylesheet
        menu = QMenu(self)
        menu.setStyleSheet(_menu_stylesheet(config_module.load_readonly().appearance))
        all_tags = library.all_known_tags()
        if not all_tags:
            action = menu.addAction("(no filters yet)")
            action.setEnabled(False)
        for tag in all_tags:
            checkbox = CustomCheckBox(tag, menu)
            checkbox.setChecked(tag in self._selected)
            checkbox.toggled.connect(lambda checked, t=tag: self._toggle(t, checked))
            action = QWidgetAction(menu)
            action.setDefaultWidget(checkbox)
            menu.addAction(action)
        self.setMenu(menu)
        self._update_text()

    def _toggle(self, tag: str, checked: bool) -> None:
        if checked and tag not in self._selected:
            self._selected.append(tag)
        elif not checked and tag in self._selected:
            self._selected.remove(tag)
        self._update_text()

    def _update_text(self) -> None:
        self.setText(", ".join(self._selected) if self._selected else "Choose filter(s)...")

    # Drawn as the same dropdown field as CustomComboBox rather than a
    # native tool button with a menu arrow.
    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        from PySide6.QtGui import QPainter
        p = QPainter(self)
        paint_dropdown_field(p, self, self.text(), open_=self.isDown(),
                             hover=getattr(self, "_hover", False), focused=self.hasFocus())
        p.end()

    def sizeHint(self):
        s = super().sizeHint()
        s.setHeight(max(s.height(), 30))
        return s

    @property
    def selected_tags(self) -> list[str]:
        return list(self._selected)


class _AutoFilterRow(ThemedFrame):
    def __init__(self, tag_names: list[str] | None = None, app_match: str = "",
                 mode: str = "open", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)

        self.filter_select = _MultiFilterSelectButton(tag_names or [])
        row.addWidget(self.filter_select, stretch=1)

        # Editable combo, not a plain text field: it doubles as a
        # dropdown of currently-running process names (so a match
        # string can be picked with a click instead of typed blind) and
        # a normal typable box, since the app you want to match might
        # not be running yet when this row is being set up.
        self.app_combo = CustomComboBox()
        self.app_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        self.app_combo.setEditable(True)
        self.app_combo.setPlaceholderText("App/process name match")
        self._refresh_running_apps(keep_text=app_match)
        row.addWidget(self.app_combo, stretch=1)

        refresh_apps_btn = CustomButton("\u21bb")  # "↻"
        refresh_apps_btn.setToolTip("Refresh running app list")
        refresh_apps_btn.setFixedWidth(28)
        refresh_apps_btn.clicked.connect(lambda: self._refresh_running_apps())
        row.addWidget(refresh_apps_btn)

        self.mode_combo = CustomComboBox()
        self.mode_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        self.mode_combo.addItem("While app is open", "open")
        self.mode_combo.addItem("Only while app is focused", "focused")
        index = self.mode_combo.findData(mode)
        self.mode_combo.setCurrentIndex(index if index >= 0 else 0)
        row.addWidget(self.mode_combo)

        self.remove_btn = CustomButton("Remove")
        row.addWidget(self.remove_btn)

    def _refresh_running_apps(self, keep_text: str | None = None) -> None:
        current_text = keep_text if keep_text is not None else self.app_combo.currentText()
        self.app_combo.clear()
        self.app_combo.addItems(autofilter.list_running_process_display_names())
        self.app_combo.setCurrentText(current_text)  # still typable -- doesn't have to match a list entry

    def to_rule(self) -> config_module.AutoFilterRule:
        return config_module.AutoFilterRule(
            tag_names=self.filter_select.selected_tags,
            app_match=self.app_combo.currentText().strip(),
            mode=self.mode_combo.currentData(),
        )


class _StorageRuleRow(ThemedFrame):
    """One Storage Filters rule: a filter, the folder its clips are kept in,
    and its place in the priority order (first match wins)."""

    def __init__(self, tag_name: str = "", folder: str = "", parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 4, 4, 4)

        self.filter_combo = CustomComboBox()
        self.filter_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        self.filter_combo.setMinimumWidth(160)
        self.refresh_options(tag_name)
        row.addWidget(self.filter_combo, stretch=1)

        # Read-only: set with Browse..., so a half-typed path is never saved
        # (and never used to move clips) while autosave runs.
        self.folder_edit = CustomLineEdit(folder)
        self.folder_edit.setReadOnly(True)
        self.folder_edit.setPlaceholderText("Choose a folder...")
        row.addWidget(self.folder_edit, stretch=2)

        self.browse_btn = CustomButton("Browse...")
        self.browse_btn.clicked.connect(self._browse)
        row.addWidget(self.browse_btn)

        self.up_btn = CustomButton("\u25b2")       # ▲
        self.up_btn.setToolTip("Higher priority")
        self.up_btn.setFixedWidth(30)
        row.addWidget(self.up_btn)
        self.down_btn = CustomButton("\u25bc")     # ▼
        self.down_btn.setToolTip("Lower priority")
        self.down_btn.setFixedWidth(30)
        row.addWidget(self.down_btn)

        self.remove_btn = CustomButton("Remove")
        row.addWidget(self.remove_btn)

    def refresh_options(self, keep: "str | None" = None) -> None:
        current = keep if keep is not None else self.tag_name
        self.filter_combo.blockSignals(True)
        self.filter_combo.clear()
        self.filter_combo.addItem("Choose a filter...", "")
        # not filters: the clip's edited mark (storage.EDITED / UNEDITED)
        from .. import storage as _storage
        for key, label in _storage.SPECIAL_LABELS.items():
            self.filter_combo.addItem(f"{label} (any clip that is {label.lower()})", key)
        names = library.all_known_tags()
        if current and current not in names and current not in _storage.SPECIAL_LABELS:
            names = [current] + names          # a rule for a filter that doesn't exist (yet)
        for name in names:
            self.filter_combo.addItem(name, name)
        index = self.filter_combo.findData(current or "")
        self.filter_combo.setCurrentIndex(index if index >= 0 else 0)
        self.filter_combo.blockSignals(False)

    @property
    def tag_name(self) -> str:
        return self.filter_combo.currentData() or ""

    def _browse(self) -> None:
        start = self.folder_edit.text() or str(config_module.load_readonly().clips_path())
        chosen = get_existing_directory(self, "Choose Storage Folder", start)
        if chosen:
            self.folder_edit.setText(chosen)

    def to_rule(self) -> config_module.StorageRule:
        return config_module.StorageRule(tag_name=self.tag_name, folder=self.folder_edit.text().strip())


class _MoveSignals(QObject):
    progress = Signal(int, int)
    finished = Signal(int)


class FiltersSettingsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._settings = config_module.load()
        self._tag_rows: list[_TagIconRow] = []
        self._auto_rows: list[_AutoFilterRow] = []
        self._storage_rows: list[_StorageRuleRow] = []

        outer = QVBoxLayout(self)

        # Same CustomButton + QStackedWidget tab pattern SettingsPage's
        # own top-level tabs already use, replacing the native
        # QTabWidget this used to be -- "filter page headers (Filters &
        # Auto Add Filters)" reported directly as one of the few
        # remaining non-custom things in Settings.
        TAB_BUTTON_SPACING = 12
        self._filters_stack = QStackedWidget()
        tab_button_group = QButtonGroup(self)
        tab_button_group.setExclusive(True)
        tab_header = QHBoxLayout()
        tab_header.setSpacing(0)

        def _add_tab(label: str, page: QWidget) -> None:
            index = self._filters_stack.count()
            self._filters_stack.addWidget(page)
            btn = CustomButton(label)
            btn.setCheckable(True)
            btn.setMinimumHeight(36)
            tab_button_group.addButton(btn, index)
            if tab_header.count() > 0:
                tab_header.addSpacing(TAB_BUTTON_SPACING)
            tab_header.addWidget(btn)
            if index == 0:
                btn.setChecked(True)

        tab_button_group.idClicked.connect(self._filters_stack.setCurrentIndex)

        _add_tab("Filters", self._build_filters_tab())
        _add_tab("Auto Add Filter", self._build_auto_filter_tab())
        _add_tab("Storage", self._build_storage_tab())

        tab_header.addStretch(1)
        outer.addLayout(tab_header)
        outer.addWidget(self._filters_stack, stretch=1)

    # ------------------------------------------------------------ Filters tab

    def _build_filters_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        display_group = CustomGroupBox("Display")
        form = display_group.make_layout(QFormLayout)

        self.show_names_check = CustomCheckBox()
        self.show_names_check.setChecked(self._settings.filter_display.show_filter_names)
        form.addRow("Show Filter Names under Clips:", self.show_names_check)

        self.show_icons_check = CustomCheckBox()
        self.show_icons_check.setChecked(self._settings.filter_display.show_filter_icons)
        form.addRow("Show Filter Icons:", self.show_icons_check)

        self.icon_location_combo = CustomComboBox()
        self.icon_location_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        for label, value in _ICON_LOCATIONS:
            self.icon_location_combo.addItem(label, value)
        index = self.icon_location_combo.findData(self._settings.filter_display.filter_icon_location)
        self.icon_location_combo.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Filter Icons Location:", self.icon_location_combo)

        self.crop_all_combo = CustomComboBox()
        self.crop_all_combo.setStyleSheet(combo_box_stylesheet(config_module.load_readonly().appearance))
        self.crop_all_combo.addItem("Off (each filter's own crop)", "")
        for label, value in SHAPE_LABELS[1:]:
            self.crop_all_combo.addItem(label, value)
        index = self.crop_all_combo.findData(getattr(self._settings.filter_display, "crop_all_icons", ""))
        self.crop_all_combo.setCurrentIndex(index if index >= 0 else 0)
        self.crop_all_combo.setToolTip("Auto-crop every filter icon to one shape; each filter then gets a "
                                       "background colour inside it")
        self.crop_all_combo.currentIndexChanged.connect(self._on_crop_all_changed)
        form.addRow("Crop All Filter Icons:", self.crop_all_combo)

        self.controls_left_check = CustomCheckBox()
        self.controls_left_check.setChecked(getattr(self._settings.filter_display, "controls_left", True))
        self.controls_left_check.setToolTip("Each filter's buttons sit right after its name instead of at the "
                                            "far right of the window")
        self.controls_left_check.toggled.connect(lambda _on: self._apply_controls_left())
        form.addRow("Controls on the Left:", self.controls_left_check)

        layout.addWidget(display_group)

        icons_group = CustomGroupBox("Tag Icons")
        icons_layout = icons_group.make_layout(QVBoxLayout)

        add_new_btn = CustomButton("+ Add New")
        add_new_btn.clicked.connect(self._add_new_tag)
        icons_layout.addWidget(add_new_btn)

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        rows_container = QWidget()
        self.rows_layout = QVBoxLayout(rows_container)
        self.rows_layout.addStretch(1)
        scroll.setWidget(rows_container)
        icons_layout.addWidget(scroll, stretch=1)
        layout.addWidget(icons_group, stretch=1)

        self._reload_tag_rows()
        return page

    def _apply_controls_left(self) -> None:
        on = self.controls_left_check.isChecked() if hasattr(self, "controls_left_check") else True
        width = 0
        for row in self._tag_rows:
            width = max(width, row.name_label.sizeHint().width())
        for row in self._tag_rows:
            row.set_controls_left(on, width + 12)

    def _on_crop_all_changed(self, _index: int) -> None:
        shape = self.crop_all_combo.currentData() or ""
        for row in self._tag_rows:
            row.set_crop_all(shape)

    def _add_new_tag(self) -> None:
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
                self._reload_tag_rows()

    @staticmethod
    def _tags_stamp():
        try:
            return (tuple(library.all_tags_with_ids()), tuple(sorted(library.tag_icons().items())),
                    tuple(sorted(library.tag_outline_colors().items())),
                    tuple(sorted(library.tag_icon_styles().items())),
                    tuple(sorted(library.tag_icon_tints().items())),
                    tuple(sorted(library.tag_icon_glows().items())),
                    tuple(sorted(library.tag_category_ids().items())), tuple(library.all_categories()), tuple(library.folder_names()))
        except Exception:  # noqa: BLE001
            return None

    def _reload_tag_rows(self) -> None:
        self._tag_rows_stamp = self._tags_stamp()
        for row in self._tag_rows:
            row.setParent(None)
            row.deleteLater()
        self._tag_rows = []
        icons = library.tag_icons()
        outline_colors = library.tag_outline_colors()
        styles = library.tag_icon_styles()
        tints = library.tag_icon_tints()
        glows = library.tag_icon_glows()
        category_ids = library.tag_category_ids()
        categories = library.all_categories()
        crop_all = self.crop_all_combo.currentData() or "" if hasattr(self, "crop_all_combo") else ""
        folders = {f.lower() for f in library.folder_names()}
        for tag_id, tag_name in library.all_tags_with_ids():
            shape, bg = styles.get(tag_name, ("", ""))
            row = _TagIconRow(
                tag_id, tag_name, icons.get(tag_name), category_ids.get(tag_id), categories,
                outline_color=outline_colors.get(tag_name), icon_shape=shape, icon_bg=bg, crop_all=crop_all,
                is_folder=tag_name.lower() in folders, icon_tint=tints.get(tag_name, ""),
                icon_glow=glows.get(tag_name, ""),
            )
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
            self._tag_rows.append(row)
        self._apply_controls_left()

    # ------------------------------------------------------------ Auto Add Filter tab

    def _build_auto_filter_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        info = QLabel(
            "Automatically apply a filter to newly captured clips based on "
            "which application is running. \"While app is open\" applies "
            "whenever a matching process is running at all; \"Only while "
            "app is focused\" applies only if that application had focus "
            "at the moment of capture."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: gray;")
        layout.addWidget(info)

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        rows_container = QWidget()
        self.auto_rows_layout = QVBoxLayout(rows_container)
        self.auto_rows_layout.addStretch(1)
        scroll.setWidget(rows_container)
        layout.addWidget(scroll, stretch=1)

        add_btn = CustomButton("+ Add Rule")
        add_btn.clicked.connect(lambda: self._add_auto_row())
        layout.addWidget(add_btn)

        for rule in self._settings.auto_filters:
            self._add_auto_row(rule.tag_names, rule.app_match, rule.mode)

        return page

    def _add_auto_row(self, tag_names: list[str] | None = None, app_match: str = "", mode: str = "open") -> None:
        row = _AutoFilterRow(tag_names, app_match, mode)
        row.remove_btn.clicked.connect(lambda: self._remove_auto_row(row))
        self.auto_rows_layout.insertWidget(self.auto_rows_layout.count() - 1, row)
        self._auto_rows.append(row)

    def _remove_auto_row(self, row: "_AutoFilterRow") -> None:
        self._auto_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    # ------------------------------------------------------------ Storage tab

    def _build_storage_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        info = QLabel(
            "Keep clips with a filter in a folder of their own. A new clip is saved "
            "straight into its folder, and adding or removing a filter later moves the "
            "clip to match. With several of these filters on one clip, the rule "
            "highest in the list wins. Clips with none of them stay in the clips "
            "folder (Settings > Clipping)."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: gray;")
        layout.addWidget(info)

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        rows_container = QWidget()
        self.storage_rows_layout = QVBoxLayout(rows_container)
        self.storage_rows_layout.addStretch(1)
        scroll.setWidget(rows_container)
        layout.addWidget(scroll, stretch=1)

        buttons = QHBoxLayout()
        add_btn = CustomButton("+ Add Rule")
        add_btn.clicked.connect(lambda: self._add_storage_row())
        buttons.addWidget(add_btn)
        buttons.addStretch(1)
        self.move_existing_btn = CustomButton("Move Existing Clips Now")
        self.move_existing_btn.setToolTip(
            "Rules apply to new clips and to filter changes on their own. This moves the "
            "clips already in the library that aren't in the folder their filters say.")
        self.move_existing_btn.setProperty("_ag_no_autosave", True)
        self.move_existing_btn.clicked.connect(self._move_existing)
        buttons.addWidget(self.move_existing_btn)
        layout.addLayout(buttons)

        self.storage_status = QLabel("")
        self.storage_status.setStyleSheet("color: gray;")
        layout.addWidget(self.storage_status)

        for rule in self._settings.storage_rules:
            self._add_storage_row(rule.tag_name, rule.folder)
        return page

    def _add_storage_row(self, tag_name: str = "", folder: str = "") -> None:
        row = _StorageRuleRow(tag_name, folder)
        row.remove_btn.clicked.connect(lambda: self._remove_storage_row(row))
        row.up_btn.clicked.connect(lambda: self._move_storage_row(row, -1))
        row.down_btn.clicked.connect(lambda: self._move_storage_row(row, +1))
        self.storage_rows_layout.insertWidget(len(self._storage_rows), row)
        self._storage_rows.append(row)

    def _remove_storage_row(self, row: "_StorageRuleRow") -> None:
        self._storage_rows.remove(row)
        row.setParent(None)
        row.deleteLater()

    def _move_storage_row(self, row: "_StorageRuleRow", step: int) -> None:
        i = self._storage_rows.index(row)
        j = i + step
        if not 0 <= j < len(self._storage_rows):
            return
        self._storage_rows[i], self._storage_rows[j] = self._storage_rows[j], self._storage_rows[i]
        self.storage_rows_layout.removeWidget(row)
        self.storage_rows_layout.insertWidget(j, row)

    def _move_existing(self) -> None:
        from .. import storage
        self.save(quiet=True)                   # the rules as they are on screen
        settings = config_module.load()
        todo = storage.pending_moves(settings)
        if not todo:
            self.storage_status.setText("Every clip is already in the folder its filters say.")
            return
        n = len(todo)
        if not ask_confirm(
            self, "Move Existing Clips",
            f"Move {n} clip{'s' if n != 1 else ''} to the folder{'s' if n != 1 else ''} "
            f"their filters say? Clips on another drive are copied there and then "
            f"removed from where they are now.",
            "Move",
        ):
            return
        import threading
        self.move_existing_btn.setEnabled(False)
        self._move_signals = signals = _MoveSignals()
        signals.progress.connect(lambda done, total: self.storage_status.setText(f"Moving clips… {done}/{total}"))
        signals.finished.connect(self._move_existing_done)
        threading.Thread(
            target=lambda: signals.finished.emit(
                storage.relocate_all(progress=lambda d, t: signals.progress.emit(d, t), settings=settings)),
            name="afterglow-storage-move-all", daemon=True,
        ).start()

    def _move_existing_done(self, moved: int) -> None:
        self.move_existing_btn.setEnabled(True)
        self.storage_status.setText(f"Moved {moved} clip{'s' if moved != 1 else ''}.")
        _notify_filter_display_changed(self)

    def refresh_dynamic_lists(self) -> None:
        """Re-reads the current set of filters from the DB -- called
        whenever Settings becomes visible again (see MainWindow), since
        this page (like the others) is built once at startup and would
        otherwise keep showing whatever filters existed at launch time
        in the tag-icon list and the Auto Add Filter multi-select
        dropdowns. The rows are rebuilt only when the filters themselves
        changed (every visit used to rebuild them: ~20 ms of a Settings click)."""
        stamp = self._tags_stamp()
        if stamp is None or stamp != getattr(self, "_tag_rows_stamp", None):
            self._reload_tag_rows()
        for row in self._auto_rows:
            row.filter_select.refresh_options()
        for row in self._storage_rows:
            row.refresh_options()

    # ------------------------------------------------------------ save

    def save(self, quiet: bool = False) -> None:
        """Called by SettingsPage's save (auto-save, quiet=True: an invalid
        colour is just skipped until it's valid, no dialog)."""
        settings = config_module.load()
        settings.filter_display.show_filter_names = self.show_names_check.isChecked()
        settings.filter_display.show_filter_icons = self.show_icons_check.isChecked()
        settings.filter_display.filter_icon_location = self.icon_location_combo.currentData()
        settings.filter_display.crop_all_icons = self.crop_all_combo.currentData() or ""
        settings.filter_display.controls_left = self.controls_left_check.isChecked()
        settings.auto_filters = [
            row.to_rule() for row in self._auto_rows if row.to_rule().tag_names
        ]
        # Storage Filters: half-filled rules are kept (so they survive autosave)
        # but only complete ones are ever used (storage.active_rules).
        settings.storage_rules = [
            r for r in (row.to_rule() for row in self._storage_rows) if r.tag_name or r.folder
        ]
        from .. import storage
        storage.remember_dirs(settings)
        config_module.save(settings)

        for row in self._tag_rows:
            library.set_tag_icon(row.tag_id, row.icon_path or None)
            outline_text = row.outline_color_edit.text().strip()
            if outline_text and not QColor(outline_text).isValid():
                if quiet:
                    continue
                show_message(
                    self, "Invalid Color",
                    f"'{outline_text}' isn't a valid outline color for '{row.tag_name}' -- "
                    f"use a hex code like #3669a0. Left unchanged.",
                )
                continue
            library.set_tag_outline_color(row.tag_id, outline_text or None)

        self._settings = settings
