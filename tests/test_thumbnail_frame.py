"""
Chosen thumbnails: the previewer's "Mark as Thumbnail Frame" (the frame on
screen; right-click: any image), the Advanced Editor's "Thumbnail" (the
playhead frame -- of the EDIT, made on Export when the edit isn't in the video
yet), the card's "Reset Thumbnail", and that cards / the upload thumbnail use it.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_thumbnail_frame.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="thumbframe_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage
app = QApplication([])
from afterglow import db, config, library, thumbnails
from afterglow.nle import ops, save

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def frame(path, t, out):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                    "-q:v", "2", str(out)], check=True)
    return out


def diff(a, b):
    ia, ib = QImage(str(a)).scaled(64, 36), QImage(str(b)).scaled(64, 36)
    tot = 0
    for y in range(36):
        for x in range(64):
            ca, cb = ia.pixelColor(x, y), ib.pixelColor(x, y)
            tot += abs(ca.red() - cb.red()) + abs(ca.green() - cb.green()) + abs(ca.blue() - cb.blue())
    return tot / (64 * 36 * 3)


db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
for name in ("a", "b"):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "8",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "15", "-c:a", "aac", str(CLIPS / f"{name}.mp4")],
                   check=True)
library.scan_and_ingest_new_videos()
vids = {v.filename: v for v in library.list_videos()}
a, b = vids["a.mp4"], vids["b.mp4"]
T = Path(tempfile.mkdtemp())

# ---- library: a frame, an image, reset
first = thumbnails.get_thumbnail(a.id, Path(a.path))
v = library.set_custom_thumbnail(a.id, None, at_seconds=4.0)
check(v.custom_thumb and Path(v.custom_thumb).exists(), "a frame becomes the clip's thumbnail (kept data, not cache)")
check(str(Path(v.custom_thumb)).startswith(str(thumbnails.CUSTOM_DIR)), "...under ~/.local/share/afterglow/thumbnails")
check(diff(v.custom_thumb, frame(a.path, 4.0, T / "a4.jpg")) < 4 and diff(v.custom_thumb, first) > 10,
      "...it is the frame at 4 s, not the first frame")
check(thumbnails.get_thumbnail(a.id, Path(a.path)) == Path(v.custom_thumb), "the upload / YouTube thumbnail uses it")
png = T / "pic.png"
img = QImage(200, 100, QImage.Format_RGB32); img.fill(0xff3366cc); img.save(str(png))
old = v.custom_thumb
v = library.set_custom_thumbnail(a.id, png)
check(v.custom_thumb != old and not Path(old).exists() and Path(v.custom_thumb).exists(),
      "any image file works (a new name each time; the old one is removed)")
px = QImage(v.custom_thumb).pixelColor(100, 50)
check(abs(px.red() - 0x33) < 12 and abs(px.blue() - 0xcc) < 12, "...and it is that picture")
gif = T / "anim.gif"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=10:d=1", str(gif)], check=True)
check(library.set_custom_thumbnail(a.id, gif).custom_thumb is not None, "a gif (its first frame) works")
try:
    library.set_custom_thumbnail(a.id, T / "missing.png"); bad = False
except ValueError:
    bad = True
check(bad and library.get_video(a.id).custom_thumb, "a file that isn't a picture fails and keeps the thumbnail")

# ---- the card shows it
from afterglow.gui.video_card import VideoCard
from afterglow.gui import thumb_loader
card = VideoCard(library.get_video(a.id), eager_thumbnail=True)
check(card._thumb_key is None or card._thumb_key[0] == library.get_video(a.id).custom_thumb,
      "the card's picture comes from the chosen thumbnail")

# ---- previewer button (left: frame on screen; right: a file)
from afterglow.gui.video_preview_dialog import VideoPreviewContent
pv = VideoPreviewContent(library.get_video(b.id))
check(pv.thumb_frame_btn.text() == "Mark as Thumbnail Frame" and pv.thumb_frame_btn.isEnabled(),
      "previewer: Mark as Thumbnail Frame")
pv._current_pos = 6.0
pv._mark_thumbnail_frame()
vb = library.get_video(b.id)
check(vb.custom_thumb and diff(vb.custom_thumb, frame(b.path, 6.0, T / "b6.jpg")) < 4, "...uses the frame on screen")
import afterglow.gui.themed_dialogs as td
td.get_open_file_name = lambda *a_, **k: (str(png), "")
pv._choose_thumbnail_image()
check(abs(QImage(library.get_video(b.id).custom_thumb).pixelColor(100, 50).blue() - 0xcc) < 12,
      "...right-click: a picture from the file chooser")
pv.close()

# ---- Advanced Editor: the playhead frame of the EDIT, made on Export
library.set_custom_thumbnail(b.id, None, user_edit=False)
check(library.get_video(b.id).custom_thumb is None and not list(thumbnails.CUSTOM_DIR.glob(f"{b.id}_*.jpg")),
      "Reset Thumbnail: back to the first frame, file removed")
src_copy = T / "b_src.mp4"
import shutil; shutil.copyfile(b.path, src_copy)
p = save.open_for_library_video(library.get_video(b.id))
ops.split_at(p, 2.0); ops.split_at(p, 5.0)
mid = [s for s in p.all_segments() if abs(s.start - 2.0) < 1e-6][0]
ops.ripple_delete(p, [mid.id])                     # output t=3 is the source's t=6
p.thumbnail_at = 3.0
vb = save.save_library_clip(p)
check(vb.custom_thumb and diff(vb.custom_thumb, frame(src_copy, 6.0, T / "src6.jpg")) < 6
      and diff(vb.custom_thumb, frame(src_copy, 3.0, T / "src3.jpg")) > 10,
      "Editor: the thumbnail is the edit's frame at the playhead (made from the exported video)")

from afterglow.gui.advanced_editor.page import AdvancedEditorPage
check(hasattr(AdvancedEditorPage, "set_thumbnail_frame") and hasattr(AdvancedEditorPage, "choose_thumbnail_image"),
      "Editor: Thumbnail button actions exist")

print()
print(f"{len(fails)} failure(s)" if fails else "ALL PASS")
sys.exit(1 if fails else 0)
