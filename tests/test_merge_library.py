"""
Settings > Appearance "Merge Local and Uploaded": one Library grid with every
clip, Local / Uploaded page buttons hidden; an uploaded clip whose file was
deleted shows there acting on its YouTube copy. Turning it off brings the pages back.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_merge_library.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="merge_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path()
CLIPS.mkdir(parents=True, exist_ok=True)
for i in range(3):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30",
                    "-t", "1", "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / f"clip{i}.mp4")], check=True)
library.scan_and_ingest_new_videos()
vids = {v.filename: v for v in library.list_videos()}
with db.get_conn() as conn:
    # clip1: uploaded, file kept.  clip2: uploaded, local file deleted.
    conn.execute("UPDATE videos SET youtube_video_id='yt1', upload_state='done' WHERE filename='clip1.mp4'")
    conn.execute("UPDATE videos SET youtube_video_id='yt2', upload_state='done', local_deleted=1 WHERE filename='clip2.mp4'")
    conn.commit()
(CLIPS / "clip2.mp4").unlink()

from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow.gui.library_page import LibraryPage

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def settle(page, s=8):
    end = time.time() + s
    idle = 0.0
    while time.time() < end and idle < 0.3:
        app.processEvents(); time.sleep(0.02)
        busy = any(t._refresh_in_progress or t._refresh_pending for t in (page.local_tab, page.uploaded_tab))
        idle = 0.0 if busy else idle + 0.02


def names(tab):
    return sorted(c._video.filename for c in tab._cards)


page = LibraryPage(); page.resize(1200, 800); page.show(); settle(page)
check(names(page.local_tab) == ["clip0.mp4", "clip1.mp4"] and page.local_btn.isVisible(),
      "off (default): Local shows the clips with files, page buttons visible")

s = config.load(); s.appearance.merge_library_tabs = True; config.save(s)
page.hide(); page.show(); settle(page)
check(names(page.local_tab) == ["clip0.mp4", "clip1.mp4", "clip2.mp4"], "on: one grid with every clip")
check(not page.local_btn.isVisible() and not page.uploaded_btn.isVisible(), "on: Local / Uploaded buttons hidden")
cards = {c._video.filename: c for c in page.local_tab._cards}
check(cards["clip2.mp4"].uploaded_view and not cards["clip0.mp4"].uploaded_view and not cards["clip1.mp4"].uploaded_view,
      "a clip whose file is gone acts on its YouTube copy; the rest are local cards")
page.close()

page2 = LibraryPage(); page2.resize(1200, 800); page2.show(); settle(page2)
check(names(page2.local_tab) == ["clip0.mp4", "clip1.mp4", "clip2.mp4"] and not page2.local_btn.isVisible(),
      "a fresh window starts merged (no double build)")
s = config.load(); s.appearance.merge_library_tabs = False; config.save(s)
page2.hide(); page2.show(); settle(page2)
check(names(page2.local_tab) == ["clip0.mp4", "clip1.mp4"] and page2.local_btn.isVisible(), "off again: pages back")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
