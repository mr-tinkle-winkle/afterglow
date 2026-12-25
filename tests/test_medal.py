"""
Medal profiles in Friends (afterglow/medal.py, gui/friends_page.py) against a
fake medal.tv (no network): guest login, profile lookup, clip pages, the cache,
sign-in-only clips, expired links, mutuals, the Friends page and Settings.

    DISPLAY=:99 QT_QPA_PLATFORM=xcb python3 tests/test_medal.py
"""
import os, sys, tempfile, json, time, subprocess, shutil, urllib.parse
from pathlib import Path
HOME = tempfile.mkdtemp(prefix="medal_home_")
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = str(Path(HOME) / ".config")
os.environ["XDG_DATA_HOME"] = str(Path(HOME) / ".local" / "share")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from afterglow import db, config, library, medal

fails = []


def check(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c:
        fails.append(m)


def pump(s=0.3):
    end = time.perf_counter() + s
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.005)


# ---------------------------------------------------------------- a fake medal.tv
JPG = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36", "-frames:v", "1",
                      "-f", "image2", "-c:v", "mjpeg", "-"], capture_output=True, check=True).stdout
now_ms = int(time.time() * 1000)
USERS = {"alice": {"userId": "111", "userName": "alice", "displayName": "Alice", "slogan": "gg",
                   "thumbnail": "https://cdn.medal.tv/avatars/a.jpg", "submissions": 30, "followers": 3},
         "bob": {"userId": "222", "userName": "bob", "displayName": "Bob", "slogan": "",
                 "thumbnail": "https://cdn.medal.tv/avatars/b.jpg", "submissions": 2, "followers": 1}}


def clip(uid, i, login=False, expires=None):
    url = ("https://cdn.medal.tv/assets/video/privacy-protected-guest-1080p.mp4" if login
           else f"https://cdn.medal.tv/mediac/{uid}_{i}.mp4?auth=exp=1")
    return {"contentId": f"c{uid}_{i}", "contentTitle": f"Clip {i} of {uid}", "contentDescription": "",
            "videoLengthSeconds": 10 + i, "created": now_ms - i * 3600_000, "thumbnailUrl": f"https://cdn.medal.tv/t/{uid}_{i}.jpg",
            "contentUrl": url, "contentShareUrl": f"https://medal.tv/games/roblox/clips/c{uid}_{i}/key",
            "category": {"categoryName": "Roblox"}, "tags": ["gakuran"], "requireLogin": login,
            "urlsExpireAt": expires or (now_ms + 6 * 3600_000), "views": i}


CLIPS = {"111": [clip("111", i, login=(i == 2)) for i in range(30)], "222": [clip("222", i) for i in range(2)]}
calls = []
state = {"guests": 0, "reject_next": 0, "mutual_ok": True}
GOOD_KEYS = set()


def fake_http(method, url, headers, body=None):
    u = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(u.query))
    calls.append((method, u.path, q, headers.get("X-Authentication", "")))
    if u.netloc == "cdn.medal.tv":
        return 200, JPG, {}
    if method == "POST" and u.path == "/api/users":
        b = json.loads(body)
        assert b["userName"] == "guest" and b["email"] == "guest" and len(b["password"]) > 20
        assert headers.get("Medal-User-Agent", "").startswith("Medal-Nextjs")
        state["guests"] += 1
        key = f"mdl_k{state['guests']}"
        GOOD_KEYS.add(key)
        return 200, json.dumps({"auth": {"userId": str(9000 + state["guests"]), "key": key}}).encode(), {}
    auth = headers.get("X-Authentication", "")
    if not auth or auth.split(",")[1] not in GOOD_KEYS:
        return 401, b'{"errorMessage":"Missing authentication"}', {}
    if state["reject_next"]:
        state["reject_next"] -= 1
        GOOD_KEYS.discard(auth.split(",")[1])
        return 401, b'{"errorMessage":"expired"}', {}
    if u.path == "/api/users":
        n = q.get("username", "").lower()
        return 200, json.dumps([USERS[n]] if n in USERS else []).encode(), {}
    if u.path.startswith("/api/users/") and u.path.endswith("/following/mutual"):
        if not state["mutual_ok"]:
            return 403, b"{}", {}
        return 200, json.dumps([USERS["bob"]] if int(q.get("offset", 0)) == 0 else []).encode(), {}
    if u.path.startswith("/api/users/"):
        uid = u.path.split("/")[3]
        found = [x for x in USERS.values() if x["userId"] == uid]
        return (200, json.dumps(found[0]).encode(), {}) if found else (404, b"{}", {})
    if u.path == "/api/content":
        allc = CLIPS.get(q["userId"], [])
        off, lim = int(q["offset"]), int(q["limit"])
        return 200, json.dumps(allc[off:off + lim]).encode(), {}
    return 404, b"{}", {}


medal._http = fake_http
db.init_db()

# ---------------------------------------------------------------- names
check(medal.username_from("https://medal.tv/u/alice") == "alice", "a profile link -> the name")
check(medal.username_from("https://medal.tv/en/u/alice?x=1") == "alice", "...with a language and query")
check(medal.username_from("medal.tv/users/111") == "111", "...a /users/<id> link -> the id")
check(medal.username_from("  @bob  ") == "bob", "...or a bare @name")

# ---------------------------------------------------------------- API + cache
rec = medal.sync_profile("https://medal.tv/u/alice", limit=26)
check(state["guests"] == 1 and medal.AUTH_FILE.exists(), "a guest login is made once and kept")
check(oct(medal.AUTH_FILE.stat().st_mode & 0o777) == "0o600", "...readable only by you")
check(all(c[3] == "9001,mdl_k1" for c in calls if c[1].startswith("/api/") and c[0] == "GET"),
      "every request sends X-Authentication: <guestId>,<key>")
check(len(rec["clips"]) == 26, f"clips fetched up to the limit, page by page ({len(rec['clips'])})")
pages = [c for c in calls if c[1] == "/api/content"]
check([p[2]["offset"] for p in pages] == ["0", "24"], "...24 at a time, newest first")
check(rec["user"]["clipCount"] == 30 and rec["user"]["displayName"] == "Alice", "profile details kept")
login = [c for c in rec["clips"] if c["login"]]
check(len(login) == 1 and login[0]["url"] == "", "a sign-in-only clip: no (placeholder) video link")
c0 = rec["clips"][0]
check(c0["url"].startswith("https://cdn.medal.tv/mediac/") and c0["tags"][0] == "Roblox",
      "a normal clip: its video link, its game as the first tag")
d = Path(medal.cached("alice")["_dir"])
check((d / "avatar.jpg").exists() and len(list((d / "thumbs").glob("*.jpg"))) == 26, "avatar + thumbnails cached")
check(not medal.is_stale(medal.cached("alice")), "fresh after a sync")

# a rejected guest is made again
state["reject_next"] = 1
medal.sync_profile("bob", limit=10)
check(state["guests"] == 2, "a rejected guest login is replaced, and the request retried")
check(medal.cached("bob")["user"]["userId"] == "222", "...and it worked")

# not found
try:
    medal.sync_profile("nobody")
    check(False, "an unknown name raises")
except medal.MedalError as e:
    check("nobody" in str(e), f"an unknown name: a clear error ({e})")

# ---------------------------------------------------------------- Friend objects
f = medal.load_friend("alice", is_me=True)
check(f.source == "medal" and f.is_me and f.id == "medal:111" and len(f.clips) == 26, "cache -> a Friend")
check(f.medal_total == 30 and f.medal_url == "https://medal.tv/u/alice", "...with the total and profile link")
fc = f.clips[0]
check(fc.source == "medal" and fc.url and fc.page.startswith("https://medal.tv/") and fc.thumb.exists(),
      "...clips with video link, page and local thumbnail")
check(fc.created_at.startswith(time.strftime("%Y")), f"...a date ({fc.created_at})")

# expired links come back fresh
fc.expires = int(time.time() * 1000) - 1000
n_before = len([c for c in calls if c[1] == "/api/content"])
u2 = medal.fresh_url(fc)
check(u2.startswith("https://cdn.medal.tv/mediac/") and len([c for c in calls if c[1] == "/api/content"]) > n_before,
      "an expired link is fetched again")
lc = next(c for c in f.clips if c.login)
check(medal.fresh_url(lc) == "", "a sign-in-only clip never gets a link")

# mutuals
m = medal.following("111", mutual=True)
check([x["userName"] for x in m] == ["bob"], "Medal mutuals")
state["mutual_ok"] = False
try:
    medal.following("111", mutual=True)
    check(False, "a refused mutuals list raises")
except medal.MedalError:
    check(True, "a refused mutuals list: MedalError (shown, not a crash)")

# ---------------------------------------------------------------- settings -> profiles
s = config.load()
check(s.friends.medal_me == "" and s.friends.medal_friends == "" and s.friends.medal_max_clips == 100, "defaults")
check(s.friends.medal_scroll is True, "Load as You Scroll: on by default")
s.friends.medal_scroll = False          # (the set-number mode first)
s.friends.medal_me = "https://medal.tv/u/alice"
s.friends.medal_friends = "bob\nhttps://medal.tv/u/alice\n\n@bob\n"
config.save(s)
check(medal.profiles() == [("https://medal.tv/u/alice", True), ("bob", False)],
      "profiles: you first, friends once each (yourself not repeated)")

# ---------------------------------------------------------------- the Friends page
from afterglow.gui import friends_page as fp
page = fp.FriendsPage()
page.resize(1200, 800)
page.show()
pump(0.5)
names = [(r.friend.name, r.friend.source, r.friend.is_me) for r in page.rows]
check(names == [("Alice", "medal", True), ("Bob", "medal", False)], f"Friends: you (Medal), then Medal friends ({names})")
check("Medal" in page.rows[0].name_label.text() and "(you)" in page.rows[0].name_label.text(), "...badged")
check("26 newest of 30" in page.rows[0].count_label.text(), f"...'newest of total' ({page.rows[0].count_label.text()})")
page.open_friend(page.rows[0].friend)
pump(0.4)
lv = page.library_view
check(lv.medal_btn.isVisible() and not lv.filters_btn.isVisible(), "a Medal library: Open on Medal, no Filters")
check(len(lv._cards) == 26, "...a card per clip")
lcard = next(c for c in lv._cards if c.clip.login)
check(any("sign-in" in l.text() for l in lcard.meta_lines), "...a sign-in-only clip says so")
opened = []
if os.environ.get("MEDAL_SHOTS"):
    lv.resize(1200, 800); pump(0.6); lv.grab().save("/tmp/medal_lib.png")
    page.stack.setCurrentWidget(page.list_page); pump(0.3); page.grab().save("/tmp/medal_list.png")
    page.stack.setCurrentWidget(lv); pump(0.2)
lv._open_player = lambda clip: opened.append(clip.url)
lv.play(lv._cards[0].clip)
check(opened and opened[0].startswith("https://cdn.medal.tv/mediac/"), "Play: the player gets the video link")

# Save to My Library: downloads, ingests, tags Medal + the game
CLIPS_DIR = config.load().clips_path()
CLIPS_DIR.mkdir(parents=True, exist_ok=True)
src = Path(HOME) / "src.mp4"
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=1",
                "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
medal.download_clip = lambda clip, dst: shutil.copy(src, dst) and dst
lv.save_to_library(lv._cards[1].clip)
end = time.time() + 10
while time.time() < end and "Saved" not in lv.status.text():
    pump(0.1)
v = next((x for x in library.list_videos() if "Clip 1 of 111" in x.title or "Clip_1" in x.path or "Clip 1" in x.path), None)
check(v is not None and "Medal" in v.tags and "Roblox" in v.tags, f"Save to My Library: downloaded + tagged ({v and v.tags})")

# a failed refresh is shown on the row, the old clips stay
fp.medal_sync().errors["bob"] = "Medal answered 500 (their site may have changed)."
page._signature = None
page.refresh()
bob_row = next(r for r in page.rows if r.friend.name == "Bob")
check("couldn't refresh" in bob_row.count_label.text() and len(bob_row.friend.clips) == 2,
      "a failed refresh: noted on the row, cached clips still there")

# Settings > Friends > Medal
from afterglow.gui.friends_settings import FriendsSettingsPage
sp = FriendsSettingsPage(config.load())
check(sp.medal_me_edit.text() == "https://medal.tv/u/alice" and "bob" in sp.medal_friends_edit.toPlainText(),
      "Settings > Friends > Medal shows them")
state["mutual_ok"] = True
s2 = config.load(); s2.friends.medal_friends = ""; config.save(s2)
sp.medal_friends_edit.setPlainText("")
sp._add_mutuals()
end = time.time() + 10
while time.time() < end and "Found" not in sp.medal_status.text() and "didn't" not in sp.medal_status.text():
    pump(0.1)
check(sp.medal_friends_edit.toPlainText().strip() == "bob", f"Add My Medal Mutuals fills the list ({sp.medal_status.text()})")
sp.medal_max_spin.setValue(48)
s3 = config.load(); sp.save_into(s3); config.save(s3)
check(config.load().friends.medal_friends == "bob" and config.load().friends.medal_max_clips == 48, "...and saves")

# ---------------------------------------------------------------- Load as You Scroll
check(not sp.medal_max_spin.isEnabled() or not sp.medal_scroll_check.isChecked(), "settings: spin greyed when scrolling")
sp.medal_scroll_check.setChecked(True)
check(not sp.medal_max_spin.isEnabled(), "...Clips per Profile greyed while Load as You Scroll is on")
s4 = config.load(); sp.save_into(s4); config.save(s4)
check(config.load().friends.medal_scroll is True, "...saves")
shutil.rmtree(medal.CACHE_DIR)
r1 = medal.sync_profile("alice", medal.PAGE, merge=True)
check(len(r1["clips"]) == 24 and not r1["complete"], "scroll mode: the first page only")
check(medal.load_more("alice") == 6 and len(medal.cached("alice")["clips"]) == 30, "load_more: the next page")
check(medal.cached("alice")["complete"] and medal.load_more("alice") == 0, "...until there's no more")
CLIPS["111"].insert(0, clip("111", 99))
r2 = medal.sync_profile("alice", medal.PAGE, merge=True)
ids = [c["id"] for c in r2["clips"]]
check(len(ids) == 31 and ids[0] == "c111_99" and len(set(ids)) == 31,
      "a refresh merges the newest page in front, keeping what was scrolled in")
shutil.rmtree(medal.CACHE_DIR)
medal.sync_profile("alice", medal.PAGE, merge=True)
page._signature = None
page.refresh()
alice = next(r.friend for r in page.rows if r.friend.name == "Alice")
check("loaded" in next(r for r in page.rows if r.friend is alice).count_label.text(), "rows: '... · N loaded'")
page.open_friend(alice)
lv.resize(1200, 800)
pump(0.5)
n0 = len(lv._cards)
bar = lv.scroll.verticalScrollBar()
bar.setValue(bar.maximum())
end = time.time() + 10
while time.time() < end and len(lv._cards) == n0:
    pump(0.1)
check(n0 == 24 and len(lv._cards) == 31, f"scrolling to the bottom loads the rest ({n0} -> {len(lv._cards)})")
pos = bar.value()
page._signature = None
page.refresh()
pump(0.3)
check(len(lv._cards) == 31 and abs(bar.value() - pos) <= 2, "a refresh keeps the cards and the scroll position")

# the Friends button shows with only Medal profiles
from afterglow.gui.main_window import MainWindow
check(MainWindow._has_friends(), "the Friends sidebar button shows for Medal profiles alone")

print("ALL PASS" if not fails else f"{len(fails)} FAIL")
sys.exit(1 if fails else 0)
