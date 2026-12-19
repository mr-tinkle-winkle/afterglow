"""
Storage Filters: "Edited" and "Unedited" rules (the clip's edited mark, not a
filter) in Settings > Filters > Storage.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_storage_edited.py
"""
import os, sys, tempfile, subprocess, shutil
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="storage_ed_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library, storage
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
EDITED, RAW, ACE = Path(HOME) / "Edited", Path(HOME) / "Raw", Path(HOME) / "Ace"
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=red:s=160x90:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


s = config.load()
s.storage_rules = [config.StorageRule(tag_name="Ace", folder=str(ACE)),
                   config.StorageRule(tag_name=storage.EDITED, folder=str(EDITED)),
                   config.StorageRule(tag_name=storage.UNEDITED, folder=str(RAW))]
storage.remember_dirs(s)
config.save(s)

check("a new (unedited) clip belongs in the Unedited folder", storage.target_dir_for_tags([], edited=False) == RAW)
check("an edited one in the Edited folder", storage.target_dir_for_tags([], edited=True) == EDITED)
check("a filter rule above them still wins", storage.target_dir_for_tags(["ace"], edited=True) == ACE)

shutil.copy(src, CLIPS / "a.mp4")
v = library.add_video(CLIPS / "a.mp4", title="a")
check("relocate_all sorts an unedited clip", storage.relocate_all() == 1 and Path(library.get_video(v.id).path).parent == RAW)
library.rename_video(v.id, title="renamed", user_edit=True)          # an edit: now edited
storage.wait_idle()
check("editing it (a rename) moves it to the Edited folder", Path(library.get_video(v.id).path).parent == EDITED,
      library.get_video(v.id).path)
library.mark_as_unedited(v.id)
storage.wait_idle()
check("Mark as Unedited moves it back", Path(library.get_video(v.id).path).parent == RAW)
library.add_tag_to_video(v.id, "Ace", user_edit=True)
storage.wait_idle()
check("a filter rule above beats the edited mark", Path(library.get_video(v.id).path).parent == ACE)

EDITED.mkdir(exist_ok=True)
shutil.copy(src, EDITED / "dropped.mp4")
added = library.scan_and_ingest_new_videos()
d = next(a for a in added if Path(a.path).name == "dropped.mp4")
check("a file dropped into the Edited folder is added as edited (and stays)",
      d.has_edit and not d.tags and Path(library.get_video(d.id).path).parent == EDITED)

from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow.gui.filters_settings_page import _StorageRuleRow
row = _StorageRuleRow(storage.EDITED, str(EDITED))
labels = [row.filter_combo.itemText(i) for i in range(row.filter_combo.count())]
check("the rule dropdown offers Edited and Unedited", any(l.startswith("Edited") for l in labels)
      and any(l.startswith("Unedited") for l in labels))
check("...and shows a saved Edited rule as Edited", row.filter_combo.currentText().startswith("Edited")
      and row.to_rule().tag_name == storage.EDITED)

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
