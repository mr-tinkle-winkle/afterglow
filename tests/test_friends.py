"""
Friends: publishing your folder into the shared folder (edited clips with their
overlay / project / thumbnail -- not the Edit Backups original -- filters,
profile, stats), reading friends, Download Filter, the Friends page / sidebar
button / Stats rows, and the backup + Restore from Friends Backup (on a fresh
"computer": a second HOME, in a subprocess).

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_friends.py
"""
import os, sys, tempfile, subprocess, time, json, shutil
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="friends_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if len(sys.argv) > 1 and sys.argv[1] == "--restore":
    # the "new computer": restore from the shared folder given
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from afterglow import db, config, friends, library
    db.init_db()
    shared = sys.argv[2]
    b = friends.list_backups(shared)
    r = friends.restore_backup(b[0], shared)
    s = config.load()
    vids = library.list_videos()
    print(json.dumps({"r": r, "my_id": s.friends.my_id, "name": s.friends.name, "folder": s.friends.folder,
                      "titles": sorted(v.title for v in vids if Path(v.path).exists()),
                      "tags": sorted(library.all_known_tags()),
                      "icons": {k: Path(v).exists() for k, v in library.tag_icons().items()},
                      "theme": s.appearance.theme}))
    sys.exit(0)

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage
app = QApplication([])
from afterglow import db, config, library, friends, overlay_support

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
for n in ("edited one", "plain two"):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
                    "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / f"{n}.mp4")], check=True)
library.scan_and_ingest_new_videos()
vids = {v.title: v for v in library.list_videos()}
ed, plain = vids["edited one"], vids["plain two"]
# an edit: a backup original + the overlay sidecar + an editor project
backup_dir = CLIPS / "Edit Backups"; backup_dir.mkdir()
shutil.copy2(ed.path, backup_dir / "edited one.orig.mp4")
with db.get_conn() as conn:
    conn.execute("UPDATE videos SET has_edit=1, backup_path=? WHERE id=?", (str(backup_dir / "edited one.orig.mp4"), ed.id))
sc = overlay_support.sidecar_dir(ed.path); sc.mkdir()
(sc / "manifest.json").write_text(json.dumps({"pieces": {}, "visible_by_default": True}))
(sc / "keys.webm").write_bytes(b"x" * 100)
from afterglow.nle import store
store.PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
store.project_path_for_video(ed.id).write_text('{"tracks": []}')
icon = Path(HOME) / "clutch.png"
img = QImage(32, 32, QImage.Format_ARGB32); img.fill(0xffff8800); img.save(str(icon))
library.add_tag_to_video(ed.id, "Clutch")
tid = next(i for i, n in library.all_tags_with_ids() if n == "Clutch")
library.set_tag_icon(tid, str(icon)); library.set_tag_outline_color(tid, "#123456")
library.set_tag_category(tid, library.create_category("Plays"))
library.create_tag("Unused")

SHARED = Path(tempfile.mkdtemp(prefix="shared_"))
avatar = Path(HOME) / "me.gif"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=5:d=1", str(avatar)], check=True)
s = config.load()
s.friends.folder, s.friends.name, s.friends.description, s.friends.avatar = str(SHARED), "Alex", "clips and stuff", str(avatar)
s.appearance.theme = "mocha"
check(friends.ensure_identity(s) and s.friends.my_id.startswith("alex-"), "an id is made once from the name")
config.save(s)

r = friends.publish(s)
me = SHARED / s.friends.my_id
lib = json.loads((me / "library.json").read_text())
check(r["clips"] == 1 and [c["title"] for c in lib["clips"]] == ["edited one"], "only EDITED clips are shared")
c = lib["clips"][0]
check((me / c["file"]).is_file() and (me / c["overlay"] / "manifest.json").is_file()
      and (me / c["project"]).is_file() and (me / c["thumb"]).is_file(),
      "...with the video, its input overlay, its Editor project and its thumbnail")
check(not any("orig" in p.name for p in me.rglob("*")), "...but never the Edit Backups original")
check(os.stat(me / c["file"]).st_ino == os.stat(ed.path).st_ino, "same drive: the clip is hard-linked (no extra space)")
check(set(lib["filters"]) == {"Clutch", "Unused"} and lib["filters"]["Clutch"]["outline_color"] == "#123456"
      and (me / lib["filters"]["Clutch"]["icon"]).is_file() and lib["filters"]["Clutch"]["category"] == "Plays",
      "filters with their icon, colour and category")
prof = json.loads((me / "profile.json").read_text())
check(prof["name"] == "Alex" and prof["avatar"] == "avatar.gif" and (me / "avatar.gif").is_file(), "profile + gif picture")
check(lib["stats"]["clips"] == 2 and lib["stats"]["edited"] == 1, "stats")
check((SHARED / "backup" / s.friends.my_id / "library.db").is_file()
      and (SHARED / "backup" / s.friends.my_id / "config.toml").is_file(), "backup: settings + library database")
t0 = (me / "library.json").stat().st_mtime_ns
mt = (me / c["file"]).stat().st_mtime_ns
bk = SHARED / "backup" / s.friends.my_id
stamps = {n: (me / n).stat().st_mtime_ns for n in ("library.json", "profile.json")}
stamps["backup.json"] = (bk / "backup.json").stat().st_mtime_ns
stamps["library.db"] = (bk / "library.db").stat().st_mtime_ns
time.sleep(0.05)
friends.publish(s)
check((me / c["file"]).stat().st_mtime_ns == mt, "publishing again leaves unchanged clips alone")
after = {n: (me / n).stat().st_mtime_ns for n in ("library.json", "profile.json")}
after["backup.json"] = (bk / "backup.json").stat().st_mtime_ns
after["library.db"] = (bk / "library.db").stat().st_mtime_ns
check(after == stamps, "...and unchanged library.json / profile.json / backup (no Syncthing re-pull loop)")
check(not [p for p in SHARED.rglob("*") if p.name.endswith(".tmp")], "no temp files left behind")
s.friends.description = "new line"; friends.publish(s)
check(json.loads((me / "profile.json").read_text())["description"] == "new line"
      and (me / "profile.json").stat().st_mtime_ns != stamps["profile.json"], "a real change is written")
s.friends.description = "clips and stuff"; friends.publish(s)
check(friends._tmp_for(me / "library.json").name.startswith(".syncthing.")
      and friends._tmp_for(me / "library.json").name.endswith(".tmp"), "temp files use the name Syncthing ignores")
library.mark_as_unedited(ed.id)
friends.publish(s)
check(json.loads((me / "library.json").read_text())["clips"] == [] and not list((me / "clips").iterdir()),
      "a clip no longer edited leaves your folder")
library.mark_as_edited(ed.id)
friends.publish(s)

# ---- "Exclude from Friends"
check(any(t == friends.EXCLUDE_TAG for t in library.all_known_tags()), "the Exclude from Friends filter exists")
was_edited = library.get_video(plain.id).has_edit
library.add_tag_to_video(ed.id, friends.EXCLUDE_TAG, user_edit=True)
friends.publish(s)
lib_x = json.loads((me / "library.json").read_text())
check(lib_x["clips"] == [] and friends.EXCLUDE_TAG not in lib_x["filters"],
      "a clip with Exclude from Friends isn't shared (and the filter itself isn't handed out)")
library.add_tag_to_video(plain.id, friends.EXCLUDE_TAG, user_edit=True)
check(library.get_video(plain.id).has_edit == was_edited, "adding it isn't an edit (Unedited stays)")
library.remove_tag_from_video(plain.id, friends.EXCLUDE_TAG, user_edit=True)
library.remove_tag_from_video(ed.id, friends.EXCLUDE_TAG, user_edit=True)
s.friends.exclude_by_default = True; config.save(s)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / "new three.mp4")], check=True)
library.scan_and_ingest_new_videos()
new3 = next(v for v in library.list_videos() if v.title == "new three")
check(friends.EXCLUDE_TAG in new3.tags and not new3.has_edit,
      "Exclude New Clips by Default: a new clip starts with the filter (and stays unedited)")
check(friends.EXCLUDE_TAG not in library.get_video(ed.id).tags, "...existing clips are untouched")
library.delete_video(new3.id) if hasattr(library, "delete_video") else None
s.friends.exclude_by_default = False; config.save(s)
friends.publish(s)

# ---- a friend: someone else's folder (a copy of Alex's, as "Sam")
check(friends.list_friends(s) == [] and not friends.has_friends(s), "you aren't your own friend")
sam = SHARED / "sam-abcde"
shutil.copytree(me, sam)
p = json.loads((sam / "profile.json").read_text()); p["name"] = "Sam"; p["id"] = "sam-abcde"
(sam / "profile.json").write_text(json.dumps(p))
(SHARED / ".stfolder").mkdir()
fl = friends.list_friends(s)
check([f.name for f in fl] == ["Sam"] and friends.has_friends(s), "a friend's folder is found (Syncthing's own folders skipped)")
fr = fl[0]
check(len(fr.clips) == 1 and fr.clips[0].path.is_file() and fr.clips[0].overlay_dir is not None
      and fr.avatar is not None and fr.filters["Clutch"]["icon_path"], "their clips, overlay, picture and filters")

# Download Filter: into a library that doesn't have it
with db.get_conn() as conn:
    conn.execute("DELETE FROM tags WHERE name='Clutch'")
friends.download_filter(fr, "Clutch")
check("Clutch" in library.all_known_tags() and Path(library.tag_icons()["Clutch"]).is_file()
      and library.tag_outline_colors()["Clutch"] == "#123456", "Download Filter: name, icon (copied), colour")
cat = dict(library.tags_grouped_by_category()[0])
check("Clutch" in cat.get("Plays", []), "...and its category")
library.add_tag_to_video(ed.id, "Clutch")

# ---- GUI: sidebar button, Friends page, Stats rows
from afterglow.gui.main_window import MainWindow, _FRIENDS_INDEX
w = MainWindow(); w.resize(1600, 900); w.show()
for _ in range(50):
    app.processEvents(); time.sleep(0.01)
check(w.friends_nav_btn.isVisible(), "the Friends button shows once there's a friend")
lay = w._sidebar_layout
order = [lay.itemAt(i).widget() for i in range(lay.count())]
check(order.index(w.friends_nav_btn) == order.index(w.library_nav_btn) + 1
      and order.index(w.editor_nav_btn) == order.index(w.friends_nav_btn) + 1,
      "...directly under Library, above Editor")
w.friends_nav_btn.click()
for _ in range(30):
    app.processEvents(); time.sleep(0.01)
page = w.friends_page
check(w.stack.currentIndex() == _FRIENDS_INDEX and [r.friend.name for r in page.rows] == ["Alex", "Sam"]
      and page.rows[0].friend.is_me and "(you)" in page.rows[0].name_label.text(),
      "Friends page lists you first (your own profile, as friends see it), then them")
page.rows[0].click(); app.processEvents()
check(page.library_view.friend.is_me and len(page.library_view._cards) == 1, "your own profile opens your shared clips")
page.library_view.back_requested.emit(); app.processEvents()
page.rows[1].click(); app.processEvents()
lv = page.library_view
check(page.stack.currentWidget() is lv and len(lv._cards) == 1, "clicking a friend opens their library")
lv._active = {"Clutch"}; lv._apply()
check(len(lv._visible_cards()) == 1, "their filters filter it")
lv._active = {"Nope"}; lv._apply()
check(len(lv._visible_cards()) == 0 and lv.empty.isVisible(), "...")
lv._active = set(); lv._apply()
# Settings > Friends > Show Filter Icons (off by default): their filters' icons on the cards
check(config.load().friends.show_filter_icons is False and not lv._cards[0].icon_labels,
      "friend cards: no filter icons by default")
_s = config.load(); _s.friends.show_filter_icons = True; config.save(_s)
lv.hide(); lv.show(); app.processEvents()
ic = lv._cards[0].icon_labels
if os.environ.get("FRIEND_SHOTS"):
    lv._cards[0].grab().save("/tmp/friend_card_icons.png")
check(len(ic) == 1 and ic[0].toolTip() == "Clutch" and not ic[0].pixmap().isNull(),
      "...on: the clip's filter icons (with their names as tooltips)")
from afterglow.gui.friends_settings import FriendsSettingsPage
_fsp = FriendsSettingsPage(config.load())
check(_fsp.friend_icons_check.isChecked(), "...shown in Settings > Friends")
_fsp.friend_icons_check.setChecked(False); _s = config.load(); _fsp.save_into(_s); config.save(_s)
lv.hide(); lv.show(); app.processEvents()
check(not lv._cards[0].icon_labels, "...off again")
# the player: a panel over the window; a click outside it (or Escape) closes it
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt as _Qt, QPoint as _QP
lv.play(lv._cards[0].clip)
for _ in range(30):
    app.processEvents(); time.sleep(0.01)
pl = lv._player
check(pl.isVisible() and pl.geometry() == w.centralWidget().rect(), "a clip plays in a panel over the window")
QTest.mouseClick(pl, _Qt.LeftButton, _Qt.NoModifier, pl.panel.geometry().center())
app.processEvents()
check(pl.isVisible(), "...a click inside the panel keeps it open")
QTest.mouseClick(pl, _Qt.LeftButton, _Qt.NoModifier, _QP(5, 5))
for _ in range(10):
    app.processEvents(); time.sleep(0.01)
check(getattr(pl, "_closing", False), "...a click outside it closes it")
lv.play(lv._cards[0].clip)
for _ in range(20):
    app.processEvents(); time.sleep(0.01)
pl2 = lv._player
QTest.keyClick(pl2, _Qt.Key_Escape)
check(getattr(pl2, "_closing", False), "...so does Escape")
from afterglow.gui.settings_page import SettingsPage
w.settings_page.stats_page.refresh_stats()
check("sam-abcde" in w.settings_page.stats_page.friend_rows, "friends show in Stats")
check(hasattr(w.settings_page, "friends_page") and w.settings_page.friends_page.name_edit.text() == "Alex",
      "Settings > Friends")
# no friends: the button hides
shutil.rmtree(sam)
w._check_friends()
check(not w.friends_nav_btn.isVisible() and w.stack.currentIndex() != _FRIENDS_INDEX, "no friends: no button")
w.close()

# ---- restore on a "new computer" (the old clips folder isn't there)
friends.publish(config.load())
CLIPS.rename(CLIPS.with_name("Clips.gone"))
out = subprocess.run([sys.executable, __file__, "--restore", str(SHARED)], capture_output=True, text=True,
                     env={**os.environ, "HOME": tempfile.mkdtemp(prefix="newpc_"), "XDG_CONFIG_HOME": "",
                          "XDG_DATA_HOME": ""})
try:
    res = json.loads(out.stdout.strip().splitlines()[-1])
except Exception:
    res = {}
    print(out.stdout[-2000:], out.stderr[-3000:])
check(res.get("my_id") == s.friends.my_id and res.get("name") == "Alex" and res.get("folder") == str(SHARED)
      and res.get("theme") == "mocha", "Restore: settings back, same identity, shared folder kept")
check("Clutch" in res.get("tags", []) and "Unused" in res.get("tags", []) and all(res.get("icons", {}).values()),
      "Restore: filters and their icons")
check(res.get("titles") == ["edited one"] and res.get("r", {}).get("clips") == 1,
      "Restore: edited clips come back from your friend folder")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
