"""Combine Videos: clips joined in the order they were selected, into the
first (same Library entry, its original in Edit Backups, the others' filters);
stream copy when the formats match, re-encode otherwise; the card menu entry."""
import os, sys, tempfile, time, subprocess, json
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="combine_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library, combine, overlay_support

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def dur(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def frame_color(p, t):
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(p), "-frames:v", "1", "-vf", "scale=1:1",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
    return tuple(r.stdout[:3])


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)


def make(name, color, d, size="320x180", audio=True):
    p = CLIPS / f"{name}.mp4"
    args = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s={size}:r=30:d={d}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=d={d}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "15"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    subprocess.run(args + [str(p)], check=True)
    return p


make("red", "red", 1); make("green", "green", 1); make("blue", "blue", 1)
library.scan_and_ingest_new_videos()
v = {x.title: x for x in library.list_videos()}
library.add_tag_to_video(v["green"].id, "Funny")
library.add_tag_to_video(v["red"].id, "Clutch")

t = time.perf_counter()
r = combine.combine_into_first([v["blue"].id, v["red"].id, v["green"].id])
dt = time.perf_counter() - t
check(r.id == v["blue"].id and r.title == "blue", "the combined clip is the first one selected")
check(abs(dur(r.path) - 3.0) < 0.15, f"all three joined ({dur(r.path):.2f}s)")
cols = [frame_color(r.path, s) for s in (0.5, 1.5, 2.5)]
check(cols[0][2] > 150 and cols[1][0] > 150 and cols[2][1] > 100, f"in the selection order: blue, red, green ({cols})")
check(r.has_edit and r.backup_path and abs(dur(r.backup_path) - 1.0) < 0.15, "the original first clip is in Edit Backups")
check({"Clutch", "Funny"} <= set(r.tags), "...and it gets the others' filters")
check(Path(v["red"].path).is_file() and len(library.list_videos()) == 3, "the others stay")
check(combine.can_copy([combine._probe(p) for p in (v["red"].path, v["green"].path)]) and dt < 6,
      f"same formats: joined without re-encoding ({dt:.2f}s)")
library.undo_edit(r.id)
check(abs(dur(library.get_video(r.id).path) - 1.0) < 0.15, "Undo Edits brings the first clip back")

# different sizes, one without sound: re-encoded to the first's size
make("big", "white", 1, "640x360"); make("quiet", "yellow", 1, audio=False)
library.scan_and_ingest_new_videos()
v = {x.title: x for x in library.list_videos()}
side = overlay_support.sidecar_dir(v["red"].path); side.mkdir(parents=True); (side / "manifest.json").write_text("{}")
r = combine.combine_into_first([v["red"].id, v["big"].id, v["quiet"].id], delete_others=True)
info = combine._probe(r.path)
check((info["w"], info["h"]) == (320, 180) and info["a"] is not None and abs(dur(r.path) - 3.0) < 0.2,
      f"mixed clips: re-encoded to the first's size, silence for the quiet one ({info['w']}x{info['h']}, {dur(r.path):.2f}s)")
check(not Path(v["big"].path).exists() and not any(x.id in (v["big"].id, v["quiet"].id) for x in library.list_videos()),
      "Delete the other clips afterwards: they're gone")
check(not overlay_support.has_sidecar(r.path), "the first clip's overlay (its part only) is taken off the combined clip")
check(not [p for p in CLIPS.iterdir() if "trim_tmp" in p.name], "no temp files left")

# ---- the card menu: selection order
from PySide6.QtCore import QTimer, QPoint, Qt
from PySide6.QtWidgets import QMenu
from PySide6.QtTest import QTest
from afterglow.gui.main_window import MainWindow
import afterglow.gui.combine_dialog as cd
make("a", "red", 1); make("b", "blue", 1)
library.scan_and_ingest_new_videos()
v = {x.title: x for x in library.list_videos()}
w = MainWindow(); w.resize(1400, 850); w.show()


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


pump(1.5)
tab = w.library_page.local_tab
tab.refresh(); pump(1.0)
tab._on_card_clicked(v["b"].id, Qt.NoModifier)
tab._on_card_clicked(v["a"].id, Qt.ControlModifier)
check(tab.selection_order() == [v["b"].id, v["a"].id], "the Library remembers the order clips were selected in")
got = {}
cd.combine_with_dialog = lambda widget, ids, on_done=None: got.setdefault("ids", ids)


def pick():
    m = next(x for x in app.topLevelWidgets() if isinstance(x, QMenu) and x.isVisible())
    got["menu"] = [a.text() for a in m.actions() if a.text()]
    a = next(a for a in m.actions() if a.text().startswith("Combine Videos"))
    m.setActiveAction(a); QTest.keyClick(m, Qt.Key_Return)


QTimer.singleShot(300, pick)
next(c for c in tab._cards if c.video_id == v["a"].id)._show_context_menu(QPoint(20, 20))
pump(0.8)
check("Combine Videos (2)" in got.get("menu", []), f"a multi-selection's menu has Combine Videos ({got.get('menu')})")
check(got.get("ids") == [v["b"].id, v["a"].id], "...and it combines in the selection order")
dlg = cd.CombineDialog([v["b"], v["a"]])
check(not dlg.delete_check.isChecked(), "the dialog keeps the others by default")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
