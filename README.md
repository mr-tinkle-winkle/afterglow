# afterglow

OBS-triggered clip capture, local clip library, Medal-style editor, and
YouTube upload. This is the `mr-tinkle-winkle/afterglow` repo, structured
to match the `puppetry`/`conduit` flake pattern for inclusion in a NixOS
system flake.

## Status

Build order, in progress:

1. **Settings page + OBS-backed clip capture — done and confirmed working
   end-to-end on your and your friend's machines.**
2. **Library page — done.** **Editor page: video playback (confirmed
   working after the libmpv/locale fixes) and now the actual trim UI --
   drag handles, live scrub, Local Save / Save & Upload — done.** The
   audio graph editor (per-segment volume/mute/trim/reposition) is still
   next.
3. **YouTube upload — built** (through YouTube Studio, not the API; see "YouTube upload" below).
   Tested against a local stand-in for Studio; not yet run against the real YouTube Studio.

## Themes
Settings > Theme opens a picker with a live preview of each: Synthwave, Phosphor Terminal,
Comic Book, Blueprint, Scrapbook, Sumi Ink, Aero, Grimoire, Brutalist, Observatory, Newspaper,
Platinum 98, Channel, Fjord, Mocha, Linen, Oscilloscope (or the classic afterglow look). Each brings its own colours,
fonts, icons, words, card frames, background and animations; Scrapbook, Aero, Comic Book and Newspaper
also have a Dark mode, and Newspaper a paper texture across the whole window (Paper Texture: lined
notebook paper or grainy newsprint) with each clip on its own sheet. **Toned Down Text** keeps a
theme's look but uses plain words ("Search", "Editor"). Pick one and press **Restart to Apply**. **Theme Animations** turns the moving parts off; they also
pause by themselves whenever afterglow isn't the focused window (no cost while you're in a game).

## Settings save themselves
There's no Save button any more: every change is saved a moment after you make it. A value that
isn't valid yet (a half-typed colour, an empty clip name) waits, with the reason in the status line.

## Faster trims, and OBS's keyframe interval
Trims copy the end of a clip instead of re-encoding it (OBS records without B-frames, so that is
exact). Only the frames from the cut-in point to the next keyframe are re-encoded, with a fast
preset (those frames are under one keyframe interval, so the size cost is a few MB at most).
The keyframe interval decides how long that part is, and it is kept at 1 s automatically:
Settings > Clipping > OBS Connection > "Keep OBS's keyframe interval at 1 s automatically" (on by
default). When it changes OBS's profile a notification says so; OBS needs one restart to apply it.
With the box off, the interval is chosen by hand from the same place (Apply to OBS). Same file size
either way (OBS records at a fixed bitrate). Needs OBS's Output Mode set to Advanced.

## Setup guide
Settings > Advanced > Setup Guide (it also opens once on a new install). Lists what a working
setup needs, in order -- OBS connection, replay buffer, keyframe interval, hotkey daemon, clip
options and hotkeys, clips folder -- each checked against the current state and marked Ready or
To do, with the steps to fix it and a button to the settings it is about; then how filters, the
Library and previewer, the Advanced Editor, the input overlay and YouTube are used. "Check Again"
re-runs the checks; the guide stays open while settings are changed.

## Hotkeys
A clip hotkey fires when its last key goes down with the rest of the combo held; other keys held at
the same time (movement keys, sprint, crouch, push-to-talk) do not block it. When two registered
hotkeys are both complete (f9 and ctrl+f9 with ctrl held) the longer one fires. Keyboards that are
unplugged, reconnected or connected after login are picked up within a few seconds, without
restarting the daemon.

## Stats
Settings > Stats shows the library as tiles (clips, total length, size on disk, recent clips,
unedited / edited / favorites / uploaded, with / without a filter, the space edited clips, unedited
clips, edit backups and input overlays take), a bar per filter, per clip type and per friend, and records (longest, shortest, largest, newest, oldest clip). Each is clickable: a count or
bar opens the Library showing exactly those clips (a banner names the view; "Show all" leaves it),
a record opens that clip in the previewer.

## Library
The Library opens with its first screen already filled in (cards and thumbnails); the rest is
added underneath in the background. Afterwards it only updates what changed: editing, renaming,
tagging, favoriting, deleting or uploading a clip, or capturing a new one, rebuilds that clip's card
and nothing else -- scroll position and selection stay. Searching, filtering and sorting hide,
show and re-order the existing cards.

A clip counts as unedited until you change it: trimming, applying or removing a filter, renaming it,
editing its description or favouriting it all remove the unedited highlight (filters added
automatically at capture don't). "Mark as Unedited" in the right-click menu brings it back.

**Merge Local and Uploaded** (Settings > General > Appearance) shows every clip in one grid instead of
the Local / Uploaded pages.

Hold Ctrl and scroll over the Library (or a friend's library) to make the cards bigger or smaller;
Ctrl+0 goes back to the normal size.

**Colour Thumbnails** (Settings > General > Theme): themes that print thumbnails in black and white
(Newspaper) show them in colour instead.

**Deep Appearance** (Settings > Appearance): the fine-grained knobs (exact padding, border widths and
brightnesses, border images, icon sizes) are folded under this button; the everyday options stay on top.

**Random Theme on Launch** (Settings > General > Theme): every time afterglow opens it switches to one
of the themes you tick under **Themes…** (all of them by default), never the same one twice in a row.

**Ibibytes** (Settings > General > Appearance, on by default) shows file sizes in KiB / MiB / GiB
(1024s); turn it off for KB / MB / GB (1000s).

**Hide Filters** and **Hide Quick Action Buttons** (Settings > General > Appearance) take the filter
icons / names or the Edit / Copy / Filters / Delete buttons off Library cards (right-click a card for
everything). **Same Layout as Friends** makes Library cards the exact card a friend's library uses.

**Clip Folders**: right-click a clip > **Move to Folder** > a folder or **New Folder…** bundles clips
into one folder card at the top of the Library; click it to open the folder, **◀ All Clips** to go
back. A folder is a filter with "Clip Folder" ticked (Settings > Filters), so any filter can become
one; right-click a folder card to rename it, turn it back into a plain filter, or remove it (the
clips stay). Searching or picking a filter lists every matching clip, inside folders or not.

A clip's thumbnail can be any frame: **Mark as Thumbnail Frame** in the previewer uses the frame on
screen, **Thumbnail** in the Advanced Editor uses the frame at the playhead (of the edit, once
exported). Right-click either button to pick any image instead; right-click a card > **Reset
Thumbnail** goes back to the first frame. The chosen thumbnail is also the one offered for YouTube.

**Edit Sidebar Buttons** (Settings > General > Appearance): drag the line between two sidebar buttons
to resize them, drag a button onto another to swap them, double-click one to make it small or full size.

Whenever afterglow has to re-encode video (a Frame Perfect trim, an Advanced Editor export, combining
mixed clips, burning in the input overlay), it uses the same encoder and bitrate / quality OBS records
with, read from OBS's profile -- an AV1 setup keeps its clips AV1 at OBS's size. If that encoder doesn't
work outside OBS, the software encoder of the same codec is used. Settings > General > **Re-encode
With** shows what that means on your machine, or switches to always-H.264. If OBS records AV1 / HEVC and
some clips use another codec, Settings > Advanced > **Re-encode Library** offers to re-encode them in
place, smaller (OBS's bitrate, at most 60 % of each clip's own). For one clip, tick **Smaller File** in
the Convert window. Input overlays are stored losslessly compressed (every pixel, frame and timestamp kept, typically 1/20-1/40
of the size). Older ones can be compacted from Settings > Advanced > **Compact Input Overlays**. There too,
**Tidy Old Clips** (off by default) drops the Edit Backup of a clip that hasn't changed for a set time
(30 days by default) and cuts its overlay to the clip's length.
Set Re-encode With to **H.264 (x264)** to go back to H.264 clips (bigger, lighter to
play): new captures are H.264 again and Re-encode Library offers to turn AV1 clips back into H.264. Captures from AV1 / HEVC
recordings are cut by copying from the keyframe before the start (up to 1 s early), never re-encoded.
Select several clips (Ctrl-click them in the order you want) and right-click > **Combine Videos** to
join them end to end, in that order, into the first one. The first clip keeps its place in the Library,
gets the others' filters, and its original goes to Edit Backups (Undo Edits brings it back); the others
stay unless you tick "Delete the other clips afterwards". Clips recorded the same way are joined
without re-encoding (seconds); mixed sizes or formats are re-encoded to the first clip's size.
Right-click a clip > **Convert…** to change it to MKV or MP4: choose the format and whether the clip
itself is replaced (same filters, overlay and history) or a converted copy is added to the Library. The
video and audio are copied, not re-encoded, so it takes seconds and loses nothing; only a stream the
new format can't hold gets re-encoded (or, for subtitles in MP4, left out). **Quick Convert** does it in
one click with Settings > General > Quick Convert (MKV, replace by default).
Right-click a clip > **Open Location** shows its file in the desktop's file manager, selected (several
selected clips: all of them).

Filter icons can be auto-cropped to a circle, hexagon or squircle (Settings > Filters, per filter), or
all at once with "Crop All Filter Icons", which also gives each filter a background colour inside the
shape (automatically the opposite of the icon's most common colour). Photos fill the shape; logos with
transparency are fitted inside it.
Each filter also has a **Color** (e.g. `0, 0, 125`): every pixel's red, green and blue are multiplied
by those values / 255, so 0, 0, 125 keeps only blue at about half brightness and 255, 255, 255 leaves the
icon unchanged (empty = off; a hex code works too). **Glow...** opens Glow (the icon's bright parts,
after Color, glow in their own colours; "Glow Over the Icon", on by default, spreads it across the
icon itself too, off keeps it mostly around it) and Backglow (the icon's shape in a colour you pick, blurred,
behind it), each 0-100 %, with a live preview. Friends see your filters' colours and glows.
"Controls on the Left" (on by default) keeps each filter's buttons right after its name instead of
at the far right of a wide window.

Filters are picked in one panel everywhere (with a search box and a Default / Recently Used / Most
Common sort on top): a card's Filters button, "Filters..." in a card's
right-click menu (for one clip or every selected clip) and the previewer's Filters button. It stays
open while filters are ticked or added and closes on Done, Escape or a click elsewhere.

Storage Filters (Settings > Filters > Storage) keep clips with a given filter (or every Edited / every
Unedited clip) in a folder of their own, for example every clip tagged "Ace" in `/mnt/games/Ace Clips`. New clips are saved straight into
their folder, adding or removing a filter moves the clip to match (in the background, also across
drives), and "Move Existing Clips Now" sorts the clips already in the library. When a clip has several
such filters, the rule highest in the list wins; clips with none stay in the clips folder. Files dropped
into a rule's folder are added to the library with that filter.

Clicking a clip opens the previewer at once, with a loading indicator in the video area until the
clip's first frame is ready.

File and folder pickers (clips folder, sounds, filter icons, imports, exports) are the desktop's own
file dialog, through the XDG desktop portal on Linux (set `AFTERGLOW_NATIVE_DIALOGS=0` to keep
Qt's default platform theme instead).

## Quick Trim (the previewer's trim bar)
The bar is a row of sections, kept or cut (cut ones are hatched). **Middle-drag** across it flips
everything under the drag: footage there is cut, cut parts are restored. **Middle-click** flips the
one section under the cursor, and it melds with matching neighbours (on|off|on, middle-click the off:
one long on). **Right-drag** on a handle moves it; elsewhere in a section it moves that section's edge on
the side of the playhead you clicked (left of it: the start, right of it: the end), as the old
start/end handles did. **Ctrl+Z / Ctrl+Y** undo and redo. **Skip Cuts** (on by default) jumps over the cuts while
playing; off, everything plays. **Save Trim** writes only the kept sections, frame-exact, with a
few milliseconds of sound fade at each join so cuts don't click (Frame Perfect Accuracy = a full
re-encode instead of the fast smart export); Undo Edits restores the original. A clip with an input
overlay also gets a **Delete Overlay** button there, which removes just that clip's overlay (after a
confirmation; the video isn't touched). In the Advanced Editor, Text > **Timer** adds a running time: it counts from its **Start Here** keyframe
(or where it appears) to its **End Here** keyframe and then keeps showing the final time. Pick a format,
a value to start from, or write the text around it with `{t}` (e.g. `Time: {t}`).
The **Advanced
Editor** button takes unsaved sections along: the clip opens there already cut that way.

## Editor projects
The Advanced Editor's **Projects** tab (left of Media) holds projects: timelines of their own, built
from any clips, that live only in the editor. **New Project** makes an empty one and enters it; the
first clip added sets its size and frame rate. A project keeps its own copy of every clip added
(a reflink or hard link where the drive allows, so usually no extra space), so trimming, editing or
deleting the clip in the Library never changes the project. **Leave Project** goes back to the clip
you were editing. **Export** makes the project a clip in your Library, named after the project;
exporting again updates that clip (the previous export is kept as its edit backup). Rename it in the
editor's name box or with Rename…; Delete… removes the project and its copies, not the exported clip.

## Edit Backups
Every edited clip keeps its original in Edit Backups so "Undo Edits" can bring it back. Settings >
Advanced > **Clear Edit Backups** deletes them to free space (the edits stay); tick filters whose clips
should keep theirs. The dialog shows how much space it frees.

## Speed
Clicking a page shows it at once, with a loading spinner until it's ready; Settings builds only the
tab you're looking at first and the others right after. With **Preload Pages**
(Settings > Advanced > Performance, on by default) afterglow builds Settings, the Editor and Friends in
the background while it sits idle, so they open instantly.

Benchmarks (`tools/bench_startup.py`, `tools/bench_capture.py`, `tools/bench_export.py`) and their
before/after numbers are in HANDOFF.md. In short: the Library's thumbnails load in the background
from small files and the Settings / Editor pages are built on first use; a capture's remaining
cost is the short head re-encode and the copy; an export renders "something drawn over an
untouched clip" (a caption, a sticker) without converting the frame to RGB and back.

## Clip indicator ("the clapper")

A small on-screen indicator for clip captures, enabled by default and configured under
Settings > Clipping > Clip Indicator:

- A movie clapper (or, as the alternative style, a pair of cartoon gloves that idle, wind up, swing in and
  clasp) slides onto the screen when a clip hotkey fires, waits ready to clap, claps when OBS has saved the clip, then gives way to a
  gray loading circle until the clip is in the library. When the clip type captures an input overlay, the
  circle turns purple until the overlay has rendered. The ring pulses as each stage completes (switchable).
  A failed capture launches the clapper into the air.
- Position (any corner, edge middle or the centre, with padding), size (156 px by default), separate enter
  and exit animations, the clapper's opacity, the processing mode (loading circle, or the clapper stays),
  the circle colours and opacity, which glove ends up in front and how the gloves are drawn (Hands style:
  retro -- cream gloves, black ink, red cuffs -- by default, or cel-shaded in the theme colours), a clap sound used only for the clapper, and the screen (the one holding
  the focused window, or the primary one) are all settings, with a live preview and a Test button.
  Corner and edge positions enter and leave through the top or bottom edge where there is one; the centre
  fades by default.
- The clapper (and the cel-shaded gloves) are coloured from the afterglow theme colours by default; the retro
  gloves have their own default colours. The gloves are hand-drawn-style 2D frames traced from a 3D model of
  the clap (`tools/hands_bake/`), so the hands interlock without passing through each other. Per clip type (the "Indicator" row of
  a clip option): colours for each part, a custom icon (on the board, or on the back of the glove) and a
  clap sound.
- Style **Off** drops the clapper entirely: just the ring, from the moment the hotkey fires -- a darker gray
  ring while OBS saves the clip, which pops into the processing colour once the save is done and then
  behaves like the usual loading ring (overlay colour, pop as it finishes; a failed capture shakes it red).
  All three ring colours (saving, processing, input overlay) are settings; the clap noise isn't used (the
  clip's usual sound plays).
- Rapid repeats stack, up to five visible, with a "+N" badge beyond that.
- The clapper sits slightly tilted clockwise and bounces a little further clockwise when it claps.

Settings > Input Overlay > Render speed: the input overlay's frame rate -- up to 60 fps (default), up to
30 fps, or the clip's own. Above the limit the overlay is drawn at a whole fraction of the clip's rate
(120 -> 60, 144 -> 48), which halves or better the time a high-frame-rate clip's overlay takes; the video
itself is not affected. The overlay starts rendering while the clip is still being trimmed.

Settings > Clipping > Processing Throttle: slows afterglow's own post-capture work (trimming,
thumbnails, the input overlay render) so a running game keeps its frame rate -- Light / Medium /
Heavy (that work runs 70 % / 45 % / 20 % of the time) or Auto (backs off as CPU / GPU load rises).
While a clip is processing, clicking the clip indicator's loading circle (or the clapper, in "stays"
mode) turns throttling off for the moment, with "THROTTLING = OFF" shown above it; clicking again turns
it back on.

The indicator runs as its own small process (`afterglow-indicator`), started on demand by the daemon, the CLI
or the GUI. On Wayland it is a layer-shell overlay (the flake builds the small shim this needs); on X11 it is
an always-on-top, click-through window. Design and status: `HANDOFF.md`.

## Friends
Settings > Friends: pick a folder you and your friends sync (Syncthing, for example), your name, a
profile picture (a gif animates) and a line about you. afterglow puts your **edited** clips in your
own folder inside it (with their input overlay, Advanced Editor project and thumbnail; never the
Edit Backups original) and reads your friends' folders; the syncing itself is the sync app's job.
When the shared folder is on the same drive as your clips, clips are hard-linked (no extra space).

Once a friend's folder shows up, a **Friends** button appears in the sidebar under Library. It lists
your friends; click one to see their edited clips with their filters. Click a clip to play it (with
their input overlay; click outside it or press Escape to close); right-click for Copy, Open Location and Save to My Library. Right-click one of
their filters in the Filters menu > **Download Filter** to add it (icon, colour, category) to yours, or
pick **Download Filters…** at the bottom of that menu to tick several (or **Select All**) and download
them at once. With **Sync Downloaded Filters** (Settings > Friends, on by default), a filter you
downloaded as a new one keeps following the friend's: when they change its icon, colours, crop, glow
or category, yours changes too. A filter you already had by that name is never synced, and deleting a
downloaded filter stops syncing it.
Settings > Stats shows each friend's clips. You're at the top of the list too, showing your library
the way your friends see it. A friend's clip cards show the length, size and date, then the filters;
Settings > Friends > **Simple Friend Cards** keeps them to one short line, and **Show Filter Icons**
(off by default) adds a row of the clip's filter icons, theirs, under the title.

**Medal** (Settings > Friends > Medal; unofficial, public clips only): add your Medal profile link
and your Medal friends' (one per line, or **Add My Medal Mutuals**) and they appear in Friends with
a Medal badge -- each with their public clips, newest first: with **Load as You Scroll** (on by
default) a page of 24 at a time, the next as you scroll down; off, a set number up front (Clips per
Profile, 100 by default). Clips play
inside afterglow; right-click for Open on Medal, Copy Link and Save to My Library (downloads it,
filters "Medal" and its game). Clips Medal only plays for signed-in viewers say so and open on
medal.tv. Medal has no clips API anymore, so afterglow reads medal.tv's own web API as a logged-out
visitor; if Medal changes their site the profiles say "couldn't refresh" and keep the last clips.

Clips with the **Exclude from Friends** filter are never shared. Turn on "Exclude New Clips by Default"
to give every new clip that filter, then remove it from the clips you want to share.

With "Backup in Shared Folder" on, your settings, library and filter icons are also kept in the shared
folder's `backup` folder; on a new computer, Settings > Advanced > **Restore from Friends Backup**
brings them back, along with your edited clips.

## Copying clips

The Copy button on a Library card puts the clip on the clipboard as a file, ready to paste into a
chat app or file manager. A left click copies it as .mp4 (a renamed copy of the same file; the
"Auto Copy as MP4" setting decides this default). Right-click the button for every option:

- **Copy**: the clip's own file, as it is.
- **Copy as .mp4** (the default).
- **Copy with input overlay**: the clip with its keyboard / mouse / controller overlay drawn in,
  exactly as the previewer shows it with the overlay on, in the clip's own format.
- **Copy with input overlay as .mp4**: the same, as a real .mp4.

The overlay versions take a few seconds to render (the card shows the progress), are kept for the
next copy, and are made again only after the clip or the overlay's placement changes. They're only
offered for clips captured with an input overlay. The clip in the library is never changed.

Copied files are put on the clipboard the way a file manager does it and marked so clipboard managers
leave them alone (KDE's Klipper used to pop up "open with which player?" on every Copy).

## YouTube upload

Uploads go through YouTube Studio running inside afterglow, not the YouTube Data API: videos uploaded
through an API project that hasn't passed Google's audit are locked to private for good, which rules
out unlisted uploads.

- **Sign in once** under Settings > YouTube (Google's own sign-in page, in a window afterglow opens; it
  closes by itself once Studio opens and shows the channel name). Whichever channel Studio has selected
  is used.
- **Upload** from the Library (right-click > Upload; a multi-selection gets one dialog listing every
  clip), the video previewer's Upload button, or the Advanced Editor's Export > "Export & Upload".
  The quick dialog has everything filled in and editable: title (the clip's title), description (from an
  editable template -- by default the filters as hashtags, the clip type, the capture date / time, the
  length and the file size), playlist (from the clip type: Settings > Clipping > Clip Options >
  "YouTube playlist"), visibility (unlisted by default).
- afterglow then works Studio's upload page by itself in a hidden window -- picks the file, fills every
  field, answers "not made for kids", sets the visibility, waits for the upload to complete, presses
  Save -- at a human pace. "Stop for review before saving" leaves the last click to you.
- While it uploads and YouTube processes the video, the clip indicator shows a **red loading circle**
  (with a small play glyph). Clicking it shows that upload's Studio window. When it's done the circle
  pulses out and the upload-done sound plays.
- Once YouTube reports the upload complete and the video really plays (checked through YouTube's public
  oEmbed endpoint), the clip moves to the **Uploaded** tab and, by default, the local file goes to the
  **system trash** (recoverable; restoring it to its old place makes the clip local again). With "Delete
  the local file after uploading" off, the clip shows in both Local and Uploaded.
- **If something fails** (signed out, Studio changed, network), the circle shakes, the error sound
  plays and the Studio window opens where it stopped: finish by hand and press "I finished it here", or
  Retry / Cancel. The local file is never touched on a failure.
- **Uploaded tab:** each card shows YouTube's thumbnail (cached locally, so browsing makes no requests)
  and the visibility. Double-click plays it in-app through YouTube's embed player (Open on YouTube is
  the fallback). Right-click: Play, Open on YouTube, Edit in Studio, Rename, Copy Link, Favorite,
  Filters, Delete from YouTube (confirmed first, then done in Studio), Remove from afterglow (YouTube
  untouched).
- Renaming an uploaded clip or changing its filters asks "Also update it on YouTube?"; yes updates the
  title and the description (rebuilt from the template, so the hashtags follow the filters).
- **Upload in browser instead** (in the quick dialog): Studio's upload page opens in your browser, the
  file's folder opens, title and description are one click from the clipboard, and pasting the finished
  video's link registers it like any other upload.

The YouTube windows run in their own small process, `afterglow-youtube`, started on demand: uploads
carry on after the main window is closed, and the main window never loads the web engine (see
`HANDOFF.md`, "YouTube upload -- BUILT", for why that matters).

## This delivery: the trim UI

Built on top of the video playback from the last phase:

- **`gui/trim_timeline.py`** — a dual-handle timeline widget. Drag either
  handle to set the trim start/end; dragging live-seeks the preview to
  follow the handle (Medal-style "see where the cut lands"), and starting
  a drag pauses playback first so the live-seek feedback isn't fighting
  normal playback. Deliberately split into pure, testable pieces: the
  coordinate math (time ↔ pixel) and the actual drag-state logic are
  separate from the Qt mouse-event handlers, which are just thin wrappers
  around them. This mattered in practice -- it meant I could directly
  verify the coordinate round-tripping, drag detection, live signal
  emission, and handle-crossing protection (dragging start past end
  clamps with a minimum gap rather than letting them cross) without
  needing to fight constructing synthetic mouse events or a real display.
- **Frame Perfect Accuracy checkbox** in the Editor, per the original
  spec -- on for an exact frame-accurate trim (full re-encode), off for a
  fast keyframe-based trim. This maps directly to the `frame_perfect` flag
  `library.apply_trim()`/`editor.py` already supported from the very
  first backend delivery; the checkbox is just finally exposing it in the UI.
- **Local Save** calls the real trim pipeline and reloads both the video
  preview and the trim timeline to reflect the new (shorter) duration
  afterward. **Save & Upload** is wired up in the UI but shows "not
  implemented yet" -- same pattern as the Library's existing Upload
  action, consistent until YouTube OAuth exists.

Verified with a real trim through the full UI flow (not just the pieces
in isolation): mocked the video widget to isolate the trim/save logic
from mpv itself, dragged the end handle from 10s down to 6s, confirmed
the live label and preview-seek updated correctly during the drag, then
called Local Save and confirmed the **actual file** got trimmed to the
right length via the real backend (10s → 6.0s with Frame Perfect checked
in one test, 10s → 5.067s unchecked in another -- correctly showing the
fast-mode keyframe-snap behavior when the checkbox is off, which is
expected, not a bug). Also verified the full save → undo cycle: after
Local Save the Undo button enables and the video widget reloads; after
Undo, duration reverts to the original and the button disables again.

## Previous delivery: fixed the segfault, per a very explicit clue in your log

Your log had the fix spelled out almost literally:

```
Non-C locale detected. This is not supported.
Call 'setlocale(LC_NUMERIC, "C");' in your code.
Segmentation fault (core dumped) afterglow
```

This is a well-documented libmpv requirement, not a mystery: Qt's own
`QApplication` construction changes the process's C library locale based
on your desktop environment's settings, and if that leaves `LC_NUMERIC`
using a non-`.` decimal separator (common outside English-language
locales), libmpv's internal numeric parsing breaks badly enough to
segfault rather than just misbehave. It's documented directly in mpv's
own client API, and is a known gotcha for anything embedding libmpv --
python-mpv's own README calls it out.

**Fixed** with `locale.setlocale(locale.LC_NUMERIC, "C")` at two points,
belt-and-suspenders: immediately after `QApplication` is constructed
(`gui/main.py`, exactly where Qt's own locale change happens), and again
right before mpv itself is created (`mpv_widget.py`). Neither touches any
other locale category -- date formatting, text, etc. are untouched, only
the specific numeric-parsing setting libmpv needs.

**Honest limitation:** I attempted to reproduce the actual segfault
directly (installed a comma-decimal locale in my sandbox and forced it
active before creating an mpv instance) and couldn't trigger a crash --
which strongly suggests the actual crash happens specifically inside the
real OpenGL render path (`paintGL()`/mpv's `render()` call), which this
sandbox cannot exercise at all (confirmed earlier: `QOpenGLWidget` isn't
supported under its `offscreen` platform, full stop). So this fix is
based on very strong, directly-stated evidence from your own log rather
than something I fully reproduced and watched fail-then-pass myself --
worth knowing the difference given how many rounds this has taken.

## Previous delivery: fixed a real `nix build` failure in the python-mpv packaging

Your build log caught something I couldn't have found without an actual
Nix build: `python-mpv`'s package definition failed at
`pythonImportsCheckPhase` with

```
OSError: Cannot find libmpv in the usual places.
```

This is a different, earlier failure point than anything runtime-related
-- it happens while Nix is building the **standalone `python-mpv`
package in isolation**, before the final `afterglow` package (with its
own `postFixup` step that puts `libmpv` on `LD_LIBRARY_PATH`) exists at
all. `mpv.py`'s own module-level code calls
`ctypes.util.find_library("mpv")` the instant it's imported, and in that
isolated build sandbox, nothing had made `libmpv` reachable yet -- so the
check correctly failed at asking a question that couldn't be true yet.

**Fixed:** added `mpv-unwrapped` (confirmed to be the correct nixpkgs
attribute for `libmpv.so`) as a `buildInput` of the `python-mpv`
derivation itself, and set `LD_LIBRARY_PATH` as a plain derivation
attribute (available across every build phase unconditionally) rather
than inside a `preCheck` hook -- deliberately avoiding a timing question
I couldn't verify without a real build: `preCheck` is tied to
`checkPhase`, which is skipped when `doCheck = false` (as it is here),
and I wasn't confident that hook would even run before the *separate*
`pythonImportsCheckPhase` that actually failed.

**Also fixed while in there:** the overlay defining `obsws-python` and
`python-mpv` was relying on a `pyFinal.pkgs` backlink to reach the main
nixpkgs set from inside the Python package-set overlay, which I
introduced without being able to confirm it actually resolves on this
exact nixpkgs revision. Restructured so `pkgs` is passed in explicitly
from `mkPython` instead, removing that assumption entirely rather than
leaving an unverified guess sitting in there for the *next* build to
possibly trip over.

I verified `mpv-unwrapped` itself is a real, well-established nixpkgs
attribute (not just assumed, per the pattern that's bitten this project
before) -- but the fix as a whole is still unverified against an actual
`nix build`, same caveat as always given I don't have `nix` in my
environment. If this specific error is gone but you hit something new,
that's still forward progress -- send it over.

## Previous delivery

### Skip-trim redundancy check (as requested)

`trigger_clip()` now checks whether the raw OBS capture is already at or
under the requested clip length before trimming at all -- if so, it skips
the re-encode entirely and just renames/moves the raw file into place.
Re-encoding a file that's already the right length (or shorter) was pure
waste: slower, and a lossy re-encode generation for zero benefit. Verified
directly: a buffer shorter than the requested length now skips the trim
path completely (confirmed via logging and that no backup/temp files are
created), while a buffer longer than requested still goes through the
normal trim path correctly.

### Library: stale entries now get pruned, not just added

Added `library.prune_missing_videos()`, which removes any library entry
whose underlying file no longer exists on disk -- called automatically
whenever the Library page loads or is navigated back to. Verified with a
video added, then its file deleted outside the app, confirming the DB
entry (and its tags) disappear on the next refresh while an untouched
video is unaffected.

### Library: Rename added to the right-click menu

Straightforward addition -- but building it surfaced a real, separate bug
worth calling out: **`library.rename_video()` was silently returning the
OLD title even though the database itself was correctly updated.** Root
cause: it opened a fresh database connection to read back the row it had
just written, before the connection that made the write had committed --
so the fresh connection couldn't see it yet (SQLite connections don't see
each other's uncommitted writes, only their own). Fixed by reading the
updated row back through the *same* connection/transaction instead.
Confirmed both the returned object and the UI label now update correctly
together.

### Editor: actual video playback

This was the biggest piece. The Editor previously showed only a static
thumbnail. It now embeds a real video player with play/pause, a seek
slider, and time display, backed by `libmpv` via `python-mpv`.

**One important design decision here:** this uses mpv's OpenGL **render
API**, not the simpler window-handle ("wid") embedding most python-mpv+Qt
examples use. wid-embedding is an X11-specific mechanism -- it doesn't
work when Qt runs as a native Wayland client, and given the earlier "Qt
platform plugin" fix means this app can now actually *start* as a native
Wayland client (rather than crash before getting that far), relying on an
X11-only embedding trick would likely have just traded one Wayland
problem for another. The render API sidesteps this: mpv draws into an
OpenGL context Qt hands it, and doesn't care what's ultimately hosting
that context on either backend.

**What's tested vs. not, precisely:** the sandbox this was built in has
no display or GPU, and its `offscreen` Qt platform plugin doesn't support
`QOpenGLWidget` at all (confirmed directly, not assumed) -- so the actual
on-screen rendering in `paintGL()`/`initializeGL()` could not be
exercised end-to-end. What I *could* and did verify directly: mpv's
underlying playback control -- load, pause/play, absolute seeking,
position and duration tracking via `observe_property` -- all work
correctly, tested against a real mpv instance using its headless
`vo=null` output (which exercises every part of the control path except
the GL draw calls). Separately, all of the surrounding Qt UI logic (play/
pause button state, slider-to-position mapping, time formatting,
seek-on-release) was tested against a mocked video widget standing in for
mpv, so that logic is independent of both mpv and GL. If the video area
comes up blank on your machine while the controls otherwise behave
correctly, that narrows the problem specifically to the GL/proc-address
wiring, not the playback logic around it -- and would be useful
information either way.

`flake.nix` updated to match: `python-mpv` and `PyOpenGL` as Python
dependencies (`python-mpv` packaged inline from PyPI, same treatment as
`obsws-python`, since I couldn't confirm it's in nixpkgs either; `PyOpenGL`
does exist in nixpkgs as `pyopengl`, confirmed), plus `mpv-unwrapped` for
`libmpv.so` itself, added to `LD_LIBRARY_PATH` in the wrapper since
python-mpv loads it via ctypes at runtime rather than at Python import time.



Your logs finally gave the real answer: OBS reported
`Replay 2026-08-22 14-03-38.mkv`, but the file it had actually just
created was `Replay 2026-08-22 14-14-08.mkv` -- a completely different,
older timestamp. `GetLastReplayBufferReplay` was returning **stale
state** from a previous save, not the one just requested. Our code then
correctly (if confusingly) reported that stale file as "never appeared on
disk" -- because it hadn't just appeared; it had already been consumed
and moved into the Clips folder by an earlier successful capture, so at
that point it genuinely didn't exist under that name anymore. Every
"fix" up to now was correctly handling a file we were never going to find,
because we were asking OBS the wrong question.

**Implemented exactly the redesign you proposed:** stop trusting
`GetLastReplayBufferReplay`'s reported path at all. Instead:

1. Query OBS's actual output directory directly (`GetRecordDirectory` --
   a proper, purpose-built request for this, rather than trying to infer
   a directory from an unreliable path).
2. Snapshot the directory's contents *before* requesting the save.
3. Request the save, then watch for whichever new file(s) actually show
   up -- ground truth from the filesystem itself, not a websocket
   response that's proven to lag behind reality.
4. If a `.mkv` and a remuxed `.mp4` both appear (OBS's "Automatically
   Remux to mp4"), prefer the `.mp4` as the real target, matching what
   you asked for -- and delete the unused sibling immediately, rather
   than guessing at sibling filenames later based on suffix-swapping.
5. Wait for the target file's size to stop changing before treating it
   as finished, same as before.

One real bug found and fixed *while building this*: my first version
detected the `.mkv` the instant it appeared and immediately started
treating it as "the" file, before the `.mp4` remux -- created moments
later, not simultaneously -- had a chance to show up. Caught this via a
timed simulation where the `.mkv` and `.mp4` appear roughly a second
apart, confirmed the bug, and fixed it with a short grace period after
the first new file appears, to let a near-simultaneous sibling catch up
before committing to a target.

Verified with direct tests: (1) a stale pre-existing file in the
directory correctly ignored, a `.mkv`+`.mp4` pair appearing about a
second apart correctly resolved to the `.mp4`, with the unused `.mkv`
cleaned up; (2) a single file with no remux sibling handled correctly;
(3) the genuine "nothing ever appears" case still fails with a clear
error; (4) the full `trigger_clip()` pipeline end-to-end, confirming OBS's
directory is left completely clean afterward.

## Previous delivery: ruled out one theory, found no smoking gun, added real visibility instead

Still no sound, no trim, clip lands in OBS's own Replay folder (not
afterglow's Clips folder) -- confirmed via your answers that this isn't
OBS's own native hotkey duplicating the save (it's only bound in
afterglow), which means our own `save_replay_buffer()` is failing on
every single attempt, silently, before ever reaching the sound step.

I had a specific, testable hypothesis: that I'd used the wrong attribute
name (`saved_replay_path`) for reading OBS's websocket response, which
would fail silently every time (Python's `getattr(..., default)` doesn't
raise on a wrong name, it just returns the default) regardless of OBS
successfully doing its own save. **I checked this directly** by pulling
apart the actual installed `obsws-python` library's response-conversion
code and confirming `savedReplayPath` → `saved_replay_path` is exactly
right. Ruling this out is worth stating plainly rather than silently
moving on -- it means the bug is genuinely somewhere else, not this.

Since I don't have your actual error message to work from this round (no
fresh logs were shared), I'm not going to guess at a specific fix blind
again. Instead:

- **Much more generous timeouts.** The wait for OBS to report the saved
  path went from 5s → 20s; the wait for the file to exist and stabilize
  on disk went from 15s → 30s. If a real, longer/higher-resolution replay
  buffer genuinely takes OBS longer to process than my conservative
  synthetic-test-based estimates, this alone may fix it.
- **Real progress logging**, not just failure messages. `save_replay_buffer()`
  now logs each stage as it happens: the save request being sent, each
  polling attempt for OBS to report a path (roughly every 2s while
  waiting), the path once reported, and the file-stabilization wait.
  Verified this logging actually fires correctly against the real method
  body (not a stubbed-out version). **Also fixed a gap that would have
  made this pointless for direct diagnosis:** `afterglow-cli` never
  configured logging output at all, so these new messages would have been
  silent when running `afterglow-cli trigger --name X` -- the exact
  command I'd suggest for isolating this. Fixed.

**What I need from you now:** run `afterglow-cli trigger --name <your
clip config>` directly (not through the daemon -- this shows the logging
immediately in your terminal rather than needing `journalctl`), and send
me everything it prints. With the logging above, this should show
exactly which stage it's stuck or failing on, rather than me continuing
to guess between several plausible-but-unconfirmed causes.

## Previous delivery: the real performance bug, plus a hang safety net

Your description this time -- one button works (slowly, ~20s), then
that exact button goes dead, then a *different* button works once and
also goes dead -- pointed away from a per-capture correctness bug (which
was already re-checked and held up) and toward the single shared worker
thread that all captures funnel through getting permanently stuck. Found
two real, compounding problems and fixed both.

### The actual reason captures were slow: decoding the entire file from frame 0, every time

Frame-perfect mode's `-ss` placement (after `-i`, for accuracy) means
ffmpeg decodes from the very start of the file up through the target
point, discarding everything before it. For a short synthetic test clip
this is barely noticeable -- but I benchmarked it against a more
realistic 1080p60 file and it took **27.5 seconds** to trim the last 5
seconds off a 30-second clip. For a real OBS replay buffer (often 60-120+
seconds, at real gameplay resolution/bitrate), this scales up
significantly, and gets *worse* the shorter your configured clip length
is relative to the buffer -- you're decoding almost the entire buffer
just to keep the last few seconds of it.

Fixed with the standard two-stage technique: a fast input-side seek
lands on the nearest keyframe at or before the target (cheap, no
decoding), then a small residual seek decodes just the short remaining
gap for exact accuracy -- instead of decoding from frame 0 every time.
Also switched the automatic pipeline's encode preset from `medium` to
`veryfast` (manual Editor exports, once built, will still default to
`medium` where quality-per-size matters more than speed). Measured
directly on the same realistic test file: **27.5s → 11.2s, ~59% faster**,
with duration still exactly correct. The improvement scales further with
a longer real buffer relative to a short clip length -- which is exactly
the common case.

This alone should explain most of the ~20s wait, and likely explains why
a second hotkey press while the first was still processing looked like
"nothing happened" -- it just meant it was queued.

### The actual reason things went permanently dead: no timeout on a stuck capture

All captures run through a single serialized worker (intentional --
avoids two hotkeys racing to talk to OBS's replay buffer at the same
time), but there was no upper bound on how long the worker would wait for
one capture before moving to the next. If any single capture ever
genuinely hangs -- an OBS websocket call that never returns, an ffmpeg
process that never exits -- every future hotkey press queues up behind
it and never runs, with no error, no crash, nothing: exactly "it just
stopped working," for every button, permanently.

Fixed: the worker now gives each capture up to 120 seconds (generous --
well beyond even a slow real capture) before logging a clear error and
moving on to the next queued press, rather than waiting forever. Verified
directly: simulated a capture that hangs indefinitely, confirmed a
second, different capture queued shortly after still gets processed
instead of waiting on the first forever.

**Worth knowing about the tradeoff here:** if the timeout does trigger,
the "only one OBS conversation at a time" guarantee is briefly given up
in exchange for not permanently bricking hotkeys -- a rare stuck capture
could in principle overlap with the next one's OBS calls. Given the
timeout is generous and this only matters in the genuine-hang case (which
should now be rare with the speed fix above), that's a reasonable trade,
but flagging it as an intentional decision rather than an oversight.

## Previous delivery: redesigned capture sequencing, per your proposal

Trimming stopped working again after some back-to-back testing and a
`pkill`/restart, and stayed broken even after a clean daemon restart --
which pointed away from stale process state and toward something in the
pipeline's own sequencing/robustness. Reproducing OBS's actual internal
behavior (its replay buffer is a concatenation of ring-buffer segments,
which can leave discontinuous timestamps) didn't reveal a correctness bug
in the existing frame-perfect trim -- but the redesign you proposed
directly addresses the real gaps regardless: not waiting for OBS's own
post-save bookkeeping to finish, not verifying the trim actually did what
it was supposed to, and not cleaning up OBS's own leftover files.

Implemented exactly as you described:

1. **Save order changed.** Sound now plays immediately once OBS confirms
   the raw file exists and is done being written -- before the slower
   trim/re-encode step, not buried after it. Verified directly: the sound
   callback now fires measurably before `trigger_clip()` returns, not at
   the very end.
2. **Added a settle delay** (2s default, `POST_SAVE_SETTLE_SECONDS` in
   `clips.py`) after the raw file looks stable, before starting the trim
   -- a defensive buffer for OBS still finishing internal work (e.g. its
   own "Automatically Remux to mp4" setting, which runs as a separate step
   after the replay file itself is written and can produce a second file
   we didn't ask for).
3. **Added a duration sanity check.** After trimming, the actual duration
   is now compared against what was requested (within 1.5s tolerance) --
   if it's off, `trigger_clip()` now raises a clear `ClipError` and
   *leaves the raw OBS file in place for inspection* instead of silently
   moving a wrong-length clip into your library. This is the single
   biggest change: "clipped but didn't trim" can no longer happen
   silently, regardless of what causes a bad trim in the future --
   verified directly by forcing a no-op trim and confirming it now raises
   instead of passing through.
4. **Cleans up OBS's own leftover files.** If OBS's "Automatically Remux
   to mp4" setting produces a sibling file (e.g. reports the `.mkv` but
   also independently creates a same-named `.mp4`), that sibling is now
   deleted once we've extracted what we need -- verified directly with a
   simulated sibling remux file, confirmed removed after a successful
   capture.
5. **Filenames are now just the timestamp** (e.g. `2026-08-22_01-21-01.mkv`),
   not prefixed with the clip config's name -- the config's name still
   appears in the video's *title* in the library, this only changes what
   the file itself is called on disk, matching what you asked for.

All five verified together in one integration test: a fake OBS producing
both a raw file and a simulated remux sibling, confirming the correct
call order, correct final filename/title, correct duration, and both the
original file *and* the sibling fully cleaned up from OBS's folder
afterward.

## Previous delivery: hotkeys work now, but captured clips weren't trimmed

Your `debug-listen` run confirmed key detection, matching, and the
capture pipeline all work correctly now. "It clipped but didn't trim" was
a real, separate, fourth bug -- found and fixed.

### Root cause: fast trim mode silently fails on sparse-keyframe files

`trigger_clip()`'s automatic trim step used fast/keyframe-seek mode
(stream-copy, no re-encode) rather than frame-perfect mode. Fast mode
seeks to the nearest keyframe *at or before* the requested start time --
which works fine when keyframes are frequent, but OBS's replay buffer
output can have a keyframe interval larger than the requested clip
length, depending on encoder settings. In the worst case (effectively one
keyframe near the very start of the saved segment), fast mode can't seek
forward at all: it snaps back to that single keyframe regardless of what
start time was actually requested, handing back the *entire* raw buffer
with zero trim applied -- silently, no error, exactly matching what you
saw.

I reproduced this directly: generated a 20s test file with only one
keyframe (mirroring a sparse-keyframe OBS-style recording), requested the
last 5 seconds via the exact logic `trigger_clip()` uses, and confirmed
fast mode returned the full 20s untouched.

**Fixed:** trigger-time trims now always use frame-perfect mode (full
re-encode) instead of fast mode. This is a real behavior change, not just
a bug fix -- fast mode's speed advantage isn't worth it here, since
whether it actually cuts anything at all depends on OBS's keyframe
interval, which is outside this app's control. The entire point of
automatic capture is reliably getting the requested length; frame-perfect
guarantees that regardless of OBS's encoder settings, at the cost of a
short re-encode per capture (a few seconds on modern hardware for a
typical short clip). `frame_perfect` remains available as an explicit
opt-in for the manual Editor (still to be built) for precise custom-range
trims, but is no longer something the automatic pipeline can silently get
wrong.

Verified with the same reproduction case (sparse-keyframe 20s file,
requesting the last 5s): frame-perfect mode now correctly returns exactly
5.00s. Also re-ran the full `trigger_clip()` pipeline end-to-end with a
fake OBS producing that same sparse-keyframe file, confirming the
complete capture → trim → library-registration flow now produces the
correct duration.

## Previous delivery: a real diagnostic tool, since guessing further isn't working

Two rounds of fixes (the mute-key tuple crash, the OBS file-timing race)
and hotkeys still do nothing. Both of those were real, confirmed bugs --
but "still broken after two confirmed fixes" means I'm out of things I
can find by re-reading the code without seeing what's actually happening
on your hardware. Rather than guess at a third bug, I've added a tool
that answers the actual question directly:

```
afterglow-cli debug-listen
```

This bypasses hotkey combo matching, the daemon, clip configs, OBS --
everything -- and just prints every raw keyboard event it sees, live,
until you Ctrl+C. Run it, then press your configured hotkey (and a few
other random keys too, for comparison). One of a few things will happen:

- **Nothing prints at all, for any key.** This means the app genuinely
  can't see your keyboard's input events -- almost certainly a
  `/dev/input` permissions problem. It'll also print
  `No keyboard devices found` up front with specific guidance (check
  `groups` includes `input`; remember group membership only applies after
  a fresh login, not just a rebuild).
- **Other keys print, but nothing happens for your specific hotkey's
  keys.** This would be unusual, but would point at something specific to
  those particular keys/that device.
- **Everything prints, including your hotkey's keys, with sensible-looking
  names** (e.g. `raw='KEY_LEFTCTRL'`, `display='ctrl'`). This means event
  delivery is fine, and the bug is specifically in combo registration or
  matching -- at which point the next step is checking that the *exact*
  hotkey string saved in your clip config matches what's printing here
  (case matters is handled, but e.g. a leftover typo or unexpected key
  name wouldn't).
- **Something prints, but the raw key names look unusual** (not the usual
  `KEY_*` format) -- worth flagging specifically, since you're on a
  Wooting 80HE, and some analog/gaming keyboards can behave unusually at
  the evdev level compared to a standard keyboard depending on what mode
  they're in.

Please run this and send me what it prints when you press your hotkey --
that tells us which of the above we're actually dealing with, rather than
me guessing at a third fix blind.

## Previous delivery: mute-key crash and OBS timing bug

Your `journalctl` output pinned down the real bug directly, and the
`afterglow-cli trigger` error confirmed your own diagnosis of a second,
separate one. Both fixed and verified:

### Bug: evdev's mute key crashed the hotkey listener permanently

```
AttributeError: 'tuple' object has no attribute 'startswith'
```

Root cause, confirmed directly: evdev's own keycode reverse-mapping isn't
consistently `str`/`list` -- some key codes resolve to a `tuple` instead.
Code 113 (mute) is one of them: it maps to
`('KEY_MIN_INTERESTING', 'KEY_MUTE')`. My code only checked for `list`,
not `tuple`, so a tuple went straight into `.startswith()` and raised.

Mute is an extremely easy key to hit by accident (volume rocker, media
keys, a stray keypress), which is exactly why this crashed within seconds
of the daemon starting in your logs. Worse: the reader thread for that
keyboard device died **permanently** when this happened -- the daemon
kept running (which is why `systemctl status` showed "active"), but that
device's hotkey detection was dead for the rest of the daemon's life,
with no visible symptom besides "the hotkey does nothing."

Fixed two ways:
1. `_display_name()` now handles `tuple` as well as `list`, at the source.
2. **More importantly:** the per-event processing in the reader thread is
   now wrapped in its own try/except that logs and continues, rather than
   letting any single malformed event kill the thread forever. This is
   the actual structural fix -- it means no *future* unexpected evdev
   quirk (and there may be others; evdev's keycode tables are large and
   not something I can exhaustively audit from here) can silently kill
   hotkey detection again the same way.

Verified directly: reproduced the exact tuple (`('KEY_MIN_INTERESTING', 'KEY_MUTE')`)
using evdev's own event categorization for the real mute keycode, fed it
through `_display_name()` and `ComboStateMachine.key_down()`, confirmed
both handle it without raising (this is now a permanent regression test
in `hotkeys.py`'s `__main__` block).

### Bug: OBS's reported replay file was checked before it finished writing

Your diagnosis was exactly right. `save_replay_buffer()` asks OBS for the
path it just saved to, then checked `path.exists()` **once, immediately**.
But OBS can report the destination path before the file is actually done
being written/remuxed to disk -- so on a slightly slower disk or a larger
buffer, the file legitimately doesn't exist yet at the moment we check,
even though OBS did fire the save correctly (matching what you saw: OBS's
replay buffer visibly triggered, but our own code errored out before ever
reaching the trim/sound/library-registration steps -- which is also why
that particular clip ended up untrimmed and silent: our pipeline never
got that far).

Fixed: now waits up to 15s for the file to (a) exist and (b) have a
stable size across two consecutive checks (not still growing), instead of
one immediate check. Verified directly with a simulated OBS that reports
the path immediately but doesn't actually finish writing the file until
1.6s later -- confirmed `save_replay_buffer()` now waits and succeeds
instead of failing immediately. Also verified the genuine-failure path
still raises a clear error (using the real 15s timeout) when a file
truly never appears at all.

## Previous delivery: "Could not load the Qt platform plugin"

Root cause, from the error text itself: *"From 6.5.0, xcb-cursor0 or
libxcb-cursor0 is needed to load the Qt xcb platform plugin"* is Qt's own
built-in message for that exact version threshold -- so updating Plasma
to unstable also bumped the Qt version afterglow gets built against
(since afterglow's flake follows your system's `nixpkgs` input, a system
update rebuilds it against the new revision too). Both the wayland *and*
xcb plugins were failing to load for the same underlying reason: on
NixOS, a binary only gets the exact runtime library closure its
derivation explicitly declares -- unlike a traditional distro, it doesn't
matter that Plasma itself already has `libxcb-cursor` on the system
somewhere; afterglow's own build never declared it as a dependency, so
its isolated closure didn't have it.

This is a known gotcha specifically with `buildPythonApplication` for
PySide6/PyQt apps on Nix: it doesn't automatically get the Qt runtime
wrapping (`QT_PLUGIN_PATH`, `LD_LIBRARY_PATH` for Qt's shared libs) that
native Qt packages get via `wrapQtAppsHook` -- that has to be wired up
explicitly.

**Fixed in `flake.nix`:** added `qt6.wrapQtAppsHook` and explicit
`qt6.qtbase` / `qt6.qtwayland` / `xcb-util-cursor` build inputs, and the
package's `postFixup` now calls `wrapQtApp` on each entry-point script
before layering the existing PATH wrapping on top. (`wrapQtAppsHook`'s
automatic detection only reliably wraps ELF binaries, not the
text/shebang scripts `buildPythonApplication` generates for
`console_scripts` -- so `wrapQtApp` is called explicitly rather than
relying on auto-wrap picking them up.) Also applied the same fix to
`devShells.default` for `nix develop`.

**Important: this is not a platform-selection fix, and doesn't hardcode
anything DE- or version-specific.** Qt still auto-detects xcb vs. wayland
at runtime from the session's `XDG_SESSION_TYPE`/`WAYLAND_DISPLAY`, the
same as any other Qt application -- this fix only makes sure that
whichever one it picks can actually load its own dependencies. That's
exactly why it should work unmodified for your friends on older Plasma
versions too: it's fixing library resolution, not choosing a backend.

**Still unverified against a real build** (no `nix` in my environment, as
before) -- I'm confident in this being the standard, correct nixpkgs
pattern for this exact class of error, but "the standard pattern" and "a
successful build on your exact nixpkgs revision" aren't the same
guarantee. If it still fails after rebuilding, the error message will be
different from this one (a missing-attribute error at evaluation time
would mean something in `qt6.*` doesn't exist under that name in your
pinned nixpkgs revision, vs. the same runtime plugin error would mean the
wrapping still isn't reaching the binary correctly) -- paste me whichever
you get.

## Earlier delivery: sound-playback and permission diagnostics

Two real bugs found and fixed, plus better diagnostics for whatever's
still wrong on your specific system (I can't see your logs from here, so
some of this is "here's how to find out" rather than "here's the fix"):

### Bug #1 (likely root cause): a sound-playback failure silently killed the whole capture

`play_sound()` shelled out to `paplay` unconditionally. Two problems:
- `paplay` traditionally ships in the **`pulseaudio`** package, not
  `pipewire` itself, even on a PipeWire-based audio stack -- and
  `flake.nix`'s `postFixup` only ever put `ffmpeg` and `pipewire` on the
  wrapped daemon's PATH. `pulseaudio` was never on PATH at all, so
  `paplay` would never have been found.
- Worse: that call was unguarded. `subprocess.Popen(["paplay", ...])`
  raising `FileNotFoundError` propagated straight up through
  `trigger_clip()` -- **before** the clip got registered in the library.
  So a hotkey press would: successfully talk to OBS, successfully trim,
  successfully move the file into your clips folder... and then die on
  the sound step, meaning the clip never made it into the library DB at
  all, despite the file existing on disk. If you've been finding files in
  the clips folder that never showed up in the app, this is almost
  certainly why.

Fixed: `play_sound()` now tries `pw-play` (PipeWire's own player,
included with the `pipewire` package -- no Pulse compat layer required)
first, falls back to `paplay`, and never raises -- a missing/broken
player now logs a warning and the capture still completes normally. Also
wrapped the call site in `trigger_clip()` with its own try/except as
defense in depth. `flake.nix` now also puts `pulseaudio` on the wrapped
PATH alongside `pipewire`/`ffmpeg`, so both players are actually available.

I verified this fix directly: simulated a PATH with `ffmpeg` but no audio
player at all, confirmed `trigger_clip()` still completes and the clip
still lands in the library (previously it wouldn't have).

### Bug #2 (possible root cause): silent crash-loop if evdev can't read /dev/input

If the daemon can't get read access to `/dev/input/event*` (e.g. this
user isn't actually in the `input` group yet), `EvdevHotkeyListener.start()`
raises -- and previously, that exception wasn't caught anywhere in
`daemon.py`'s startup path, so the whole process would crash with a bare
Python traceback. Under the systemd service's `Restart = "on-failure"`,
that means a silent crash-loop: `systemctl --user status` would show
"activating (auto-restart)" but nothing would obviously explain why
unless you went digging in `journalctl`.

Fixed: this failure now logs a specific, actionable error (checks for
`input` group membership, notes that group membership only takes effect
after a fresh login) before re-raising, so it's immediately visible in
`journalctl --user -u afterglow-daemon` rather than a bare traceback.
Also added logging of exactly which keyboard devices were found (or
permission-denied) on startup.

### How to actually diagnose what's happening on your machine

1. **Check whether the daemon is even running:**
   ```
   systemctl --user status afterglow-daemon
   ```
   If it says "activating (auto-restart)" repeatedly, it's crash-looping
   -- go to step 2. If it's not even listed, the service either wasn't
   enabled by the NixOS module (check `services.afterglow.enable = true;`
   made it into your active config) or the rebuild didn't apply it yet.

2. **Read the actual logs:**
   ```
   journalctl --user -u afterglow-daemon -e
   ```
   With this delivery's fixes, a permission problem now shows a clear
   `FAILED TO START HOTKEY LISTENER` message instead of a bare traceback.
   If you see that, confirm with `groups` that `input` is actually listed
   -- and if you only just rebuilt with the module enabled, **log out and
   back in** (group membership doesn't apply to already-running sessions),
   then `systemctl --user restart afterglow-daemon`.

3. **Bypass hotkeys entirely to isolate the problem** -- this tells you
   whether the *capture pipeline* works at all, independent of hotkey
   detection:
   ```
   afterglow-cli trigger --name <your clip config name>
   ```
   If this works (produces a clip, shows up in the Library), the problem
   is specifically in hotkey detection (permissions, device discovery, or
   the combo not matching). If this *also* fails, the problem is
   somewhere in the OBS/trim/sound pipeline itself, and the error message
   from this command will say where.

4. **Run the daemon in the foreground** to watch it live while you press
   the hotkey:
   ```
   systemctl --user stop afterglow-daemon
   afterglow-daemon
   ```
   You should see `Discovered N usable keyboard device(s): [...]` on
   startup. If N is 0, or if you see permission-denied warnings, that
   confirms the `/dev/input` access problem. Press your configured hotkey
   -- you should see `Hotkey fired: '<name>' -- capturing clip...` in the
   log. If nothing prints at all when you press it, the combo isn't
   matching what was actually registered -- double check the exact combo
   shown in `Active hotkeys: [...]` against what you're pressing.



Three things, in response to real feedback from running the app:

### 1. Fixed a crash: recording a hotkey aborted the app

`QThread: Destroyed while thread '' is still running` / `Aborted (core
dumped)`. Real bug in `gui/hotkey_record_dialog.py`: the recording
QThread was signaled to stop but the dialog moved on (`accept()`/
`reject()`) without actually waiting for it to finish first, so Qt tore
down a still-running QThread object and aborted the process. Fixed by
blocking on `self._thread.wait()` after every `stop()` call before the
dialog proceeds.

While in there, also fixed a related resource leak: the evdev reader
threads used `device.read_loop()`, which blocks until the *next* key
event before it can even check whether it's been asked to stop -- so
repeatedly opening/closing the hotkey-record dialog would pile up reader
threads that only exited whenever some unrelated future keypress happened
to occur on that device. Rewrote it with a `select()`-based read with a
timeout so reader threads notice `stop()` within ~0.2s regardless of
whether a key was pressed.

### 2. Added a `.desktop` entry + icon set so the app shows up in search

Nothing was missing on your end -- `buildPythonApplication` only installs
the Python package by default, not XDG application/icon data, and I
hadn't added any. Now included:

- `data/applications/afterglow.desktop`
- `data/icons/hicolor/{16,22,24,32,48,64,128,256,512}/apps/afterglow.png`,
  generated from the two images you sent (the "small" master for the
  smaller icon-theme sizes, the "large" master for the bigger ones --
  both were 1024x1024 source files, resized down with Lanczos)
- `flake.nix`'s package build now has a `postInstall` step that installs
  both into `$out/share/...`
- the GUI itself also sets its window icon at runtime (`QIcon.fromTheme`,
  falling back to a repo-relative dev path if run outside the Nix
  package), so it shows correctly in the taskbar/alt-tab too

**Note for after you rebuild:** KDE's KRunner/app-launcher search relies
on a cache (`kbuildsycoca`) that doesn't always pick up new `.desktop`
files immediately. If it still doesn't show up in search right after
rebuilding, try logging out and back in, or running
`kbuildsycoca6 --noincremental` (or `kbuildsycoca5`, depending on your
Plasma version) manually.

### 3. Restructured the nav: Settings / Library / Editor, all live

- **Library page** (`gui/library_page.py`, `gui/video_card.py`): Local and
  Uploaded sub-tabs (built from one shared, parameterized grid widget
  rather than duplicated code, since they only differ in which videos
  they show). Each tab has a search bar (title/description substring,
  case-insensitive), a Filters dropdown (checkable list of all known
  tags, ANDed together), and a thumbnail grid. Thumbnails are the video's
  first frame via `ffmpeg` (`thumbnails.py`), cached to
  `~/.cache/afterglow/thumbnails/`, keyed by video id *and* file mtime --
  so a trim (which changes the file's mtime) automatically invalidates
  the old thumbnail without any explicit cache-clearing logic anywhere in
  the edit/undo path. Right-click a card for Edit / Upload / Delete / Add
  Filter, matching the original spec (Add Filter opens a text box with a
  filtering dropdown of existing tags, plus a "+" to add a brand new one).
  Uploaded is currently always empty (nothing has a YouTube id yet) and
  shows an empty state -- it's real, just has nothing to show until phase 3.
- **Editor page** (`gui/editor_page.py`): shows the currently-loaded
  video's info and an Undo button. Persistence works because of how
  `MainWindow` is structured, not because of any explicit save/restore
  code -- each page (`SettingsPage`, `LibraryPage`, `EditorPage`) is
  constructed exactly once in `MainWindow.__init__` and kept alive inside
  the `QStackedWidget` for the app's entire lifetime. Switching nav only
  changes which widget is *visible*; it never destroys or recreates them.
  So `EditorPage.current_video_id` just stays whatever it was set to,
  automatically, across any number of trips to Settings or Library and
  back. `load_video()` is the only place that state ever changes.
- `library.list_videos()` gained a `search` parameter (title/description
  substring match) to back the search bar.

## Layout

```
afterglow/            the installable Python package
  config.py, db.py, editor.py, library.py, clips.py, obs_client.py,
  hotkeys.py, daemon.py, cli.py, thumbnails.py
  indicator/                           the clip indicator helper process (see "Clip indicator")
  indicator_client.py                  how the daemon / CLI / GUI talk to it
  gui/
    main.py, main_window.py, settings_page.py, clip_config_row.py,
    hotkey_record_dialog.py, library_page.py, video_card.py, editor_page.py
data/
  applications/afterglow.desktop
  icons/hicolor/.../apps/afterglow.png    (generated icon set)
  icon_sources/                            (your two original master PNGs, kept for future re-generation)
pyproject.toml         package metadata + entry points
flake.nix              packages.default, devShells.default, nixosModules.default
shell.nix              legacy pip-venv dev shell (nix develop is preferred now)
```

Entry points (from `pyproject.toml`):
- `afterglow` — GUI
- `afterglow-daemon` — background hotkey/capture daemon
- `afterglow-cli` — CLI (see `afterglow/cli.py`'s docstring for commands)
- `afterglow-indicator` — the clip indicator's helper process

## Using this as a flake input

```nix
afterglow = {
    url = "github:mr-tinkle-winkle/afterglow";
    inputs.nixpkgs.follows = "nixpkgs";
};
```

```nix
inputs.afterglow.nixosModules.default
{
    services.afterglow = {
        enable = true;
        user = "mrtw";
    };
}
```

The module:
- installs the `afterglow` package system-wide (so `afterglow` /
  `afterglow-cli` are on PATH, the GUI is launchable, and it now shows up
  in the application launcher/search per the fix above)
- adds `cfg.user` to the `input` group (needed for evdev hotkey capture —
  same requirement puppetry already has for that user)
- runs `afterglow-daemon` as a **systemd user service** (`systemd.user`,
  not a system-wide service) under `default.target`, with
  `Restart = "on-failure"`

## obsws-python packaging note

`obsws-python` isn't in nixpkgs, so `flake.nix` packages it inline from
PyPI (pinned to 1.8.0, hash computed directly from the downloaded sdist).
If you ever need to bump it: download the new sdist from PyPI, and either
run `nix hash convert --hash-algo sha256 --to sri <hex-digest>` or ask me
to recompute it the way I did this one.

## What's tested vs. not

Tested directly (installed the package fresh into a clean venv and ran
against it, headless via `QT_QPA_PLATFORM=offscreen` for GUI pieces):

- The QThread crash fix -- confirmed the dialog's stop/wait sequencing is
  correct by re-running the hotkey state-machine test suite after the
  evdev read-loop rewrite (the pure-logic parts; see the caveat below for
  what's still unverified).
- Thumbnail generation + caching (including the cache-hit path).
- Library page: grid population, search filtering, tag filtering
  (including toggling a filter off again), delete via a card's context
  menu, and the empty-state label showing correctly for an empty Uploaded
  tab (verified by actually switching to that tab on-screen -- an
  `isVisible()` check on a background tab reads `False` regardless of the
  widget's own visibility flag, which tripped me up for a second before I
  confirmed it wasn't a real bug).
- Editor routing from a Library card's Edit action, and state persistence
  across navigating to other pages and back.
- Trim + Undo through the Editor page's Undo button.

**Still not testable in this sandbox (no `/dev/input`, no `nix`, no real
display):**
- The evdev fix's actual behavior on real hardware -- record a hotkey a
  few times in a row and confirm both that it no longer crashes and that
  reader threads aren't piling up (`ps -eLf | grep afterglow` thread
  count should stay flat across repeated open/close of the record dialog).
- Whether the app now actually appears in KRunner search after a rebuild
  (and whether you need the `kbuildsycoca` nudge mentioned above).
- The flake build itself, still un-`nix build`-ed for the same reason as
  last time.

