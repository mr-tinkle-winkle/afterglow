"""A friend's library: Download Filters (several at once, Select All) and
Sync Downloaded Filters (on by default: filters downloaded as new ones keep
following the friend's look; ones you already had, or deleted, are left alone)."""
import os, sys, tempfile, time, json
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="filter_sync_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage, QColor
app = QApplication([])
from afterglow import db, library, config, friends
from afterglow.gui import filter_icons as fi

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


db.init_db()
check(config.load().friends.sync_downloaded_filters is True, "Sync Downloaded Filters is on by default")
fdir = Path(HOME) / "shared" / "apple-xyz"
(fdir / "filters").mkdir(parents=True)


def icon(name, color):
    img = QImage(32, 32, QImage.Format_ARGB32)
    img.fill(QColor(color))
    img.save(str(fdir / "filters" / name))
    return str(fdir / "filters" / name)


filters = {
    "Clutch": {"icon_path": icon("clutch.png", "#ff0000"), "outline_color": "#112233", "shape": "circle",
               "background": "", "color": "#00007d", "glow": json.dumps({"glow": 40, "back": "", "back_amt": 100}),
               "category": "Plays"},
    "Funny": {"icon_path": icon("funny.png", "#00ff00"), "outline_color": "", "shape": "", "background": "",
              "color": "", "glow": "", "category": ""},
    "Mine Too": {"icon_path": "", "outline_color": "#abcdef", "shape": "", "background": "", "color": "",
                 "glow": "", "category": ""},
}
fr = friends.Friend(id="apple-xyz", dir=fdir, name="Apple", description="", avatar=None, updated="1",
                    filters=filters)

library.create_tag("Mine Too")              # you already have one by this name
mine_id = next(i for i, n in library.all_tags_with_ids() if n == "Mine Too")
library.set_tag_outline_color(mine_id, "#999999")

# ---- Download Filters dialog
from afterglow.gui.friends_page import DownloadFiltersDialog
dlg = DownloadFiltersDialog(fr)
check(sorted(dlg.checks) == ["Clutch", "Funny", "Mine Too"], "the dialog lists every filter of theirs")
check(not dlg.download_btn.isEnabled() and dlg.select_all_btn.text() == "Select All", "nothing ticked at first")
dlg.select_all_btn.click()
check(dlg.selected() == list(dlg.checks) and dlg.download_btn.text() == "Download 3"
      and dlg.select_all_btn.text() == "Select None", "Select All ticks every one (and becomes Select None)")
dlg.select_all_btn.click()
check(dlg.selected() == [], "...Select None unticks them")
dlg.select_all_btn.click()
done = friends.download_filters(fr, dlg.selected())
check(sorted(done) == ["Clutch", "Funny", "Mine Too"], "downloaded all three at once")
check(Path(library.tag_icons()["Clutch"]).is_file() and library.tag_outline_colors()["Clutch"] == "#112233"
      and library.tag_icon_styles()["Clutch"][0] == "circle" and library.tag_icon_tints()["Clutch"] == "#00007d"
      and fi.parse_glow(library.tag_icon_glows()["Clutch"])["glow"] == 40, "...with icon, outline, crop, Color, Glow")
check("Clutch" in dict(library.tags_grouped_by_category()[0]).get("Plays", []), "...and category")
check(library.tag_outline_colors()["Mine Too"] == "#999999", "a filter you already had keeps yours")
rec = friends.downloaded_filters()
check(sorted(rec.get("apple-xyz", [])) == ["Clutch", "Funny"], f"only NEW filters are remembered for syncing ({rec})")

# ---- Sync Downloaded Filters
check(friends.sync_downloaded_filters([fr]) == [], "nothing to do when they already match (no writes)")
filters["Clutch"].update(outline_color="#445566", shape="hexagon", color="", glow="", category="Highlights")
icon("clutch.png", "#0000ff")
filters["Funny"]["icon_path"] = ""
filters["Mine Too"]["outline_color"] = "#000000"
changed = friends.sync_downloaded_filters([fr])
check(sorted(changed) == ["Clutch", "Funny"], f"their changes sync ({changed})")
check(library.tag_outline_colors()["Clutch"] == "#445566" and library.tag_icon_styles()["Clutch"][0] == "hexagon"
      and "Clutch" not in library.tag_icon_tints() and "Clutch" not in library.tag_icon_glows(),
      "...outline, crop, and cleared Color / Glow")
check("Clutch" in dict(library.tags_grouped_by_category()[0]).get("Highlights", []), "...category")
px = QImage(library.tag_icons()["Clutch"]).pixelColor(5, 5)
check(px.blue() == 255 and px.red() == 0, "...their new icon picture")
check("Funny" not in library.tag_icons(), "...and a removed icon")
check(library.tag_outline_colors()["Mine Too"] == "#999999", "your own same-name filter is never synced")

s = config.load()
s.friends.sync_downloaded_filters = False
config.save(s)
filters["Clutch"]["outline_color"] = "#ffffff"
check(friends.sync_downloaded_filters([fr], config.load()) == [] and library.tag_outline_colors()["Clutch"] == "#445566",
      "off: nothing syncs")
s.friends.sync_downloaded_filters = True
config.save(s)
with db.get_conn() as conn:
    conn.execute("DELETE FROM tags WHERE name='Funny'")
friends.sync_downloaded_filters([fr], config.load())
check("Funny" not in library.all_known_tags(), "a downloaded filter you deleted isn't brought back")
check(friends.downloaded_filters().get("apple-xyz") == ["Clutch"], "...and is forgotten (a new one by that name is yours)")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
