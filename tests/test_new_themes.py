"""
Round-2 themes (Newspaper + dark, Platinum 98, Channel, Fjord, Mocha, Linen),
Comic Book's dark mode, Newspaper's paper texture, "Toned Down Text", and the
theme picker (previews instead of a dropdown).

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_new_themes.py
"""
import os, sys, tempfile, subprocess, time
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="newthemes_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from afterglow import db, config, library
db.init_db()
CLIPS = config.load().clips_path(); CLIPS.mkdir(parents=True, exist_ok=True)
for i, c in enumerate(("orange", "skyblue", "purple")):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color=c={c}:s=320x180:d=1",
                    "-c:v", "libx264", "-preset", "ultrafast", str(CLIPS / f"c{i}.mp4")], check=True)
library.scan_and_ingest_new_videos()

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QColor, QPainter, QPixmap, QImage
from PySide6.QtCore import QRectF, QSize, Qt, QTimer
app = QApplication([])
from afterglow.gui import fonts
fonts.load_bundled_fonts()
from afterglow.gui import theme_presets as tp, theme_fx

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def pump(t=0.2):
    e = time.perf_counter() + t
    while time.perf_counter() < e:
        app.processEvents(); time.sleep(0.003)


NEW = ("newspaper", "platinum", "channel", "fjord", "mocha", "linen")
check("the six new themes are offered", all(t in tp.ORDER and t in tp.PRESETS for t in NEW))
from PySide6.QtGui import QFontDatabase
fams = set(QFontDatabase.families())
needed = {f for t in NEW for f in (tp.PRESETS[t].font_body, tp.PRESETS[t].font_display, tp.PRESETS[t].nav_font,
                                    tp.PRESETS[t].font_masthead) if f}
check("every font they use is bundled", needed <= fams, str(needed - fams))
check("Newspaper and Comic Book have dark modes", tp.PRESETS["newspaper"].dark and tp.PRESETS["comic"].dark)
nd = tp.resolve("newspaper", True)
check("Newspaper dark: light ink on dark paper", tp._dark(nd.library_bg) and not tp._dark(nd.text))
cd = tp.resolve("comic", True)
check("Comic dark: dark pages, the comic look kept", tp._dark(cd.library_bg) and cd.font_display == "Bangers"
      and cd.shadow_offset == 7)

# every new theme (and Comic dark) paints its backdrop, frame, decor, hover and header without error
for tid, dark in [(t, False) for t in NEW] + [("newspaper", True), ("comic", True)]:
    tp.set_active_for_tests(tid, dark)
    p = tp.active()
    pm = QPixmap(400, 300)
    pm.fill(Qt.transparent)
    g = QPainter(pm)
    try:
        theme_fx.paint_backdrop(g, QRectF(0, 0, 400, 300), p, t=1.0)
        theme_fx.paint_card_shadow(g, QRectF(10, 10, 200, 150), p.radius)
        theme_fx.paint_card_frame(g, QRectF(10, 10, 200, 150), p.radius, True, 3, QRectF(20, 30, 180, 90))
        theme_fx.paint_card_decor(g, QRectF(10, 10, 200, 150), True, 3)
        ok = True
    except Exception as e:  # noqa: BLE001
        ok = False
        print(e)
    g.end()
    img = pm.toImage()
    check(f"{tid}{' dark' if dark else ''}: paints", ok and img.pixelColor(300, 250).alpha() == 255)
    h = theme_fx.ThemeHeader()
    h.resize(600, 60)
    h.set_count(3)
    try:
        h.grab()
        check(f"{tid}{' dark' if dark else ''}: header paints", True)
    except Exception as e:  # noqa: BLE001
        check(f"{tid}{' dark' if dark else ''}: header paints", False, str(e))

# Newspaper's paper texture: on = grain, off = a flat page
tp.set_active_for_tests("newspaper", False)
s = config.load(); s.appearance.theme_texture = True; config.save(s)
theme_fx._static_cache.clear()
tex = theme_fx._static_layer(tp.active(), QSize(300, 200)).toImage()
s.appearance.theme_texture = False; config.save(s)
theme_fx._static_cache.clear()
flat = theme_fx._static_layer(tp.active(), QSize(300, 200)).toImage()
distinct = lambda im: len({im.pixel(x, y) for x in range(0, 300, 7) for y in range(0, 200, 7)})
check("paper texture: a grained page", distinct(tex) > 40, str(distinct(tex)))
check("paper texture off: flat", distinct(flat) <= 2, str(distinct(flat)))
_np = tp.active()
check("stories are their own sheet, lighter than the page (they stand out)",
      theme_fx.card_fill(QColor(_np.card_bg)).alpha() == 255
      and QColor(_np.card_bg).lightness() > QColor(_np.library_bg).lightness() + 10 and bool(_np.shadow))
s.appearance.__setattr__("theme_texture", True); config.save(s)
check("with the texture, the info box lets the sheet's grain through", theme_fx.info_fill(QColor("#f3eee2")).alpha() == 0)
_img = QImage(200, 200, QImage.Format_ARGB32); _img.fill(QColor(_np.card_bg))
_gp = QPainter(_img); theme_fx.paint_paper_grain(_gp, QRectF(0, 0, 200, 200), False); _gp.end()
check("...and the sheet has grain", len({_img.pixel(x, y) for x in range(0, 200, 5) for y in range(0, 200, 5)}) > 40)
s.appearance.theme_texture = False; config.save(s)
check("...without it too, the info box is clear (cards are sketched boxes on the paper)",
      theme_fx.info_fill(QColor("#f3eee2")).alpha() == 0 and theme_fx.sketch_cards())

# halftone thumbnails
from afterglow.gui import video_card
src = QPixmap(64, 36)
src.fill(QColor("#ff8800"))
ht = video_card._treat_thumb(src).toImage()
c = ht.pixelColor(10, 10)
check("Newspaper thumbnails are grey halftone", abs(c.red() - c.green()) < 6 and abs(c.green() - c.blue()) < 6)
tp.set_active_for_tests("fjord", False)
c2 = video_card._treat_thumb(src).toImage().pixelColor(10, 10)
check("other themes leave thumbnails alone", c2.name() == "#ff8800")

# Toned Down Text
tp.set_active_for_tests("newspaper", False)
tp.set_plain_text_for_tests(False)
check("themed words by default", tp.word("search", "Search") == "Search the archive"
      and tp.word("nav_editor", "Editor") == "The Press Room")
tp.set_plain_text_for_tests(True)
check("Toned Down Text: plain words", tp.word("search", "x") == "Search" and tp.word("nav_editor", "x") == "Editor"
      and tp.word("header_title") == "Library")
tp.set_active_for_tests("brutalist", False)
tp.set_plain_text_for_tests(True)
pm_plain = tp.glyph_pixmap("edit_icon.png")
tp.set_plain_text_for_tests(False)
pm_word = tp.glyph_pixmap("edit_icon.png")
check("...and icons that are words ('EDIT') become symbols", pm_plain is not None and pm_word is not None
      and pm_plain.toImage() != pm_word.toImage())
tp.set_plain_text_for_tests(False)

# Settings: picker + the two new switches
tp.set_active_for_tests(None)
from afterglow.gui.main_window import MainWindow
w = MainWindow(); w.resize(1400, 860); w.show(); pump(1.0)
w.settings_nav_btn.click(); pump(0.4)
sp = w.settings_page
sp.show_tab("Theme"); pump(0.3)
check("Theme is a button that opens previews (the dropdown is hidden)", sp.theme_pick_btn.isVisible()
      and not sp.theme_combo.isVisible())
seen = {}


def pick():
    d = sp._theme_picker
    seen["tiles"] = list(d.tiles)
    img = d.tiles["platinum"].grab().toImage()
    seen["drawn"] = len({img.pixel(x, y) for x in range(0, img.width(), 9) for y in range(0, img.height() - 30, 9)})
    d.tiles["platinum"].click()


QTimer.singleShot(700, pick)
sp._open_theme_picker()
pump(0.3)
check("the picker shows a tile for every theme", seen.get("tiles") == list(tp.ORDER))
check("each tile is a drawn preview", seen.get("drawn", 0) > 8, str(seen.get("drawn")))
check("clicking a tile picks it", sp.theme_combo.currentData() == "platinum" and "Platinum" in sp.theme_pick_btn.text())
check("Paper Texture is only for themes that have one", not sp.theme_texture_check.isEnabled())
sp.theme_combo.setCurrentIndex(sp.theme_combo.findData("newspaper")); pump(0.1)
check("...Newspaper has it", sp.theme_texture_check.isEnabled() and sp.theme_dark_check.isEnabled())
sp.theme_plain_check.setChecked(True)
sp.theme_texture_check.setChecked(False)
pump(0.1)
check("a change asks for a restart", sp.theme_restart_btn.isVisibleTo(sp))
sp.flush_autosave(); pump(0.2)
a = config.load().appearance
check("saved: theme, texture, toned down text", a.theme == "newspaper" and a.theme_texture is False
      and a.theme_plain_text is True)

print("ALL PASS" if not fails else f"{len(fails)} FAILED")
os._exit(1 if fails else 0)
