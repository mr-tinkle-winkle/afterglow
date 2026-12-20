"""
Ctrl+scroll changes the card size in the Library and in a friend's library
(one shared zoom, saved); plain scrolling still scrolls; Ctrl+0 resets.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_card_zoom.py
"""
import os, sys, tempfile, subprocess, time, json, shutil
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="zoom_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtCore import Qt, QPoint, QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library, friends

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents(); time.sleep(0.005)


def wheel(widget, dy, ctrl=True):
    pos = QPointF(widget.width() / 2, widget.height() / 2)
    ev = QWheelEvent(pos, widget.mapToGlobal(pos), QPoint(0, 0), QPoint(0, dy), Qt.NoButton,
                     Qt.ControlModifier if ctrl else Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, ev)


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
for i in range(12):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                    "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / f"c{i:02d}.mp4")], check=True)
library.scan_and_ingest_new_videos()
for v in library.list_videos():
    library.mark_as_edited(v.id)

from afterglow.gui.main_window import MainWindow
from afterglow.gui import card_zoom, video_card
w = MainWindow(); w.resize(1600, 900); w.show(); pump(3)
tab = w.library_page.local_tab
w0 = tab._cards[0].width(); cols0 = tab._current_columns
check(config.load().appearance.card_zoom == 1.0 and video_card.THUMB_SIZE.width() == 400, "normal size by default")
sb = tab.scroll.verticalScrollBar()
wheel(tab.scroll.viewport(), -120); pump(2)
check(card_zoom.zoom().value == 0.9 and video_card.THUMB_SIZE.width() == 360, "Ctrl+scroll down: 10% smaller")
check(tab._cards[0].width() < w0 and tab._current_columns >= cols0, "...the Library's cards rebuild smaller (more per row)")
check(abs(config.load().appearance.card_zoom - 0.9) < 1e-6, "...and it's saved")
for _ in range(3):
    wheel(tab.scroll.viewport(), 120)
pump(2)
check(abs(card_zoom.zoom().value - 1.2) < 1e-6 and tab._cards[0].width() > w0, "Ctrl+scroll up: bigger")
v_before = sb.value()
check(sb.maximum() > 0, "(the grid scrolls)")
wheel(tab.scroll.viewport(), -360, ctrl=False); pump(0.8)
check(abs(card_zoom.zoom().value - 1.2) < 1e-6, "plain scrolling doesn't zoom")
for _ in range(30):
    wheel(tab.scroll.viewport(), -120)
pump(2)
check(card_zoom.zoom().value == card_zoom.MIN_ZOOM, "it stops at the smallest size")
QTest.keyClick(tab.scroll, Qt.Key_0, Qt.ControlModifier); pump(2)
check(card_zoom.zoom().value == 1.0 and tab._cards[0].width() == w0, "Ctrl+0: normal size again")

# a friend's library: the same zoom
s = config.load()
SH = Path(tempfile.mkdtemp(prefix="sh_")); s.friends.folder, s.friends.name = str(SH), "Me"
friends.ensure_identity(s); config.save(s); friends.publish(s)
d = SH / "sam-zzzzz"; shutil.copytree(SH / s.friends.my_id, d)
p = json.loads((d / "profile.json").read_text()); p["name"] = "Sam"; (d / "profile.json").write_text(json.dumps(p))
w._check_friends(); w.friends_nav_btn.click(); pump(1.5)
page = w.friends_page; page.refresh(); page.rows[0].click(); pump(1)
lv = page.library_view
fw0 = lv._cards[0].width()
wheel(lv.scroll.viewport(), 240); pump(1.5)
check(abs(card_zoom.zoom().value - 1.2) < 1e-6 and lv._cards[0].width() > fw0, "a friend's library zooms with Ctrl+scroll too")
w.library_nav_btn.click(); pump(2)
check(tab._cards[0].width() > w0, "...and it's the same zoom as your Library")
w.close()

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
