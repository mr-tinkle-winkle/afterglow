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
        outer.addStretch(1)

        from .friends_page import sync
        sync().status.connect(self._on_status)
        if sync().last_status:
            self.status_label.setText(sync().last_status)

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
        settings.appearance.simple_friend_cards = self.simple_friend_cards_check.isChecked()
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
