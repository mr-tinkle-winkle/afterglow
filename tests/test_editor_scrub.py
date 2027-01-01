"""Advanced Editor scrubbing: while the playhead moves, pictures are decoded
on a small budget (the UI never stalls on a long seek); once it rests, the
exact frame is drawn."""
import os, sys, tempfile, subprocess, time
HOME = tempfile.mkdtemp(prefix="scrub_home_")
os.environ["HOME"] = HOME
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=120:d=4",
                "-c:v", "libx264", "-preset", "ultrafast", "-g", "120", str(CLIPS / "clip.mp4")], check=True)
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import library
from afterglow.gui.main_window import MainWindow

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents(); time.sleep(0.003)


library.scan_and_ingest_new_videos()
w = MainWindow(); w.resize(1600, 1000); w.show(); pump(1.5)
w._open_in_editor(library.list_videos()[0].id); pump(1.5)
ctl = w.editor_page.ctl
prev = w.editor_page.preview
seen = []
orig = prev.renderer.frame


def spy(t, ww, hh):
    seen.append((round(t, 3), prev.renderer.decode_budget))
    return orig(t, ww, hh)


prev.renderer.frame = spy
for t in (3.9, 0.5, 2.7, 1.1):
    ctl.set_playhead(t)
    pump(0.03)
moving = [b for _t, b in seen]
check(moving and all(b == prev.SCRUB_BUDGET for b in moving), f"while moving: a decode budget per picture ({moving})")
seen.clear()
pump(0.4)
check(seen and seen[-1] == (1.1, None), f"at rest: the exact frame ({seen})")
check(prev.renderer.decode_budget is None, "the budget is put back afterwards")
print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
