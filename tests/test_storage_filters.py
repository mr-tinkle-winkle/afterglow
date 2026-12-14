"""
Storage Filters (storage.py, Settings > Filters > Storage): clips with a filter
are kept in that rule's folder.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_storage_filters.py
"""
import os, sys, tempfile, subprocess, shutil, time, errno
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="storage_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library, storage, overlay_support
db.init_db()
CLIPS = config.load().clips_path()
CLIPS.mkdir(parents=True, exist_ok=True)
ACE = Path(HOME) / "Ace Clips"
FUNNY = Path(HOME) / "Funny"
OUTSIDE = Path(HOME) / "Imported"
OUTSIDE.mkdir()

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                "-t", "1", "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)


def new_clip(name, folder=CLIPS):
    p = folder / name
    shutil.copy(src, p)
    os.utime(p, (1_700_000_000, 1_700_000_000))
    return library.add_video(p, title=p.stem)


def set_rules(*rules):
    s = config.load()
    s.storage_rules = [config.StorageRule(tag_name=t, folder=str(f)) for t, f in rules]
    storage.remember_dirs(s)
    config.save(s)


def path_of(vid):
    return Path(library.get_video(vid).path)


# 1. rules
set_rules(("Ace", ACE), ("Funny", FUNNY), ("Half", ""), ("", Path(HOME) / "nowhere"))
check("incomplete rules are ignored", [n for n, _ in storage.active_rules()] == ["ace", "funny"])
check("first matching rule wins", storage.target_dir_for_tags(["Funny", "ace"]) == ACE)
check("filter names match case-insensitively", storage.target_dir_for_tags(["FUNNY"]) == FUNNY)
check("no rule -> the clips folder", storage.target_dir_for_tags(["Other"]) == CLIPS)

# 2. a filter moves the clip; removing it moves it back
v = new_clip("one.mp4")
sc = overlay_support.sidecar_dir(Path(v.path))
sc.mkdir()
(sc / "manifest.json").write_text('{"clip": "one.mp4"}')
library.add_tag_to_video(v.id, "Ace")
storage.wait_idle()
p = path_of(v.id)
check("adding the filter moves the clip into its folder", p == ACE / "one.mp4" and p.exists(), str(p))
check("the old file is gone", not (CLIPS / "one.mp4").exists())
check("the modification time is kept (thumbnail cache key)", int(p.stat().st_mtime) == 1_700_000_000)
check("the overlay sidecar moved with it", overlay_support.sidecar_dir(p).is_dir() and not sc.exists())
library.add_tag_to_video(v.id, "Funny")
storage.wait_idle()
check("a lower-priority filter doesn't move it", path_of(v.id) == ACE / "one.mp4")
library.remove_tag_from_video(v.id, "Ace")
storage.wait_idle()
check("removing the top filter moves it to the next rule's folder", path_of(v.id) == FUNNY / "one.mp4")
library.remove_tag_from_video(v.id, "Funny")
storage.wait_idle()
check("removing the last one moves it back to the clips folder", path_of(v.id) == CLIPS / "one.mp4")

# 3. another drive: copied under a temporary name, then into place, original removed
real_rename = os.rename
def cross_device(a, b):
    raise OSError(errno.EXDEV, "Invalid cross-device link")
storage.os.rename = cross_device
try:
    library.add_tag_to_video(v.id, "Ace")
    storage.wait_idle()
finally:
    storage.os.rename = real_rename
p = path_of(v.id)
check("cross-drive move lands in the folder", p == ACE / "one.mp4" and p.exists(), str(p))
check("...the original is removed", not (CLIPS / "one.mp4").exists())
check("...no temporary file is left", not any(storage.TMP_MARK in f.name for f in ACE.iterdir()))
check("...and the time is kept", int(p.stat().st_mtime) == 1_700_000_000)
library.remove_tag_from_video(v.id, "Ace")
storage.wait_idle()

# 4. a name already taken in the folder
taken = new_clip("two.mp4")
ACE.mkdir(exist_ok=True)
shutil.copy(src, ACE / "two.mp4")          # an unrelated file with the same name
library.add_tag_to_video(taken.id, "Ace")
storage.wait_idle()
check("a taken name is numbered, the other file left alone",
      path_of(taken.id) == ACE / "two (2).mp4" and (ACE / "two.mp4").exists(), str(path_of(taken.id)))
(ACE / "two.mp4").unlink()

# 5. a clip outside afterglow's folders stays where it is
imported = new_clip("imp.mp4", OUTSIDE)
library.add_tag_to_video(imported.id, "Ace")
storage.wait_idle()
check("a clip imported from elsewhere is not moved", path_of(imported.id) == OUTSIDE / "imp.mp4")

# 6. an open clip (previewer) moves only when it's left
held = new_clip("held.mp4")
storage.hold(held.id)
library.add_tag_to_video(held.id, "Funny")
storage.wait_idle()
check("a held clip isn't moved while held", path_of(held.id) == CLIPS / "held.mp4")
storage.release(held.id)
storage.wait_idle()
check("...and moves on release", path_of(held.id) == FUNNY / "held.mp4")

# 7. the scan picks up files dropped into a rule folder, but not temporary ones
shutil.copy(src, FUNNY / "dropped.mp4")
shutil.copy(src, FUNNY / f".x{storage.TMP_MARK}.mp4")
added = library.scan_and_ingest_new_videos()
names = [Path(a.path).name for a in added]
check("a file dropped into a rule folder is added to the library", "dropped.mp4" in names, str(names))
check("an in-progress move's temporary file is not", not any(storage.TMP_MARK in n for n in names))
dropped = next(a for a in added if Path(a.path).name == "dropped.mp4")
check("...and it gets that folder's filter, so it stays there",
      dropped.tags == ["Funny"] and Path(dropped.path) == FUNNY / "dropped.mp4", str(dropped.tags))
(FUNNY / f".x{storage.TMP_MARK}.mp4").unlink()

# 8. renaming a filter keeps its rule
tid = next(i for i, n in library.all_tags_with_ids() if n == "Funny")
library.rename_tag(tid, "Hilarious")
check("renaming a filter renames it in the storage rules",
      [r.tag_name for r in config.load().storage_rules][:2] == ["Ace", "Hilarious"])
check("...and the clip doesn't move", path_of(held.id) == FUNNY / "held.mp4")

# 9. "Move existing clips now": a changed rule folder; clips in the old one follow
NEW_FUNNY = Path(HOME) / "Funny 2"
set_rules(("Ace", ACE), ("Hilarious", NEW_FUNNY))
todo = storage.pending_moves()
check("pending moves = the clips in the old folder", sorted(Path(v.path).name for v in todo) == ["dropped.mp4", "held.mp4"],
      str([v.path for v in todo]))
progress = []
moved = storage.relocate_all(progress=lambda d, t: progress.append((d, t)))
check("relocate_all moves them", moved == 2 and path_of(held.id) == NEW_FUNNY / "held.mp4")
check("...reporting progress", progress == [(1, 2), (2, 2)])
set_rules()                      # every rule removed: clips go home when asked
moved = storage.relocate_all()
check("with the rules removed, clips in old rule folders go back to the clips folder",
      path_of(held.id) == CLIPS / "held.mp4" and path_of(taken.id).parent == CLIPS, f"moved={moved}")
check("...but not imported ones", path_of(imported.id) == OUTSIDE / "imp.mp4")

# 10. no rules at all: a filter change never starts the mover
s = config.load(); s.storage_known_dirs = []; config.save(s)
storage._worker = None
library.add_tag_to_video(held.id, "Ace")
check("without rules nothing is queued", storage._worker is None)

# 11. the Settings page: rows, order, autosave, "Move Existing Clips Now"
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
app = QApplication([])


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


from afterglow.gui import filters_settings_page as fsp
from afterglow.gui.main_window import MainWindow
w = MainWindow(); w.resize(1400, 850); w.show(); pump(1.0)
w.settings_nav_btn.click(); pump(0.5)
sp = w.settings_page
sp.show_tab("Filters"); pump(0.3)
page = sp.filters_settings_page
answers = iter([str(ACE), str(FUNNY)])
fsp.get_existing_directory = lambda *a, **k: next(answers)
add_btn = next(b for b in page.findChildren(fsp.CustomButton) if b.text() == "+ Add Rule"
               and b.parent() is page.storage_rows_layout.parentWidget().parentWidget().parentWidget().parentWidget())
for tag in ("Ace", "Hilarious"):
    add_btn.click(); pump(0.2)
    row = page._storage_rows[-1]
    row.filter_combo.setCurrentIndex(row.filter_combo.findData(tag))
    row.browse_btn.click(); pump(0.2)
page._storage_rows[1].up_btn.click(); pump(0.2)
sp.flush_autosave(); pump(0.2)
saved = [(r.tag_name, r.folder) for r in config.load().storage_rules]
check("rules made on the page are saved, in the order shown", saved == [("Hilarious", str(FUNNY)), ("Ace", str(ACE))],
      str(saved))
check("the folder field can't be typed into (only Browse...)", page._storage_rows[0].folder_edit.isReadOnly())
fsp.ask_confirm = lambda *a, **k: True
page.move_existing_btn.click()
e = time.perf_counter() + 10
while time.perf_counter() < e and not page.move_existing_btn.isEnabled():
    app.processEvents(); time.sleep(0.01)
pump(0.2)
# held has Hilarious + Ace, and Hilarious is now first
check("Move Existing Clips Now moves clips to their (re-ordered) rule folders", path_of(held.id) == FUNNY / "held.mp4",
      str(path_of(held.id)))
check("...and says so", page.storage_status.text() == "Moved 3 clips.", page.storage_status.text())

# 12. the previewer holds its clip: a filter ticked there moves it on close
w.library_nav_btn.click(); pump(0.8)
w._show_preview_overlay(library.get_video(held.id), lambda vid: (None, None))
pump(0.8)
library.remove_tag_from_video(held.id, "Hilarious")
storage.wait_idle(); pump(0.3)
check("a clip open in the previewer isn't moved", path_of(held.id) == FUNNY / "held.mp4")
w._preview_overlay.close_overlay(immediate=True)
pump(0.3); storage.wait_idle(); pump(0.2)
check("...it moves when the previewer closes", path_of(held.id) == ACE / "held.mp4", str(path_of(held.id)))

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
