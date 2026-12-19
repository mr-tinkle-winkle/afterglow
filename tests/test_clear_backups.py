"""
Settings > Advanced > Clear Edit Backups: deletes edited clips' pre-edit
copies (edits stay, Undo goes) except for clips with a kept filter.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_clear_backups.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="clearbk_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
for n in ("a", "b", "c"):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "15", str(CLIPS / f"{n}.mp4")], check=True)
library.scan_and_ingest_new_videos()
v = {x.title: x for x in library.list_videos()}
for n in ("a", "b"):
    library.apply_trim(v[n].id, 0.5, 3.0)
library.add_tag_to_video(v["b"].id, "Keep Me")
a, b, c = (library.get_video(v[n].id) for n in ("a", "b", "c"))
check(a.backup_path and b.backup_path and Path(a.backup_path).exists() and not c.backup_path, "setup: two edited clips with backups")
s0 = library.edit_backups_summary(["Keep Me"])
check(s0["count"] == 1 and s0["kept"] == 1 and s0["bytes"] == os.stat(a.backup_path).st_size, "summary: one to clear, one kept")

from afterglow.gui import clear_backups as CB
from afterglow.gui.themed_dialogs import ThemedDialog
dlg = CB.ClearBackupsDialog()
check(set(dlg.checks) >= {"Keep Me"} and not dlg.checks["Keep Me"].isChecked() and "2 backups" in dlg.summary.text(),
      "dialog: every filter, nothing kept at first, summary says 2")
dlg.checks["Keep Me"].setChecked(True)
check("1 backup to clear" in dlg.summary.text() and "Kept: 1" in dlg.summary.text(), "ticking a filter keeps its clips")

orig_exec = CB.ClearBackupsDialog.exec
CB.ClearBackupsDialog.exec = lambda self: (self.checks["Keep Me"].setChecked(True), ThemedDialog.Accepted)[1]
CB.show_message = lambda *a, **k: None
r = CB.clear_edit_backups(None)
a2, b2 = library.get_video(a.id), library.get_video(b.id)
check(r["count"] == 1 and not Path(a.backup_path).exists() and a2.backup_path is None and a2.has_edit,
      "cleared: the backup is gone, the edit stays")
check(b2.backup_path and Path(b2.backup_path).exists(), "the kept filter's clip keeps its backup")
check(config.load().clear_backups_keep_filters == ["Keep Me"], "the kept filters are remembered")
dlg2 = CB.ClearBackupsDialog()
check(dlg2.checks["Keep Me"].isChecked() and not dlg2.ok_btn.isEnabled(), "...ticked next time; nothing left to clear")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
