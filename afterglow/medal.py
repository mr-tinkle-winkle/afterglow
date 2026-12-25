"""
Medal profiles in the Friends tab (Settings > Friends > Medal). UNOFFICIAL:
Medal retired its public clips API, so this talks to the same web API medal.tv's
own pages use, as a logged-out visitor would. It only ever sees PUBLIC clips,
and it may stop working whenever Medal changes their site -- then the Medal
profiles say so instead of the rest of afterglow breaking.

How it works (as medal.tv does for a logged-out visitor):

* A guest account: POST /api/users {"userName": "guest", "email": "guest",
  "password": <random>} -> {"auth": {"userId", "key"}}. Kept in
  DATA_DIR/medal_auth.json and reused; made again if Medal rejects it (401).
* Every request: headers `X-Authentication: <userId>,<key>` and
  `Medal-User-Agent: Medal-Nextjs/1.0 (simplified_signup)`.
* GET /api/users?username=<name> -> [profile]  (userId, userName, displayName,
  thumbnail = avatar URL, submissions = clip count).
* GET /api/content?userId=<id>&privacy=0&limit=24&offset=N&sortDirection=DESC
  -> [clip]: contentId, contentTitle, videoLengthSeconds, created (ms),
  thumbnailUrl, contentUrl (a signed .mp4, valid until urlsExpireAt ms),
  contentShareUrl / directClipUrl (the clip's page), category.categoryName,
  tags, requireLogin (true: guests get a "privacy-protected" placeholder video
  instead -- those clips show, but play only on Medal).
* GET /api/users/<id>/following[/mutual]?limit=&offset= -> people (best
  effort: Medal may not show these to a guest).

sync_profile() caches a profile's clips (+ avatar and thumbnails, whose links
expire) in CACHE_DIR/<userId>/; load_friend() turns that cache into a
friends.Friend whose clips are friends.FriendClip with source="medal" and the
video URL in `url`. The Friends page refreshes the caches in the background
(gui/friends_page.MedalSync).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

from . import config as config_module

API = "https://medal.tv/api"
SITE = "https://medal.tv"
AUTH_FILE = config_module.DATA_DIR / "medal_auth.json"
CACHE_DIR = Path.home() / ".cache" / "afterglow" / "medal"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
MEDAL_UA = "Medal-Nextjs/1.0 (simplified_signup)"
PAGE = 24                    # clips per request (what medal.tv asks for)
STALE_AFTER = 30 * 60        # seconds: refresh a cached profile after this
TIMEOUT = 25

_lock = threading.Lock()


class MedalError(Exception):
    """Something Medal said no to (or a change on their side): shown to the user."""


# ---------------------------------------------------------------- names / links

def username_from(text: str) -> str:
    """A Medal profile link (medal.tv/u/<name>, medal.tv/users/<id>) or a bare
    name -> the name (or the numeric id, for /users/<id> links)."""
    t = (text or "").strip()
    if not t:
        return ""
    m = re.search(r"medal\.tv/(?:[a-z]{2}/)?(?:u|users)/([^/?#\s]+)", t, re.I)
    if m:
        return urllib.parse.unquote(m.group(1))
    return t.lstrip("@").split()[0]


def profile_url(name_or_id: str) -> str:
    n = str(name_or_id)
    return f"{SITE}/users/{n}" if n.isdigit() else f"{SITE}/u/{urllib.parse.quote(n)}"


# ---------------------------------------------------------------- HTTP

def _http(method: str, url: str, headers: dict, body: "bytes | None" = None) -> "tuple[int, bytes, dict]":
    """One request -> (status, body, headers). (Tests replace this.)"""
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        try:
            data = e.read()
        except Exception:  # noqa: BLE001
            data = b""
        return e.code, data, dict(e.headers or {})
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise MedalError(f"Couldn't reach Medal ({getattr(e, 'reason', e)}).") from e


def _base_headers() -> dict:
    return {"User-Agent": UA, "Accept": "application/json", "Medal-User-Agent": MEDAL_UA,
            "Referer": SITE + "/"}


def _load_auth() -> "dict | None":
    try:
        a = json.loads(AUTH_FILE.read_text())
        if a.get("userId") and a.get("key"):
            return a
    except (OSError, ValueError):
        pass
    return None


def _make_guest() -> dict:
    body = json.dumps({"userName": "guest", "email": "guest", "password": str(uuid.uuid4())}).encode()
    h = _base_headers()
    h["Content-Type"] = "application/json"
    status, data, headers = _http("POST", f"{API}/users", h, body)
    if status == 429:
        raise MedalError(f"Medal is rate-limiting; try again in {headers.get('Retry-After', 'a few')} seconds.")
    try:
        j = json.loads(data or b"{}")
    except ValueError:
        j = {}
    auth = j.get("auth") or {}
    uid = str(auth.get("userId") or (j.get("user") or {}).get("userId") or "")
    key = str(auth.get("key") or "")
    if status >= 400 or not uid or not key:
        raise MedalError("Medal didn't hand out a guest login (their site may have changed).")
    a = {"userId": uid, "key": key, "created": int(time.time())}
    try:
        AUTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        AUTH_FILE.write_text(json.dumps(a))
        os.chmod(AUTH_FILE, 0o600)
    except OSError:
        pass
    return a


def _auth(renew: bool = False) -> dict:
    with _lock:
        a = None if renew else _load_auth()
        return a or _make_guest()


def get(path: str, params: "dict | None" = None):
    """GET /api/<path> as the guest -> parsed JSON. A rejected guest is made
    again once; a rate limit waits (up to 30 s) and tries once more."""
    url = f"{API}/{path}" + (("?" + urllib.parse.urlencode(params)) if params else "")
    renew = False
    for attempt in range(3):
        a = _auth(renew=renew)
        renew = False
        h = _base_headers()
        h["X-Authentication"] = f"{a['userId']},{a['key']}"
        status, data, headers = _http("GET", url, h)
        if status == 401 and attempt < 2:
            renew = True                     # the guest was rejected: make a new one
            continue
        if status == 429 and attempt < 2:
            try:
                wait = min(30.0, float(headers.get("Retry-After") or 5))
            except ValueError:
                wait = 5.0
            time.sleep(wait)
            continue
        if status == 404:
            raise MedalError("Not found on Medal.")
        if status >= 400:
            raise MedalError(f"Medal answered {status} (their site may have changed).")
        try:
            return json.loads(data or b"null")
        except ValueError as e:
            raise MedalError("Medal sent something unexpected (their site may have changed).") from e
    raise MedalError("Medal kept refusing (rate limit or login).")


# ---------------------------------------------------------------- API calls

def find_user(name_or_id: str) -> dict:
    """A Medal user by name (or numeric id) -> their profile dict."""
    n = username_from(name_or_id)
    if not n:
        raise MedalError("No Medal name given.")
    if n.isdigit():
        u = get(f"users/{n}")
    else:
        found = get("users", {"username": n})
        u = next((x for x in (found or []) if str(x.get("userName", "")).lower() == n.lower()), None) \
            or (found[0] if isinstance(found, list) and found else None)
    if not isinstance(u, dict) or not u.get("userId"):
        raise MedalError(f"No Medal user called “{n}”.")
    return u


def user_clips(user_id: str, limit: int = 100) -> list:
    """Their newest public clips (up to `limit`), newest first."""
    out = []
    offset = 0
    while len(out) < limit:
        page = get("content", {"userId": user_id, "privacy": 0, "limit": PAGE, "offset": offset,
                               "sortDirection": "DESC"})
        if not isinstance(page, list) or not page:
            break
        out.extend(page)
        if len(page) < PAGE:
            break
        offset += PAGE
    return out[:limit]


def following(user_id: str, mutual: bool = False, limit: int = 200) -> list:
    """People they follow (mutual: who follow them back) -> [profile]. Medal
    may not show this to a guest: MedalError then."""
    out = []
    offset = 0
    path = f"users/{user_id}/following" + ("/mutual" if mutual else "")
    while len(out) < limit:
        page = get(path, {"limit": 50, "offset": offset})
        items = page if isinstance(page, list) else (page or {}).get("items") or (page or {}).get("users") or []
        items = [i.get("user", i) if isinstance(i, dict) else i for i in items]
        if not items:
            break
        out.extend(i for i in items if isinstance(i, dict) and i.get("userId"))
        if len(items) < 50:
            break
        offset += 50
    return out[:limit]


# ---------------------------------------------------------------- the cache

def _clip_record(c: dict) -> dict:
    """The bits of one Medal clip afterglow keeps."""
    url = str(c.get("contentUrl") or "")
    login = bool(c.get("requireLogin")) or "privacy-protected" in url
    tags = []
    game = ((c.get("category") or {}).get("categoryName") or "").strip()
    if game:
        tags.append(game)
    tags += [str(t) for t in (c.get("tags") or []) if str(t).strip() and str(t) != game][:4]
    page = str(c.get("contentShareUrl") or c.get("directClipUrl") or "")
    if not page and c.get("contentId"):
        page = f"{SITE}/clips/{c['contentId']}"
    return {
        "id": str(c.get("contentId") or ""),
        "title": str(c.get("contentTitle") or "Untitled clip"),
        "description": str(c.get("contentDescription") or ""),
        "duration": float(c.get("videoLengthSeconds") or 0) or None,
        "created": int(c.get("created") or c.get("publishedAt") or 0),
        "thumb_url": str(c.get("thumbnailUrl") or c.get("thumbnail720p") or ""),
        "url": "" if login else url,
        "page": page,
        "login": login,
        "expires": int(c.get("urlsExpireAt") or 0),
        "views": int(c.get("views") or 0),
        "tags": tags,
    }


def _cache_dir(user_id: str) -> Path:
    return CACHE_DIR / re.sub(r"[^0-9A-Za-z_-]", "_", str(user_id))


def _download(url: str, dst: Path) -> bool:
    if not url:
        return False
    try:
        status, data, _h = _http("GET", url, {"User-Agent": UA, "Referer": SITE + "/"})
    except MedalError:
        return False
    if status >= 400 or not data:
        return False
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".part")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
        return True
    except OSError:
        return False


def sync_profile(name_or_id: str, limit: int = 100, merge: bool = False) -> dict:
    """Fetch a profile + its newest public clips into the cache (thumbnails
    and avatar too). Returns the cached record. MedalError on failure (the
    old cache stays).

    merge (Load as You Scroll): fetch only the newest `limit` and put them in
    front of the clips already loaded by scrolling (same clip -> the new copy,
    with its fresh video link), so scrolled-in pages aren't thrown away."""
    u = find_user(name_or_id)
    uid = str(u["userId"])
    clips = [_clip_record(c) for c in user_clips(uid, limit)]
    complete = len(clips) < limit
    d = _cache_dir(uid)
    if merge:
        old = _read_rec(d)
        if old is not None:
            have = {c["id"] for c in clips}
            clips = clips + [c for c in old.get("clips") or [] if c.get("id") not in have]
            complete = bool(old.get("complete")) or complete
    (d / "thumbs").mkdir(parents=True, exist_ok=True)
    avatar = ""
    av_url = str(u.get("thumbnail") or "")
    if av_url:
        ext = os.path.splitext(urllib.parse.urlparse(av_url).path)[1] or ".jpg"
        av = d / f"avatar{ext}"
        if av.exists() or _download(av_url, av):
            avatar = av.name
    _fetch_thumbs(d, clips, prune=True)
    rec = {"user": {"userId": uid, "userName": str(u.get("userName") or name_or_id),
                    "displayName": str(u.get("displayName") or u.get("userName") or name_or_id),
                    "slogan": str(u.get("slogan") or ""), "clipCount": int(u.get("submissions") or 0),
                    "avatar": avatar, "followers": int(u.get("followers") or 0)},
           "clips": clips, "fetched": int(time.time()), "query": username_from(name_or_id),
           "complete": complete}
    _write_rec(d, rec)
    return rec


def _read_rec(d: Path) -> "dict | None":
    try:
        return json.loads((d / "profile.json").read_text())
    except (OSError, ValueError):
        return None


def _write_rec(d: Path, rec: dict) -> None:
    rec = {k: v for k, v in rec.items() if not k.startswith("_")}
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "profile.json.part"
    tmp.write_text(json.dumps(rec))
    os.replace(tmp, d / "profile.json")


def _fetch_thumbs(d: Path, clips: list, prune: bool = False) -> None:
    keep = set()
    (d / "thumbs").mkdir(parents=True, exist_ok=True)
    for c in clips:
        if not c.get("id"):
            continue
        t = d / "thumbs" / f"{c['id']}.jpg"
        keep.add(t.name)
        if not t.exists():
            _download(c.get("thumb_url", ""), t)
    if prune:
        for old in (d / "thumbs").glob("*.jpg"):
            if old.name not in keep:
                try:
                    old.unlink()
                except OSError:
                    pass


def load_more(name_or_id: str, count: int = PAGE) -> int:
    """Load as You Scroll: the next `count` clips of a cached profile (after
    the ones already loaded) into its cache. Returns how many were new (0 =
    nothing more, and the profile is marked complete)."""
    rec = cached(name_or_id)
    if rec is None:
        rec = sync_profile(name_or_id, PAGE, merge=True)
        return len(rec["clips"])
    if rec.get("complete"):
        return 0
    d = Path(rec["_dir"])
    uid = str(rec["user"]["userId"])
    have = {c.get("id") for c in rec.get("clips") or []}
    page = get("content", {"userId": uid, "privacy": 0, "limit": count, "offset": len(have),
                           "sortDirection": "DESC"})
    page = page if isinstance(page, list) else []
    new = [r for r in (_clip_record(c) for c in page) if r["id"] and r["id"] not in have]
    _fetch_thumbs(d, new)
    rec["clips"] = list(rec.get("clips") or []) + new
    if len(page) < count:
        rec["complete"] = True
    _write_rec(d, rec)
    return len(new)


def cached(name_or_id: str) -> "dict | None":
    """The cached record for a profile (by the name/link it was added with)."""
    q = username_from(name_or_id).lower()
    if not q or not CACHE_DIR.is_dir():
        return None
    for d in CACHE_DIR.iterdir():
        try:
            rec = json.loads((d / "profile.json").read_text())
        except (OSError, ValueError):
            continue
        u = rec.get("user") or {}
        if q in (str(rec.get("query", "")).lower(), str(u.get("userName", "")).lower(), str(u.get("userId", ""))):
            rec["_dir"] = str(d)
            return rec
    return None


def is_stale(rec: "dict | None") -> bool:
    if not rec:
        return True
    now = time.time()
    if now - rec.get("fetched", 0) > STALE_AFTER:
        return True
    # a video link that's about to run out (the newest page: older scrolled-in
    # pages get theirs again when played -- fresh_url)
    exp = [c["expires"] for c in (rec.get("clips") or [])[:PAGE] if c.get("url") and c.get("expires")]
    return bool(exp) and min(exp) / 1000 - now < 10 * 60


def load_friend(name_or_id: str, is_me: bool = False, error: str = ""):
    """The cached profile as a friends.Friend (None if never fetched)."""
    from .friends import Friend, FriendClip
    rec = cached(name_or_id)
    if rec is None:
        return None
    d = Path(rec["_dir"])
    u = rec.get("user") or {}
    clips = []
    for i, c in enumerate(rec.get("clips") or []):
        thumb = d / "thumbs" / f"{c.get('id')}.jpg"
        created = ""
        if c.get("created"):
            try:
                created = datetime.fromtimestamp(c["created"] / 1000).isoformat(timespec="seconds")
            except (OverflowError, OSError, ValueError):
                created = ""
        clips.append(FriendClip(
            id=i, title=c.get("title", ""), description=c.get("description", ""),
            path=Path(c.get("page") or ""), overlay_dir=None, project=None,
            thumb=thumb if thumb.exists() else None, duration=c.get("duration"), created_at=created,
            tags=list(c.get("tags") or []), favorite=False, size=0,
            source="medal", url=c.get("url", ""), page=c.get("page", ""), login=bool(c.get("login")),
            expires=int(c.get("expires") or 0), medal_id=str(c.get("id", ""))))
    avatar = d / u["avatar"] if u.get("avatar") and (d / u["avatar"]).exists() else None
    n = int(u.get("clipCount") or 0)
    desc = u.get("slogan") or ""
    return Friend(id=f"medal:{u.get('userId')}", dir=d, name=u.get("displayName") or u.get("userName") or "",
                  description=desc, avatar=avatar,
                  updated=str(rec.get("fetched", "")), clips=clips, is_me=is_me,
                  source="medal", medal_name=str(u.get("userName") or ""), medal_total=n,
                  medal_error=error, medal_url=profile_url(u.get("userName") or u.get("userId")))


def fresh_url(clip) -> str:
    """A clip's video link, fetched again if it has run out (links expire
    after some hours). "" if it can't be played without signing in."""
    if clip.login:
        return ""
    if clip.url and clip.expires / 1000 - time.time() > 60:
        return clip.url
    # refresh the profile it came from
    for d in CACHE_DIR.iterdir() if CACHE_DIR.is_dir() else []:
        try:
            rec = json.loads((d / "profile.json").read_text())
        except (OSError, ValueError):
            continue
        ids = [c.get("id") for c in rec.get("clips") or []]
        if clip.medal_id in ids:
            # fetch down to that clip again (pages of the newest, merged in)
            upto = ids.index(clip.medal_id) + 1
            limit = ((upto + PAGE - 1) // PAGE) * PAGE
            rec = sync_profile(rec["user"]["userId"], limit, merge=True)
            for c in rec["clips"]:
                if c["id"] == clip.medal_id:
                    return c["url"]
    return clip.url


def download_clip(clip, dst: Path) -> Path:
    """The clip's .mp4 into dst (for Save to My Library)."""
    url = fresh_url(clip)
    if not url:
        raise MedalError("Medal only plays this clip for signed-in viewers.")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": SITE + "/"})
    tmp = dst.with_suffix(dst.suffix + ".part")
    try:
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        os.replace(tmp, dst)
    except (urllib.error.URLError, OSError) as e:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise MedalError(f"Download failed ({getattr(e, 'reason', e)}).") from e
    return dst


def profiles(settings=None) -> "list[tuple[str, bool]]":
    """The Medal profiles to show: (name/link, is_me), you first."""
    f = (settings or config_module.load_readonly()).friends
    out = []
    if f.medal_me.strip():
        out.append((f.medal_me.strip(), True))
    seen = {username_from(f.medal_me).lower()} if f.medal_me.strip() else set()
    for line in (f.medal_friends or "").splitlines():
        n = username_from(line)
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append((line.strip(), False))
    return out
