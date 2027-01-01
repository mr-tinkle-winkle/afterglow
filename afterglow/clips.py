"""
Clip options: named presets of (length_seconds, sound, hotkey), plus the
pipeline that fires when a hotkey is pressed:

    1. tell OBS to save its replay buffer -> wait for the raw file to
       actually exist and finish being written (obs_client.py identifies
       the new file by watching OBS's output directory for new entries,
       and already deletes any unused sibling -- e.g. an auto-remux
       counterpart -- as soon as it picks the one to use)
    2. play the configured feedback sound (immediate confirmation that the
       raw capture succeeded, before the slower trim/re-encode step)
    3. wait a short settle period -- OBS can still be doing internal
       bookkeeping even after the raw file's size has stabilized
    4. trim the raw file down to this clip option's configured length
       (always frame-perfect/re-encode -- see trigger_clip()'s docstring
       for why fast/keyframe mode is unsafe here)
    5. verify the trimmed duration actually matches what was requested,
       loudly, rather than silently accepting a wrong-length result
    6. move the trimmed file into the clips library folder, named by
       timestamp alone (the clip config's name still goes in the title,
       just not the filename)
    7. register the result in the library DB
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import db
from . import config as config_module
from . import autofilter
from . import keyframes
from . import overlay_support
from . import indicator_client
from .editor import TrimRequest, commit_trim, probe_duration, EditorError
from .obs_client import OBSClient, OBSError
from .library import add_video, add_tag_to_video, get_video, path_in_library, Video

# Settling the raw replay file before trimming it: OBS reports the save
# (ReplayBufferSaved) once the file is closed, so this is only a safety net
# -- wait until the file's size has stopped changing for SETTLE_STABLE_FOR
# seconds, polling every SETTLE_POLL, for at most POST_SAVE_SETTLE_SECONDS.
# (This used to be a flat 2 s sleep on every capture.)
POST_SAVE_SETTLE_SECONDS = 2.0
SETTLE_POLL = 0.02
SETTLE_STABLE_FOR = 0.06      # was 0.15: OBS reports the save after closing the file, so this is a re-check, not a wait


def _settle(path: Path, max_wait: float) -> None:
    deadline = time.monotonic() + max(0.0, max_wait)
    last, since = None, time.monotonic()
    while True:
        try:
            st = path.stat()
            cur = (st.st_size, st.st_mtime_ns)
        except OSError:
            cur = None
        now = time.monotonic()
        if cur != last:
            last, since = cur, now
        elif cur is not None and cur[0] > 0 and now - since >= SETTLE_STABLE_FOR:
            return
        if now >= deadline:
            return
        time.sleep(SETTLE_POLL)

# How far off the actual trimmed duration is allowed to be from the
# requested length before we treat it as a real failure rather than normal
# encoding rounding. Generous on purpose -- this is a last-resort sanity
# check, not a precision requirement (frame_perfect mode is already what
# gets us precision; this just catches "something went very wrong").
DURATION_TOLERANCE_SECONDS = 1.5

# How close raw_duration needs to be to the requested clip length before
# we skip trimming entirely and just move the raw capture into place.
# This covers both "exactly equal" and "raw buffer is actually shorter
# than the requested length" (trim_start would be 0 either way -- there's
# nothing to cut). Re-encoding a file that's already the right length (or
# shorter) wastes time and a generation of quality for zero benefit.
SKIP_TRIM_TOLERANCE_SECONDS = 0.2


class ClipError(RuntimeError):
    pass


@dataclass
class ClipConfig:
    id: int
    name: str
    length_seconds: int
    sound_path: str | None
    hotkey: str | None
    sort_order: int
    # Input overlay (Puppetry) -- see input_overlay.py / HANDOFF.md.
    overlay_enabled: bool = False
    overlay_pieces: list = field(default_factory=lambda: ["keyboard", "mouse"])
    overlay_visible_default: bool = True
    overlay_offset_ms: float = 0.0
    # Per-piece placement overrides for this clip type ({} = use global).
    overlay_placements: dict = field(default_factory=dict)
    # Clip indicator (the clapper) -- colours per part ({} = defaults), an optional custom
    # icon image ("" = none), and a clap sound ("" = this clip type's / the global clip sound).
    indicator_colors: dict = field(default_factory=dict)
    indicator_icon_path: str = ""
    indicator_clap_sound: str = ""
    # YouTube upload: the playlist (by name, as Studio lists it) uploads of this type go into.
    youtube_playlist: str = ""


def _json_or(text, default):
    try:
        v = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return v if isinstance(v, type(default)) else default


def _row_to_clip_config(row) -> ClipConfig:
    keys = row.keys()
    extra = {}
    if "overlay_enabled" in keys:
        extra = dict(
            overlay_enabled=bool(row["overlay_enabled"]),
            overlay_pieces=_json_or(row["overlay_pieces"], ["keyboard", "mouse"]),
            overlay_visible_default=bool(row["overlay_visible_default"]),
            overlay_offset_ms=float(row["overlay_offset_ms"] or 0.0),
            overlay_placements=_json_or(row["overlay_placements"], {}),
        )
    if "indicator_colors" in keys:
        extra.update(
            indicator_colors=_json_or(row["indicator_colors"], {}),
            indicator_icon_path=row["indicator_icon_path"] or "",
            indicator_clap_sound=row["indicator_clap_sound"] or "",
        )
    if "youtube_playlist" in keys:
        extra["youtube_playlist"] = row["youtube_playlist"] or ""
    return ClipConfig(
        id=row["id"], name=row["name"], length_seconds=row["length_seconds"],
        sound_path=row["sound_path"], hotkey=row["hotkey"], sort_order=row["sort_order"],
        **extra,
    )


# ---------------------------------------------------------------- CRUD

def create_clip_config(name: str, length_seconds: int, sound_path: str | None = None,
                        hotkey: str | None = None, **overlay_fields) -> ClipConfig:
    name = name.strip()
    if not name:
        raise ClipError("Clip config name can't be empty.")
    if length_seconds <= 0:
        raise ClipError("Clip length must be positive.")
    with db.get_conn() as conn:
        max_order = conn.execute("SELECT COALESCE(MAX(sort_order), -1) AS m FROM clip_configs").fetchone()["m"]
        try:
            cur = conn.execute(
                """INSERT INTO clip_configs (name, length_seconds, sound_path, hotkey, sort_order)
                   VALUES (?, ?, ?, ?, ?)""",
                (name, length_seconds, sound_path, hotkey, max_order + 1),
            )
        except sqlite3.IntegrityError:
            raise ClipError(
                f"A clip config named '{name}' already exists. Names must be "
                f"unique (case-insensitive) since they're used to trigger clips "
                f"by name, e.g. `trigger --name {name}`."
            )
        new_id = cur.lastrowid
    if overlay_fields:
        return update_clip_config(new_id, **overlay_fields)
    return get_clip_config(new_id)


def update_clip_config(clip_config_id: int, **fields) -> ClipConfig:
    allowed = {"name", "length_seconds", "sound_path", "hotkey", "sort_order",
               "overlay_enabled", "overlay_pieces", "overlay_visible_default",
               "overlay_offset_ms", "overlay_placements",
               "indicator_colors", "indicator_icon_path", "indicator_clap_sound",
               "youtube_playlist"}
    bad = set(fields) - allowed
    if bad:
        raise ClipError(f"Unknown fields: {bad}")
    # JSON-valued / boolean overlay columns are stored as text / ints.
    for k in ("overlay_pieces", "overlay_placements", "indicator_colors"):
        if k in fields and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k])
    for k in ("overlay_enabled", "overlay_visible_default"):
        if k in fields:
            fields[k] = int(bool(fields[k]))
    if "name" in fields:
        fields["name"] = fields["name"].strip()
        if not fields["name"]:
            raise ClipError("Clip config name can't be empty.")
    if not fields:
        return get_clip_config(clip_config_id)
    with db.get_conn() as conn:
        set_clause = ", ".join(f"{k} = ?" for k in fields)
        try:
            conn.execute(f"UPDATE clip_configs SET {set_clause} WHERE id = ?",
                         (*fields.values(), clip_config_id))
        except sqlite3.IntegrityError:
            raise ClipError(
                f"A clip config named '{fields.get('name')}' already exists. "
                f"Names must be unique (case-insensitive)."
            )
    return get_clip_config(clip_config_id)


def get_clip_config(clip_config_id: int) -> ClipConfig:
    with db.get_conn() as conn:
        row = conn.execute("SELECT * FROM clip_configs WHERE id = ?", (clip_config_id,)).fetchone()
        if row is None:
            raise ClipError(f"No clip config with id {clip_config_id}")
        return _row_to_clip_config(row)


def get_clip_config_by_name(name: str) -> ClipConfig:
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM clip_configs WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
        if row is None:
            available = [r["name"] for r in conn.execute("SELECT name FROM clip_configs ORDER BY sort_order")]
            hint = f" Available: {', '.join(available)}" if available else " No clip configs exist yet."
            raise ClipError(f"No clip config named '{name}'.{hint}")
        return _row_to_clip_config(row)


def list_clip_configs() -> list[ClipConfig]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM clip_configs ORDER BY sort_order").fetchall()
        return [_row_to_clip_config(r) for r in rows]


def delete_clip_config(clip_config_id: int) -> None:
    with db.get_conn() as conn:
        conn.execute("DELETE FROM clip_configs WHERE id = ?", (clip_config_id,))


# ---------------------------------------------------------------- sound

def play_sound(sound_path: str | None) -> None:
    """
    Fire-and-forget playback. Tries pw-play first (PipeWire's own player,
    ships directly with the `pipewire` package -- no Pulse compatibility
    layer needed), falling back to paplay (traditionally shipped by the
    `pulseaudio` package, not `pipewire` itself, despite both being
    "the PipeWire audio stack" from a user's perspective -- worth being
    explicit about since getting this wrong is exactly the kind of thing
    that silently breaks sound feedback on a real system).

    Never raises: a missing/broken audio player should degrade to "no
    sound played" rather than aborting the whole clip capture pipeline
    that called this. The caller also wraps this call in a try/except as
    defense in depth, but this function shouldn't rely on that.
    """
    if not sound_path:
        return
    p = Path(sound_path)
    if not p.exists():
        print(f"Warning: configured sound file does not exist, skipping: {p}")
        return

    for player_cmd in (["pw-play", str(p)], ["paplay", str(p)]):
        try:
            subprocess.Popen(player_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except FileNotFoundError:
            continue
    print(
        "Warning: neither pw-play nor paplay found on PATH -- no sound "
        "played. (On NixOS this usually means the `pipewire` and/or "
        "`pulseaudio` packages aren't available to this process.)"
    )


def _resolve_keyframe_sound(keyframe: str, clip_cfg: "ClipConfig", settings) -> str | None:
    """Which sound (if any) to play for a given pipeline keyframe.
    REPLAY_BUFFER_COMPLETED alone keeps its pre-Advanced-Sound fallback
    chain (per-clip-config override, then the old global default) so
    existing configs sound exactly like they did before Advanced Sound
    existed unless a person opts into the new per-keyframe setting for
    it too. The other four keyframes are pure additions with nothing to
    stay backward-compatible with."""
    if keyframe == keyframes.REPLAY_BUFFER_COMPLETED:
        # The clip indicator's clap IS this moment (OBS confirming the save): with the
        # indicator on, a clap sound set on the clip type wins, else the same chain as always
        # -- "the global clip sound". Played once, here; the indicator never plays sound itself.
        ci = getattr(settings, "clip_indicator", None)
        # (style "off" has no clapper, so no clapper noise: the clip's usual sound plays)
        clap = ((clip_cfg.indicator_clap_sound or getattr(ci, "clap_sound", ""))
                if getattr(ci, "enabled", False) and getattr(ci, "style", "") != "off" else "")
        return (
            clap
            or clip_cfg.sound_path
            or settings.advanced_sounds.get(keyframe)
            or settings.default_sound_path
            or None
        )
    return settings.advanced_sounds.get(keyframe) or None


def clap_sound_delay(settings) -> float:
    """Seconds to hold the clap sound back so it lands on the indicator's impact: the Hands style winds
    up and swings in before the hands meet; the clapper snaps shut at once."""
    ci = getattr(settings, "clip_indicator", None)
    if ci is not None and getattr(ci, "enabled", False) and getattr(ci, "style", "") == "hands":
        from .indicator import HANDS_CONTACT_MS
        return HANDS_CONTACT_MS / 1000.0
    return 0.0


def _play_keyframe_sound(keyframe: str, clip_cfg: "ClipConfig", settings) -> None:
    try:
        sound = _resolve_keyframe_sound(keyframe, clip_cfg, settings)
        delay = clap_sound_delay(settings) if keyframe == keyframes.REPLAY_BUFFER_COMPLETED else 0.0
        if sound and delay > 0:
            timer = threading.Timer(delay, play_sound, args=(sound,))
            timer.daemon = True
            timer.start()
            return
        play_sound(sound)
    except Exception as e:
        print(f"Warning: failed to play '{keyframe}' clip sound (pipeline continues): {e}")


def _play_error_sound(keyframe: str, settings) -> None:
    sound = settings.error_sounds.get(keyframe) or settings.default_error_sound_path or None
    try:
        play_sound(sound)
    except Exception as e:
        print(f"Warning: failed to play error sound for '{keyframe}': {e}")


# ---------------------------------------------------------------- input overlay capture

_OVERLAY_THREADS: "list[threading.Thread]" = []
_OVERLAY_LOCK = threading.Lock()


def wait_for_overlays(timeout: "float | None" = None) -> None:
    """Block until every background input-overlay render has finished (tests, CLI)."""
    with _OVERLAY_LOCK:
        threads = list(_OVERLAY_THREADS)
    for t in threads:
        t.join(timeout)


class _OverlayCapture:
    """The input-overlay half of one clip capture (Puppetry integration).

    Three steps, each as early as it can run:
    1. on_sent(t_save) FREEZES Puppetry's input buffer the moment the save
       request is sent (a file copy -- instant).
    2. begin_render() starts drawing the pieces as soon as the clip's length
       is known -- i.e. BEFORE the trim, in parallel with it. The render only
       needs the frozen input and the span [t_save - length, t_save], not the
       finished file. (It used to start after the clip was trimmed, moved and
       added to the library, so the whole trim was dead time for the overlay.)
       It draws only the clip's own span: rendering the whole replay length
       (aio.start_clip) took ~0.7 s per second of buffer per piece with the
       real Puppetry -- a quarter hour for a 1200 s buffer.
    3. finish() -- on its own thread once the clip is in the library -- waits
       for the pieces and writes `<clip>.input/`. If the finished clip turned
       out a different length than step 2 assumed (more than one frame), the
       pieces are drawn again for the real span, so the overlay never ends up
       out of step with the video.
    All of them swallow every failure into self.error (logged; the error
    noise plays from finish()) -- a missing overlay never costs a clip. Does
    nothing at all when the clip type has the overlay off."""

    def __init__(self, clip_cfg: "ClipConfig", settings, indicator_id: "str | None" = None):
        self.enabled = bool(clip_cfg.overlay_enabled)
        self._cfg, self._settings = clip_cfg, settings
        # The clip indicator's capture id: the purple circle stays up through this render and
        # is told how it ended (overlay_done / overlay_fail). None = no indicator.
        self.indicator_id = indicator_id
        self.error: str | None = None
        self.fps: float | None = None          # OBS's output fps (the fallback when the file can't be probed)
        self.t_save: float | None = None
        self._workdir: Path | None = None
        self._buffer: Path | None = None
        self._clip_info: "tuple | None" = None
        self._job = None                       # overlay_support.RenderJob once begin_render() has run
        self._job_dir: Path | None = None
        self._render_started: float | None = None

    def on_sent(self, t_save: float) -> None:
        if not self.enabled:
            return
        self.t_save = t_save
        try:
            import tempfile
            self._workdir = Path(tempfile.mkdtemp(prefix="afterglow_input_"))
            self._buffer = overlay_support.freeze_input(self._workdir / "inputs.jsonl")
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            print(f"Input overlay: couldn't freeze Puppetry's input buffer: {e}")

    def _pieces(self) -> list:
        return list(self._cfg.overlay_pieces) or ["keyboard", "mouse"]

    def begin_render(self, raw_path: Path, duration: float, final_path: Path) -> None:
        """Start drawing the pieces for a clip that will be `duration` seconds
        long and end up at `final_path` (which doesn't exist yet). `raw_path`
        is OBS's file, read for its frame rate only. Returns at once."""
        if not self.enabled or self._buffer is None or self.t_save is None or duration <= 0:
            return
        try:
            try:
                _d, clip_fps = overlay_support.probe_clip(raw_path)
            except Exception:  # noqa: BLE001
                clip_fps = self.fps or 60.0
            fps = overlay_support.render_fps(clip_fps, getattr(self._settings, "overlay_max_fps", 0))
            self._clip_fps = clip_fps
            # straight into `<clip>.input.new/`, next to where the clip will be: no copy
            # afterwards, and it is what tells the previewer an overlay is on its way
            dest = overlay_support.sidecar_dir(final_path)
            self._job_dir = dest.with_name(dest.name + ".new")
            shutil.rmtree(self._job_dir, ignore_errors=True)
            self._render_started = time.time()
            self._job = overlay_support.start_render(
                self._buffer, self._job_dir, self.t_save - duration, self.t_save, fps, self._pieces(),
                offset_ms=self._cfg.overlay_offset_ms)
        except Exception as e:  # noqa: BLE001 -- finish() falls back to rendering afterwards
            print(f"Input overlay: couldn't start rendering early ({e}); rendering after the clip is saved instead.")
            self._job = None

    def abandon(self) -> None:
        """The capture failed after begin_render(): let the pieces finish in the
        background and throw them away."""
        job, job_dir, workdir = self._job, self._job_dir, self._workdir
        self._job = None
        if job is None and workdir is None:
            return

        def cleanup():
            if job is not None:
                job.wait()
            if job_dir is not None:
                shutil.rmtree(job_dir, ignore_errors=True)
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)
        threading.Thread(target=cleanup, name="afterglow-input-overlay-cleanup", daemon=True).start()

    def finish_in_background(self, video_id: int, clip_path: Path, clip_cfg: "ClipConfig", settings,
                             duration: "float | None" = None):
        """finish() on its own thread (returned; None when the overlay is off).
        `duration` is the finished clip's length when the caller already knows
        it (saves a probe). If the clip is renamed while its pieces render,
        the finished sidecar follows it to the new name."""
        if not self.enabled:
            return None
        if duration is not None and duration > 0:
            self._clip_info = (duration, getattr(self, "_clip_fps", None) or self.fps or 60.0)
        else:
            try:
                self._clip_info = overlay_support.probe_clip(clip_path)   # now, before the clip can be renamed
            except Exception as e:  # noqa: BLE001 -- finish() reports it
                self.error = self.error or str(e)

        def run():
            self.finish(clip_path, clip_cfg, settings)
            if overlay_support.has_sidecar(clip_path) and not Path(clip_path).exists():
                try:
                    overlay_support.move_sidecar(clip_path, get_video(video_id).path)
                except Exception as e:  # noqa: BLE001 -- the clip was deleted meanwhile, etc.
                    print(f"Input overlay: the clip moved while rendering and the overlay couldn't follow: {e}")
                    overlay_support.delete_sidecar(clip_path)
        t = threading.Thread(target=run, name="afterglow-input-overlay", daemon=False)
        with _OVERLAY_LOCK:
            _OVERLAY_THREADS[:] = [x for x in _OVERLAY_THREADS if x.is_alive()] + [t]
        t.start()
        return t

    def _early_job_fits(self) -> bool:
        """Whether begin_render()'s pieces cover the finished clip: same length
        to within one video frame."""
        job = self._job
        if job is None or self._clip_info is None:
            return False
        duration, clip_fps = self._clip_info
        return abs(job.duration - duration) <= 1.0 / max(clip_fps or 60.0, 1.0) + 0.002

    def finish(self, clip_path: Path, clip_cfg: "ClipConfig", settings) -> None:
        if not self.enabled:
            return
        # the render gets its own timeout: past it the purple circle is told it failed
        cancel_timeout = indicator_client.arm_overlay_timeout(self.indicator_id)
        try:
            if self._buffer is None:
                raise overlay_support.OverlayError(self.error or "Puppetry's input was never frozen")
            pl = overlay_support.resolve_placements(settings.overlay_placements, clip_cfg.overlay_placements,
                                                    overlay_support.element_types())
            started = self._render_started or time.time()
            manifest = None
            if self._job is not None:
                job = self._job
                if self._early_job_fits() and Path(job.workdir) == \
                        overlay_support.sidecar_dir(clip_path).with_name(overlay_support.sidecar_dir(clip_path).name + ".new"):
                    manifest = overlay_support.install_render(
                        job, self._buffer, clip_path, clip_end=self.t_save, placements=pl,
                        visible_by_default=clip_cfg.overlay_visible_default)
                else:
                    # the clip came out a different length (or somewhere else) than assumed: draw again
                    job.wait()
                    shutil.rmtree(job.workdir, ignore_errors=True)
                    started = time.time()
                    print("Input overlay: the finished clip differs from what the early render assumed; "
                          "rendering again for the real span.")
            if manifest is None:
                manifest = overlay_support.capture_clip(
                    self._buffer, clip_path, clip_end=self.t_save,
                    pieces=self._pieces(), placements=pl,
                    offset_ms=clip_cfg.overlay_offset_ms, visible_by_default=clip_cfg.overlay_visible_default,
                    clip_info=self._clip_info, max_fps=getattr(settings, "overlay_max_fps", 0))
            print(f"Input overlay: {', '.join(manifest['pieces'])} made in {time.time() - started:.1f}s")
            _play_keyframe_sound(keyframes.INPUT_OVERLAY, clip_cfg, settings)
            if manifest.get("errors"):
                print(f"Input overlay: some pieces failed: {manifest['errors']}")
            indicator_client.emit(self.indicator_id, "overlay_done")
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
            print(f"Input overlay could not be captured (the clip was kept): {e}")
            _play_error_sound(keyframes.INPUT_OVERLAY, settings)
            overlay_support.delete_sidecar(clip_path)
            if self._job_dir is not None:
                shutil.rmtree(self._job_dir, ignore_errors=True)
            indicator_client.emit(self.indicator_id, "overlay_fail")   # the circle flashes red -- the clip itself is safe
        finally:
            cancel_timeout()
            if self._workdir is not None:
                shutil.rmtree(self._workdir, ignore_errors=True)


def _make_card_thumbnail(video_id: int, path: Path) -> None:
    def run():
        try:
            from . import thumbnails
            thumbnails.get_card_thumbnail(video_id, Path(path))
        except Exception as e:  # noqa: BLE001 -- the GUI makes it on demand anyway
            print(f"Thumbnail for the new clip couldn't be made yet: {e}")
    threading.Thread(target=run, name="afterglow-card-thumbnail", daemon=False).start()


# ---------------------------------------------------------------- trigger pipeline

_AUTO = object()


def trigger_clip(clip_config_id: int, indicator_id: "str | None | object" = _AUTO,
                 extra_tags: "list[str] | None" = None) -> Video:
    """
    The full hotkey-press pipeline. Returns the newly-created library Video.

    `indicator_id` is the clip indicator's capture id. The daemon allocates it the moment the
    hotkey is pressed (so the clapper slides on even while an earlier capture is still being
    processed) and passes it in; left at the default, this function starts the indicator itself
    (CLI / GUI triggers). None = no indicator for this capture.

    Wrapped end-to-end in a single try/except that tracks which named
    keyframe (see keyframes.py) is currently in flight and plays that
    keyframe's configured Error Noise -- falling back to the global
    default -- before re-raising, rather than nesting a separate
    try/except around each of the five stages individually.
    """
    clip_cfg = get_clip_config(clip_config_id)
    settings = config_module.load()
    try:
        from . import throttle
        throttle.ensure_running()           # this process's processing throttle (idles when off)
    except Exception as e:  # noqa: BLE001 -- never cost a clip over the throttle
        print(f"Processing throttle unavailable: {e}")
    stage = keyframes.HOTKEY_RECEIVED
    cid = indicator_client.begin(clip_config_id, settings) if indicator_id is _AUTO else indicator_id
    indicator_closed = False       # `done` / `overlay` sent: the capture is over as far as the indicator goes
    try:
        # First thing in the pipeline, before anything else has even
        # been attempted -- the practical stand-in for "the hotkey was
        # pressed", since the actual OS-level key event is caught by
        # daemon.py's listener a layer up from here, immediately calling
        # straight into this function with no other work in between.
        # HOTKEY_RECEIVED and REPLAY_BUFFER_SENT both name the ACT of
        # reaching that point (not a chunk of work that could fail on
        # its own before then), so their sound plays immediately on
        # arrival. The remaining three keyframes name something
        # completing (a save, a trim, a move+DB-write) -- for those,
        # `stage` is set BEFORE attempting the underlying work, but the
        # success sound only plays AFTER it's confirmed done, so a
        # failure during that work is correctly attributed to the
        # keyframe it belongs to instead of whichever one came earlier.
        _play_keyframe_sound(stage, clip_cfg, settings)

        # Snapshot which Auto Add Filter rules currently match right away --
        # what's open/focused at the moment the hotkey was actually pressed
        # is what matters, not several seconds later once the OBS save/trim
        # pipeline below has finished (the user may well have already
        # alt-tabbed away by then).
        # On its own thread, started NOW (so it still sees what is focused at the
        # hotkey) but no longer in front of the save request: looking up the
        # focused window / running programs takes a few to a few hundred ms,
        # and all of it used to delay OBS being asked for the replay.
        auto_tags_box: list = []

        def _collect_auto_tags():
            try:
                auto_tags_box.append(autofilter.compute_active_auto_tags(settings))
            except Exception as e:  # noqa: BLE001 -- never cost a clip over a filter rule
                print(f"Auto Add Filter rules couldn't be evaluated: {e}")
                auto_tags_box.append([])
        auto_tags_thread = threading.Thread(target=_collect_auto_tags, name="afterglow-auto-tags", daemon=True)
        auto_tags_thread.start()

        stage = keyframes.REPLAY_BUFFER_SENT
        _play_keyframe_sound(stage, clip_cfg, settings)

        stage = keyframes.REPLAY_BUFFER_COMPLETED  # set before the call: a failure inside it belongs to this keyframe
        # Input overlay (Puppetry): the job has to start the moment
        # SaveReplayBuffer is SENT -- that freezes the input and starts
        # rendering while OBS writes the file. Any failure here is
        # remembered, never raised: a missing overlay must never cost a clip.
        overlay = _OverlayCapture(clip_cfg, settings, indicator_id=cid)
        with OBSClient(settings.obs) as obs_client:
            raw_path = obs_client.save_replay_buffer(on_sent=overlay.on_sent)  # already waits for exists + size-stable
            # (after the save, not before it: this is only the overlay's fallback frame rate)
            overlay.fps = obs_client.get_fps() if clip_cfg.overlay_enabled else None
        _play_keyframe_sound(stage, clip_cfg, settings)
        indicator_client.emit(cid, "clap")      # OBS confirmed the save: the clapper claps (with the sound above)

        # Make sure OBS has really finished writing (normally instant: the
        # save event comes after the file is closed).
        _settle(raw_path, POST_SAVE_SETTLE_SECONDS)

        raw_duration = probe_duration(raw_path)
        trim_start = max(0.0, raw_duration - clip_cfg.length_seconds)
        requested_duration = raw_duration - trim_start

        stage = keyframes.TRIM_FINISHED  # set before attempting it (or the skip-branch below) for the same reason
        # Storage Filters: the clip is written straight into the folder its filters
        # pick (the Auto Add Filter result, normally ready long before OBS's save is),
        # so it never has to be moved afterwards.
        auto_tags_thread.join(timeout=10)
        auto_tag_names = list(auto_tags_box[0] if auto_tags_box else [])
        # filters asked for with the capture (cli.py trigger --filter) count too
        for extra in extra_tags or []:
            if extra.strip() and extra.strip() not in auto_tag_names:
                auto_tag_names.append(extra.strip())
        try:
            from . import storage
            clips_dir = storage.target_dir_for_tags(auto_tag_names, settings)
        except Exception as e:  # noqa: BLE001 -- never cost a clip over a storage rule
            print(f"Storage Filters couldn't be evaluated: {e}")
            clips_dir = settings.clips_path()
        try:
            clips_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            print(f"Storage folder {clips_dir} is unavailable ({e}); using the clips folder.")
            clips_dir = settings.clips_path()
            clips_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        # Filename is just the timestamp now (not prefixed with the clip
        # config's name) -- the config's name still shows up in the title
        # below, this only changes what the file on disk is called.
        final_name = f"{timestamp}{raw_path.suffix}"
        final_path = clips_dir / final_name
        # Two clips saved within the same second (fast trims make that easy)
        # would share a name: number the later one instead of colliding.
        n = 2
        while final_path.exists() or path_in_library(final_path):
            final_path = clips_dir / f"{timestamp}-{n}{raw_path.suffix}"
            n += 1
        # The clip's length is known now: the input overlay starts rendering here, alongside
        # the trim, instead of after the clip is in the library.
        overlay.begin_render(raw_path, requested_duration, final_path)
        trimmed = False
        if trim_start <= SKIP_TRIM_TOLERANCE_SECONDS:
            # The raw buffer is already at or under the requested clip length
            # -- there's nothing meaningful to cut. Skip the re-encode
            # entirely and just use the raw capture as-is, renamed into place
            # below like any other result. Saves the encode time/quality cost
            # for a trim that would have been a no-op anyway.
            print(
                f"Raw capture ({raw_duration:.2f}s) is already at or under the "
                f"requested length ({clip_cfg.length_seconds}s) -- skipping "
                f"trim, using it as-is."
            )
            actual_duration = raw_duration
        else:
            request = TrimRequest(
                video_path=raw_path, start_sec=trim_start, end_sec=raw_duration,
                # Trigger-time trims must always be frame-perfect, NOT
                # fast/keyframe-seek mode -- confirmed by direct reproduction:
                # OBS's replay buffer output can have a keyframe interval larger
                # than the requested clip length (sometimes only a single keyframe
                # near the very start of the saved segment, depending on encoder
                # settings). Fast mode snaps the start time back to the nearest
                # keyframe at-or-before the request -- if that's the file's only
                # keyframe, at time 0, you get the ENTIRE raw buffer back with no
                # trim applied at all, regardless of the requested clip length.
                # Frame-perfect is a SMART cut (editor.commit_trim / smartcut.py):
                # only the frames before the first keyframe inside the clip are
                # re-encoded, the rest is copied untouched -- a couple of seconds
                # instead of re-encoding the whole clip.
                frame_perfect=True,
                # "veryfast" for whatever does get re-encoded: speed matters more
                # here than optimal compression.
                preset="veryfast",
                # The smart cut encodes only the frames before the first keyframe
                # (under one keyframe interval). Measured on a 1440p 120 fps file:
                # 197 frames take 3.35 s at "veryfast" and 1.40 s at "ultrafast", for
                # ~12 MB more on a ~290 MB clip -- and that encode was 75% of the whole
                # time from "OBS saved the file" to "clip in the library". CRF 17
                # (was 18) makes up for ultrafast's simpler tools.
                smart_preset="ultrafast", smart_crf=17,
                # AV1 / HEVC recordings: keep OBS's encode (copy from the keyframe
                # before the start) instead of a whole-clip H.264 re-encode
                # ...unless Settings > Re-encode With is H.264 (x264): then
                # clips are H.264 as before (smoother to play, bigger)
                keyframe_copy_fallback=getattr(config_module.load_readonly(), "reencode_encoder", "obs") != "x264",
            )
            # Straight into the clips folder (no extra copy when OBS's folder
            # is on another disk); the raw file is removed only once it's done.
            commit_trim(request, has_prior_edit=False, existing_backup=None, skip_backup=True,
                        output_path=final_path, known_duration=raw_duration)
            trimmed = True

            # Verify the trim actually produced roughly the requested length,
            # loudly, rather than trusting ffmpeg's exit code alone. This is what
            # would have caught "clipped but didn't trim" as an immediate error
            # instead of a silent wrong-length file reaching the library.
            actual_duration = probe_duration(final_path)
            if abs(actual_duration - requested_duration) > DURATION_TOLERANCE_SECONDS:
                try:
                    final_path.unlink()
                except OSError:
                    pass
                raise ClipError(
                    f"Trim produced an unexpected duration: got {actual_duration:.2f}s, "
                    f"expected ~{requested_duration:.2f}s. The raw OBS file has been left "
                    f"in place at {raw_path} for inspection rather than being moved/deleted."
                )
        _play_keyframe_sound(stage, clip_cfg, settings)

        stage = keyframes.CLEANED_UP_MOVED  # set before attempting it, same reason as above
        if trimmed:
            try:
                raw_path.unlink()
            except OSError as e:
                print(f"Could not remove the raw replay file {raw_path}: {e}")
        else:
            shutil.move(str(raw_path), str(final_path))
        video = add_video(
            final_path,
            title=f"{clip_cfg.name} - {timestamp}",
            description="",
            clip_config_id=clip_cfg.id,
            duration=actual_duration,
        )
        if auto_tag_names:
            for tag_name in auto_tag_names:
                add_tag_to_video(video.id, tag_name)
            video = get_video(video.id)
        _play_keyframe_sound(stage, clip_cfg, settings)
        # The clip is in the library. With an input overlay still to render the circle turns
        # purple and keeps spinning (overlay_done / overlay_fail come from the render's thread);
        # without one the circle is done.
        indicator_client.emit(cid, "overlay" if overlay.enabled else "done")
        indicator_closed = True

        # Input overlay last, in the background: the clip is already safe in
        # the library, and rendering the pieces takes a while (about as long
        # as the clip, per piece, in parallel). Its own success/error noise.
        stage = keyframes.INPUT_OVERLAY
        overlay.finish_in_background(video.id, final_path, clip_cfg, settings, duration=actual_duration)
        # The Library card's thumbnail, made now so the GUI finds it ready (it would otherwise
        # make it itself the first time the card is shown). Off this thread: never delays the clip.
        _make_card_thumbnail(video.id, final_path)
        # A capture just proved OBS is there: make sure its keyframe interval is still 1 s
        # (a new / switched OBS profile). A few small file reads, off this thread.
        if getattr(settings.obs, "auto_keyframe_interval", True):
            from . import obs_profile
            threading.Thread(target=obs_profile.auto_apply, args=(settings,), name="afterglow-keyint",
                             daemon=True).start()

        return video
    except Exception:
        _play_error_sound(stage, settings)
        try:
            overlay.abandon()       # pieces already rendering for a clip that didn't make it
        except NameError:
            pass                    # failed before the overlay object existed
        if not indicator_closed:
            indicator_client.emit(cid, "fail")  # the clapper is launched into the air and falls offscreen
        raise


if __name__ == "__main__":
    db.init_db()
    cfg = create_clip_config(name="Ace", length_seconds=30, hotkey="ctrl+shift+f9")
    print("Created clip config:", cfg)
    print("All configs:", list_clip_configs())
    updated = update_clip_config(cfg.id, length_seconds=45, hotkey="ctrl+shift+f10")
    print("Updated:", updated)
    delete_clip_config(cfg.id)
    print("After delete:", list_clip_configs())
    print("\n(trigger_clip() needs a live OBS instance -- not exercised in this sandbox)")
