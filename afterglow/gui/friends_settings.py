"""
Settings > Friends (afterglow/friends.py has how the shared folder works), and
the Advanced tab's "Restore from Friends Backup".
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import config as config_module, friends as friends_mod
from .custom_button import CustomButton
from .custom_checkbox import CustomCheckBox
from .custom_group_box import CustomGroupBox
from .custom_line_edit import CustomLineEdit
from .custom_message_dialog import ask_confirm, show_message
from .themed_dialogs import get_existing_directory, get_open_file_name


class FriendsSettingsPage(QWidget):
    def __init__(self, settings: "config_module.AppSettings", parent=None):
        super().__init__(parent)
        f = settings.friends
        outer = QVBoxLayout(self)

        intro = QLabel(
            "Share your edited clips with friends through a folder you all sync (for example with "
            "Syncthing). afterglow only writes your own folder inside it and reads your friends' "
            "folders; the syncing is up to the sync app. A Friends button appears in the sidebar once "
            "a friend's folder shows up.")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        group = CustomGroupBox("Friends")
        form = group.make_layout(QFormLayout)
        self.folder_edit = CustomLineEdit(f.folder)
        self.folder_edit.setPlaceholderText("The shared folder (off when empty)")
        browse = CustomButton("Browse…")
        browse.clicked.connect(self._browse_folder)
        row = QHBoxLayout()
        row.addWidget(self.folder_edit, stretch=1)
        row.addWidget(browse)
        form.addRow("Shared Folder:", row)

        self.name_edit = CustomLineEdit(f.name)
        self.name_edit.setPlaceholderText("What friends see")
        form.addRow("Your Name:", self.name_edit)

        self.avatar_edit = CustomLineEdit(f.avatar)
        self.avatar_edit.setPlaceholderText("An image or a gif")
        from .friends_page import Avatar
        self.avatar_preview = Avatar(Path(f.avatar) if f.avatar else None, 56, f.name)
        av_btn = CustomButton("Choose…")
        av_btn.clicked.connect(self._choose_avatar)
        self.avatar_edit.textChanged.connect(
            lambda t: self.avatar_preview.set_path(Path(t).expanduser() if t.strip() else None))
        arow = QHBoxLayout()
        arow.addWidget(self.avatar_preview)
        arow.addWidget(self.avatar_edit, stretch=1)
        arow.addWidget(av_btn)
        form.addRow("Profile Picture:", arow)

        self.desc_edit = CustomLineEdit(f.description)
        self.desc_edit.setPlaceholderText("A line about you")
        form.addRow("Description:", self.desc_edit)

        self.share_check = CustomCheckBox()
        self.share_check.setChecked(f.share_clips)
        self.share_check.setToolTip("Your edited clips go in your folder with their input overlay, Editor "
                                    "project and thumbnail. The Edit Backups original stays here.")
        form.addRow("Share Edited Clips:", self.share_check)

        self.exclude_check = CustomCheckBox()
        self.exclude_check.setChecked(f.exclude_by_default)
        self.exclude_check.setToolTip("Every new clip gets the \"Exclude from Friends\" filter. Clips with "
                                      "that filter are never shared; remove it from a clip to share it.")
        form.addRow("Exclude New Clips by Default:", self.exclude_check)

        self.simple_friend_cards_check = CustomCheckBox()
        self.simple_friend_cards_check.setChecked(
            bool(getattr(settings.appearance, "simple_friend_cards", False)))
        self.simple_friend_cards_check.setToolTip(
            "A friend's clip cards show just the length and filters under the title. "
            "Off: the length, size and date, then the filters.")
        form.addRow("Simple Friend Cards:", self.simple_friend_cards_check)

        self.friend_icons_check = CustomCheckBox()
        self.friend_icons_check.setChecked(bool(getattr(f, "show_filter_icons", False)))
        self.friend_icons_check.setToolTip("A friend's clip cards show their filters' icons in a row under "
                                           "the title (filters without an icon are just named).")
        form.addRow("Show Filter Icons:", self.friend_icons_check)

        self.sync_filters_check = CustomCheckBox()
        self.sync_filters_check.setChecked(bool(getattr(f, "sync_downloaded_filters", True)))
        self.sync_filters_check.setToolTip("Filters you download from a friend (as new filters) keep following "
                                           "theirs: icon, outline, Color, crop, glow and category.")
        form.addRow("Sync Downloaded Filters:", self.sync_filters_check)

        self.backup_check = CustomCheckBox()
        self.backup_check.setChecked(f.backup)
        self.backup_check.setToolTip("Keep a backup of your settings, library and filter icons in the "
                                     "shared folder's \"backup\" folder (Settings > Advanced > Restore "
                                     "from Friends Backup).")
        form.addRow("Backup in Shared Folder:", self.backup_check)

        prow = QHBoxLayout()
        self.publish_btn = CustomButton("Update My Folder Now")
        self.publish_btn.setProperty("_ag_no_autosave", True)
        self.publish_btn.clicked.connect(self._publish_now)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        prow.addWidget(self.publish_btn)
        prow.addWidget(self.status_label, stretch=1)
        form.addRow("", prow)
        self.id_label = QLabel(self._id_text(f))
        self.id_label.setStyleSheet("color: gray;")
        form.addRow("", self.id_label)
        outer.addWidget(group)

        # Medal (afterglow/medal.py): public Medal profiles in the Friends tab
        mgroup = CustomGroupBox("Medal")
        mform = mgroup.make_layout(QFormLayout)
        mnote = QLabel("Show public Medal clips in the Friends tab -- yours and your Medal friends'. "
                       "Unofficial (Medal has no clips API anymore): afterglow reads medal.tv's own web "
                       "pages as a logged-out visitor, so private clips never show and it can stop working "
                       "if Medal changes their site. Clips play here; Save to My Library downloads one.")
        mnote.setWordWrap(True)
        mform.addRow(mnote)
        self.medal_me_edit = CustomLineEdit(f.medal_me)
        self.medal_me_edit.setPlaceholderText("medal.tv/u/yourname (or just the name)")
        mform.addRow("Your Medal Profile:", self.medal_me_edit)
        from PySide6.QtWidgets import QPlainTextEdit
        self.medal_friends_edit = QPlainTextEdit(f.medal_friends)
        self.medal_friends_edit.setPlaceholderText("One Medal profile link or name per line")
        self.medal_friends_edit.setFixedHeight(110)
        self.medal_friends_edit.textChanged.connect(self._medal_text_changed)
        mform.addRow("Medal Friends:", self.medal_friends_edit)
        from PySide6.QtWidgets import QSpinBox
        self.medal_max_spin = QSpinBox()
        self.medal_max_spin.setRange(12, 1000)
        self.medal_max_spin.setSingleStep(24)
        self.medal_max_spin.setValue(int(f.medal_max_clips or 100))
        self.medal_max_spin.setToolTip("How many of each profile's newest clips to fetch")
        self.medal_scroll_check = CustomCheckBox()
        self.medal_scroll_check.setChecked(bool(getattr(f, "medal_scroll", True)))
        self.medal_scroll_check.setToolTip("Fetch a page of clips at a time, the next one as you scroll down "
                                           "a Medal profile -- instead of a set number up front")
        self.medal_scroll_check.toggled.connect(lambda on: self.medal_max_spin.setEnabled(not on))
        self.medal_max_spin.setEnabled(not self.medal_scroll_check.isChecked())
        mform.addRow("Load as You Scroll:", self.medal_scroll_check)
        mform.addRow("Clips per Profile:", self.medal_max_spin)
        mrow = QHBoxLayout()
        self.medal_mutuals_btn = CustomButton("Add My Medal Mutuals")
        self.medal_mutuals_btn.setProperty("_ag_no_autosave", True)
        self.medal_mutuals_btn.setToolTip("Adds the people you follow on Medal who follow you back "
                                          "(if Medal shows that list to afterglow)")
        self.medal_mutuals_btn.clicked.connect(self._add_mutuals)
        self.medal_refresh_btn = CustomButton("Refresh Medal Now")
        self.medal_refresh_btn.setProperty("_ag_no_autosave", True)
        self.medal_refresh_btn.clicked.connect(self._refresh_medal)
        self.medal_status = QLabel("")
        self.medal_status.setWordWrap(True)
        mrow.addWidget(self.medal_mutuals_btn)
        mrow.addWidget(self.medal_refresh_btn)
        mrow.addWidget(self.medal_status, stretch=1)
        mform.addRow("", mrow)
        outer.addWidget(mgroup)
        outer.addStretch(1)
        from .friends_page import medal_sync
        medal_sync().status.connect(self._on_medal_status)

        from .friends_page import sync
        sync().status.connect(self._on_status)
        if sync().last_status:
            self.status_label.setText(sync().last_status)

    def _medal_text_changed(self) -> None:
        # QPlainTextEdit isn't one of the widgets Settings autosaves on: nudge it
        page = self.parent()
        while page is not None and not hasattr(page, "_schedule_autosave"):
            page = page.parent()
        if page is not None:
            page._schedule_autosave()

    def _flush(self) -> None:
        page = self.parent()
        while page is not None and not hasattr(page, "flush_autosave"):
            page = page.parent()
        if page is not None:
            page.flush_autosave()

    def _refresh_medal(self) -> None:
        self._flush()
        from .friends_page import medal_sync
        from .. import medal
        if not medal.profiles():
            self.medal_status.setText("Add your Medal profile or a Medal friend first.")
            return
        medal_sync().refresh_stale(force=True)

    def _on_medal_status(self, msg: str) -> None:
        try:
            self.medal_status.setText(msg)
        except RuntimeError:
            pass

    def _add_mutuals(self) -> None:
        """Your Medal mutuals (worker thread) -> appended to Medal Friends."""
        import threading
        from .. import medal
        from .friends_page import _Relay
        me = self.medal_me_edit.text().strip()
        if not me:
            self.medal_status.setText("Enter your Medal profile first.")
            return
        self.medal_status.setText("Asking Medal for your mutuals…")
        relay = _Relay(self)

        def work():
            try:
                uid = medal.find_user(me)["userId"]
                people = medal.following(str(uid), mutual=True)
                relay.done.emit("\n".join("ok:" + str(p.get("userName") or p.get("userId")) for p in people))
            except Exception as e:  # noqa: BLE001
                relay.done.emit("err:" + str(e))

        def finished(text: str) -> None:
            try:
                if text.startswith("err:"):
                    self.medal_status.setText("Medal didn't share your mutuals with afterglow: " + text[4:]
                                              + " Add them by name instead.")
                    return
                names = [t[3:] for t in text.splitlines() if t.startswith("ok:")]
                have = {medal.username_from(l).lower() for l in self.medal_friends_edit.toPlainText().splitlines()}
                new = [n for n in names if n.lower() not in have]
                if new:
                    cur = self.medal_friends_edit.toPlainText().rstrip()
                    self.medal_friends_edit.setPlainText((cur + "\n" if cur else "") + "\n".join(new))
                self.medal_status.setText(f"Found {len(names)} mutual{'s' if len(names) != 1 else ''}, "
                                          f"added {len(new)}.")
            except RuntimeError:
                pass
        relay.done.connect(finished)
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _id_text(f) -> str:
        return f"Your folder in it: {f.my_id}" if f.my_id else "Your folder is made the first time it's updated."

    def _browse_folder(self) -> None:
        d = get_existing_directory(self, "Choose the Shared Friends Folder", self.folder_edit.text())
        if d:
            self.folder_edit.setText(d)

    def _choose_avatar(self) -> None:
        p, _ = get_open_file_name(self, "Choose a Profile Picture", self.avatar_edit.text(),
                                  "Images (*.png *.jpg *.jpeg *.gif *.webp *.bmp);;All Files (*)")
        if p:
            self.avatar_edit.setText(p)

    def _publish_now(self) -> None:
        from .friends_page import sync
        page = self.parent()
        while page is not None and not hasattr(page, "flush_autosave"):
            page = page.parent()
        if page is not None:
            page.flush_autosave()
        if not config_module.load_readonly().friends.folder:
            self.status_label.setText("Choose the shared folder first.")
            return
        self.status_label.setText("Updating…")
        sync().publish_now(force=True)

    def _on_status(self, msg: str) -> None:
        try:
            self.status_label.setText(msg)
            self.id_label.setText(self._id_text(config_module.load_readonly().friends))
        except RuntimeError:
            pass

    def save_into(self, settings: "config_module.AppSettings") -> None:
        f = settings.friends
        before = (f.folder, f.name, f.description, f.avatar, f.share_clips, f.backup, f.exclude_by_default)
        f.exclude_by_default = self.exclude_check.isChecked()
        medal_before = (f.medal_me, f.medal_friends, f.medal_max_clips, f.medal_scroll)
        f.medal_me = self.medal_me_edit.text().strip()
        f.medal_friends = self.medal_friends_edit.toPlainText().strip()
        f.medal_max_clips = self.medal_max_spin.value()
        f.medal_scroll = self.medal_scroll_check.isChecked()
        if (f.medal_me, f.medal_friends, f.medal_max_clips, f.medal_scroll) != medal_before:
            from PySide6.QtCore import QTimer as _QT
            from .friends_page import medal_sync
            _QT.singleShot(1500, lambda: medal_sync().refresh_stale(
                force=(f.medal_max_clips, f.medal_scroll) != medal_before[2:]))
        settings.appearance.simple_friend_cards = self.simple_friend_cards_check.isChecked()
        f.show_filter_icons = self.friend_icons_check.isChecked()
        f.sync_downloaded_filters = self.sync_filters_check.isChecked()
        f.folder = self.folder_edit.text().strip()
        f.name = self.name_edit.text().strip()
        f.description = self.desc_edit.text().strip()
        f.avatar = self.avatar_edit.text().strip()
        f.share_clips = self.share_check.isChecked()
        f.backup = self.backup_check.isChecked()
        if f.folder:
            friends_mod.ensure_identity(settings)
        if f.folder or f.exclude_by_default:
            try:
                friends_mod.ensure_exclude_filter()
            except Exception:  # noqa: BLE001
                pass
        if (f.folder, f.name, f.description, f.avatar, f.share_clips, f.backup, f.exclude_by_default) != before:
            from .friends_page import sync
            sync().schedule(1500)


def build_restore_group(parent_page) -> CustomGroupBox:
    """Settings > Advanced: Restore from Friends Backup."""
    group = CustomGroupBox("Friends Backup")
    lay = group.make_layout(QVBoxLayout)
    note = QLabel("Restore your settings, library (filters, names, favourites) and filter icons from the "
                  "\"backup\" folder in a shared Friends folder -- for a new computer or a lost library. "
                  "Your edited clips come back from your friend folder in it.")
    note.setWordWrap(True)
    lay.addWidget(note)
    btn = CustomButton("Restore from Friends Backup…")
    btn.setProperty("_ag_no_autosave", True)
    btn.clicked.connect(lambda: restore_from_friends_backup(parent_page))
    row = QHBoxLayout()
    row.addWidget(btn)
    row.addStretch(1)
    lay.addLayout(row)
    return group


def restore_from_friends_backup(parent) -> bool:
    folder = config_module.load_readonly().friends.folder
    if not folder or not friends_mod.list_backups(folder):
        folder = get_existing_directory(parent, "Choose the Shared Friends Folder", folder or "")
        if not folder:
            return False
    backups = friends_mod.list_backups(folder)
    if not backups:
        show_message(parent, "Restore from Friends Backup", f"No backups in {Path(folder) / 'backup'}.")
        return False
    if len(backups) == 1:
        chosen = backups[0]
    else:
        from PySide6.QtWidgets import QMenu
        from PySide6.QtGui import QCursor
        menu = QMenu(parent)
        acts = {}
        for b in backups:
            acts[menu.addAction(f"{b.name}  ({b.id}, {b.updated[:16].replace('T', ' ')})")] = b
        a = menu.exec(QCursor.pos())
        if a is None:
            return False
        chosen = acts[a]
    when = chosen.updated[:16].replace("T", " ")
    if not ask_confirm(parent, "Restore from Friends Backup",
                       f"Replace this computer's afterglow settings and library with the backup of "
                       f"“{chosen.name}” from {when}?\n\nThe current ones are kept next to them "
                       f"(.before-restore). afterglow restarts afterwards.", "Restore", danger=True):
        return False
    try:
        r = friends_mod.restore_backup(chosen, folder)
    except Exception as e:  # noqa: BLE001
        show_message(parent, "Restore Failed", str(e))
        return False
    show_message(parent, "Restored",
                 f"Restored settings and library, {r['icons']} filter icons and {r['clips']} edited clips. "
                 "afterglow restarts now.")
    from .main_window import restart_app
    restart_app()
    return True
