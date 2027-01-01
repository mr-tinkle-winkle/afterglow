"""The Library's columns fill the window's width on opening, not maximized
too (they used to stay at one squeezed column until the window was resized:
the first cards were laid out before the window had its size)."""
import os, sys, tempfile, subprocess, time, shutil
HOME = tempfile.mkdtemp(prefix="tiling_home_")
os.environ["HOME"] = HOME
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / "c0.mp4")], check=True)
for i in range(1, 24):
    shutil.copy(CLIPS / "c0.mp4", CLIPS / f"c{i}.mp4")
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import library
library.scan_and_ingest_new_videos()
from afterglow.gui.main_window import MainWindow

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s):
    e = time.perf_counter() + s
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


for width in (1000, 1250, 1500, 1750):
    w = MainWindow(); w.resize(width, 800); w.show(); pump(2.5)
    tab = w.library_page.local_tab
    vp = tab.scroll.viewport().width()
    cell = tab._cards[0].sizeHint().width()
    hs = max(0, tab.grid_layout._hs)
    m = tab.grid_layout.contentsMargins()
    fit = max(1, (vp - m.left() - m.right() + hs) // (cell + hs))
    check(tab._current_columns == fit and not tab.scroll.horizontalScrollBar().isVisible(),
          f"{width} px window: {tab._current_columns} columns, {fit} fit")
    w.close(); w.deleteLater(); pump(0.3)

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
