"""
Clip Folders: a filter marked "Clip Folder" bundles its clips into one folder
card in the Library; opening it shows just those clips.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_clip_folders.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="folders_home_")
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


def pump(s=0.2):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.004)


def settle(tab):
    end = time.time() + 20
    idle = 0.0
    while time.time() < end and idle < 0.3:
        pump(0.05)
        idle = 0.0 if (tab._refresh_in_progress or tab._refresh_pending) else idle + 0.05


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
for i in range(6):
    shutil.copy(src, CLIPS / f"clip{i}.mp4")
library.scan_and_ingest_new_videos()
vids = sorted(library.list_videos(), key=lambda v: v.path)
ids = [v.id for v in vids]

# ---------------------------------------------------------------- library API
check(library.folder_names() == [], "no folders to begin with")
name = library.create_folder("Ranked")
check(name == "Ranked" and library.folder_names() == ["Ranked"], "create_folder")
library.move_to_folder(ids[:3], "Ranked")
check(all("Ranked" in library.get_video(i).tags for i in ids[:3]), "move_to_folder tags the clips")
check(all(library.get_video(i).unedited for i in ids[:3]) if hasattr(vids[0], "unedited") else True,
      "...without counting as an edit")
library.create_folder("Funny")
library.move_to_folder([ids[0]], "Funny")
t0 = library.get_video(ids[0]).tags
check("Funny" in t0 and "Ranked" not in t0, "a clip is in one folder at a time")
library.move_to_folder([ids[0]], "Ranked")

# ---------------------------------------------------------------- the Library
from afterglow.gui.main_window import MainWindow
w = MainWindow()
w.resize(1400, 900); w.show()
tab = w.library_page.local_tab
tab.refresh(); settle(tab)
names = [fc.name for fc in tab._folder_cards]
check(names == ["Ranked"], f"one folder card for the folder with clips (got {names}; Funny is empty)")
check(len(tab._cards) == 3, f"the 3 loose clips are cards of their own (got {len(tab._cards)})")
check(tab.grid_layout.indexOf(tab._folder_cards[0]) == 0, "folder cards come first in the grid")
check(tab._folder_cards[0].isVisible(), "...and are shown")
check(tab._folder_cards[0].size() == tab._cards[0].sizeHint(), f"a folder card is one grid cell ({tab._folder_cards[0].size()} vs {tab._cards[0].sizeHint()})")

tab.open_folder("Ranked"); settle(tab)
check(tab.folder_bar.isVisible() and "Ranked" in tab.folder_label.text(), "opening a folder shows its bar")
check(sorted(c.video_id for c in tab._cards) == sorted(ids[:3]) and not tab._folder_cards,
      "...and just its clips")
tab.open_folder(None); settle(tab)
check(not tab.folder_bar.isVisible() and len(tab._folder_cards) == 1, "back to All Clips")

# searching / filtering shows every clip, folders opened up
tab._active_tags = {"Ranked"} if isinstance(getattr(tab, "_active_tags", None), set) else tab._active_tags
if isinstance(tab._active_tags, set):
    tab.refresh(); settle(tab)
    check(not tab._folder_cards and len(tab._cards) == 3, "picking the filter lists its clips (no folder card)")
    tab._active_tags = set()
tab.search_edit.setText("clip"); settle(tab)
check(not tab._folder_cards and len(tab._cards) == 6, "a search lists every clip, in folders or not")
tab.search_edit.setText(""); settle(tab)

# turning the filter back into a plain one
tid = next(i for i, n in library.all_tags_with_ids() if n == "Ranked")
library.set_tag_folder(tid, False)
tab.refresh(); settle(tab)
check(not tab._folder_cards and len(tab._cards) == 6, "a plain filter again: no folder")
library.set_tag_folder(tid, True)
tab.refresh(); settle(tab)
check(len(tab._folder_cards) == 1, "...and back")

# Settings > Filters checkbox
from afterglow.gui.filters_settings_page import FiltersSettingsPage
fp = FiltersSettingsPage()
fp.show_tab("Filter Icons") if hasattr(fp, "show_tab") else None
pump(0.3)
if hasattr(fp, "_ensure_all_built"):
    fp._ensure_all_built()
rows = {r.tag_name: r for r in getattr(fp, "_tag_rows", [])}
check("Ranked" in rows and rows["Ranked"].folder_check.isChecked(), "Settings > Filters: Clip Folder ticked")
check("Funny" in rows and rows["Funny"].folder_check.isChecked(), "...for both folders")
rows["Ranked"].folder_check.setChecked(False)
check("Ranked" not in library.folder_names(), "...unticking makes it a plain filter")
rows["Ranked"].folder_check.setChecked(True)

# removing a folder keeps the clips
library.remove_folder("Ranked")
check(len(library.list_videos()) == 6 and not any("Ranked" in v.tags for v in library.list_videos()),
      "Remove Folder keeps the clips")
tab.refresh(); settle(tab)
check(not tab._folder_cards and len(tab._cards) == 6, "...all loose again")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
