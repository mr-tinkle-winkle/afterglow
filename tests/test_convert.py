"""Convert a clip to MKV / MP4 (afterglow/convert.py): remux (streams copied),
Replace the Clip (same Library entry, filters, overlay; old file gone) or
Make a Copy (a new clip with the same filters); the card's Convert… dialog
and Quick Convert (Settings > General, MKV + replace by default)."""
import os, sys, tempfile, time, subprocess, json
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="convert_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library, convert, overlay_support

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def streams(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json", str(p)],
                       capture_output=True, text=True)
    return sorted((s["codec_type"], s["codec_name"]) for s in json.loads(r.stdout)["streams"])


db.init_db()
s = config.load()
check(s.quick_convert_format == "mkv" and s.quick_convert_mode == "replace", "Quick Convert defaults: MKV, replace")
CLIPS = s.clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
src = CLIPS / "boss fight.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
                "-f", "lavfi", "-i", "sine=f=440:d=2", "-c:v", "libx264", "-preset", "ultrafast",
                "-c:a", "aac", "-shortest", str(src)], check=True)
library.scan_and_ingest_new_videos()
v = next(x for x in library.list_videos() if x.title == "boss fight")
library.add_tag_to_video(v.id, "Clutch")
library.set_favorite(v.id, True)
side = overlay_support.sidecar_dir(src); side.mkdir(parents=True)
(side / "manifest.json").write_text(json.dumps({"clip": src.name}))
before = streams(src)

# ---- Replace the Clip -> MKV
t = time.perf_counter()
r = convert.convert_clip(v.id, "mkv", "replace")
dt = time.perf_counter() - t
check(r.id == v.id and r.path.endswith("boss fight.mkv") and Path(r.path).is_file() and not src.exists(),
      "replace: same clip, now .mkv, the .mp4 is gone")
check(streams(r.path) == before, f"...the streams copied as they were, not re-encoded ({streams(r.path)})")
check("Clutch" in r.tags and r.favorite, "...filters and favourite kept")
check(overlay_support.sidecar_dir(r.path).is_dir() and not side.exists(), "...its input overlay moved with it")
check(dt < 5, f"...fast ({dt:.2f}s)")
check([x.id for x in library.list_videos()] == [v.id], "...still one clip in the Library")
library.scan_and_ingest_new_videos(); library.prune_missing_videos()
check([x.id for x in library.list_videos()] == [v.id], "...and a Library scan agrees (no duplicate, not pruned)")
check(convert.convert_clip(v.id, "mkv", "replace").path == r.path, "replacing with the format it already is: nothing")

# ---- Make a Copy -> MP4
c = convert.convert_clip(v.id, "mp4", "duplicate")
check(c.id != v.id and c.path.endswith(".mp4") and Path(c.path).is_file() and Path(r.path).is_file(),
      "copy: a new .mp4 clip, the .mkv stays")
check(c.title == "boss fight" and "Clutch" in c.tags and c.favorite, "...same title, filters, favourite")
check(len(library.list_videos()) == 2, "...two clips now")
c2 = convert.convert_clip(v.id, "mkv", "duplicate")
check(c2.path != r.path and Path(c2.path).suffix == ".mkv", f"a copy in the same format gets its own name ({Path(c2.path).name})")
check(not [p for p in CLIPS.iterdir() if "render_tmp" in p.name or p.name.endswith(".converting")], "no temp files left")
# a scan while a converted file is being handed over leaves it alone
held = CLIPS / "held.mkv"
subprocess.run(["cp", r.path, str(held)], check=True)
(CLIPS / "held.mkv.converting").touch()
library.scan_and_ingest_new_videos()
check(not any(x.path == str(held) for x in library.list_videos()), "the Library scan skips a file being converted")
(CLIPS / "held.mkv.converting").unlink(); held.unlink()

# ---- an MKV with a stream MP4 can't hold (subtitles): dropped, the rest copied
sub = Path(HOME) / "subs.srt"
sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
mk = Path(HOME) / "subs.mkv"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=1",
                "-i", str(sub), "-map", "0", "-map", "1", "-c:v", "libx264", "-preset", "ultrafast", "-c:s", "srt",
                str(mk)], check=True)
how = convert.convert_file(mk, Path(HOME) / "subs_out.mp4", "mp4")
check(how == "remux" and streams(Path(HOME) / "subs_out.mp4") == [("video", "h264")],
      f"MKV -> MP4 with subtitles: they're left out, the video copied ({how})")
how = convert.convert_file(mk, Path(HOME) / "subs_out.mkv", "mkv")
check(("subtitle", "subrip") in streams(Path(HOME) / "subs_out.mkv"), "...MKV keeps every stream")

# ---- Smaller File: re-encoded in place, only kept when smaller
big = CLIPS / "huge old.mkv"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3",
                "-f", "lavfi", "-i", "sine=d=3", "-c:v", "mpeg4", "-q:v", "1", "-c:a", "libmp3lame", "-shortest", str(big)],
               check=True)
library.scan_and_ingest_new_videos()
hv = next(x for x in library.list_videos() if x.title == "huge old")
before_size = big.stat().st_size
r = convert.convert_clip(hv.id, "mkv", "replace", smaller=True)
check(r.id == hv.id and r.path == str(big) and big.stat().st_size < before_size * 0.7,
      f"Smaller File: same clip, same name, much smaller ({before_size} -> {big.stat().st_size})")
check(streams(big)[1][1] != "mpeg4" and ("audio", "mp3") in streams(big), f"...video re-encoded, audio copied ({streams(big)})")
small_size = big.stat().st_size
try:
    convert.convert_clip(hv.id, "mkv", "replace", smaller=True)
    shrank_again = True
except convert.ConvertError as e:
    shrank_again = "smaller" in str(e)
check(big.stat().st_size <= small_size and shrank_again, "a clip that won't get smaller is left as it is (or shrinks a bit more)")

# ---- the dialog + Quick Convert (background)
from afterglow.gui.convert_dialog import ConvertDialog, quick_convert, run
d = ConvertDialog(2)
check(d.choice() == ("mkv", "replace"), "Convert… opens on the Quick Convert defaults")
d.format_combo.setCurrentIndex(d.format_combo.findData("mp4")); d.mode_combo.setCurrentIndex(d.mode_combo.findData("duplicate"))
check(d.choice() == ("mp4", "duplicate"), "...and both can be changed")
check(not d.smaller(), "Smaller File is off by default")
flag = []
quick_convert(None, [c.id], lambda: flag.append(1))
end = time.time() + 20
while not flag and time.time() < end:
    app.processEvents(); time.sleep(0.02)
c_after = library.get_video(c.id)
check(flag and c_after.path.endswith(".mkv") and not Path(c.path).exists(), "Quick Convert: MKV, replaced (in the background)")

# ---- the clip card's right-click menu: Quick Convert to MKV
from PySide6.QtCore import QTimer, QPoint, Qt
from PySide6.QtWidgets import QMenu
from PySide6.QtTest import QTest
from afterglow.gui.main_window import MainWindow
mp4 = CLIPS / "menu clip.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(mp4)], check=True)
library.scan_and_ingest_new_videos()
mv = next(x for x in library.list_videos() if x.title == "menu clip")
w = MainWindow(); w.resize(1400, 850); w.show()


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


pump(1.5)
w.library_page.local_tab.refresh(); pump(1.0)
card = next(c for c in w.library_page.local_tab._cards if c.video_id == mv.id)
seen = {}


def pick():
    m = next(x for x in app.topLevelWidgets() if isinstance(x, QMenu) and x.isVisible())
    seen["order"] = [x.text() for x in m.actions() if x.text()]
    a = next(a for a in m.actions() if a.text().startswith("Quick Convert"))
    m.setActiveAction(a)
    QTest.keyClick(m, Qt.Key_Return)


QTimer.singleShot(300, pick)
card._show_context_menu(QPoint(20, 20))
end = time.time() + 15
while time.time() < end and not library.get_video(mv.id).path.endswith(".mkv"):
    pump(0.1)
order = seen.get("order", [])
check("Convert…" in order and "Quick Convert to MKV" in order and order.index("Delete") == order.index("Quick Convert to MKV") + 1,
      f"the card menu has Convert… and Quick Convert to MKV, above Delete ({order})")
check(library.get_video(mv.id).path.endswith("menu clip.mkv") and not mp4.exists(), "choosing Quick Convert converts the clip")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
