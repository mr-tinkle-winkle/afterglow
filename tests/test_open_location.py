"""
"Open Location" in a clip's right-click menu: asks the desktop's file manager
(org.freedesktop.FileManager1.ShowItems over the session bus) to show the file
selected; with no file manager on the bus it opens the folder instead.

Runs its own private D-Bus session bus and watches it with dbus-monitor.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_open_location.py
"""
import os, sys, tempfile, subprocess, shutil, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="openloc_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

bus = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"],
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True)
address = bus.stdout.readline().strip()
os.environ["DBUS_SESSION_BUS_ADDRESS"] = address
monitor_log = Path(HOME) / "monitor.txt"
monitor = subprocess.Popen(["dbus-monitor", "--address", address, "interface='org.freedesktop.FileManager1'"],
                           stdout=open(monitor_log, "w"), stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
import atexit
atexit.register(lambda: (monitor.kill(), bus.kill()))
time.sleep(0.5)

from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "_s.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", "1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
for name in ("first clip", "second"):
    shutil.copy(src, CLIPS / f"{name}.mp4")
library.scan_and_ingest_new_videos()

from PySide6.QtWidgets import QApplication, QMenu
from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtTest import QTest
app = QApplication([])
from PySide6.QtGui import QDesktopServices
opened = []
QDesktopServices.openUrl = lambda url: opened.append(url.toLocalFile()) or True
from afterglow.gui.main_window import MainWindow
from afterglow.gui.library_page import _VideoGridTab
from afterglow.gui import open_location

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(t=0.2):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


w = MainWindow(); w.resize(1400, 850); w.show(); pump(1.2)
tab = w.library_page.local_tab
pump(1.0)
card = tab._cards[0]
video = library.get_video(card.video_id)

seen = {}


def pick(label_start):
    def go():
        m = next(x for x in app.topLevelWidgets() if isinstance(x, QMenu) and x.isVisible())
        a = next(a for a in m.actions() if a.text().startswith(label_start))
        seen["text"] = a.text(); seen["enabled"] = a.isEnabled()
        seen["order"] = [x.text() for x in m.actions() if x.text()]
        m.setActiveAction(a)
        QTest.keyClick(m, Qt.Key_Return)
    return go


QTimer.singleShot(300, pick("Open Location"))
card._show_context_menu(QPoint(20, 20))
pump(1.5)
log = monitor_log.read_text()
uri = Path(video.path).as_uri()
check("the menu has Open Location (next to Copy)", seen.get("text") == "Open Location" and seen.get("enabled")
      and seen["order"].index("Open Location") == seen["order"].index("Copy") + 1, str(seen.get("order")))
check("it asks the file manager to show the file selected (FileManager1.ShowItems)",
      "member=ShowItems" in log and uri.replace(" ", "%20") in log, log[-600:])
check("with no file manager on the bus, the folder opens instead", opened == [str(Path(video.path).parent)], str(opened))

# a selection: one entry, every file
ids = [c.video_id for c in tab._cards[:2]]
tab._on_card_clicked(ids[0], Qt.NoModifier)
tab._on_card_clicked(ids[1], Qt.ControlModifier)
opened.clear()
QTimer.singleShot(300, pick("Open Location"))
next(c for c in tab._cards if c.video_id == ids[0])._show_context_menu(QPoint(20, 20))
pump(1.5)
log = monitor_log.read_text()
check("on a selection: 'Open Location (2)', both files in one request",
      seen.get("text") == "Open Location (2)" and all(Path(library.get_video(i).path).as_uri().replace(" ", "%20") in log
                                                        for i in ids))
check("...and the shared folder opens once", opened == [str(CLIPS)], str(opened))

# missing file: greyed out
Path(library.get_video(ids[1]).path).rename(Path(HOME) / "away.mp4")
tab._on_card_clicked(ids[1], Qt.NoModifier)
QTimer.singleShot(300, lambda: (pick("Open Location")(), None))
seen.clear()
def look():
    m = next(x for x in app.topLevelWidgets() if isinstance(x, QMenu) and x.isVisible())
    a = next(a for a in m.actions() if a.text().startswith("Open Location"))
    seen["enabled"] = a.isEnabled()
    m.close()
QTimer.singleShot(300, look)
next(c for c in tab._cards if c.video_id == ids[1])._show_context_menu(QPoint(20, 20))
pump(0.5)
check("a clip whose file is missing has it greyed out", seen.get("enabled") is False)
check("show_in_file_manager with no existing file does nothing", open_location.show_in_file_manager([Path(HOME) / "nope.mp4"]) is False)

monitor.kill(); bus.kill()
print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
