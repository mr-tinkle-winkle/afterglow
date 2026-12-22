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

# ---------------------------------------------------------------- Same Layout as Friends
check(config.load().appearance.simple_cards_friend_layout is False, "Same Layout as Friends: off by default")
check(not sp.simple_friend_layout_check.isEnabled(), "...greyed out without Simple Cards")
sp.simple_cards_check.setChecked(True)
check(sp.simple_friend_layout_check.isEnabled(), "...enabled with it")
sp.simple_friend_layout_check.setChecked(True); sp._save()
check(config.load().appearance.simple_cards_friend_layout is True, "...saves")
from afterglow.gui import video_card as vc_mod
fc = VideoCard(v)
check(fc._friend_layout and not action_tips(fc), "the friend layout: no action buttons")
check(fc.width() == vc_mod.THUMB_SIZE.width() + 16 or fc.sizeHint().width() == vc_mod.THUMB_SIZE.width() + 16,
      f"...a friend card's width: thumbnail + 16 ({fc.sizeHint().width()})")
tx = texts(fc)
check(any("0:12" in t and "·" in t for t in tx), f"...length · size · date line ({tx})")
check(any(t == "Clutch" for t in tx), "...then the filters")
fc.set_selected(True)
img = fc.grab()
check(not img.isNull(), "...paints (selected)")
from afterglow.gui.friends_settings import FriendsSettingsPage
fsp = FriendsSettingsPage(config.load())
check(not fsp.simple_friend_cards_check.isChecked(), "Settings > Friends > Simple Friend Cards: off by default")
s2 = config.load(); fsp.simple_friend_cards_check.setChecked(True); fsp.save_into(s2); config.save(s2)
check(config.load().appearance.simple_friend_cards is True, "...saves")
fc2 = VideoCard(v)
tx2 = texts(fc2)
check(any("0:12" in t and "Clutch" in t for t in tx2) and not any("·" in t for t in tx2),
      f"...on: one 'length   filters' line ({tx2})")
fc.sizeHint(); fc2.sizeHint()

# a friend's card: the details too
from afterglow.friends import FriendClip, Friend
from afterglow.gui.friends_page import FriendClipCard
from afterglow.gui import friends_page as fpmod
s3 = config.load(); s3.appearance.simple_friend_cards = False; config.save(s3)
clip = FriendClip(id=1, title="Nice", description="", path=Path(v.path), overlay_dir=None, project=None,
                  thumb=None, duration=12.0, created_at="2026-12-20T10:00:00", tags=["Clutch"],
                  favorite=True, size=3_000_000)
friend = Friend(id="x", dir=Path(HOME), name="Sam", description="", avatar=None, updated="")
card = FriendClipCard(friend, clip, None)
lines = [l.text() for l in card.meta_lines]
check(len(lines) == 2 and "0:12" in lines[0] and "3.0 MB" in lines[0] and "Dec 20, 2026" in lines[0],
      f"friend card: length · size · date ({lines})")
check(lines[1] == "Clutch" and card.title.text().startswith("★"), "...filters line, favourite star")
s3.appearance.simple_friend_cards = True; config.save(s3)
card2 = FriendClipCard(friend, clip, None)
check([l.text() for l in card2.meta_lines] == ["0:12   Clutch"], "Simple Friend Cards: the one short line")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
