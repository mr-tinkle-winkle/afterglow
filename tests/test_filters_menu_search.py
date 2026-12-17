"""
The filters menu (preview_filters_panel: the one panel for adding filters to
clips -- card button, right-click, previewer) has a search box and a sort
choice on top: Default (as before), Recently Used, Most Common.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_filters_menu_search.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="fmenu_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", "1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
for i in range(4):
    shutil.copy(src, CLIPS / f"c{i}.mp4")
library.scan_and_ingest_new_videos()
vids = [v.id for v in library.list_videos()]

# filters: Alpha (on 3 clips, used long ago), Bravo (1 clip, used most recently),
# Charlie (2 clips, used in between), Delta (never used), Echo in a category
for t in ("Alpha", "Bravo", "Charlie", "Delta", "Echo"):
    library.create_tag(t)
cat = library.create_category("Games")
library.set_tag_category(next(i for i, n in library.all_tags_with_ids() if n == "Echo"), cat)
for v in vids[1:4]:
    library.add_tag_to_video(v, "Alpha")
time.sleep(0.02)
for v in vids[2:4]:
    library.add_tag_to_video(v, "Charlie")
time.sleep(0.02)
library.add_tag_to_video(vids[3], "Bravo")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
app = QApplication([])
from afterglow.gui.main_window import MainWindow
from afterglow.gui import preview_filters_panel as pfp
from afterglow.gui.custom_group_box import CustomGroupBox

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(t=0.2):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


def shown(panel):
    return list(panel._checkboxes.keys())


usage = library.tag_usage()
check("usage counts clips per filter", usage["Alpha"][0] == 3 and usage["Charlie"][0] == 2 and usage["Delta"] == (0, 0))
check("usage remembers when each was last added", usage["Bravo"][1] > usage["Charlie"][1] > usage["Alpha"][1] > 0)

w = MainWindow(); w.resize(1400, 850); w.show(); pump(1.2)
panel = pfp.open_filters_panel(w.library_page, {vids[0]})
pump(0.3)
check("search box and sort box at the top", panel.search_edit.isVisible() and panel.sort_combo.isVisible()
      and panel.search_edit.geometry().top() < panel._scroll.geometry().top())
check("sort defaults to Default", panel.sort_combo.currentData() == "")
groups = [g.title() if hasattr(g, "title") else "" for g in panel._content.findChildren(CustomGroupBox)]
check("Default looks as before: the category as a group, loose filters by name",
      len(panel._content.findChildren(CustomGroupBox)) == 1
      and [t for t in shown(panel) if t != "Echo"] == ["Alpha", "Bravo", "Charlie", "Delta"], str(shown(panel)))
check("the search box has focus when the menu opens", panel.search_edit.hasFocus())

height = panel._scroll.height()
QTest.keyClicks(panel.search_edit, "ha")
pump(0.1)
check("typing filters the list (case-insensitive, anywhere in the name)", shown(panel) == ["Alpha", "Charlie"], str(shown(panel)))
check("...without the menu jumping in size", panel._scroll.height() == height)
panel.search_edit.setText("ech"); pump(0.1)
check("search finds filters inside a category", shown(panel) == ["Echo"])
panel.search_edit.setText("zzz"); pump(0.1)
check("no match says so", not shown(panel) and "no matching" in " ".join(
    l.text() for l in panel._content.findChildren(pfp.QLabel)))
panel.search_edit.setText("del"); pump(0.1)
QTest.keyClick(panel.search_edit, Qt.Key_Return); pump(0.1)
check("Enter ticks the first filter shown", "Delta" in library.get_video(vids[0]).tags)
check("...and the menu stays open", pfp.open_panel() is panel and panel.isVisible())
panel.search_edit.setText(""); pump(0.1)

panel.sort_combo.setCurrentIndex(panel.sort_combo.findData("recent")); pump(0.1)
check("Recently Used: last added first, never-used last", shown(panel) == ["Delta", "Bravo", "Charlie", "Alpha", "Echo"],
      str(shown(panel)))
check("...as one list (no category groups)", not panel._content.findChildren(CustomGroupBox))
check("the menu stays open while changing the sort", pfp.open_panel() is panel and panel.isVisible())
panel.sort_combo.setCurrentIndex(panel.sort_combo.findData("common")); pump(0.1)
# Delta is on one clip now (ticked above) and more recent than Bravo: ties go to the more recent
check("Most Common: on the most clips first (ties: more recent first)",
      shown(panel) == ["Alpha", "Charlie", "Delta", "Bravo", "Echo"], str(shown(panel)))
panel.search_edit.setText("a"); pump(0.1)
check("search works within a sort", shown(panel) == ["Alpha", "Charlie", "Delta", "Bravo"], str(shown(panel)))
check("the sort is remembered", config.load().filter_display.add_menu_sort == "common")
pfp.close_filters_panel(); pump(0.2)
panel = pfp.open_filters_panel(w.library_page, {vids[0]}); pump(0.2)
check("...next time the menu opens", panel.sort_combo.currentData() == "common" and panel.search_edit.text() == "")
pfp.close_filters_panel(); pump(0.2)

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
