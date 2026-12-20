"""
Settings > Appearance "Simple Cards": Library cards like a friend's library --
thumbnail, title, one "length   filters" line; no action buttons or filter icons.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_simple_cards.py
"""
import os, sys, tempfile, subprocess
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="simple_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication, QToolButton, QAbstractButton
from PySide6.QtGui import QImage
app = QApplication([])
from afterglow import db, config, library

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=12",
                "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / "a.mp4")], check=True)
library.scan_and_ingest_new_videos()
v = library.list_videos()[0]
library.add_tag_to_video(v.id, "Clutch")
icon = Path(HOME) / "i.png"; img = QImage(16, 16, QImage.Format_ARGB32); img.fill(0xff00ff00); img.save(str(icon))
tid = next(i for i, n in library.all_tags_with_ids() if n == "Clutch"); library.set_tag_icon(tid, str(icon))
v = library.get_video(v.id)
from afterglow.gui.video_card import VideoCard
from afterglow.gui.outlined_label import OutlinedLabel


def texts(card):
    return [l.text() for l in card.findChildren(OutlinedLabel)]


def action_tips(card):
    return [b.toolTip() for b in card.findChildren(QAbstractButton) if b.toolTip().startswith(("Edit", "Copy", "Delete"))]


normal = VideoCard(v)
check(action_tips(normal), "normal cards: action buttons")
check(config.load().appearance.simple_cards is False, "Simple Cards is off by default")
s = config.load(); s.appearance.simple_cards = True; config.save(s)
simple = VideoCard(v)
check(not action_tips(simple), "Simple Cards: no action buttons")
check(any("0:12" in t and "Clutch" in t for t in texts(simple)), "...one line with the length and filters")
check(len(simple.findChildren(QAbstractButton)) < len(normal.findChildren(QAbstractButton)), "...fewer controls")
from afterglow.gui.settings_page import SettingsPage
sp = SettingsPage()
check(sp.simple_cards_check.isChecked(), "Settings > Appearance > Simple Cards")
sp.simple_cards_check.setChecked(False); sp._save()
check(config.load().appearance.simple_cards is False, "...saves")
check(sp.binary_units_check.isChecked() and config.load().appearance.binary_units is True,
      "Settings > Appearance > Ibibytes, on by default")
sp.binary_units_check.setChecked(False); sp._save()
from afterglow import units
check(config.load().appearance.binary_units is False and units.format_size(2_500_000) == "2.5 MB",
      "...off: MB (1000s)")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
