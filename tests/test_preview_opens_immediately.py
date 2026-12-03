"""
The previewer opens at once: the overlay (scrim, title, transport, a
loading indicator where the video goes) is painted BEFORE the clip is
probed or handed to mpv; the clip then loads once, plays, and the
indicator goes away with the first frame. Prev/Next load the same way.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_preview_opens_immediately.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="popen_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path()
CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30",
                "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264", "-preset", "ultrafast",
                "-c:a", "aac", "-shortest", str(src)], check=True)
for i in range(3):
    shutil.copy(src, CLIPS / f"clip{i}.mp4")
library.scan_and_ingest_new_videos()

from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow.gui.main_window import MainWindow
from afterglow.gui import video_preview_dialog as vpd
from afterglow.gui import mpv_widget

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(t):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.002)


loads = []
orig_load = mpv_widget.MpvVideoWidget.load
mpv_widget.MpvVideoWidget.load = lambda self, path, *a, **k: (loads.append((time.perf_counter(), path)),
                                                              orig_load(self, path, *a, **k))[1]
plays = []
orig_play = mpv_widget.MpvVideoWidget.play
mpv_widget.MpvVideoWidget.play = lambda self: (plays.append(time.perf_counter()), orig_play(self))[1]
paints = []
orig_paint = vpd.VideoPreviewOverlay.paintEvent
def _paint(self, ev):
    paints.append((time.perf_counter(), bool(self.content.video_widget.is_loading), len(loads)))
    orig_paint(self, ev)
vpd.VideoPreviewOverlay.paintEvent = _paint

w = MainWindow(); w.resize(1400, 850); w.show(); pump(1.5)
vids = library.list_videos()
t0 = time.perf_counter()
w._show_preview_overlay(vids[0], lambda vid: (None, next(v for v in vids if v.id != vid)))
ov = w._preview_overlay
vw = ov.content.video_widget
check("nothing loaded during the open call itself", not loads)
check("loading indicator on right away", vw.is_loading)
e = time.perf_counter() + 5
while time.perf_counter() < e and (vw._frame is None or vw.is_loading):
    app.processEvents(); time.sleep(0.002)
check("overlay painted before the clip was loaded", bool(paints) and paints[0][2] == 0, str(paints[:2]))
check("first paint shows the loading indicator", bool(paints) and paints[0][1])
check("first paint within 150 ms", bool(paints) and paints[0][0] - t0 < 0.15, f"{(paints[0][0]-t0)*1000:.0f} ms" if paints else "")
check("clip loaded exactly once", len(loads) == 1, str(len(loads)))
check("a frame arrived and the indicator went away", vw._frame is not None and not vw.is_loading)
pump(0.6)
check("playing (play called once, not paused)", len(plays) == 1 and not vw.is_paused, f"plays={len(plays)}")
check("still one load after the old 150 ms reload window", len(loads) == 1, str(len(loads)))

# Prev / Next
n_before = len(loads)
ov.content._go_to_next()
check("next clip: indicator on until its frame", vw.is_loading)
e = time.perf_counter() + 5
while time.perf_counter() < e and (vw.is_loading or len(loads) == n_before):
    app.processEvents(); time.sleep(0.002)
check("next clip loaded once and shown", len(loads) == n_before + 1 and not vw.is_loading)

# close with the fade-out, then reopen
ov.close_overlay()
pump(0.5)
check("overlay closed after fade-out", w._preview_overlay is None or not ov.isVisible())
w._show_preview_overlay(vids[1], w.library_page.neighbors_for)
pump(1.0)
check("reopened and playing", w._preview_overlay is not None and not w._preview_overlay.content.video_widget.is_loading)
w._preview_overlay.close_overlay(immediate=True)
pump(0.3)

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
