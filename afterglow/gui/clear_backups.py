"""
Settings > Advanced > Storage > Clear Edit Backups: frees the space the
pre-edit copies take (library.clear_edit_backups). The edits stay; Undo Edits
(and re-opening those clips' Advanced Editor projects) goes. Clips with any
ticked filter keep their backups -- the ticks are remembered.
"""
from __future__ import annotations

from PySide6.QtWidgets import QScrollArea, QWidget, QVBoxLayout

from .. import config as config_module, library
from ..youtube.template import format_size
from .custom_checkbox import CustomCheckBox
from .custom_message_dialog import show_message
from .themed_dialogs import ThemedDialog


class ClearBackupsDialog(ThemedDialog):
    def __init__(self, parent=None):
        super().__init__("Clear Edit Backups", parent)
        keep = set(config_module.load_readonly().clear_backups_keep_filters)
        self.lay.addWidget(self.label(
            "Deletes the original (pre-edit) copy of each edited clip to free space. The edits stay; "
            "Undo Edits and re-opening a clip's Advanced Editor project won't be possible for them.",
            dim=True))
        self.summary = self.label("")
        self.lay.addWidget(self.summary)
        self.lay.addWidget(self.label("Keep the backups of clips with these filters:"))
        host = QWidget()
        col = QVBoxLayout(host)
        col.setContentsMargins(4, 4, 4, 4)
        self.checks: dict = {}
        usage = library.tag_usage()
        for tag in sorted(library.all_known_tags(), key=str.lower):
            cb = CustomCheckBox(f"{tag}  ({usage.get(tag, (0, 0))[0]})")
            cb.setChecked(tag in keep)
            cb.toggled.connect(lambda _on: self._update())
            col.addWidget(cb)
            self.checks[tag] = cb
        if not self.checks:
            col.addWidget(self.label("(no filters yet)", dim=True))
        col.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(host)
        scroll.setMinimumHeight(min(320, 40 + 30 * max(1, len(self.checks))))
        self.lay.addWidget(scroll, stretch=1)
        row, self.ok_btn = self.button_row("Clear Edit Backups")
        self.lay.addLayout(row)
        self.setMinimumWidth(460)
        self._update()

    def keep_filters(self) -> list:
        return [t for t, cb in self.checks.items() if cb.isChecked()]

    def _update(self) -> None:
        s = library.edit_backups_summary(self.keep_filters())
        text = (f"{s['count']} backup{'s' if s['count'] != 1 else ''} to clear: {format_size(s['bytes'])} freed."
                if s["count"] else "No backups to clear.")
        if s["kept"]:
            text += f"\nKept: {s['kept']} ({format_size(s['kept_bytes'])})."
        self.summary.setText(text)
        self.ok_btn.setEnabled(s["count"] > 0)


def clear_edit_backups(parent) -> "dict | None":
    dlg = ClearBackupsDialog(parent)
    if dlg.exec() != ThemedDialog.Accepted:
        return None
    keep = dlg.keep_filters()
    s = config_module.load()
    s.clear_backups_keep_filters = keep
    config_module.save(s)
    r = library.clear_edit_backups(keep)
    msg = f"Cleared {r['count']} edit backup{'s' if r['count'] != 1 else ''}, freeing {format_size(r['bytes'])}."
    if r["failed"]:
        msg += f"\n{r['failed']} couldn't be cleared."
    show_message(parent, "Clear Edit Backups", msg)
    return r
