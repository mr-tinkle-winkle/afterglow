"""
Main window: left sidebar nav across the 3 pages -- Settings, Library,
Editor. All three are live now (no more "coming soon" placeholders).

Each page is constructed once here and lives inside the QStackedWidget for
the app's whole lifetime; switching nav only changes which one is visible.
This is also what makes the Editor page's "remember what I was last
editing" requirement work for free -- see editor_page.py's docstring.

The sidebar is icon-only: Library and Editor are the two primary nav
buttons (stretched to fill most of the sidebar's height, so they scale
with the window), with Settings demoted to a small gear button pinned to
the bottom rather than a third nav-list entry -- Library is the page
you land on and return to, Settings is something you dip into
occasionally.

The sidebar's width and each nav icon's size both scale with the window
rather than staying fixed -- a fixed 72px sidebar with fixed 32px icons
looked proportionally too small once the window was large/fullscreen.

All three nav buttons are now `LibraryTabButton` -- "the same custom
button type as switching between local/uploaded videos in the library,"
per the direct request -- rather than the old `_ScalingIconButton`
(border-gradient images, hue shift, per-button brightness multipliers,
icon darkening, a pulse animation) that lived here through many past
sessions. That whole system is gone now, not just visually hidden: no
border ring at all, every button fully rounded on all four corners
(there's no touching seam anymore either, now that real padding sits
between them -- see SIDEBAR_SPACING below), and the same simple
turquoise-fill-dims-when-inactive look the Library page's own Local/
Uploaded buttons have.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QButtonGroup, QStackedWidget, QSizePolicy,
)

from .. import config as config_module
from .library_page import LibraryPage, LibraryTabButton
from .resources import resource_qpixmap
from .scaling import compute_scale
from .theme import Theme
from .scale_reveal import crossfade_to_index
from .page_outline import paint_page_outline


def _notify(text: str) -> None:
    """A one-line desktop notification (notify-send), printed as well."""
    print(text)
    import shutil, subprocess
    if shutil.which("notify-send"):
        try:
            subprocess.Popen(["notify-send", "-a", "afterglow", "-i", "afterglow", "afterglow", text],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

# Indices into self.stack -- fixed at construction time (see __init__).
_SETTINGS_INDEX = 0
_LIBRARY_INDEX = 1
_EDITOR_INDEX = 2
_FRIENDS_INDEX = 3          # appended last (the Friends page is built on first use)

SIDEBAR_WIDTH_FRACTION = 0.07  # of the whole window's width
SIDEBAR_MIN_WIDTH = 64
SIDEBAR_MAX_WIDTH = 140

# Padding around/between the sidebar's own three buttons -- NOT a fixed
# constant, but the exact same appearance.ui_padding used for the
# Library grid's own card-to-card spacing, per the direct request
# ("ensure that the padding between them is the same padding between
# videos"). Read once at construction; a live-settings-change mid-
# session isn't retrofitted here any more than the sidebar's other
# construction-time values are (see this module's own docstring).


class _Sidebar(QWidget):
    """Plain QWidget subclass purely so it can paint its own 3px,
    15%-darker-than-itself outline -- "sidebar" is one of the page
    elements Requested: this on, alongside Local/Uploaded/Library/
    Editor/Settings. No explicit background of its own (inherits
    MainWindow's central-widget app_background()), same basis as
    Editor/Settings' own outlines."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)  # first -- see EditorPage's own paintEvent comment for why
        theme = Theme(config_module.load_readonly().appearance)
        paint_page_outline(self, theme.app_background())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        from . import wheel_guard, fonts, app_chrome
        fonts.load_bundled_fonts()    # the editor's bundled text fonts (+ the themes' fonts)
        from . import theme_presets
        theme_presets.apply_to_app(QApplication.instance())   # the theme's font + palette (no-op for classic)
        wheel_guard.install()         # the wheel never changes combo boxes anywhere in the app
        app_chrome.install()          # app-styled tooltips, text-field menus, scroll bars
        self.setWindowTitle("afterglow")
        # 16:9-ish and reasonably large by default, matching the
        # 1920x1080 reference-scale baseline in scaling.py -- the
        # previous 1000x700 (a boxier ~10:7 ratio) was what read as
        # "opens vertically maximized and horizontally somewhat slim"
        # on a widescreen display, since a non-widescreen-ish window
        # size looks comparatively narrow next to a fullscreen-shaped
        # taskbar/monitor.
        self.resize(1600, 900)

        appearance = config_module.load_readonly().appearance
        theme = Theme(appearance)

        central = QWidget()
        self.setCentralWidget(central)
        # No OpenGL widget in this window, ever (there used to be a 0x0 one
        # here, to pre-empt the surface switch the previewer's GL video
        # widget caused): one GL widget makes Qt composite the whole window
        # through OpenGL on every repaint -- see gui/mpv_widget.py. The
        # video player renders in software now; tests/test_theme_perf.py
        # checks the window stays a raster surface.
        # App-wide background -- always wired in (same pattern as
        # VideoCard's card_background()/accent(): Theme itself decides
        # whether this is Afterglow's fixed color or a live KDE-palette
        # equivalent, this call doesn't need its own separate check).
        #
        # QPalette, not setStyleSheet("background-color: ...") -- an
        # unscoped stylesheet property is a well-known Qt gotcha where
        # the style engine applies it across the WHOLE descendant
        # subtree (effectively "* { ... }"), which can bleed into other
        # widgets' own custom painting on a real compositor even though
        # they have nothing to do with this one -- and this sandbox's
        # offscreen platform doesn't reliably reproduce that same
        # cascading, so testing clean here isn't proof it's safe on a
        # real display. central being the single ancestor of literally
        # everything else in the app makes this the highest-risk place
        # in the whole codebase for that mistake specifically. Setting
        # the palette directly instead affects only this one widget.
        central.setAutoFillBackground(True)
        central_palette = central.palette()
        central_palette.setColor(central.backgroundRole(), theme.app_background())
        # Newspaper with its paper texture on: the window behind everything is
        # paper, not a flat colour (theme_fx.paper_brush_for_app)
        from . import theme_fx, theme_presets
        paper = theme_fx.paper_brush_for_app(theme_presets.active())
        if paper is not None:
            central_palette.setBrush(central.backgroundRole(), paper)
        central.setPalette(central_palette)
        layout = QHBoxLayout(central)

        # ---- sidebar: Library + Editor (icon-only, fill the height),
        # gear (Settings) pinned to the bottom ----
        self.sidebar = _Sidebar()
        self.sidebar.setFixedWidth(round(self.width() * SIDEBAR_WIDTH_FRACTION))
        sidebar_layout = QVBoxLayout(self.sidebar)
        # Same padding as the Library grid's own card-to-card spacing,
        # not a separate hardcoded constant -- see module docstring.
        sidebar_padding = appearance.ui_padding
        sidebar_layout.setContentsMargins(
            sidebar_padding, sidebar_padding, sidebar_padding, sidebar_padding
        )
        sidebar_layout.setSpacing(sidebar_padding)
        layout.addWidget(self.sidebar)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        # All three fully rounded now ('full' -- no touching-seam corner
        # skipping needed anymore, now that real padding separates them)
        # and no border-gradient system at all -- see module docstring.
        from .theme_presets import word
        self.library_nav_btn = LibraryTabButton(resource_qpixmap("library.png"), "full")
        self.library_nav_btn.setToolTip(word("nav_library", "Library"))
        self.library_nav_btn.set_theme_word(word("nav_library"))
        self.editor_nav_btn = LibraryTabButton(resource_qpixmap("editor.png"), "full")
        self.editor_nav_btn.setToolTip(word("nav_editor", "Editor"))
        self.editor_nav_btn.set_theme_word(word("nav_editor"))
        self.settings_nav_btn = LibraryTabButton(resource_qpixmap("settings.png"), "full")
        self.settings_nav_btn.setToolTip(word("nav_settings", "Settings"))

        # Friends: shown under Library once a friend's folder is in the shared
        # Friends folder (gui/friends_page.py, afterglow/friends.py).
        self.friends_nav_btn = LibraryTabButton(resource_qpixmap("friends.png"), "full")
        self.friends_nav_btn.setToolTip(word("nav_friends", "Friends"))
        self.friends_nav_btn.set_theme_word(word("nav_friends"))

        # Order and height shares: Settings > Appearance > Edit Sidebar Buttons
        # (gui/sidebar_layout.py). By default Library and Editor (and Friends)
        # share the height; the gear stays just tall enough for its icon.
        self._sidebar_layout = sidebar_layout
        self._nav_buttons = {"library": self.library_nav_btn, "friends": self.friends_nav_btn,
                             "editor": self.editor_nav_btn, "settings": self.settings_nav_btn}
        self.apply_sidebar_layout()

        self.nav_group.addButton(self.library_nav_btn, _LIBRARY_INDEX)
        self.nav_group.addButton(self.editor_nav_btn, _EDITOR_INDEX)
        self.nav_group.addButton(self.settings_nav_btn, _SETTINGS_INDEX)
        self.nav_group.addButton(self.friends_nav_btn, _FRIENDS_INDEX)
        self.nav_group.idClicked.connect(self._on_nav_clicked)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, stretch=1)

        # Only the Library is built at startup -- it is the page the app opens
        # on. Settings and the Editor (and the modules behind them: the nle
        # engine, PyAV, numpy, mpv) are built the first time they are needed:
        # see the settings_page / editor_page properties. Together they were
        # ~45% of the time to the first painted window (measured: 0.52 s of
        # MainWindow() + ~0.3 s of imports on a 2-core machine). An empty
        # placeholder holds each one's place in the stack until then.
        self._settings_page = None
        self._editor_page = None
        self.library_page = LibraryPage()

        # Insertion order must match _SETTINGS_INDEX / _LIBRARY_INDEX /
        # _EDITOR_INDEX above.
        from .loading_page import LoadingPage
        self.stack.addWidget(LoadingPage("Settings"))
        self.stack.addWidget(self.library_page)
        self.stack.addWidget(LoadingPage("Editor"))
        self.stack.addWidget(LoadingPage("Friends"))        # Friends (built on first use)
        self._friends_page = None

        # Double-click / context-menu "Edit" in the Library routes here to
        # the Editor page (and loads that video into it).
        self.library_page.edit_requested.connect(self._open_in_editor)
        # Left-click on a card's thumbnail -- opens the preview overlay
        # (see video_preview_dialog.py's own module docstring for why
        # this is an embedded overlay, not a separate top-level window).
        self.library_page.preview_requested.connect(self._show_preview_overlay)
        self._preview_overlay = None
        # Darkens the sidebar's Library icon while a refresh is actually
        # in flight -- see LibraryPage/_VideoGridTab.refresh()'s own
        # comments for why this replaced a fixed-time debounce.
        self.library_page.loading_changed.connect(self.library_nav_btn.set_loading)
        self.library_nav_btn.set_loading(bool(self.library_page._loading_tabs))   # the fill already running
        # Prev/Next arrows in the Editor -- see EditorPage.set_neighbor_provider
        # and LibraryPage.neighbors_for's own docstrings for how this stays
        # live rather than being a one-time snapshot of the video list.
        # (wired when the Editor is built -- see the editor_page property)

        self.library_nav_btn.setChecked(True)
        self.stack.setCurrentIndex(_LIBRARY_INDEX)
        self._setup_youtube()
        # Once the Library has its cards, load the other pages' modules on a
        # background thread so the first click on Settings / Editor only has
        # to build widgets, not import everything first.
        QTimer.singleShot(1500, self._preload_page_modules)
        QTimer.singleShot(2500, self._auto_keyframe_interval)
        self._setup_friends()
        self._setup_preload()

    # ------------------------------------------------------------ sidebar / friends

    def apply_sidebar_layout(self) -> None:
        """Lays the sidebar's buttons out by the saved order and height shares."""
        from .sidebar_layout import current
        lay = self._sidebar_layout
        while lay.count():
            lay.takeAt(0)
        self._compact_nav = set()
        for key, weight in current():
            btn = self._nav_buttons[key]
            if weight > 0:
                btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
                btn.setMinimumHeight(0)
                btn.setMaximumHeight(16777215)
                lay.addWidget(btn, stretch=max(1, int(round(weight * 1000))))
            else:
                btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
                self._compact_nav.add(key)
                lay.addWidget(btn)
        if self.isVisible():
            self._size_nav_buttons()

    def _setup_friends(self) -> None:
        from . import friends_page
        from .. import friends as friends_mod
        self.friends_nav_btn.setVisible(self._has_friends())
        fs = config_module.load_readonly().friends
        if fs.medal_me.strip() or fs.medal_friends.strip():
            friends_page.medal_sync().refresh_stale()     # Medal profiles (afterglow/medal.py)
        if fs.folder or fs.exclude_by_default:
            try:
                friends_mod.ensure_exclude_filter()      # "Exclude from Friends" in every filters menu
            except Exception:  # noqa: BLE001
                pass
        self._friends_timer = QTimer(self)
        self._friends_timer.setInterval(20000)       # a friend's folder appearing (Syncthing) shows the button
        self._friends_timer.timeout.connect(self._check_friends)
        self._friends_timer.start()
        self._start_tidy_timer()
        sync = friends_page.sync()
        sync.schedule(6000)                           # your folder, once the window is up
        watcher = getattr(self.library_page, "_db_watcher", None)
        if watcher is not None:
            watcher.fileChanged.connect(lambda _p: sync.schedule(8000))

    @staticmethod
    def _has_friends() -> bool:
        """A friend's folder in the shared folder, or a Medal profile added."""
        from .. import friends as friends_mod
        fs = config_module.load_readonly().friends
        return bool(fs.medal_me.strip() or fs.medal_friends.strip()) or friends_mod.has_friends()

    def _check_friends(self) -> None:
        has = self._has_friends()
        if has != self.friends_nav_btn.isVisible():
            self.friends_nav_btn.setVisible(has)
            if not has and self.stack.currentIndex() == _FRIENDS_INDEX:
                self.library_nav_btn.setChecked(True)
                self._on_nav_clicked(_LIBRARY_INDEX)
        if has and self._friends_page is not None and self.stack.currentIndex() == _FRIENDS_INDEX:
            self._friends_page.refresh()
        if has:
            self._sync_friend_filters()

    def _start_tidy_timer(self) -> None:
        """Tidy Old Clips (afterglow/storage_tidy.py, off by default): a minute
        after opening, then every 6 hours, off the GUI thread."""
        def run():
            import threading
            from .. import storage_tidy
            if getattr(config_module.load_readonly(), "tidy_old_clips", False):
                threading.Thread(target=storage_tidy.tidy, daemon=True, name="afterglow-tidy").start()
        self._tidy_timer = QTimer(self)
        self._tidy_timer.setInterval(6 * 3600 * 1000)
        self._tidy_timer.timeout.connect(run)
        self._tidy_timer.start()
        QTimer.singleShot(60_000, run)

    def _sync_friend_filters(self) -> None:
        """Sync Downloaded Filters without the Friends tab open: when a friend's
        filters change (their library.json or filter pictures), their downloaded filters
        follow it. Nothing is written when the looks already match."""
        from .. import friends as friends_mod
        try:
            if not getattr(config_module.load_readonly().friends, "sync_downloaded_filters", True):
                return
            if not friends_mod.downloaded_filters():
                return
            fl = friends_mod.list_friends()
            def stamp(f):
                # their library.json (filters' looks) and filter pictures --
                # profile.json's "updated" doesn't change for those
                out = [f.id]
                for p in [f.dir / friends_mod.LIBRARY, *sorted((f.dir / "filters").glob("*"))]:
                    try:
                        out.append(p.stat().st_mtime_ns)
                    except OSError:
                        out.append(0)
                return tuple(out)
            sig = tuple(stamp(f) for f in fl)
            if sig == getattr(self, "_filter_sync_sig", None):
                return
            self._filter_sync_sig = sig
            friends_mod.sync_downloaded_filters(fl)
        except Exception:  # noqa: BLE001
            pass

    def open_friend(self, friend_id: str) -> None:
        """Settings > Stats > a friend: their library on the Friends page."""
        self.friends_nav_btn.setVisible(True)
        self.friends_nav_btn.setChecked(True)
        self._on_nav_clicked(_FRIENDS_INDEX)
        page = self.friends_page
        page.refresh()
        f = next((x for x in page.friends if x.id == friend_id), None)
        if f is not None:
            page.open_friend(f)

    @property
    def friends_page(self):
        if self._friends_page is None:
            from .friends_page import FriendsPage
            self._friends_page = FriendsPage()
            self._swap_into_stack(_FRIENDS_INDEX, self._friends_page)
        return self._friends_page

    # ------------------------------------------------------------ lazy pages

    def _auto_keyframe_interval(self) -> None:
        """OBS's keyframe interval kept at 1 s (obs_profile.auto_apply); says so
        once in the status bar + a notification when it changed something."""
        import threading
        from .. import obs_profile

        def run():
            obs_profile.auto_apply(on_changed=_notify)
        threading.Thread(target=run, name="afterglow-keyint", daemon=True).start()

    # ---- background preloading (Settings > Advanced > Performance > Preload Pages)

    def _setup_preload(self) -> None:
        """While the window sits idle, build the pages not built yet, one per
        idle second: Settings, the Editor, Friends (when there are friends).
        Idle = the pointer hasn't moved since the last check (or afterglow isn't
        the active window), no previewer open, the Library not mid-refresh."""
        self._preload_timer = QTimer(self)
        self._preload_timer.setInterval(1000)
        self._preload_timer.timeout.connect(self._preload_tick)
        self._preload_cursor = None
        if config_module.load_readonly().preload_pages:
            QTimer.singleShot(3000, self._start_preload)

    def _start_preload(self) -> None:
        from PySide6.QtGui import QCursor
        self._preload_cursor = QCursor.pos()
        self._preload_timer.start()

    def _preload_pending(self) -> list:
        out = []
        if self._settings_page is None:
            out.append("settings_page")
        if self._editor_page is None:
            out.append("editor_page")
        if self._friends_page is None and self.friends_nav_btn.isVisible():
            out.append("friends_page")
        return out

    def _preload_tick(self) -> None:
        if not config_module.load_readonly().preload_pages:
            self._preload_timer.stop()
            return
        pending = self._preload_pending()
        if not pending:
            if not self.friends_nav_btn.isVisible():
                self._preload_timer.setInterval(20000)      # Friends may appear later
                return
            self._preload_timer.stop()
            return
        if pending[0] == "settings_page" and self._preview_overlay is None:
            # Settings builds one tab per turn of the event loop (a few dozen ms
            # each), so it doesn't wait for an idle pointer
            self._preload_timer.setInterval(1000)
            self.settings_page
            return
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication
        pos = QCursor.pos()
        moved = pos != self._preload_cursor
        self._preload_cursor = pos
        active = self.isActiveWindow()
        if active and (moved or QApplication.mouseButtons() != Qt.NoButton):
            return
        if self._preview_overlay is not None:
            return
        tab = self.library_page.local_tab
        if getattr(tab, "_refresh_in_progress", False) or getattr(tab, "_refresh_pending", False):
            return
        self._preload_timer.setInterval(1000)
        getattr(self, pending[0])          # builds it, hidden, in its slot

    def _preload_page_modules(self) -> None:
        if self._settings_page is not None and self._editor_page is not None:
            return
        import threading

        def _imports():
            try:
                from . import settings_page, editor_page, video_preview_dialog  # noqa: F401
            except Exception:
                pass   # the real import (on first use) reports whatever is wrong
        threading.Thread(target=_imports, name="afterglow-preload", daemon=True).start()

    def _swap_into_stack(self, index: int, page: QWidget) -> None:
        """A built page goes INTO its slot's stand-in (a LoadingPage, which
        then just hosts it) rather than replacing the stand-in in the stack:
        removing a page from the QStackedWidget and making another current
        cost ~220 ms when Settings opened unbuilt."""
        from .loading_page import LoadingPage
        old = self.stack.widget(index)
        if isinstance(old, LoadingPage):
            old.host(page)
            return
        if old is not None and old is not page and hasattr(old, "hosted") and old.hosted() is not None:
            old.host(page)
            return
        current = self.stack.currentIndex() == index
        self.stack.insertWidget(index, page)
        self.stack.removeWidget(old)
        if current:
            self.stack.setCurrentWidget(page)
        old.deleteLater()

    @property
    def settings_page(self):
        """The Settings page, built on first use."""
        if self._settings_page is None:
            from .settings_page import SettingsPage
            self._settings_page = SettingsPage()
            self._settings_page.rebuild_requested.connect(self._rebuild_settings_page)
            self._swap_into_stack(_SETTINGS_INDEX, self._settings_page)
        return self._settings_page

    @settings_page.setter
    def settings_page(self, page) -> None:
        self._settings_page = page

    @property
    def editor_page(self):
        """The Editor page, built on first use."""
        if self._editor_page is None:
            from .editor_page import EditorPage
            self._editor_page = EditorPage()
            # Prev/Next arrows in the Editor -- see EditorPage.set_neighbor_provider
            # and LibraryPage.neighbors_for's own docstrings for how this stays
            # live rather than being a one-time snapshot of the video list.
            self._editor_page.set_neighbor_provider(self.library_page.neighbors_for)
            self._swap_into_stack(_EDITOR_INDEX, self._editor_page)
            self._editor_page.apply_scale(compute_scale(self.width(), self.height()))
        return self._editor_page

    def _rebuild_settings_page(self) -> None:
        """Settings were imported / reset outside the page's widgets: swap in a
        page built from the new values (auto-save would otherwise write the
        old ones back)."""
        from .settings_page import SettingsPage
        old = self.settings_page
        new = SettingsPage()
        new.rebuild_requested.connect(self._rebuild_settings_page)
        self._settings_page = new
        self._swap_into_stack(_SETTINGS_INDEX, new)          # replaces `old` inside its slot
        old.hide()
        old.deleteLater()

    # ------------------------------------------------------------ YouTube

    def _setup_youtube(self) -> None:
        """"Also update it on YouTube?" after renaming / re-filtering an uploaded clip, and the
        upload queue's client (the uploads themselves run in the afterglow-youtube process --
        see youtube/host.py for why; a running one is picked up here without starting it)."""
        from .youtube_sync import YouTubeSync
        from .upload_queue import upload_queue
        self._youtube_sync = YouTubeSync(self)
        upload_queue().job_finished.connect(self._on_upload_job_finished)

    def _on_upload_job_finished(self, job) -> None:
        if job.state == "done" and job.error and self.isVisible():
            self.library_page.show_status_message(job.error)
            QTimer.singleShot(8000, self.library_page.clear_status_message)

    def _show_preview_overlay(self, video, neighbor_provider) -> None:
        # Replaces whichever overlay might already be open rather than
        # stacking a second one on top -- "even allows you to open two"
        # was a real bug in the old separate-top-level-window version,
        # which had nothing here to prevent exactly that.
        if self._preview_overlay is not None:
            self._preview_overlay.close_overlay(immediate=True)
        from .video_preview_dialog import VideoPreviewOverlay
        overlay = VideoPreviewOverlay(video, neighbor_provider=neighbor_provider, parent=self.centralWidget())
        overlay.setGeometry(self.centralWidget().rect())
        overlay.closed.connect(self._on_preview_overlay_closed)
        overlay.content.advanced_edit_requested.connect(self._open_from_preview)
        overlay.show()
        overlay.raise_()
        self._preview_overlay = overlay

    # ---- setup guide -------------------------------------------------------

    def show_setup_guide(self):
        """Open the setup guide (non-modal, so the settings it points at can be
        changed while it stays open). One at a time."""
        from .setup_guide import SetupGuideDialog
        existing = getattr(self, "_setup_guide", None)
        if existing is not None:
            try:
                if existing.isVisible():
                    existing.raise_()
                    existing.activateWindow()
                    return existing
            except RuntimeError:
                pass
        dialog = SetupGuideDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        dialog.navigate_requested.connect(self._on_setup_guide_navigate)
        self._setup_guide = dialog
        dialog.show()
        return dialog

    def maybe_show_setup_guide(self) -> None:
        """First start of a new install (nothing in the library, never shown
        before): open the guide once. Called by gui/main.py after show()."""
        try:
            settings = config_module.load()
            if settings.setup_guide_seen:
                return
            from .. import library
            settings.setup_guide_seen = True
            config_module.save(settings)
            if library.list_videos():
                return          # an existing install that just got this version: don't pop anything up
        except Exception:  # noqa: BLE001
            return
        QTimer.singleShot(600, self.show_setup_guide)

    def _on_setup_guide_navigate(self, check) -> None:
        if check.settings_tab:
            self.open_settings_tab(check.settings_tab)
        elif check.page == "library":
            self.library_nav_btn.setChecked(True)
            self._on_nav_clicked(_LIBRARY_INDEX)
        elif check.page == "editor":
            self.editor_nav_btn.click()

    def open_settings_tab(self, label: str) -> None:
        if self.stack.currentIndex() != _SETTINGS_INDEX:
            self.settings_nav_btn.setChecked(True)
            self._on_nav_clicked(_SETTINGS_INDEX)
        self.settings_page.show_tab(label)

    # ---- Settings > Stats: a clicked stat ---------------------------------

    def show_library_filtered(self, request: dict) -> None:
        """Go to the Library showing the clips a stat stands for (see
        LibraryPage.show_filtered for `request`)."""
        if self.stack.currentIndex() != _LIBRARY_INDEX:
            self.library_nav_btn.setChecked(True)
            self._on_nav_clicked(_LIBRARY_INDEX)
        self.library_page.show_filtered(request)

    def open_video_by_id(self, video_id: int) -> None:
        """Go to the Library and open one clip in the previewer (a "record"
        on the Stats page: longest clip, newest clip...)."""
        from .. import library
        try:
            video = library.get_video(video_id)
        except Exception:  # noqa: BLE001 -- deleted since the stats were computed
            self.library_page.show_status_message("That clip is no longer in the library.")
            video = None
        if self.stack.currentIndex() != _LIBRARY_INDEX:
            self.library_nav_btn.setChecked(True)
            self._on_nav_clicked(_LIBRARY_INDEX)
        if video is not None:
            self._show_preview_overlay(video, self.library_page.neighbors_for)

    def _on_preview_overlay_closed(self) -> None:
        self._preview_overlay = None

    def _open_from_preview(self, video_id: int) -> None:
        """The previewer's "Advanced Editor" button: close the preview and
        open that clip in the Editor."""
        if self._preview_overlay is not None:
            self._preview_overlay.close_overlay(immediate=True)
        self._open_in_editor(video_id)

    def closeEvent(self, event) -> None:
        # Flush the editor's autosave and stop its worker/audio; shut the
        # previewer's player down cleanly (its mpv thread must not outlive it).
        if self._preview_overlay is not None:
            self._preview_overlay.close_overlay(immediate=True)
        if self._editor_page is not None:
            self._editor_page.shutdown()
        from . import thumb_loader
        thumb_loader.loader().shutdown()
        from .upload_queue import upload_queue
        if upload_queue().busy():
            # they live in the afterglow-youtube process, which finishes them on its own
            _notify("afterglow keeps uploading to YouTube in the background; the uploads finish without this window.")
        super().closeEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._preview_overlay is not None:
            self._preview_overlay.setGeometry(self.centralWidget().rect())
        width = round(self.width() * SIDEBAR_WIDTH_FRACTION)
        width = max(SIDEBAR_MIN_WIDTH, min(SIDEBAR_MAX_WIDTH, width))
        self.sidebar.setFixedWidth(width)

        # Icon size for all three nav buttons scales off the sidebar's
        # own width, same "just enough padding" idea the old
        # icon_size_for_width() used -- width is always the limiting
        # dimension here since the sidebar is tall and narrow.
        self._size_nav_buttons()

        # "The current scale is great for fullscreen -- scale everything
        # based on the window size." 1920x1080 is treated as the 1.0x
        # baseline (see scaling.py) that the various hardcoded sizes
        # above were tuned against, so this scales the Editor's
        # trim-timeline/volume-bar sizing and the Library cards' title
        # font up or down together as the window resizes, rather than
        # them staying fixed while just the sidebar/its icons scaled.
        scale = compute_scale(self.width(), self.height())
        if self._editor_page is not None:
            self._editor_page.apply_scale(scale)
        self.library_page.apply_scale(scale)

    def _size_nav_buttons(self) -> None:
        width = self.sidebar.width()
        appearance = config_module.load_readonly().appearance
        icon_padding = 14
        base_icon_size = max(width - icon_padding, 8)
        sizes = {"library": appearance.library_icon_size, "friends": appearance.library_icon_size,
                 "editor": appearance.editor_icon_size, "settings": appearance.settings_icon_size}
        for key, btn in self._nav_buttons.items():
            icon = round(base_icon_size * sizes[key] / 100)
            btn.set_icon_target_size(icon)
            # a small button: just tall enough for its icon plus a little padding
            if key in getattr(self, "_compact_nav", ()):
                btn.setFixedHeight(icon + 12)

    def current_page(self):
        """The page on screen: the built page itself, not the slot hosting it."""
        w = self.stack.currentWidget()
        hosted = getattr(w, "hosted", None)
        return (hosted() or w) if callable(hosted) else w

    def _on_nav_clicked(self, index: int) -> None:
        if index == _LIBRARY_INDEX:
            # Direct click on Library (not the Editor-redirect case
            # below, which sets its own message right after this) --
            # clear any "Select a video." prompt left over from an
            # earlier redirect, since it no longer applies once the
            # user has actively chosen to look at the Library.
            self.library_page.clear_status_message()

        if index == _SETTINGS_INDEX:
            # Settings is built once at startup (like the other two
            # pages) and never rebuilt on nav -- refresh whatever it
            # shows that can change while the app's been running
            # (filters created/renamed from the Library since launch).
            # Deferred via singleShot(0), NOT called directly here --
            # this used to run BEFORE crossfade_to_index below, meaning
            # the page switch itself couldn't even START rendering
            # until this finished. Still reported as a perceptible
            # delay ("still page switch lag") even after last round's
            # fix to crossfade_to_index itself, which only addressed
            # ONE source of blocking (the old pre-switch snapshot grab)
            # -- this synchronous refresh call was a SECOND, independent
            # one sitting right next to it. singleShot(0, ...) schedules
            # it to run on the next event-loop iteration instead of
            # blocking this one, so Qt gets a chance to actually PAINT
            # the already-switched page first.
            # (A page built just now is already current; only an existing one needs it.)
            if self._settings_page is not None:
                # after the switch's first frames, not before them
                QTimer.singleShot(160, self._settings_page.refresh_dynamic_lists)
        # A page not built yet (Settings ~300 ms, the Editor ~100-200 ms): switch to
        # its loading stand-in NOW, and build the page once that is on screen --
        # the click answers at once instead of after the build.
        builder = {_SETTINGS_INDEX: ("_settings_page", "settings_page"),
                   _EDITOR_INDEX: ("_editor_page", "editor_page"),
                   _FRIENDS_INDEX: ("_friends_page", "friends_page")}.get(index)
        if builder is not None and getattr(self, builder[0]) is None:
            stand_in = self.stack.widget(index)
            from .loading_page import LoadingPage
            if isinstance(stand_in, LoadingPage) and not getattr(stand_in, "_build_hooked", False):
                stand_in._build_hooked = True
                attr = builder[1]
                stand_in.first_painted.connect(lambda a=attr: QTimer.singleShot(0, lambda: getattr(self, a)))
                if stand_in._painted:            # painted before (preloading was interrupted)
                    QTimer.singleShot(0, lambda a=attr: getattr(self, a))
            elif not isinstance(stand_in, LoadingPage):
                getattr(self, builder[1])

        crossfade_to_index(self.stack, index)
        # Switching TO Library does refresh it (this is what picks up clips
        # dropped into the folder by hand, which the DB file watcher can't
        # see). It's cheap in the usual case: _VideoGridTab.refresh()
        # compares a signature of what it would show against what's on
        # screen and skips the rebuild entirely when nothing changed. The
        # refresh itself is time-sliced and coalesced, so spam clicks
        # never stack up rebuilds. (An older comment here claimed this
        # refresh had been removed; it hadn't been.)
        # After the fade (120 ms), not at 0: a refresh scans the clips folder
        # and compares every card -- ~15 ms that used to land before the
        # first frame of the switch (measured: the Library appeared ~70 ms
        # after the click, ~45 ms of it this and the fade's first frame).
        if index == _LIBRARY_INDEX:
            QTimer.singleShot(150, self.library_page.refresh)

    def _open_in_editor(self, video_id: int) -> None:
        self.editor_page.load_video(video_id)
        self.editor_nav_btn.setChecked(True)
        crossfade_to_index(self.stack, _EDITOR_INDEX)


def restart_app() -> None:
    """Start a fresh afterglow window and close this one -- how a theme change
    is applied (every widget is built from the theme, so a clean start is
    simpler and more reliable than repainting everything in place). The new
    process inherits this one's environment (the Nix wrapper's paths too)."""
    import sys
    from PySide6.QtCore import QProcess
    args = list(getattr(sys, "orig_argv", [sys.executable] + sys.argv))[1:]
    if QProcess.startDetached(sys.executable, args):
        QApplication.instance().quit()
