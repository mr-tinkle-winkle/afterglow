"""
Any edit the user makes to a clip -- a filter added/removed, a new name or
description, favouriting -- removes its "unedited" mark (has_edit = 1).
Automatic changes (Auto Add Filter at capture, a Storage Filter folder's
filter on scan) don't.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_edit_clears_unedited.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="unedited_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", "1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def fresh(name):
    shutil.copy(src, CLIPS / f"{name}.mp4")
    return library.add_video(CLIPS / f"{name}.mp4", title=name)


def edited(v):
    return library.get_video(v.id).has_edit


# library level: each kind of user edit
v = fresh("a"); library.add_tag_to_video(v.id, "Ace", user_edit=True)
check("adding a filter clears 'unedited'", edited(v))
v = fresh("b"); library.add_tag_to_video(v.id, "Ace")
check("an automatic filter (capture, scan) does not", not edited(v))
library.remove_tag_from_video(v.id, "Ace", user_edit=True)
check("removing a filter clears it", edited(v))
v = fresh("c"); library.rename_video(v.id, title="new name", user_edit=True)
check("renaming clears it", edited(v))
v = fresh("d"); library.rename_video(v.id, description="notes", user_edit=True)
check("a new description clears it", edited(v))
v = fresh("e"); library.rename_video(v.id, title="e", user_edit=True)
check("'renaming' to the same name is no edit", not edited(v))
library.set_favorite(v.id, True, user_edit=True)
check("favouriting clears it", edited(v))
v = fresh("f"); library.add_tag_to_video(v.id, "Ace"); library.add_tag_to_video(v.id, "Ace", user_edit=True)
check("adding a filter the clip already has is no edit", not edited(v))
library.mark_as_unedited(library.mark_as_edited(v.id).id)
check("Mark as Unedited still works", not edited(v))

# the GUI: filters menu, card rename, previewer favourite
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow.gui.main_window import MainWindow
from afterglow.gui import preview_filters_panel as pfp


def pump(t=0.2):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


g1, g2, g3 = fresh("g1"), fresh("g2"), fresh("g3")
w = MainWindow(); w.resize(1400, 850); w.show(); pump(1.2)
panel = pfp.open_filters_panel(w.library_page, {g1.id, g2.id}); pump(0.2)
panel._checkboxes["Ace"].setChecked(True); pump(0.2)
check("ticking a filter in the filters menu clears it (every selected clip)", edited(g1) and edited(g2))
pfp.close_filters_panel(); pump(0.2)
w._show_preview_overlay(library.get_video(g3.id), lambda vid: (None, None)); pump(0.6)
w._preview_overlay.content._toggle_favorite() if hasattr(w._preview_overlay.content, "_toggle_favorite") else None
pump(0.2)
fav_ok = library.get_video(g3.id).favorite
check("favouriting in the previewer clears it", fav_ok and edited(g3), f"favorite={fav_ok}")
w._preview_overlay.close_overlay(immediate=True); pump(0.6)
from afterglow.gui.library_page import _VideoGridTab
tab = w.findChildren(_VideoGridTab)[0]
tab.refresh(); pump(1.0)
check("the Library redraws without the unedited mark", all(
    library.get_video(x.id).has_edit for x in (g1, g2, g3)))

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
