"""
The Settings page (page 1 of 3 in the eventual app). Covers only what's
needed for the clipping functionality right now, per the current build
order: OBS connection, clips directory, default sound, and the clip
options list (name/length/sound/hotkey each), and the YouTube tab
(gui/youtube_settings.py: sign-in, upload defaults, the description template).

Save strategy: auto-save. Every input on every Settings tab is watched
(_watch_for_autosave); a change starts a short debounce and then _save()
runs quietly -- a value that doesn't validate yet (a half-typed colour, an
empty clip name) shows in the status line instead of popping a dialog, and
is saved as soon as it's valid. Leaving the page flushes anything pending.
Clip config rows are diffed against the DB on save (added /
updated / deleted) rather than the naive "delete everything, reinsert
everything" approach, so that a clip config's numeric id -- and therefore
any daemon state or future video->clip_config_id references -- stays
stable across edits.
"""
from __future__ import annotations

import tomllib

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit,
    QLabel, QScrollArea, QGridLayout,
    QComboBox, QStackedWidget, QButtonGroup, QFrame, QSizePolicy,
)
from PySide6.QtCore import Qt, QTimer, Signal, QSize
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QCheckBox, QRadioButton

from .. import config as config_module
from .. import clips
from ..clips import ClipError
from .clip_config_row import ClipConfigRow
from .clip_indicator_settings import ClipIndicatorGroup
from .filters_settings_page import FiltersSettingsPage
from .stats_settings_page import StatsPage
from .overlay_options import InputOverlaySettingsPage
from .custom_button import CustomButton
from .custom_combo_box import CustomComboBox
from .custom_checkbox import CustomCheckBox
from .custom_line_edit import CustomLineEdit
from .custom_spinbox import CustomSpinBox, CustomDoubleSpinBox
from .custom_combo_style import combo_box_stylesheet
from .custom_group_box import CustomGroupBox
from .custom_message_dialog import show_message
from .theme import Theme
from .page_outline import paint_page_outline, BORDER_WIDTH
from .smooth_scroll_area import SmoothScrollArea
from .themed_dialogs import get_color, get_existing_directory, get_open_file_name, get_save_file_name


CLIP_OPTIONS_MIN_HEIGHT = 340   # px, the clip option list inside Settings > Clipping


AUTOSAVE_DELAY_MS = 600


class _TabHeaderScroll(QScrollArea):
    """Settings' tab buttons in one row that scrolls sideways (wheel) when it
    doesn't fit, with no visible scroll bar; as tall as the buttons."""

    def __init__(self, host: QWidget):
        super().__init__()
        self.setWidget(host)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        host.setAutoFillBackground(False)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def sizeHint(self):
        h = self.widget().sizeHint().height()
        return QSize(super().sizeHint().width(), h)

    def minimumSizeHint(self):
        return QSize(120, self.widget().sizeHint().height())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self.setFixedHeight(self.widget().sizeHint().height())

    def wheelEvent(self, e) -> None:
        bar = self.horizontalScrollBar()
        if bar.maximum() > 0:
            d = e.angleDelta().y() or e.angleDelta().x()
            bar.setValue(bar.value() - d)
            e.accept()
        else:
            e.ignore()


class SettingsPage(QWidget):
    # Settings were replaced from outside the page's widgets (import / revert
    # to defaults): MainWindow swaps in a fresh page so auto-save can't write
    # the old values back over them.
    rebuild_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(AUTOSAVE_DELAY_MS)
        self._autosave_timer.timeout.connect(lambda: self._save(quiet=True))
        self._autosave_ready = False
        self._settings = config_module.load()
        # (self._rows -- the clip-option rows -- appears when the Clip Options tab is built)
        self._deleted_ids: set[int] = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(BORDER_WIDTH, BORDER_WIDTH, BORDER_WIDTH, BORDER_WIDTH)

        # ---- header row: one fully separate, fully-rounded custom
        # button per settings page, each with real padding between them
        # (NOT touching/corner-skipped like the Library's Local/
        # Uploaded pair) -- per the direct instruction for this new
        # UI styling pass. Text for now; CustomButton already supports
        # set_icon_pixmap()/set_circular() for when Max provides the
        # actual per-tab icons and asks for these to become circles,
        # same as the Library header's Search/Refresh/Sort buttons --
        # no new plumbing needed for that later step.
        TAB_BUTTON_SPACING = 12
        self._settings_stack = QStackedWidget()
        self._tab_button_group = QButtonGroup(self)
        self._tab_button_group.setExclusive(True)
        tab_header = QHBoxLayout()
        tab_header.setSpacing(0)

        # Tabs are built lazily: only the one shown first is built here; the
        # rest are built one per turn of the event loop right after (so the
        # page appears in ~a tenth of the old time and stays responsive), and
        # a tab clicked before its turn is built on the spot. Anything that
        # reaches for a widget of an unbuilt tab (self.stats_page, a test, a
        # save) finishes them all first -- __getattr__ / _ensure_all_built.
        self._tab_labels: list[str] = []
        self._tab_builders: list = []
        self._tab_scrolls: list = []
        self._tab_built: list[bool] = []

        def _add_settings_tab(label: str, builder) -> None:
            index = self._settings_stack.count()
            # Every page goes inside its own scroll area. A QStackedWidget's
            # minimum height is the LARGEST minimum of any of its pages
            # (hidden ones included), and the General page's Appearance
            # group alone needs ~1035px -- with nothing scrollable, that
            # propagated all the way up to MainWindow as a hard ~1128px
            # minimum window height. Measured directly via minimumSizeHint().
            scroll = SmoothScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.viewport().setAutoFillBackground(False)
            scroll.setAutoFillBackground(False)
            self._settings_stack.addWidget(scroll)
            self._tab_labels.append(label)
            self._tab_builders.append(builder)
            self._tab_scrolls.append(scroll)
            self._tab_built.append(False)
            btn = CustomButton(label)
            btn.setCheckable(True)
            btn.setMinimumHeight(36)
            self._tab_button_group.addButton(btn, index)
            if tab_header.count() > 0:
                tab_header.addSpacing(TAB_BUTTON_SPACING)
            tab_header.addWidget(btn)
            if index == 0:
                btn.setChecked(True)

        self._tab_button_group.idClicked.connect(self._on_tab_clicked)

        def _page(*builders, stretch_last=False):
            page = QWidget()
            lay = QVBoxLayout(page)
            for i, b in enumerate(builders):
                last = i == len(builders) - 1
                lay.addWidget(b(), stretch=1 if (last and stretch_last) else 0)
            if not stretch_last:
                lay.addStretch(1)
            return page

        def _clip_options_page():
            self._rows: list[ClipConfigRow] = []
            page = _page(self._build_clip_options_group, stretch_last=True)
            self._load_clip_configs()
            return page

        def _indicator_page():
            self.indicator_group = ClipIndicatorGroup(self._settings)
            return _page(lambda: self.indicator_group)

        def _filters_page():
            self.filters_settings_page = FiltersSettingsPage()
            return self.filters_settings_page

        def _stats_page():
            self.stats_page = StatsPage()
            return self.stats_page

        def _overlay_page():
            self.input_overlay_page = InputOverlaySettingsPage(self._settings)
            return self.input_overlay_page

        def _youtube_page():
            from .youtube_settings import YouTubeSettingsPage
            self.youtube_page = YouTubeSettingsPage(self._settings)
            return self.youtube_page

        def _friends_page():
            from .friends_settings import FriendsSettingsPage
            self.friends_page = FriendsSettingsPage(self._settings)
            return self.friends_page

        def _advanced_page():
            from .friends_settings import build_restore_group
            return _page(self._build_setup_guide_group, self._build_afterglow_theme_group,
                         self._build_reset_group, self._build_import_export_group,
                         self._build_performance_group, self._build_backups_group,
                         self._build_reencode_library_group,
                         lambda: build_restore_group(self))

        # "Clipping" used to hold OBS, clipping, the throttle, the clip
        # indicator and the clip options, and "General" the theme too: split
        # up so the first tab shown builds (and paints) in a fraction of the time.
        _add_settings_tab("Clipping", lambda: _page(self._build_obs_group, self._build_clipping_group,
                                                    self._build_throttle_group))
        _add_settings_tab("Clip Options", _clip_options_page)
        _add_settings_tab("Indicator", _indicator_page)
        _add_settings_tab("Theme", lambda: _page(self._build_theme_group))
        _add_settings_tab("General", lambda: _page(self._build_appearance_group, self._build_editor_group))
        _add_settings_tab("Filters", _filters_page)
        _add_settings_tab("Stats", _stats_page)
        _add_settings_tab("Input Overlay", _overlay_page)
        _add_settings_tab("YouTube", _youtube_page)
        _add_settings_tab("Friends", _friends_page)
        _add_settings_tab("Advanced", _advanced_page)

        tab_header.addStretch(1)
        # The tab row scrolls sideways (mouse wheel) when the window is too
        # narrow for all of it, instead of setting the window's minimum width.
        header_host = QWidget()
        header_host.setLayout(tab_header)
        header_host.setAutoFillBackground(False)
        self._tab_header_scroll = _TabHeaderScroll(header_host)
        outer.addWidget(self._tab_header_scroll)
        outer.addWidget(self._settings_stack, stretch=1)

        save_row = QHBoxLayout()
        self.status_label = QLabel("Changes save automatically.")
        save_row.addWidget(self.status_label, stretch=1)
        outer.addLayout(save_row)

        self._autosave_ready = True
        self._build_tab(0)
        QTimer.singleShot(0, self._build_next_tab)

    # ------------------------------------------------------------ lazy tabs

    def _build_tab(self, index: int) -> None:
        if self._tab_built[index]:
            return
        self._tab_built[index] = True
        page = self._tab_builders[index]()
        scroll = self._tab_scrolls[index]
        scroll.setWidget(page)
        # QScrollArea.setWidget() force-enables autoFillBackground on the
        # page; off again so it stays transparent over the app background.
        page.setAutoFillBackground(False)
        self._watch_for_autosave(page)

    def _build_next_tab(self) -> None:
        """One unbuilt tab per turn of the event loop, until all are built."""
        for i, built in enumerate(self._tab_built):
            if not built:
                self._build_tab(i)
                if not all(self._tab_built):
                    QTimer.singleShot(0, self._build_next_tab)
                return

    def _ensure_all_built(self) -> None:
        for i, built in enumerate(self._tab_built):
            if not built:
                self._build_tab(i)

    def all_tabs_built(self) -> bool:
        return all(self._tab_built)

    def _on_tab_clicked(self, index: int) -> None:
        self._build_tab(index)
        self._settings_stack.setCurrentIndex(index)

    def __getattr__(self, name: str):
        # only reached for attributes that don't exist (yet): a widget of a
        # tab that isn't built -- build them all and look again
        if name.startswith("__") or name in ("_tab_built", "_tab_builders", "_tab_scrolls"):
            raise AttributeError(name)
        try:
            built = object.__getattribute__(self, "_tab_built")
        except AttributeError:
            raise AttributeError(name) from None
        if all(built):
            raise AttributeError(name)
        self._ensure_all_built()
        return object.__getattribute__(self, name)

    # ------------------------------------------------------------ auto-save

    def _watch_for_autosave(self, root: QWidget) -> None:
        """Connect every input under `root` (once each) to the auto-save
        debounce. Buttons that change things without an input signal (Add,
        Remove, Browse..., pick an icon) schedule a save too, and re-scan for
        widgets they may have created."""
        skip = set(self._tab_button_group.buttons())
        for w in [root] + root.findChildren(QWidget):
            if w.property("_ag_autosave") or w in skip:
                continue
            if isinstance(w, QLineEdit):
                if isinstance(w.parent(), QAbstractSpinBox):     # a spin box's own editor
                    continue
                w.textChanged.connect(self._schedule_autosave)
            elif isinstance(w, QAbstractSpinBox) and hasattr(w, "valueChanged"):
                w.valueChanged.connect(self._schedule_autosave)
            elif isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self._schedule_autosave)
            elif isinstance(w, (CustomCheckBox, QCheckBox, QRadioButton)):
                w.toggled.connect(self._schedule_autosave)
            elif isinstance(w, QAbstractButton):
                if w.property("_ag_no_autosave") or w.isCheckable():
                    continue
                w.clicked.connect(self._after_button)
            else:
                continue
            w.setProperty("_ag_autosave", True)

    def _schedule_autosave(self, *_a) -> None:
        if self._autosave_ready:
            self.status_label.setText("Saving…")
            self._autosave_timer.start()

    def _after_button(self, *_a) -> None:
        # (after the click's own handler -- it may add rows / open a dialog)
        QTimer.singleShot(0, lambda: (self._watch_for_autosave(self), self._schedule_autosave()))

    def flush_autosave(self) -> None:
        """Save now if a change is still waiting for its debounce."""
        if self._autosave_timer.isActive():
            self._autosave_timer.stop()
            self._save(quiet=True)

    def hideEvent(self, event) -> None:
        self.flush_autosave()
        super().hideEvent(event)

    def _problem(self, quiet: bool, title: str, text: str) -> None:
        if quiet:
            self.status_label.setText(f"Not saved yet — {text}")
        else:
            show_message(self, title, text)

    # ------------------------------------------------------------ OBS group

    def paintEvent(self, event) -> None:
        # super() first, border second -- same reasoning as Editor's
        # own paintEvent (a real style could paint an opaque background
        # via the base class that would erase a border drawn first).
        super().paintEvent(event)
        # 3px, 15%-darker-than-itself page outline -- Settings has no
        # explicit background of its own, so this darkens the same
        # inherited app_background() Editor's outline uses too.
        theme = Theme(config_module.load_readonly().appearance)
        paint_page_outline(self, theme.app_background())

    def _build_obs_group(self) -> CustomGroupBox:
        group = CustomGroupBox("OBS Connection")
        form = group.make_layout(QFormLayout)

        self.obs_host_edit = CustomLineEdit(self._settings.obs.host)
        form.addRow("Host:", self.obs_host_edit)

        self.obs_port_spin = CustomSpinBox()
        self.obs_port_spin.setRange(1, 65535)
        self.obs_port_spin.setValue(self._settings.obs.port)
        form.addRow("Port:", self.obs_port_spin)

        pw_row = QHBoxLayout()
        self.obs_password_edit = CustomLineEdit(self._settings.obs.password)
        self.obs_password_edit.setEchoMode(QLineEdit.Password)
        show_btn = CustomButton("Show")
        show_btn.setCheckable(True)
        show_btn.toggled.connect(
            lambda checked: self.obs_password_edit.setEchoMode(
                QLineEdit.Normal if checked else QLineEdit.Password
            )
        )
        pw_row.addWidget(self.obs_password_edit)
        pw_row.addWidget(show_btn)
        form.addRow("Password:", pw_row)

        self.obs_wait_after_finish_spin = CustomDoubleSpinBox()
        self.obs_wait_after_finish_spin.setRange(0.0, 30.0)
        self.obs_wait_after_finish_spin.setSingleStep(0.5)
        self.obs_wait_after_finish_spin.setSuffix(" sec")
        self.obs_wait_after_finish_spin.setValue(
            self._settings.obs.wait_after_replay_buffer_finishes_sec
        )
        self.obs_wait_after_finish_spin.setToolTip(
            "afterglow reacts to OBS's own ReplayBufferSaved event, so this "
            "should normally stay at 0. Only raise it if capture still "
            "seems to grab an incomplete/truncated file on your machine."
        )
        form.addRow("Wait after OBS Replay Buffer Finishes:", self.obs_wait_after_finish_spin)

        test_btn = CustomButton("Test Connection")
        test_btn.setProperty("_ag_no_autosave", True)
        test_btn.clicked.connect(self._test_obs_connection)
        form.addRow("", test_btn)

        # OBS's keyframe interval (written into OBS's own profile -- see obs_profile.py)
        self.obs_auto_keyint_check = CustomCheckBox("Keep OBS's keyframe interval at 1 s automatically")
        self.obs_auto_keyint_check.setChecked(bool(getattr(self._settings.obs, "auto_keyframe_interval", True)))
        self.obs_auto_keyint_check.setToolTip(
            "Checks OBS's profile when afterglow starts and after each clip, and sets the keyframe\n"
            "interval to 1 s if it is anything else (a notification says so; OBS needs a restart once).\n"
            "Clips trim about twice as fast with 1 s than with OBS's default 2 s. Turn off to choose\n"
            "the interval yourself below.")
        form.addRow("", self.obs_auto_keyint_check)
        kf_row = QHBoxLayout()
        self.obs_keyint_combo = CustomComboBox()
        for sec in (1, 2, 3, 4):
            self.obs_keyint_combo.addItem(f"{sec} s" + ("  (fastest trims)" if sec == 1 else ""), sec)
        self.obs_keyint_combo.setProperty("_ag_autosave", True)     # an OBS action, not an afterglow setting
        kf_apply = CustomButton("Apply to OBS")
        kf_apply.setProperty("_ag_no_autosave", True)
        kf_apply.clicked.connect(self._apply_obs_keyint)
        kf_row.addWidget(self.obs_keyint_combo, stretch=1)
        kf_row.addWidget(kf_apply)
        form.addRow("OBS Keyframe Interval:", kf_row)
        self.obs_keyint_status = QLabel("")
        self.obs_keyint_status.setWordWrap(True)
        form.addRow("", self.obs_keyint_status)
        self._kf_apply_btn = kf_apply
        self.obs_auto_keyint_check.toggled.connect(self._on_auto_keyint_toggled)
        self._refresh_obs_keyint()
        self._on_auto_keyint_toggled(self.obs_auto_keyint_check.isChecked(), apply_now=False)

        return group

    def _on_auto_keyint_toggled(self, on: bool, apply_now: bool = True) -> None:
        # automatic = always 1 s: the manual choice is only for when it is off
        self.obs_keyint_combo.setEnabled(not on)
        self._kf_apply_btn.setEnabled(not on)
        if on and apply_now:
            from .. import obs_profile
            self._settings.obs.auto_keyframe_interval = True
            msg = obs_profile.auto_apply(self._settings, on_changed=lambda _m: None)
            self._refresh_obs_keyint()
            if msg:
                show_message(self, "OBS Keyframe Interval", msg)

    def _refresh_obs_keyint(self) -> None:
        from .. import obs_profile
        info = obs_profile.read_keyframe_info()
        if not info.ok:
            self.obs_keyint_status.setText(info.reason)
            return
        cur = info.keyint_sec
        self.obs_keyint_status.setText(
            f"Profile “{info.profile}”: OBS currently puts a keyframe every "
            + (f"{cur} s." if cur else "few seconds (Auto).")
            + " Trims re-encode only up to the first keyframe, so shorter = faster trims."
              " Same file size (OBS records at a fixed bitrate).")
        i = self.obs_keyint_combo.findData(cur if cur else 2)
        if i >= 0:
            self.obs_keyint_combo.setCurrentIndex(i)

    def _apply_obs_keyint(self) -> None:
        from .. import obs_profile
        sec = int(self.obs_keyint_combo.currentData() or 1)
        try:
            obs_profile.set_keyint_sec(sec)
        except (RuntimeError, OSError, ValueError) as e:
            show_message(self, "Couldn't Change OBS", str(e))
            return
        self._refresh_obs_keyint()
        if obs_profile.obs_running():
            show_message(self, "OBS Keyframe Interval",
                         f"Set to {sec} s. Restart OBS for it to take effect.")
        else:
            show_message(self, "OBS Keyframe Interval", f"Set to {sec} s. It applies the next time OBS starts.")

    def _test_obs_connection(self) -> None:
        from ..config import OBSSettings
        from ..obs_client import OBSClient, OBSError

        test_settings = OBSSettings(
            host=self.obs_host_edit.text().strip(),
            port=self.obs_port_spin.value(),
            password=self.obs_password_edit.text(),
        )
        try:
            with OBSClient(test_settings) as c:
                buffer_len = c.get_replay_buffer_max_seconds()
            msg = "Connected to OBS successfully."
            if buffer_len:
                msg += f"\nConfigured replay buffer length: {buffer_len}s"
                max_clip_len = max((r.length_spin.value() for r in self._rows), default=0)
                if max_clip_len > buffer_len:
                    msg += (
                        f"\n\nWarning: your longest clip option ({max_clip_len}s) "
                        f"exceeds OBS's replay buffer length ({buffer_len}s). "
                        f"That clip will end up shorter than requested. "
                        f"Increase the buffer length in OBS's Output settings."
                    )
            show_message(self, "OBS Connection", msg)
        except OBSError as e:
            show_message(self, "OBS Connection Failed", str(e))

    # ------------------------------------------------------------ clipping group

    def _build_clipping_group(self) -> CustomGroupBox:
        group = CustomGroupBox("Clip Capture")
        form = group.make_layout(QFormLayout)

        dir_row = QHBoxLayout()
        self.clips_dir_edit = CustomLineEdit(self._settings.clips_dir)
        dir_browse = CustomButton("Browse...")
        dir_browse.clicked.connect(self._browse_clips_dir)
        dir_row.addWidget(self.clips_dir_edit)
        dir_row.addWidget(dir_browse)
        form.addRow("Clips folder:", dir_row)

        sound_row = QHBoxLayout()
        self.default_sound_edit = CustomLineEdit(self._settings.default_sound_path)
        self.default_sound_edit.setPlaceholderText("(no default sound)")
        sound_browse = CustomButton("Browse...")
        sound_browse.clicked.connect(self._browse_default_sound)
        sound_row.addWidget(self.default_sound_edit)
        sound_row.addWidget(sound_browse)
        form.addRow("Default sound:", sound_row)

        # Holds the dialog's result between "Advanced Sound..." closing
        # and _save() actually writing it to self._settings -- mirrors
        # every other field on this page, which all stay as pending
        # widget state until Save is clicked.
        self._pending_advanced_sounds = dict(self._settings.advanced_sounds)
        self._pending_error_sounds = dict(self._settings.error_sounds)
        self._pending_default_error_sound = self._settings.default_error_sound_path
        advanced_sound_btn = CustomButton("Advanced Sound...")
        advanced_sound_btn.clicked.connect(self._open_advanced_sound_dialog)
        form.addRow("", advanced_sound_btn)

        # a clip card's Quick Convert (afterglow/convert.py)
        from .. import convert as convert_mod
        qc_row = QHBoxLayout()
        self.quick_convert_format_combo = CustomComboBox()
        for key, label in convert_mod.FORMATS.items():
            self.quick_convert_format_combo.addItem(label, key)
        i = self.quick_convert_format_combo.findData(getattr(self._settings, "quick_convert_format", "mkv"))
        self.quick_convert_format_combo.setCurrentIndex(max(0, i))
        self.quick_convert_mode_combo = CustomComboBox()
        for key, label in convert_mod.MODES.items():
            self.quick_convert_mode_combo.addItem(label, key)
        i = self.quick_convert_mode_combo.findData(getattr(self._settings, "quick_convert_mode", "replace"))
        self.quick_convert_mode_combo.setCurrentIndex(max(0, i))
        self.quick_convert_format_combo.setToolTip("What a clip's right-click > Quick Convert converts it to")
        self.quick_convert_mode_combo.setToolTip("Replace the Clip: the clip becomes the new file. "
                                                 "Make a Copy: a converted copy is added to the Library.")
        qc_row.addWidget(self.quick_convert_format_combo)
        qc_row.addWidget(self.quick_convert_mode_combo)
        qc_row.addStretch(1)
        form.addRow("Quick Convert:", qc_row)

        # what re-encodes use (afterglow/encoders.py)
        enc_row = QHBoxLayout()
        self.reencode_combo = CustomComboBox()
        self.reencode_combo.addItem("Same as OBS", "obs")
        self.reencode_combo.addItem("H.264 (x264)", "x264")
        self.reencode_combo.setCurrentIndex(max(0, self.reencode_combo.findData(
            getattr(self._settings, "reencode_encoder", "obs"))))
        self.reencode_combo.setToolTip(
            "When afterglow has to re-encode video (Frame Perfect trims, Advanced Editor exports, Combine "
            "Videos, burned-in overlays...):\nSame as OBS: OBS's own encoder and bitrate / quality "
            "(an AV1 setup keeps AV1 clips at OBS's size).\nH.264 (x264): always H.264.")
        enc_row.addWidget(self.reencode_combo)
        self.reencode_info = QLabel("")
        self.reencode_info.setStyleSheet("opacity: 0.7;")
        enc_row.addWidget(self.reencode_info, 1)
        form.addRow("Re-encode With:", enc_row)
        self.reencode_combo.currentIndexChanged.connect(lambda _i: self._describe_encoder())
        # Re-encode Library (Advanced) depends on this choice: check again once it's saved
        self.reencode_combo.currentIndexChanged.connect(
            lambda _i: QTimer.singleShot(1500, self._scan_reencode_candidates)
            if getattr(self, "_reencode_group", None) is not None else None)
        QTimer.singleShot(0, self._describe_encoder)

        return group

    # ------------------------------------------------------------ appearance group

    def _build_backups_group(self):
        """Settings > Advanced > Edit Backups: Clear Edit Backups (gui/clear_backups.py)."""
        from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QLabel
        group = CustomGroupBox("Edit Backups")
        lay = group.make_layout(QVBoxLayout)
        note = QLabel("Every edited clip keeps its original in Edit Backups (for Undo Edits). Clear them "
                      "to free space; you choose filters whose clips keep theirs.")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        self.clear_backups_btn = CustomButton("Clear Edit Backups…")
        self.clear_backups_btn.setProperty("_ag_no_autosave", True)
        self.clear_backups_btn.clicked.connect(self._clear_edit_backups)
        row.addWidget(self.clear_backups_btn)
        row.addStretch(1)
        lay.addLayout(row)

        # Tidy Old Clips (afterglow/storage_tidy.py)
        tidy_row = QHBoxLayout()
        self.tidy_check = CustomCheckBox("Tidy Old Clips after")
        self.tidy_check.setChecked(bool(getattr(self._settings, "tidy_old_clips", False)))
        self.tidy_check.setToolTip("A clip that hasn't changed for this long loses its Edit Backup (the edit stays; "
                                   "clips with a kept filter from Clear Edit Backups are skipped), and its input "
                                   "overlay is cut to the clip's length if it runs longer.")
        tidy_row.addWidget(self.tidy_check)
        self.tidy_days_spin = CustomSpinBox()
        self.tidy_days_spin.setRange(1, 3650)
        self.tidy_days_spin.setSuffix(" days")
        self.tidy_days_spin.setValue(int(getattr(self._settings, "tidy_after_days", 30) or 30))
        self.tidy_days_spin.setToolTip("Days without changes to the clip")
        tidy_row.addWidget(self.tidy_days_spin)
        tidy_row.addWidget(QLabel("without changes"))
        tidy_row.addStretch(1)
        lay.addLayout(tidy_row)

        # Compact Input Overlays (afterglow/overlay_compact.py)
        from .. import overlay_compact as oc
        self.compact_note = QLabel("Input overlays are stored losslessly compressed (new captures already are). "
                                   "Checking older ones…")
        self.compact_note.setWordWrap(True)
        lay.addWidget(self.compact_note)
        crow = QHBoxLayout()
        self.compact_btn = CustomButton("Compact Input Overlays…")
        self.compact_btn.setProperty("_ag_no_autosave", True)
        self.compact_btn.setEnabled(False)
        self.compact_btn.clicked.connect(self._compact_overlays)
        crow.addWidget(self.compact_btn)
        self.compact_stop = CustomButton("Stop")
        self.compact_stop.setProperty("_ag_no_autosave", True)
        self.compact_stop.clicked.connect(lambda: oc.JOB and oc.JOB.cancel.set())
        self.compact_stop.hide()
        crow.addWidget(self.compact_stop)
        self.compact_skip = CustomButton("Skip This Clip")
        self.compact_skip.setProperty("_ag_no_autosave", True)
        self.compact_skip.setToolTip("Give up on the overlay it's on (it stays as it was) and go on with the next")
        self.compact_skip.clicked.connect(lambda: oc.JOB and oc.JOB.skip.set())
        self.compact_skip.hide()
        crow.addWidget(self.compact_skip)
        crow.addStretch(1)
        lay.addLayout(crow)
        self._compact_found = None
        if oc.JOB is not None and not oc.JOB.finished:
            self._watch_compact()
        else:
            QTimer.singleShot(300, self._scan_compact)
        return group

    def _scan_compact(self) -> None:
        import threading
        from .. import overlay_compact as oc
        result: list = []
        threading.Thread(target=lambda: result.append(oc.scan()), daemon=True, name="afterglow-compact-scan").start()

        def poll():
            if not result:
                QTimer.singleShot(250, poll)
                return
            pieces, size = result[0]
            try:
                self._compact_found = pieces
                if not pieces:
                    self.compact_note.setText("Input overlays are stored losslessly compressed: all of yours already are.")
                    self.compact_btn.setEnabled(False)
                    return
                self.compact_note.setText(
                    f"{len(pieces)} input overlay piece{'s are' if len(pieces) != 1 else ' is'} stored uncompressed "
                    f"({size / 1e6:.0f} MB). Compacting keeps every pixel, frame and timestamp (checked before "
                    f"each original is replaced) at a fraction of the size, typically 1/20-1/40.")
                self.compact_btn.setText(f"Compact {len(pieces)} Overlay Piece{'s' if len(pieces) != 1 else ''}")
                self.compact_btn.setEnabled(True)
            except RuntimeError:
                pass
        QTimer.singleShot(250, poll)

    def _compact_overlays(self) -> None:
        from .. import overlay_compact as oc
        if not self._compact_found:
            return
        oc.JOB = oc.Job(self._compact_found).start()
        self._watch_compact()

    def _watch_compact(self) -> None:
        from .. import overlay_compact as oc
        job = oc.JOB
        try:
            if job is None:
                return
            if job.finished:
                self.compact_stop.hide()
                self.compact_skip.hide()
                self.compact_btn.show()
                self.compact_note.setText(f"Compacted {job.done - job.skipped} of {len(job.pieces)} pieces, "
                                          f"{job.saved / 1e6:.0f} MB freed."
                                          + (f" {job.skipped} skipped." if job.skipped else "")
                                          + (" Stopped." if job.cancel.is_set() else ""))
                oc.JOB = None
                QTimer.singleShot(4000, self._scan_compact)
                return
            self.compact_btn.hide()
            self.compact_stop.show()
            self.compact_skip.show()
            self.compact_note.setText(f"Compacting {job.done + 1} of {len(job.pieces)} ({job.current})… "
                                      f"{job.saved / 1e6:.0f} MB freed so far")
        except RuntimeError:
            return
        QTimer.singleShot(500, self._watch_compact)

    def _build_reencode_library_group(self):
        """Settings > Advanced > Re-encode Library (afterglow/reencode_library.py):
        only shown when OBS's codec isn't H.264 and the Library has clips in another codec
        (worked out off the GUI thread when the page opens)."""
        from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QLabel
        from .. import reencode_library as rl
        group = CustomGroupBox("Re-encode Library")
        lay = group.make_layout(QVBoxLayout)
        self.reencode_lib_note = QLabel("")
        self.reencode_lib_note.setWordWrap(True)
        lay.addWidget(self.reencode_lib_note)
        row = QHBoxLayout()
        self.reencode_lib_btn = CustomButton("Re-encode…")
        self.reencode_lib_btn.setProperty("_ag_no_autosave", True)
        self.reencode_lib_btn.clicked.connect(self._reencode_library)
        row.addWidget(self.reencode_lib_btn)
        self.reencode_lib_cancel = CustomButton("Stop")
        self.reencode_lib_cancel.setProperty("_ag_no_autosave", True)
        self.reencode_lib_cancel.clicked.connect(lambda: rl.JOB and rl.JOB.cancel.set())
        self.reencode_lib_cancel.hide()
        row.addWidget(self.reencode_lib_cancel)
        self.reencode_lib_skip = CustomButton("Skip This Clip")
        self.reencode_lib_skip.setProperty("_ag_no_autosave", True)
        self.reencode_lib_skip.setToolTip("Give up on the clip it's on (it keeps its original) and go on with the next")
        self.reencode_lib_skip.clicked.connect(lambda: rl.JOB and rl.JOB.skip.set())
        self.reencode_lib_skip.hide()
        row.addWidget(self.reencode_lib_skip)
        row.addStretch(1)
        lay.addLayout(row)
        group.hide()
        self._reencode_group = group
        self._reencode_found = None
        if rl.JOB is not None and not rl.JOB.finished:
            group.show()
            self._watch_reencode()
        else:
            self._scan_reencode_candidates()
        return group

    def _scan_reencode_candidates(self) -> None:
        import threading
        from .. import reencode_library as rl
        result: list = []

        def work():
            try:
                result.append(rl.candidates())
            except Exception:  # noqa: BLE001
                result.append(("", []))
        threading.Thread(target=work, daemon=True, name="afterglow-reencode-scan").start()

        def poll():
            if not result:
                QTimer.singleShot(200, poll)
                return
            target, found = result[0]
            try:
                self._reencode_found = (target, found)
                if not target or not found:
                    self._reencode_group.hide()           # nothing to do: not shown at all
                    return
                name = rl.CODEC_NAMES.get(target, target.upper())
                size = sum(s for _i, _p, s in found)
                if target == "h264":
                    self.reencode_lib_note.setText(
                        f"{len(found)} clip{'s aren' if len(found) != 1 else ' isn'}'t H.264 ({size / 1e9:.1f} GB). "
                        f"Re-encode With is H.264, so they can go back to H.264: smoother to play, but bigger "
                        f"files. In place (same filters, overlays and dates); it runs in the background.")
                    self.reencode_lib_btn.setText(f"Re-encode {len(found)} Clip{'s' if len(found) != 1 else ''} to H.264…")
                    self.reencode_lib_btn.setEnabled(True)
                    self._reencode_group.show()
                    return
                self.reencode_lib_note.setText(
                    f"{len(found)} clip{'s aren' if len(found) != 1 else ' isn'}'t {name} ({size / 1e9:.1f} GB), but OBS "
                    f"records {name}. Re-encoding turns them into {name} with OBS's encoder, smaller (OBS's bitrate, "
                    f"at most 60 % of each clip's own; a clip that wouldn't shrink is left alone), in place (same "
                    f"filters, overlays and dates). It runs in the background and can take a while.")
                self.reencode_lib_btn.setText(f"Re-encode {len(found)} Clip{'s' if len(found) != 1 else ''} to {name}…")
                self.reencode_lib_btn.setEnabled(True)
                self._reencode_group.show()
            except RuntimeError:
                pass
        QTimer.singleShot(200, poll)

    def _reencode_library(self) -> None:
        from .. import reencode_library as rl
        from .custom_message_dialog import ask_confirm
        if not self._reencode_found or not self._reencode_found[1]:
            return
        target, found = self._reencode_found
        name = rl.CODEC_NAMES.get(target, target.upper())
        if not ask_confirm(self, "Re-encode Library",
                           f"Re-encode {len(found)} clip{'s' if len(found) != 1 else ''} to {name}?\n\n"
                           "Each clip's file is replaced (a re-encode can't be undone); a clip whose result "
                           "doesn't check out keeps its original. You can stop at any time.",
                           "Re-encode", danger=True):
            return
        rl.JOB = rl.Job([vid for vid, _p, _s in found]).start()
        self._watch_reencode()

    def _watch_reencode(self) -> None:
        from .. import reencode_library as rl
        job = rl.JOB
        try:
            if job is None:
                return
            total = len(job.ids)
            if job.finished:
                self.reencode_lib_cancel.hide()
                self.reencode_lib_skip.hide()
                self.reencode_lib_btn.show()
                msg = f"Re-encoded {job.done} of {total} clips."
                if job.skipped:
                    msg += f" {job.skipped} skipped."
                if job.cancel.is_set():
                    msg += " Stopped."
                if job.failed:
                    msg += f" {len(job.failed)} kept their original (it wouldn't get smaller, or the result didn't check out)."
                self.reencode_lib_note.setText(msg)
                rl.JOB = None
                QTimer.singleShot(4000, self._scan_reencode_candidates)   # anything left?
                return
            self.reencode_lib_btn.hide()
            self.reencode_lib_cancel.show()
            self.reencode_lib_skip.show()
            self.reencode_lib_note.setText(f"Re-encoding {job.done + len(job.failed) + job.skipped + 1} of {total}: "
                                           f"{job.current}…")
        except RuntimeError:
            return                                   # the page went away; the job carries on
        QTimer.singleShot(500, self._watch_reencode)

    def _clear_edit_backups(self) -> None:
        from .clear_backups import clear_edit_backups
        if clear_edit_backups(self) is not None:
            self._settings.clear_backups_keep_filters = list(
                config_module.load_readonly().clear_backups_keep_filters)

    def _edit_sidebar_buttons(self) -> None:
        """Settings > Appearance > Edit Sidebar Buttons (gui/sidebar_layout.py): saved
        and applied to the sidebar right away."""
        from .sidebar_layout import SidebarEditorDialog
        from .. import friends as friends_mod
        dlg = SidebarEditorDialog(self, show_friends=True)
        self._sidebar_dialog = dlg
        if dlg.exec() != SidebarEditorDialog.Accepted:
            return
        s = config_module.load()
        s.appearance.sidebar_layout = dlg.result_text()
        config_module.save(s)
        self._settings.appearance.sidebar_layout = s.appearance.sidebar_layout
        w = self.window()
        if hasattr(w, "apply_sidebar_layout"):
            w.apply_sidebar_layout()

    def _build_theme_group(self) -> CustomGroupBox:
        """Theme picker (gui/theme_presets.py). The choice saves like any other
        setting; it's applied by restarting the window ("Restart to Apply")."""
        from . import theme_presets
        group = CustomGroupBox("Theme")
        form = group.make_layout(QFormLayout)
        a = self._settings.appearance
        self.theme_combo = CustomComboBox()
        for tid in theme_presets.ORDER:
            self.theme_combo.addItem(theme_presets.NAMES[tid], tid)
        i = self.theme_combo.findData(getattr(a, "theme", "classic"))
        self.theme_combo.setCurrentIndex(max(0, i))
        # The combo keeps the choice (and saves it); what the user sees is a button
        # that opens the picker of live previews (gui/theme_picker.py).
        self.theme_combo.setVisible(False)
        self.theme_pick_btn = CustomButton(theme_presets.NAMES.get(self.theme_combo.currentData(), "Theme") + "  ▸")
        self.theme_pick_btn.setToolTip("Choose a theme from previews of each")
        self.theme_pick_btn.clicked.connect(self._open_theme_picker)
        theme_row = QHBoxLayout()
        theme_row.addWidget(self.theme_pick_btn)
        theme_row.addWidget(self.theme_combo)
        theme_row.addStretch(1)
        form.addRow("Theme:", theme_row)
        self.theme_blurb = QLabel("")
        self.theme_blurb.setWordWrap(True)
        form.addRow("", self.theme_blurb)
        self.theme_dark_check = CustomCheckBox()
        self.theme_dark_check.setChecked(bool(getattr(a, "theme_dark", False)))
        form.addRow("Dark Mode:", self.theme_dark_check)
        self.theme_anim_check = CustomCheckBox()
        self.theme_anim_check.setChecked(bool(getattr(a, "theme_animations", True)))
        self.theme_anim_check.setToolTip("The theme's moving background and card animations. "
                                         "Off: the same look, standing still.")
        form.addRow("Theme Animations:", self.theme_anim_check)
        self.theme_texture_check = CustomCheckBox()
        self.theme_texture_check.setChecked(bool(getattr(a, "theme_texture", True)))
        self.theme_texture_check.setToolTip("A real paper texture behind the page instead of a flat colour "
                                            "(themes that offer one: Newspaper).")
        tex_row = QHBoxLayout()
        tex_row.addWidget(self.theme_texture_check)
        self.paper_style_combo = CustomComboBox()
        self.paper_style_combo.addItem("Lined", "lined")
        self.paper_style_combo.addItem("Newsprint", "newsprint")
        i = self.paper_style_combo.findData(getattr(a, "paper_style", "lined"))
        self.paper_style_combo.setCurrentIndex(max(0, i))
        self.paper_style_combo.setToolTip("Lined: ruled lines and a margin, like notebook paper. "
                                          "Newsprint: grainy, uneven newspaper stock.")
        tex_row.addWidget(self.paper_style_combo)
        tex_row.addStretch(1)
        form.addRow("Paper Texture:", tex_row)
        self.theme_plain_check = CustomCheckBox()
        self.theme_plain_check.setChecked(bool(getattr(a, "theme_plain_text", False)))
        self.theme_plain_check.setToolTip("Keep the theme's look but use plain words: \"Search\" instead of "
                                          "\"Search the archive\", \"Editor\" instead of \"The Press Room\".")
        form.addRow("Toned Down Text:", self.theme_plain_check)
        self.theme_color_thumbs_check = CustomCheckBox()
        self.theme_color_thumbs_check.setChecked(bool(getattr(a, "theme_color_thumbs", False)))
        self.theme_color_thumbs_check.setToolTip("Themes that print clip thumbnails in black and white "
                                                 "(Newspaper's halftone): show them in colour instead.")
        form.addRow("Colour Thumbnails:", self.theme_color_thumbs_check)
        # Random Theme on Launch (gui/random_theme.py)
        self.random_theme_check = CustomCheckBox()
        self.random_theme_check.setChecked(bool(getattr(a, "random_theme", False)))
        self.random_theme_check.setToolTip("Every time afterglow opens, switch to one of the chosen themes "
                                           "at random (never the same one twice in a row).")
        self._random_theme_pool = getattr(a, "random_theme_pool", "") or ""
        self.random_theme_pick_btn = CustomButton("")
        self.random_theme_pick_btn.setToolTip("Choose which themes it picks from")
        self.random_theme_pick_btn.clicked.connect(self._choose_random_themes)
        rnd_row = QHBoxLayout()
        rnd_row.addWidget(self.random_theme_check)
        rnd_row.addWidget(self.random_theme_pick_btn)
        rnd_row.addStretch(1)
        form.addRow("Random Theme on Launch:", rnd_row)
        self.random_theme_check.toggled.connect(lambda _on: self._refresh_random_theme_btn())
        self._refresh_random_theme_btn()
        restart_row = QHBoxLayout()
        self.theme_status = QLabel("")
        self.theme_status.setWordWrap(True)
        self.theme_restart_btn = CustomButton("Restart to Apply")
        self.theme_restart_btn.setProperty("_ag_no_autosave", True)
        self.theme_restart_btn.clicked.connect(self._restart_for_theme)
        restart_row.addWidget(self.theme_status, stretch=1)
        restart_row.addWidget(self.theme_restart_btn)
        form.addRow("", restart_row)
        self._running_theme = (getattr(a, "theme", "classic"), bool(getattr(a, "theme_dark", False)),
                               bool(getattr(a, "theme_animations", True)), bool(getattr(a, "theme_texture", True)),
                               bool(getattr(a, "theme_plain_text", False)), getattr(a, "paper_style", "lined"))
        for w in (self.theme_combo, self.paper_style_combo):
            w.currentIndexChanged.connect(self._refresh_theme_controls)
        for w in (self.theme_dark_check, self.theme_anim_check, self.theme_texture_check, self.theme_plain_check):
            w.toggled.connect(self._refresh_theme_controls)
        self._refresh_theme_controls()
        return group

    def _refresh_random_theme_btn(self) -> None:
        from .random_theme import all_ids
        chosen = [t for t in self._random_theme_pool.split(",") if t.strip()]
        n = len(chosen) if chosen else len(all_ids())
        self.random_theme_pick_btn.setText(f"Themes ({n})…")
        self.random_theme_pick_btn.setEnabled(self.random_theme_check.isChecked())

    def _choose_random_themes(self) -> None:
        from .random_theme import all_ids
        from .themed_dialogs import ThemedDialog
        from . import theme_presets
        dlg = ThemedDialog("Random Theme: pick from", self)
        dlg.lay.addWidget(dlg.label("afterglow opens with one of these, at random.", dim=True))
        current = {t for t in self._random_theme_pool.split(",") if t.strip()} or set(all_ids())
        grid = QGridLayout()
        boxes = {}
        for i, tid in enumerate(all_ids()):
            cb = CustomCheckBox(theme_presets.NAMES.get(tid, tid))
            cb.setChecked(tid in current)
            grid.addWidget(cb, i // 2, i % 2)
            boxes[tid] = cb
        dlg.lay.addLayout(grid)
        sel = QHBoxLayout()
        all_btn = CustomButton("All")
        none_btn = CustomButton("None")
        all_btn.clicked.connect(lambda: [b.setChecked(True) for b in boxes.values()])
        none_btn.clicked.connect(lambda: [b.setChecked(False) for b in boxes.values()])
        sel.addWidget(all_btn)
        sel.addWidget(none_btn)
        sel.addStretch(1)
        dlg.lay.addLayout(sel)
        row, _ok = dlg.button_row("Save")
        dlg.lay.addLayout(row)
        self._random_theme_dialog = dlg
        if dlg.exec():
            picked = [t for t, b in boxes.items() if b.isChecked()]
            self._random_theme_pool = "" if len(picked) in (0, len(boxes)) else ",".join(picked)
            self._refresh_random_theme_btn()
            self._save()
        self._random_theme_dialog = None

    def _theme_choice(self) -> tuple:
        return (self.theme_combo.currentData() or "classic", self.theme_dark_check.isChecked(),
                self.theme_anim_check.isChecked(), self.theme_texture_check.isChecked(),
                self.theme_plain_check.isChecked(), self.paper_style_combo.currentData() or "lined")

    def _open_theme_picker(self) -> None:
        from .theme_picker import ThemePickerDialog
        dlg = ThemePickerDialog(self.theme_combo.currentData() or "classic", self.theme_dark_check.isChecked(), self)
        self._theme_picker = dlg
        if dlg.exec():
            i = self.theme_combo.findData(dlg.selected)
            if i >= 0:
                self.theme_combo.setCurrentIndex(i)
        self._theme_picker = None

    def _refresh_theme_controls(self, *_a) -> None:
        from . import theme_presets
        tid = self.theme_combo.currentData() or "classic"
        p = theme_presets.PRESETS.get(tid)
        self.theme_pick_btn.setText(theme_presets.NAMES.get(tid, tid) + "  ▸")
        self.theme_blurb.setText(p.blurb if p else "afterglow's own look, with every colour editable below.")
        self.theme_dark_check.setEnabled(bool(p and p.dark))
        self.theme_texture_check.setEnabled(bool(p and p.texture))
        self.paper_style_combo.setEnabled(bool(p and p.texture) and self.theme_texture_check.isChecked())
        self.theme_plain_check.setEnabled(p is not None)
        self.theme_color_thumbs_check.setEnabled(bool(p and p.thumb))
        changed = self._theme_choice() != self._running_theme
        self.theme_restart_btn.setVisible(changed)
        self.theme_status.setText("Saved — restart the window to switch." if changed else "")

    def _restart_for_theme(self) -> None:
        self._save(quiet=True)
        from .main_window import restart_app
        restart_app()

    def _build_appearance_group(self) -> CustomGroupBox:
        group = CustomGroupBox("Appearance")
        form = group.make_layout(QFormLayout)
        a = self._settings.appearance

        # ---- UI update (Phase 1) ----
        self.rounded_corners_check = CustomCheckBox()
        self.rounded_corners_check.setChecked(a.rounded_corners_enabled)
        form.addRow("Rounded Corners:", self.rounded_corners_check)

        self.rounded_corner_radius_spin = CustomSpinBox()
        self.rounded_corner_radius_spin.setRange(0, 100)
        self.rounded_corner_radius_spin.setSuffix(" px")
        self.rounded_corner_radius_spin.setValue(a.rounded_corner_radius)
        form.addRow("Corner Radius:", self.rounded_corner_radius_spin)

        self.custom_buttons_check = CustomCheckBox()
        self.custom_buttons_check.setChecked(a.custom_buttons_enabled)
        self.custom_buttons_check.setToolTip(
            "Custom-painted buttons matching your KDE theme's colors, in "
            "place of plain native/KDE-styled buttons."
        )
        form.addRow("Custom Buttons:", self.custom_buttons_check)

        self.afterglow_theme_check = CustomCheckBox()
        self.afterglow_theme_check.setChecked(a.afterglow_theme_enabled)
        self.afterglow_theme_check.setToolTip(
            "Overrides Custom Buttons' color source with fixed colors instead "
            "of your live KDE theme -- edit the actual colors under Settings > "
            "Advanced."
        )
        form.addRow("Afterglow Theme:", self.afterglow_theme_check)

        self.ui_padding_spin = CustomSpinBox()
        self.ui_padding_spin.setRange(0, 100)
        self.ui_padding_spin.setSuffix(" px")
        self.ui_padding_spin.setValue(a.ui_padding)
        self.ui_padding_spin.setToolTip(
            "Shared spacing used everywhere -- between video cards, around a "
            "card's own inner boxes, and (later) between sidebar panels."
        )
        form.addRow("Padding:", self.ui_padding_spin)

        card_text_row = QHBoxLayout()
        self.card_text_color_edit = CustomLineEdit(a.card_text_color)
        card_text_pick = CustomButton("Pick...")
        card_text_pick.clicked.connect(lambda: self._pick_color(self.card_text_color_edit))
        card_text_row.addWidget(self.card_text_color_edit)
        card_text_row.addWidget(card_text_pick)
        form.addRow("Card Text Color:", card_text_row)

        card_text_outline_row = QHBoxLayout()
        self.card_text_outline_color_edit = CustomLineEdit(a.card_text_outline_color)
        card_text_outline_pick = CustomButton("Pick...")
        card_text_outline_pick.clicked.connect(lambda: self._pick_color(self.card_text_outline_color_edit))
        card_text_outline_row.addWidget(self.card_text_outline_color_edit)
        card_text_outline_row.addWidget(card_text_outline_pick)
        form.addRow("Card Text Outline Color:", card_text_outline_row)

        self.card_text_outline_width_spin = CustomDoubleSpinBox()
        self.card_text_outline_width_spin.setRange(0.0, 10.0)
        self.card_text_outline_width_spin.setSingleStep(0.5)
        self.card_text_outline_width_spin.setValue(a.card_text_outline_width)
        self.card_text_outline_width_spin.setToolTip(
            "Only affects the title -- the smaller info/date/tag-name lines "
            "always render fill-only (no stroke) regardless of this setting, "
            "since even the thinnest usable outline swallows their whole "
            "glyph at that small a font size. Verified directly: even the "
            "default of 3.0 already makes the title's fill color completely "
            "invisible at this app's current title font size -- lower this "
            "if you want the two-tone fill+outline look back."
        )
        form.addRow("Card Text Outline Width:", self.card_text_outline_width_spin)

        self.filter_outline_check = CustomCheckBox()
        self.filter_outline_check.setChecked(a.filter_outline_enabled)
        self.filter_outline_check.setToolTip(
            "Outlines each filter icon's own shape (not a square) in the Card "
            "Text Outline Color above, unless a filter has its own override "
            "color set in Settings > Filters."
        )
        form.addRow("Filter Outline:", self.filter_outline_check)

        self.resize_text_check = CustomCheckBox()
        self.resize_text_check.setChecked(a.resize_text_to_fit)
        self.resize_text_check.setToolTip(
            "Shrinks a clip's title font just enough to keep it on one line "
            "instead of wrapping to a second."
        )
        form.addRow("Resize Text to Fit:", self.resize_text_check)

        self.extended_dates_check = CustomCheckBox()
        self.extended_dates_check.setChecked(a.extended_dates)
        self.extended_dates_check.setToolTip(
            "Shows the full date and time (down to the second, whatever's "
            "in the video's own metadata) everywhere a video's date is "
            "shown, instead of just the date."
        )
        form.addRow("Extended Dates:", self.extended_dates_check)

        self.inactive_border_width_spin = CustomSpinBox()
        self.inactive_border_width_spin.setRange(0, 50)
        self.inactive_border_width_spin.setValue(a.inactive_border_width)
        form.addRow("Inactive Border Width:", self.inactive_border_width_spin)

        self.inactive_border_brightness_spin = CustomSpinBox()
        self.inactive_border_brightness_spin.setRange(0, 100)
        self.inactive_border_brightness_spin.setSuffix("%")
        self.inactive_border_brightness_spin.setValue(a.inactive_border_brightness)
        form.addRow("Inactive Border Brightness:", self.inactive_border_brightness_spin)

        self.active_border_width_spin = CustomSpinBox()
        self.active_border_width_spin.setRange(0, 50)
        self.active_border_width_spin.setValue(a.active_border_width)
        form.addRow("Active Border Width:", self.active_border_width_spin)

        self.active_border_brightness_spin = CustomSpinBox()
        self.active_border_brightness_spin.setRange(0, 100)
        self.active_border_brightness_spin.setSuffix("%")
        self.active_border_brightness_spin.setValue(a.active_border_brightness)
        form.addRow("Active Border Brightness:", self.active_border_brightness_spin)

        # Per-button multiplier ON TOP OF the two shared brightness
        # settings above -- 100% = no change from the shared value for
        # that button; e.g. 50% here darkens this ONE button further
        # still, while values above 100% only get back toward "no
        # darkening at all" rather than actually brightening past it
        # (see _ScalingIconButton's own comment on why).
        self.library_border_brightness_mult_spin = CustomSpinBox()
        self.library_border_brightness_mult_spin.setRange(0, 200)
        self.library_border_brightness_mult_spin.setSuffix("%")
        self.library_border_brightness_mult_spin.setValue(a.library_border_brightness_multiplier)
        form.addRow("Library Border Brightness Multiplier:", self.library_border_brightness_mult_spin)

        self.editor_border_brightness_mult_spin = CustomSpinBox()
        self.editor_border_brightness_mult_spin.setRange(0, 200)
        self.editor_border_brightness_mult_spin.setSuffix("%")
        self.editor_border_brightness_mult_spin.setValue(a.editor_border_brightness_multiplier)
        form.addRow("Editor Border Brightness Multiplier:", self.editor_border_brightness_mult_spin)

        self.settings_border_brightness_mult_spin = CustomSpinBox()
        self.settings_border_brightness_mult_spin.setRange(0, 200)
        self.settings_border_brightness_mult_spin.setSuffix("%")
        self.settings_border_brightness_mult_spin.setValue(a.settings_border_brightness_multiplier)
        form.addRow("Settings Border Brightness Multiplier:", self.settings_border_brightness_mult_spin)

        # Shared across all three sidebar buttons (see
        # AppearanceSettings.sidebar_border_image_path's own comment for
        # why this one isn't per-button like the multipliers above).
        sidebar_image_row = QHBoxLayout()
        self.sidebar_border_image_edit = CustomLineEdit(a.sidebar_border_image_path)
        self.sidebar_border_image_edit.setPlaceholderText("(use the built-in gradient)")
        sidebar_image_browse = CustomButton("Browse...")
        sidebar_image_browse.clicked.connect(
            lambda: self._browse_border_image(self.sidebar_border_image_edit)
        )
        sidebar_image_row.addWidget(self.sidebar_border_image_edit)
        sidebar_image_row.addWidget(sidebar_image_browse)
        form.addRow("Sidebar Border Image:", sidebar_image_row)

        self.sidebar_border_hue_shift_spin = CustomSpinBox()
        self.sidebar_border_hue_shift_spin.setRange(0, 359)
        self.sidebar_border_hue_shift_spin.setSuffix("\u00b0")
        self.sidebar_border_hue_shift_spin.setValue(a.sidebar_border_hue_shift)
        form.addRow("Sidebar Border Hue Shift:", self.sidebar_border_hue_shift_spin)

        self.settings_border_combo = CustomComboBox()
        self.settings_border_combo.setStyleSheet(combo_box_stylesheet(a))
        self.settings_border_combo.addItem("Disabled", "disabled")
        self.settings_border_combo.addItem("Only when on the settings page", "only_settings")
        self.settings_border_combo.addItem("Always", "always")
        index = self.settings_border_combo.findData(a.settings_border_mode)
        self.settings_border_combo.setCurrentIndex(index if index >= 0 else 1)
        form.addRow("Border around Settings?", self.settings_border_combo)

        self.unedited_selected_border_width_spin = CustomSpinBox()
        # Range max used to be 50 while the actual default (see
        # config.py) had already been doubled past that several times
        # (72, then 144) -- QSpinBox.setValue() silently CLAMPS an
        # out-of-range value rather than erroring, so every time this
        # page was opened the field silently displayed 50 instead of
        # the real value, and clicking Save (for ANY reason, even an
        # unrelated field) would write that clamped 50 back over the
        # real setting. This is almost certainly the actual bug behind
        # "changing the thickness in the past doesn't seem to have
        # worked" -- found directly by comparing this range against
        # AppearanceSettings' own default, not guessed. Raised well
        # past the current default so the same mistake doesn't quietly
        # recur the next time this value needs to grow.
        self.unedited_selected_border_width_spin.setRange(0, 400)
        self.unedited_selected_border_width_spin.setValue(a.unedited_selected_border_width)
        form.addRow("Unedited/Selected Border Width:", self.unedited_selected_border_width_spin)

        self.unedited_highlight_brightness_spin = CustomSpinBox()
        self.unedited_highlight_brightness_spin.setRange(0, 100)
        self.unedited_highlight_brightness_spin.setSuffix("%")
        self.unedited_highlight_brightness_spin.setValue(a.unedited_highlight_brightness)
        form.addRow("Unedited Highlight Brightness:", self.unedited_highlight_brightness_spin)

        unedited_image_row = QHBoxLayout()
        self.unedited_border_image_edit = CustomLineEdit(a.unedited_border_image_path)
        self.unedited_border_image_edit.setPlaceholderText("(use the built-in gradient)")
        unedited_image_browse = CustomButton("Browse...")
        unedited_image_browse.clicked.connect(
            lambda: self._browse_border_image(self.unedited_border_image_edit)
        )
        unedited_image_row.addWidget(self.unedited_border_image_edit)
        unedited_image_row.addWidget(unedited_image_browse)
        form.addRow("Unedited Border Image:", unedited_image_row)

        self.unedited_border_hue_shift_spin = CustomSpinBox()
        self.unedited_border_hue_shift_spin.setRange(0, 359)
        self.unedited_border_hue_shift_spin.setSuffix("\u00b0")
        self.unedited_border_hue_shift_spin.setValue(a.unedited_border_hue_shift)
        form.addRow("Unedited Border Hue Shift:", self.unedited_border_hue_shift_spin)

        selected_image_row = QHBoxLayout()
        self.selected_border_image_edit = CustomLineEdit(a.selected_border_image_path)
        self.selected_border_image_edit.setPlaceholderText("(use the built-in gold/white gradient)")
        selected_image_browse = CustomButton("Browse...")
        selected_image_browse.clicked.connect(
            lambda: self._browse_border_image(self.selected_border_image_edit)
        )
        selected_image_row.addWidget(self.selected_border_image_edit)
        selected_image_row.addWidget(selected_image_browse)
        form.addRow("Selected Border Image:", selected_image_row)

        self.filter_icon_size_spin = CustomSpinBox()
        self.filter_icon_size_spin.setRange(8, 200)
        self.filter_icon_size_spin.setSuffix(" px")
        self.filter_icon_size_spin.setValue(a.filter_icon_size)
        form.addRow("Filter Icons Size:", self.filter_icon_size_spin)

        # Replaces the old single "Library Page Icons Size" -- that one
        # setting was actually wired to all three sidebar nav buttons at
        # once (a bug) and had no effect at all on the Library page's own
        # tab icons, despite the name. Five independent settings now:
        # three for the sidebar nav buttons (Library/Editor/Settings),
        # two for the Library page's own Local ("Saved Videos")/Uploaded
        # tab icons.
        self.library_icon_size_spin = CustomSpinBox()
        self.library_icon_size_spin.setRange(10, 200)
        self.library_icon_size_spin.setSuffix("%")
        self.library_icon_size_spin.setValue(a.library_icon_size)
        form.addRow("Library Icon Size (sidebar):", self.library_icon_size_spin)

        self.editor_icon_size_spin = CustomSpinBox()
        self.editor_icon_size_spin.setRange(10, 200)
        self.editor_icon_size_spin.setSuffix("%")
        self.editor_icon_size_spin.setValue(a.editor_icon_size)
        form.addRow("Editor Icon Size (sidebar):", self.editor_icon_size_spin)

        self.settings_icon_size_spin = CustomSpinBox()
        self.settings_icon_size_spin.setRange(10, 200)
        self.settings_icon_size_spin.setSuffix("%")
        self.settings_icon_size_spin.setValue(a.settings_icon_size)
        form.addRow("Settings Icon Size (sidebar):", self.settings_icon_size_spin)

        self.saved_videos_icon_size_spin = CustomSpinBox()
        self.saved_videos_icon_size_spin.setRange(10, 200)
        self.saved_videos_icon_size_spin.setSuffix("%")
        self.saved_videos_icon_size_spin.setValue(a.saved_videos_icon_size)
        form.addRow("Saved Videos Icon Size (Library tab):", self.saved_videos_icon_size_spin)

        self.uploaded_videos_icon_size_spin = CustomSpinBox()
        self.uploaded_videos_icon_size_spin.setRange(10, 200)
        self.uploaded_videos_icon_size_spin.setSuffix("%")
        self.uploaded_videos_icon_size_spin.setValue(a.uploaded_videos_icon_size)
        form.addRow("Uploaded Videos Icon Size (Library tab):", self.uploaded_videos_icon_size_spin)

        # A combo box rather than a checkbox pair (Fullscreen + Maximized)
        # deliberately -- two independent checkboxes could both end up
        # checked at once, which has no sensible meaning. Moved here from
        # Clipping since it's a startup-appearance choice.
        self.startup_window_mode_combo = CustomComboBox()
        self.startup_window_mode_combo.setStyleSheet(combo_box_stylesheet(a))
        self.startup_window_mode_combo.addItem("Normal", "normal")
        self.startup_window_mode_combo.addItem("Maximized", "maximized")
        self.startup_window_mode_combo.addItem("Fullscreen", "fullscreen")
        index = self.startup_window_mode_combo.findData(a.startup_window_mode)
        self.startup_window_mode_combo.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Startup Window Mode:", self.startup_window_mode_combo)

        self.merge_library_check = CustomCheckBox()
        self.merge_library_check.setChecked(bool(getattr(a, "merge_library_tabs", False)))
        self.merge_library_check.setToolTip(
            "Hide the Local / Uploaded pages and show every clip in one grid. "
            "Uploaded clips whose file was deleted act on the YouTube copy.")
        form.addRow("Merge Local and Uploaded:", self.merge_library_check)

        self.hide_card_filters_check = CustomCheckBox()
        self.hide_card_filters_check.setChecked(bool(getattr(a, "hide_card_filters", False)))
        self.hide_card_filters_check.setToolTip("Library cards show no filter icons or names "
                                                "(right-click a card > Filters still works).")
        form.addRow("Hide Filters:", self.hide_card_filters_check)
        self.hide_card_actions_check = CustomCheckBox()
        self.hide_card_actions_check.setChecked(bool(getattr(a, "hide_card_actions", False)))
        self.hide_card_actions_check.setToolTip("Library cards show no Edit / Copy / Filters / Delete buttons "
                                                "(right-click a card for everything).")
        form.addRow("Hide Quick Action Buttons:", self.hide_card_actions_check)
        self.simple_friend_layout_check = CustomCheckBox()
        self.simple_friend_layout_check.setChecked(bool(getattr(a, "simple_cards_friend_layout", False)))
        self.simple_friend_layout_check.setToolTip(
            "Library cards exactly like a friend's library: a plain card with the thumbnail, title and "
            "the same info lines (Settings > Friends > Simple Friend Cards). No buttons.")
        form.addRow("Same Layout as Friends:", self.simple_friend_layout_check)

        self.binary_units_check = CustomCheckBox()
        self.binary_units_check.setChecked(bool(getattr(a, "binary_units", True)))
        self.binary_units_check.setToolTip(
            "File sizes in gibibytes, mebibytes... (GiB, MiB: 1024s). "
            "Off: gigabytes, megabytes (GB, MB: 1000s).")
        form.addRow("Ibibytes:", self.binary_units_check)

        self.sidebar_edit_btn = CustomButton("Edit Sidebar Buttons…")
        self.sidebar_edit_btn.setToolTip("Resize the sidebar's buttons (drag the gaps between them) and "
                                         "swap their places")
        self.sidebar_edit_btn.setProperty("_ag_no_autosave", True)
        self.sidebar_edit_btn.clicked.connect(self._edit_sidebar_buttons)
        form.addRow("Sidebar:", self.sidebar_edit_btn)

        note = QLabel(
            "Sidebar/border settings apply next launch (the sidebar buttons "
            "are only ever built once)."
        )
        note.setStyleSheet("color: gray;")
        note.setWordWrap(True)
        form.addRow("", note)

        self._split_deep_appearance(form)
        return group

    # The fine-grained appearance knobs (exact paddings, border widths and
    # brightnesses, border images, icon sizes...) live under "Deep Appearance",
    # folded away until asked for; the everyday ones stay on top.
    _DEEP_APPEARANCE_ROWS = (
        "Padding:", "Card Text Outline Color:", "Card Text Outline Width:",
        "Inactive Border Width:", "Inactive Border Brightness:", "Active Border Width:",
        "Active Border Brightness:", "Library Border Brightness Multiplier:",
        "Editor Border Brightness Multiplier:", "Settings Border Brightness Multiplier:",
        "Sidebar Border Image:", "Sidebar Border Hue Shift:", "Border around Settings?",
        "Unedited/Selected Border Width:", "Unedited Highlight Brightness:", "Unedited Border Image:",
        "Unedited Border Hue Shift:", "Selected Border Image:", "Filter Icons Size:",
        "Library Icon Size (sidebar):", "Editor Icon Size (sidebar):", "Settings Icon Size (sidebar):",
        "Saved Videos Icon Size (Library tab):", "Uploaded Videos Icon Size (Library tab):",
    )

    def _split_deep_appearance(self, form: QFormLayout) -> None:
        """Move the Deep Appearance rows out of `form` into a folded section
        at its end, opened by a "Deep Appearance ▸" button."""
        deep = QWidget()
        deep_form = QFormLayout(deep)
        deep_form.setContentsMargins(16, 4, 0, 4)
        moved = 0
        row = 0
        while row < form.rowCount():
            item = form.itemAt(row, QFormLayout.LabelRole)
            lab = item.widget() if item is not None else None
            text = lab.text() if isinstance(lab, QLabel) else ""
            if text in self._DEEP_APPEARANCE_ROWS:
                taken = form.takeRow(row)
                field = taken.fieldItem
                label_w = taken.labelItem.widget() if taken.labelItem is not None else None
                if field is not None and field.widget() is not None:
                    deep_form.addRow(label_w, field.widget())
                elif field is not None and field.layout() is not None:
                    deep_form.addRow(label_w, field.layout())
                moved += 1
                continue
            row += 1
        self.deep_appearance_btn = CustomButton("Deep Appearance  ▸")
        self.deep_appearance_btn.setProperty("_ag_no_autosave", True)
        self.deep_appearance_btn.setToolTip("Exact paddings, border widths and brightnesses, border images, icon sizes")
        self.deep_appearance = deep
        deep.setVisible(False)

        def toggle():
            on = deep.isHidden()
            deep.setVisible(on)
            self.deep_appearance_btn.setText("Deep Appearance  ▾" if on else "Deep Appearance  ▸")
        self.deep_appearance_btn.clicked.connect(toggle)
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.deep_appearance_btn)
        btn_row.addStretch(1)
        form.addRow("", btn_row)
        form.addRow(deep)
        self._deep_appearance_count = moved

    def _build_editor_group(self) -> QWidget:
        """The "Editor" header: Advanced Editor preferences."""
        a = self._settings.appearance
        group = CustomGroupBox("Editor")
        form = group.make_layout(QFormLayout)
        self.editor_handle_side_combo = CustomComboBox()
        self.editor_handle_side_combo.setStyleSheet(combo_box_stylesheet(a))
        self.editor_handle_side_combo.addItem("Left", "left")
        self.editor_handle_side_combo.addItem("Right", "right")
        index = self.editor_handle_side_combo.findData(a.editor_track_handle_side)
        self.editor_handle_side_combo.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Track Handle Side:", self.editor_handle_side_combo)
        note = QLabel("Which side of the timeline the track headers (with the 3-line reorder handle) sit on. "
                      "Applies next launch.")
        note.setStyleSheet("color: gray;")
        note.setWordWrap(True)
        form.addRow("", note)
        return group

    def _browse_clips_dir(self) -> None:
        path = get_existing_directory(self, "Choose Clips Folder", self.clips_dir_edit.text())
        if path:
            self.clips_dir_edit.setText(path)

    def _browse_default_sound(self) -> None:
        path, _ = get_open_file_name(
            self, "Choose Default Sound", "", "Audio Files (*.wav *.mp3 *.ogg *.flac);;All Files (*)"
        )
        if path:
            self.default_sound_edit.setText(path)

    def _browse_border_image(self, edit: QLineEdit) -> None:
        path, _ = get_open_file_name(
            self, "Choose Border Image", "", "Image Files (*.png *.jpg *.jpeg *.bmp *.webp);;All Files (*)"
        )
        if path:
            edit.setText(path)

    # ------------------------------------------------------------ Afterglow Theme group

    def _build_afterglow_theme_group(self) -> CustomGroupBox:
        group = CustomGroupBox("Afterglow Theme")
        form = group.make_layout(QFormLayout)
        a = self._settings.appearance

        accent_row, self.afterglow_accent_edit = self._build_color_row(a.afterglow_color_accent)
        form.addRow("Accent (buttons, card info box):", accent_row)

        card_bg_row, self.afterglow_card_bg_edit = self._build_color_row(a.afterglow_color_card_background)
        form.addRow("Card Background:", card_bg_row)

        app_bg_row, self.afterglow_app_bg_edit = self._build_color_row(a.afterglow_color_app_background)
        form.addRow("App Background:", app_bg_row)

        library_row, self.afterglow_library_edit = self._build_color_row(a.afterglow_color_library)
        form.addRow("Library Pages:", library_row)

        turquoise_row, self.afterglow_turquoise_edit = self._build_color_row(a.afterglow_color_turquoise)
        form.addRow("Local/Uploaded Tab Icons:", turquoise_row)

        note = QLabel(
            "These only take effect when both Custom Buttons and Afterglow "
            "Theme are on (Settings > General)."
        )
        note.setWordWrap(True)
        form.addRow(note)

        return group

    def show_tab(self, label: str) -> bool:
        """Switch to the settings tab called `label` ("Clipping", "Filters", ...)."""
        try:
            index = self._tab_labels.index(label)
        except ValueError:
            return False
        self._build_tab(index)
        button = self._tab_button_group.button(index)
        if button is not None:
            button.setChecked(True)
        self._settings_stack.setCurrentIndex(index)
        return True

    def _build_setup_guide_group(self) -> CustomGroupBox:
        group = CustomGroupBox("Setup Guide")
        layout = group.make_layout(QVBoxLayout)
        self.setup_guide_btn = CustomButton("Open Setup Guide...")
        self.setup_guide_btn.setProperty("_ag_no_autosave", True)
        self.setup_guide_btn.clicked.connect(lambda _c=False: self._open_setup_guide())
        layout.addWidget(self.setup_guide_btn)
        note = QLabel("Walks through everything afterglow needs (OBS connection, replay buffer, keyframe "
                      "interval, hotkey daemon, clip options) and shows which steps are done.")
        note.setWordWrap(True)
        layout.addWidget(note)
        return group

    def _open_setup_guide(self) -> None:
        opener = getattr(self.window(), "show_setup_guide", None)
        if opener is not None:
            opener()

    def _build_reset_group(self) -> CustomGroupBox:
        """Recovery tools for exactly the class of problem that's come
        up repeatedly: a color or setting default changes in a new
        build, but an already-saved config keeps showing the OLD
        value, and it can look indistinguishable from a real rendering
        bug from the outside. Added directly on the request --
        "before assuming there is a bug" -- as the first thing to try."""
        group = CustomGroupBox("Reset")
        layout = group.make_layout(QVBoxLayout)

        colors_btn = CustomButton("Revert to Default Colors")
        colors_btn.clicked.connect(self._revert_default_colors)
        layout.addWidget(colors_btn)

        settings_btn = CustomButton("Revert to Default Settings")
        settings_btn.clicked.connect(self._revert_default_settings)
        layout.addWidget(settings_btn)

        note = QLabel(
            "\"Revert to Default Colors\" resets just the Afterglow Theme "
            "and card-text colors above. \"Revert to Default Settings\" "
            "resets every appearance setting (padding, borders, rounding, "
            "etc., in addition to colors) -- reopen Settings afterward to "
            "see the reset values reflected everywhere."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        return group

    def _build_import_export_group(self) -> CustomGroupBox:
        """Export the ENTIRE current config (not just appearance) to an
        arbitrary file, or replace it wholesale from one -- per Max's
        request, for handing a "new default settings" file back to a
        future Claude session rather than describing every field by
        hand. Distinct from the Reset group above: Reset always goes to
        this BUILD's own code defaults; Import/Export moves a real,
        specific config file in and out of the app."""
        group = CustomGroupBox("Import / Export Settings")
        layout = group.make_layout(QVBoxLayout)

        export_btn = CustomButton("Export Settings...")
        export_btn.clicked.connect(self._export_settings)
        layout.addWidget(export_btn)

        import_btn = CustomButton("Import Settings...")
        import_btn.clicked.connect(self._import_settings)
        layout.addWidget(import_btn)

        note = QLabel(
            "Exports/imports the whole config file (all tabs, not just "
            "Advanced) as a single .toml file. Importing replaces every "
            "current setting and reopens this page to reflect it."
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        return group

    def _build_throttle_group(self) -> CustomGroupBox:
        from .. import throttle
        group = CustomGroupBox("Processing Throttle")
        layout = group.make_layout(QVBoxLayout)
        form = QFormLayout()
        layout.addLayout(form)
        self.throttle_combo = CustomComboBox()
        self.throttle_combo.setStyleSheet(combo_box_stylesheet(self._settings.appearance))
        for mode in throttle.MODES:
            self.throttle_combo.addItem(throttle.MODE_LABELS[mode], mode)
        index = self.throttle_combo.findData(getattr(self._settings, "processing_throttle", "off"))
        self.throttle_combo.setCurrentIndex(index if index >= 0 else 0)
        form.addRow("Throttle:", self.throttle_combo)
        note = QLabel(
            "Slows afterglow's own work after a capture (trimming, thumbnails, the input overlay render) "
            "so the game you're playing keeps its frame rate. Light / Medium / Heavy let that work run "
            "70% / 45% / 20% of the time; Auto follows how busy your CPU and GPU are and backs off as "
            "they fill up. While a clip is processing, click the clip indicator's loading circle (or the "
            "clapper, if it stays) to turn throttling off for now -- \"THROTTLING = OFF\" shows above it; "
            "click again to turn it back on.")
        note.setWordWrap(True)
        layout.addWidget(note)
        return group

    def _build_performance_group(self) -> CustomGroupBox:
        group = CustomGroupBox("Performance")
        layout = group.make_layout(QVBoxLayout)

        self.offload_scan_checkbox = CustomCheckBox("Offload library scanning to the background daemon")
        self.offload_scan_checkbox.setChecked(self._settings.offload_library_scan_to_daemon)
        self.offload_scan_checkbox.toggled.connect(self._save)
        layout.addWidget(self.offload_scan_checkbox)

        note = QLabel(
            "When on, the app itself skips scanning the clips folder and "
            "cleaning up the library on every open/refresh -- the background "
            "daemon does that continuously instead (it's already running for "
            "hotkey capture), and the app just reads whatever it's already "
            "found. Fewer redundant filesystem scans overall. Takes effect "
            "immediately, no restart needed for either the app or the daemon."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        self.preload_pages_checkbox = CustomCheckBox("Preload Pages")
        self.preload_pages_checkbox.setChecked(self._settings.preload_pages)
        self.preload_pages_checkbox.setToolTip(
            "While afterglow sits idle, build the Settings, Editor and Friends pages in the "
            "background (one at a time) so they open instantly. Off: each is built the first "
            "time you open it.")
        self.preload_pages_checkbox.toggled.connect(self._save)
        layout.addWidget(self.preload_pages_checkbox)

        self.auto_copy_mp4_checkbox = CustomCheckBox("Auto Copy as MP4")
        self.auto_copy_mp4_checkbox.setChecked(self._settings.auto_copy_as_mp4)
        self.auto_copy_mp4_checkbox.toggled.connect(self._save)
        layout.addWidget(self.auto_copy_mp4_checkbox)

        mp4_note = QLabel(
            "When on, Copying a video whose file isn't already .mp4 puts a "
            ".mp4-named copy on the clipboard instead of the original "
            "extension -- a pure rename via a fresh copy, not a remux or "
            "re-encode of any kind. The original file in the library is "
            "never touched."
        )
        mp4_note.setWordWrap(True)
        layout.addWidget(mp4_note)
        return group

    def _export_settings(self) -> None:
        path, _ = get_save_file_name(
            self, "Export Settings", "afterglow-settings.toml", "TOML Files (*.toml)"
        )
        if not path:
            return
        try:
            config_module.export_to_file(path)
        except OSError as exc:
            show_message(self, "Export Failed", f"Could not write settings to {path}:\n{exc}")

    def _import_settings(self) -> None:
        path, _ = get_open_file_name(self, "Import Settings", "", "TOML Files (*.toml)")
        if not path:
            return
        try:
            config_module.import_from_file(path)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            show_message(self, "Import Failed", f"Could not read settings from {path}:\n{exc}")
            return
        self._autosave_timer.stop()
        self._autosave_ready = False
        show_message(self, "Settings Imported", "Settings were imported successfully.")
        self.rebuild_requested.emit()

    def _revert_default_colors(self) -> None:
        defaults = config_module.AppearanceSettings()
        self.afterglow_accent_edit.setText(defaults.afterglow_color_accent)
        self.afterglow_card_bg_edit.setText(defaults.afterglow_color_card_background)
        self.afterglow_app_bg_edit.setText(defaults.afterglow_color_app_background)
        self.afterglow_library_edit.setText(defaults.afterglow_color_library)
        self.afterglow_turquoise_edit.setText(defaults.afterglow_color_turquoise)
        self.card_text_color_edit.setText(defaults.card_text_color)
        self.card_text_outline_color_edit.setText(defaults.card_text_outline_color)
        self._save()

    def _revert_default_settings(self) -> None:
        settings = config_module.load()
        settings.appearance = config_module.AppearanceSettings()
        config_module.save(settings)
        self._settings = settings
        self._autosave_timer.stop()
        self._autosave_ready = False
        show_message(self, "Reverted", "All appearance settings have been reset to their defaults.")
        self.rebuild_requested.emit()

    def _build_color_row(self, initial_hex: str) -> tuple[QHBoxLayout, QLineEdit]:
        row = QHBoxLayout()
        edit = CustomLineEdit(initial_hex)
        edit.setMaxLength(9)  # "#RRGGBB" or "#AARRGGBB"
        pick_btn = CustomButton("Pick...")
        pick_btn.clicked.connect(lambda: self._pick_color(edit))
        row.addWidget(edit)
        row.addWidget(pick_btn)
        return row, edit

    def _pick_color(self, edit: QLineEdit) -> None:
        current = QColor(edit.text().strip())
        if not current.isValid():
            current = QColor("#ffffff")
        color = get_color(current, self, "Choose Color")
        if color.isValid():
            edit.setText(color.name())

    def _open_advanced_sound_dialog(self) -> None:
        from .advanced_sound_dialog import AdvancedSoundDialog
        dialog = AdvancedSoundDialog(
            self._pending_advanced_sounds, self._pending_error_sounds,
            self._pending_default_error_sound, parent=self,
        )
        if dialog.exec():
            self._pending_advanced_sounds = dialog.get_advanced_sounds()
            self._pending_error_sounds = dialog.get_error_sounds()
            self._pending_default_error_sound = dialog.get_default_error_sound()

    # ------------------------------------------------------------ clip options group

    def _build_clip_options_group(self) -> CustomGroupBox:
        group = CustomGroupBox("Clip Options")
        outer = group.make_layout(QVBoxLayout)

        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        self.rows_container = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.addStretch(1)
        scroll.setWidget(self.rows_container)
        # The Clipping tab scrolls as a whole (see _add_settings_tab), so a stretch factor alone
        # lets this list shrink to nothing under the tall Clip Indicator group above it: give it
        # a floor of about one and a half rows.
        scroll.setMinimumHeight(CLIP_OPTIONS_MIN_HEIGHT)
        outer.addWidget(scroll, stretch=1)

        add_btn = CustomButton("+ Add Clip Option")
        add_btn.clicked.connect(lambda: self._add_row())
        outer.addWidget(add_btn)

        return group

    def _load_clip_configs(self) -> None:
        for cfg in clips.list_clip_configs():
            self._add_row(cfg.id, cfg.name, cfg.length_seconds, cfg.sound_path, cfg.hotkey, overlay={
                "overlay_enabled": cfg.overlay_enabled, "overlay_pieces": cfg.overlay_pieces,
                "overlay_visible_default": cfg.overlay_visible_default, "overlay_offset_ms": cfg.overlay_offset_ms,
                "overlay_placements": cfg.overlay_placements},
                indicator={"indicator_colors": cfg.indicator_colors, "indicator_icon_path": cfg.indicator_icon_path,
                           "indicator_clap_sound": cfg.indicator_clap_sound},
                youtube_playlist=cfg.youtube_playlist)

    def _add_row(self, clip_config_id: int | None = None, name: str = "New Clip",
                 length_seconds: int = 30, sound_path: str | None = None,
                 hotkey: str | None = None, overlay: dict | None = None, indicator: dict | None = None,
                 youtube_playlist: str = "") -> None:
        row = ClipConfigRow(clip_config_id, name, length_seconds, sound_path, hotkey, overlay=overlay,
                            indicator=indicator, indicator_style_provider=self.indicator_group.style_dict,
                            youtube_playlist=youtube_playlist)
        row.delete_requested.connect(lambda: self._remove_row(row))
        row.changed.connect(self._schedule_autosave)    # incl. a recorded hotkey / overlay options
        # insert before the trailing stretch
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)
        self._rows.append(row)

    def _remove_row(self, row: ClipConfigRow) -> None:
        if row.clip_config_id is not None:
            self._deleted_ids.add(row.clip_config_id)
        self._rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self._schedule_autosave()

    # ------------------------------------------------------------ save

    def _describe_encoder(self) -> None:
        """Re-encode With's note (which encoder that means here), worked out
        off the GUI thread (it test-encodes once)."""
        import threading
        from .. import encoders
        mode = self.reencode_combo.currentData() or "obs"
        self.reencode_info.setText("…")
        result: list = []

        class _S:
            reencode_encoder = mode

        def work():
            try:
                result.append(encoders.describe(_S()))
            except Exception as e:  # noqa: BLE001
                result.append(str(e))
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if result:
                try:
                    self.reencode_info.setText(result[0])
                except RuntimeError:
                    pass
            else:
                QTimer.singleShot(150, poll)
        QTimer.singleShot(150, poll)

    def _save(self, quiet: bool = False) -> None:
        self._autosave_timer.stop()
        self._ensure_all_built()
        # Validate all rows first so a bad row doesn't leave things half-saved.
        seen_names = set()
        for row in self._rows:
            fields = row.to_fields()
            if not fields["name"]:
                self._problem(quiet, "Invalid Clip Option", "Every clip option needs a name.")
                return
            key = fields["name"].lower()
            if key in seen_names:
                self._problem(
                    quiet, "Duplicate Name",
                    f"Clip option name '{fields['name']}' is used more than once. "
                    f"Names must be unique.",
                )
                return
            seen_names.add(key)

        self._settings.obs.auto_keyframe_interval = self.obs_auto_keyint_check.isChecked()
        self._settings.obs.host = self.obs_host_edit.text().strip()
        self._settings.obs.port = self.obs_port_spin.value()
        self._settings.obs.password = self.obs_password_edit.text()
        self._settings.obs.wait_after_replay_buffer_finishes_sec = (
            self.obs_wait_after_finish_spin.value()
        )
        self._settings.clips_dir = self.clips_dir_edit.text().strip()
        self._settings.quick_convert_format = self.quick_convert_format_combo.currentData() or "mkv"
        self._settings.quick_convert_mode = self.quick_convert_mode_combo.currentData() or "replace"
        self._settings.reencode_encoder = self.reencode_combo.currentData() or "obs"
        if hasattr(self, "tidy_check"):
            self._settings.tidy_old_clips = self.tidy_check.isChecked()
            self._settings.tidy_after_days = self.tidy_days_spin.value()
        self._settings.default_sound_path = self.default_sound_edit.text().strip()
        self._settings.advanced_sounds = dict(self._pending_advanced_sounds)
        self._settings.error_sounds = dict(self._pending_error_sounds)
        self._settings.default_error_sound_path = self._pending_default_error_sound
        self._settings.offload_library_scan_to_daemon = self.offload_scan_checkbox.isChecked()
        self._settings.preload_pages = self.preload_pages_checkbox.isChecked()
        self._settings.auto_copy_as_mp4 = self.auto_copy_mp4_checkbox.isChecked()
        self._settings.processing_throttle = self.throttle_combo.currentData() or "off"

        a = self._settings.appearance
        a.rounded_corners_enabled = self.rounded_corners_check.isChecked()
        a.rounded_corner_radius = self.rounded_corner_radius_spin.value()
        a.custom_buttons_enabled = self.custom_buttons_check.isChecked()
        a.afterglow_theme_enabled = self.afterglow_theme_check.isChecked()
        a.ui_padding = self.ui_padding_spin.value()
        a.filter_outline_enabled = self.filter_outline_check.isChecked()
        a.resize_text_to_fit = self.resize_text_check.isChecked()
        a.extended_dates = self.extended_dates_check.isChecked()
        a.inactive_border_width = self.inactive_border_width_spin.value()
        a.inactive_border_brightness = self.inactive_border_brightness_spin.value()
        a.active_border_width = self.active_border_width_spin.value()
        a.active_border_brightness = self.active_border_brightness_spin.value()
        a.library_border_brightness_multiplier = self.library_border_brightness_mult_spin.value()
        a.editor_border_brightness_multiplier = self.editor_border_brightness_mult_spin.value()
        a.settings_border_brightness_multiplier = self.settings_border_brightness_mult_spin.value()
        a.sidebar_border_image_path = self.sidebar_border_image_edit.text().strip()
        a.sidebar_border_hue_shift = self.sidebar_border_hue_shift_spin.value()
        a.unedited_border_image_path = self.unedited_border_image_edit.text().strip()
        a.unedited_border_hue_shift = self.unedited_border_hue_shift_spin.value()
        a.selected_border_image_path = self.selected_border_image_edit.text().strip()
        a.settings_border_mode = self.settings_border_combo.currentData()
        a.unedited_selected_border_width = self.unedited_selected_border_width_spin.value()
        a.unedited_highlight_brightness = self.unedited_highlight_brightness_spin.value()
        a.filter_icon_size = self.filter_icon_size_spin.value()
        a.library_icon_size = self.library_icon_size_spin.value()
        a.editor_icon_size = self.editor_icon_size_spin.value()
        a.settings_icon_size = self.settings_icon_size_spin.value()
        a.saved_videos_icon_size = self.saved_videos_icon_size_spin.value()
        a.uploaded_videos_icon_size = self.uploaded_videos_icon_size_spin.value()
        a.startup_window_mode = self.startup_window_mode_combo.currentData()
        a.merge_library_tabs = self.merge_library_check.isChecked()
        a.hide_card_filters = self.hide_card_filters_check.isChecked()
        a.hide_card_actions = self.hide_card_actions_check.isChecked()
        a.simple_cards_friend_layout = self.simple_friend_layout_check.isChecked()
        a.binary_units = self.binary_units_check.isChecked()
        a.theme = self.theme_combo.currentData() or "classic"
        a.theme_dark = self.theme_dark_check.isChecked()
        a.theme_animations = self.theme_anim_check.isChecked()
        a.random_theme = self.random_theme_check.isChecked()
        a.theme_color_thumbs = self.theme_color_thumbs_check.isChecked()
        a.random_theme_pool = self._random_theme_pool
        a.theme_texture = self.theme_texture_check.isChecked()
        a.paper_style = self.paper_style_combo.currentData() or "lined"
        a.theme_plain_text = self.theme_plain_check.isChecked()
        a.editor_track_handle_side = self.editor_handle_side_combo.currentData()

        for label, edit in (
            ("Accent", self.afterglow_accent_edit),
            ("Card Background", self.afterglow_card_bg_edit),
            ("App Background", self.afterglow_app_bg_edit),
            ("Library Pages", self.afterglow_library_edit),
            ("Local/Uploaded Tab Icons", self.afterglow_turquoise_edit),
            ("Card Text Color", self.card_text_color_edit),
            ("Card Text Outline Color", self.card_text_outline_color_edit),
        ):
            if not QColor(edit.text().strip()).isValid():
                self._problem(
                    quiet, "Invalid Color",
                    f"'{edit.text()}' isn't a valid color for {label} -- "
                    f"use a hex code like #257fff.",
                )
                return
        a.afterglow_color_accent = self.afterglow_accent_edit.text().strip()
        a.afterglow_color_card_background = self.afterglow_card_bg_edit.text().strip()
        a.afterglow_color_app_background = self.afterglow_app_bg_edit.text().strip()
        a.afterglow_color_library = self.afterglow_library_edit.text().strip()
        a.afterglow_color_turquoise = self.afterglow_turquoise_edit.text().strip()
        a.card_text_color = self.card_text_color_edit.text().strip()
        a.card_text_outline_color = self.card_text_outline_color_edit.text().strip()
        a.card_text_outline_width = self.card_text_outline_width_spin.value()

        problem = self.youtube_page.validate()
        if problem:
            self._problem(quiet, "Invalid Setting", problem)
            return
        self.input_overlay_page.save_into(self._settings)
        self.indicator_group.save_into(self._settings)
        self.youtube_page.save_into(self._settings)
        self.friends_page.save_into(self._settings)
        # flipped from the previewer since this page loaded its copy: keep the latest
        # ...and the same for what the Library changes on its own (Ctrl+scroll card size,
        # the Info dropdown) and Edit Sidebar Buttons
        latest = config_module.load()
        self._settings.preview_input_overlay = latest.preview_input_overlay
        self._settings.appearance.card_zoom = latest.appearance.card_zoom
        self._settings.appearance.sidebar_layout = latest.appearance.sidebar_layout
        self._settings.card_info = latest.card_info
        config_module.save(self._settings)
        self.filters_settings_page.save(quiet=quiet)

        try:
            for clip_config_id in self._deleted_ids:
                clips.delete_clip_config(clip_config_id)
            self._deleted_ids.clear()

            for row in self._rows:
                fields = row.to_fields()
                if row.clip_config_id is None:
                    new_cfg = clips.create_clip_config(**fields)
                    row.clip_config_id = new_cfg.id
                else:
                    clips.update_clip_config(row.clip_config_id, **fields)
        except ClipError as e:
            self._problem(quiet, "Save Failed", str(e))
            return

        self.input_overlay_page.refresh_status()   # which clip types capture the overlay
        self.status_label.setText("All changes saved.")

    def refresh_dynamic_lists(self) -> None:
        """Passthrough to the Filters sub-page -- see its own docstring
        for why this is needed (called by MainWindow on Settings nav)."""
        self.filters_settings_page.refresh_dynamic_lists()
