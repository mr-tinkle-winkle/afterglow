"""
Quick Trim (the quick editor's trim bar, gui/preview_trim_bar.py): a clip
is a row of sections, each kept ("on") or cut ("off"). Stored as the list
of KEPT intervals [(a, b), ...] -- sorted, apart, inside [0, duration]; the
gaps between them (and before the first / after the last) are the cuts.

  invert_range(a, b)   middle-drag: everything in [a, b] flips (kept parts
                       there are cut, cut parts restored)
  invert_section(t)    middle-tap: the whole section under t flips, and so
                       melds with its neighbours (on|off|on -> one on)
  move_edge(i, t)      right-drag: an edge between two sections moves

Saving (save_sections): one start-end range goes through the plain quick
trim (library.apply_trim); several are rendered through the Advanced
Editor's export (project_for_sections: one segment per kept section, back
to back, with a few ms of sound-only fade at each join so cuts don't
click) -- frame-exact either way; "Frame Perfect" there means a full
re-encode instead of the smart, stream-copying export. The project is kept
as the clip's Advanced Editor project, so it opens with the cuts in place.
"""
from __future__ import annotations

MIN_GAP = 0.05            # seconds: shorter kept or cut sections disappear
# clip id -> unsaved sections, handed from the quick editor to the Advanced
# Editor ("Advanced Editor" button): nle/save.open_for_library_video uses them
PENDING: dict = {}
JOIN_FADE = 0.006         # seconds of sound fade on each side of a join


def normalize(keeps, duration: float) -> list:
    """Clamped, sorted, merged; no section (kept or cut) shorter than MIN_GAP
    except at the very ends (a cut can't be shorter than MIN_GAP anywhere)."""
    d = max(0.0, float(duration))
    iv = sorted((max(0.0, min(d, float(a))), max(0.0, min(d, float(b)))) for a, b in keeps)
    iv = [(a, b) for a, b in iv if b - a > 1e-9]
    merged: list = []
    for a, b in iv:
        if merged and a - merged[-1][1] < MIN_GAP:        # touching / a sliver of a cut: meld
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    merged = [(a, b) for a, b in merged if b - a >= MIN_GAP]
    # a sliver cut at either end of the clip goes too
    if merged and merged[0][0] < MIN_GAP:
        merged[0] = (0.0, merged[0][1])
    if merged and d - merged[-1][1] < MIN_GAP:
        merged[-1] = (merged[-1][0], d)
    return merged


def is_kept(keeps, t: float) -> bool:
    return any(a <= t < b for a, b in keeps)


def sections(keeps, duration: float) -> list:
    """Every section in order: (a, b, kept)."""
    out = []
    t = 0.0
    for a, b in keeps:
        if a - t > 1e-9:
            out.append((t, a, False))
        out.append((a, b, True))
        t = b
    if duration - t > 1e-9:
        out.append((t, duration, False))
    return out


def invert_range(keeps, a: float, b: float, duration: float) -> list:
    """Flip everything inside [a, b]. Returns the new kept list (the old one
    if nothing at all would be left)."""
    a, b = sorted((max(0.0, a), min(duration, b)))
    if b - a < 1e-6:
        return list(keeps)
    out = []
    for s0, s1, kept in sections(keeps, duration):
        # the part of this section outside [a, b] stays; inside flips
        for x0, x1, flip in ((s0, min(s1, a), False), (max(s0, a), min(s1, b), True), (max(s0, b), s1, False)):
            if x1 - x0 > 1e-9 and (kept != flip):
                out.append((x0, x1))
    new = normalize(out, duration)
    return new if new else list(keeps)


def section_at(keeps, t: float, duration: float) -> "tuple[float, float, bool]":
    for s in sections(keeps, duration):
        if s[0] <= t < s[1] or (t >= duration and s[1] >= duration - 1e-9):
            return s
    return (0.0, duration, True)


def invert_section(keeps, t: float, duration: float) -> list:
    """Flip the one section under t (which then melds with same-state
    neighbours: on|off|on with the off tapped -> a single on)."""
    a, b, _kept = section_at(keeps, t, duration)
    return invert_range(keeps, a, b, duration)


def edges(keeps, duration: float) -> list:
    """Every draggable edge, in order: each kept section's start and end
    (one at 0 or at the end is draggable too: dragging it inwards cuts the
    clip's start / end)."""
    out = []
    for a, b in keeps:
        out.append(a)
        out.append(b)
    return out


def move_edge(keeps, index: int, t: float, duration: float) -> list:
    """Edge `index` (of edges()) moved to t, between its neighbours. Not
    normalized (call normalize when the drag ends) so a section can be
    dragged down to nothing and back within one drag."""
    flat = edges(keeps, duration)
    if not (0 <= index < len(flat)):
        return list(keeps)
    lo = flat[index - 1] if index > 0 else 0.0
    hi = flat[index + 1] if index + 1 < len(flat) else duration
    flat[index] = max(lo, min(hi, t))
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat), 2)]


def nearest_edge(keeps, t: float, duration: float) -> int:
    flat = edges(keeps, duration)
    if not flat:
        return -1
    return min(range(len(flat)), key=lambda i: abs(flat[i] - t))


def grab_edge(keeps, t: float, playhead: float, duration: float, near: float = 0.0) -> int:
    """The edge a right-click at t grabs (index into edges()).

    An edge within `near` seconds of the click is grabbed directly. A click
    inside a kept section grabs that section's edge on the click's side of
    the playhead (the playhead held inside the section): left of it pulls
    the start in, right of it pulls the end in. A click before the first or
    after the last section moves that outer edge; one in a cut gap takes
    the gap's nearer edge."""
    flat = edges(keeps, duration)
    if not flat:
        return -1
    best = nearest_edge(keeps, t, duration)
    if near > 0 and abs(flat[best] - t) <= near:
        return best
    if t <= flat[0]:
        return 0
    if t >= flat[-1]:
        return len(flat) - 1
    for k, (a, b) in enumerate(keeps):
        if a <= t <= b:
            ph = min(max(playhead, a), b)
            return 2 * k if t < ph else 2 * k + 1
    return best


def kept_total(keeps) -> float:
    return sum(b - a for a, b in keeps)


def is_whole(keeps, duration: float) -> bool:
    return len(keeps) == 1 and keeps[0][0] <= 1e-6 and keeps[0][1] >= duration - 1e-6


# ---------------------------------------------------------------- saving

def project_for_sections(video, keeps):
    """An Advanced Editor project of the clip with only the kept sections,
    back to back (with sound fades at the joins)."""
    import copy
    from .nle import save
    project = save.new_project_for_file(str(video.path), library_video_id=video.id, output_path=str(video.path))
    track = next(t for t in project.tracks if t.segments)
    base = track.segments[0]
    track.segments = []
    t = 0.0
    n = len(keeps)
    for i, (a, b) in enumerate(keeps):
        seg = copy.deepcopy(base)
        from .nle.model import new_id
        seg.id = new_id()
        seg.start = t
        for part in seg.parts:
            part.src_in = a
            part.src_out = b
        seg.audio_fade_in = JOIN_FADE if i > 0 else 0.0
        seg.audio_fade_out = JOIN_FADE if i < n - 1 else 0.0
        track.segments.append(seg)
        t += b - a
    return project


def save_sections(video_id: int, keeps, frame_perfect: bool = False, progress=None):
    """Write the clip as only its kept sections. Returns the updated Video."""
    from . import library
    video = library.get_video(video_id)
    keeps = normalize(keeps, video.duration_sec or max(b for _a, b in keeps))
    if not keeps:
        raise ValueError("Nothing would be left of the clip.")
    if len(keeps) == 1:
        return library.apply_trim(video_id, keeps[0][0], keeps[0][1], frame_perfect=frame_perfect)
    from .nle import save
    project = project_for_sections(video, keeps)
    return save.save_library_clip(project, progress=progress, smart=not frame_perfect)
