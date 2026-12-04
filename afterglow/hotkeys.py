"""
Global hotkey capture, evdev/uinput-style (same family of approach as the
macro daemon), so combos work regardless of window/game focus and
regardless of which desktop environment or window manager is running --
this matters since the friend group spans several different setups.

This module is split into two layers on purpose:

  - ComboStateMachine: pure logic, no I/O. Feeds it abstract key-down/up
    events, it tells you when a registered combo is "hit". Fully unit
    testable without real hardware -- this is what's tested below, since
    this sandbox has no real input devices to test the evdev layer against.

  - EvdevHotkeyListener: thin I/O wrapper that reads real keyboard devices
    via python-evdev and feeds ComboStateMachine. Not exercised in this
    sandbox (no /dev/input here) -- needs a real test on your machine.
    Requires the running user to have read access to /dev/input/event*
    (typically membership in the "input" group on NixOS -- the same
    permission the macro daemon already needs, so if that works today,
    this should too).

Combo string format: modifiers first in a fixed order, then other keys
alphabetically, lowercase, joined with "+". E.g. "ctrl+shift+f9".
Left/right variants of a modifier are treated as the same modifier
(ctrl+f9 fires whether it's left or right ctrl).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger("clipping-daemon.hotkeys")

# --------------------------------------------------------------- combo format

_MODIFIER_ORDER = ["ctrl", "shift", "alt", "meta"]

_MODIFIER_KEY_MAP = {
    "KEY_LEFTCTRL": "ctrl", "KEY_RIGHTCTRL": "ctrl",
    "KEY_LEFTSHIFT": "shift", "KEY_RIGHTSHIFT": "shift",
    "KEY_LEFTALT": "alt", "KEY_RIGHTALT": "alt",
    "KEY_LEFTMETA": "meta", "KEY_RIGHTMETA": "meta",
}


def _display_name(evdev_key_name: str | list | tuple) -> str:
    # evdev's own keycode reverse-mapping isn't consistently str/list --
    # some codes (e.g. 113, which resolves to both 'KEY_MIN_INTERESTING'
    # and 'KEY_MUTE') come back as a tuple, not a list. Mute is a key
    # that's trivially easy to hit incidentally, which is exactly what
    # crashed the reader thread in practice: this function only checked
    # for `list`, so a tuple went straight into `.startswith()` and blew
    # up. Handling both defensively here, at the source, rather than
    # trusting every caller to normalize first.
    if isinstance(evdev_key_name, (list, tuple)):
        evdev_key_name = evdev_key_name[0]
    if evdev_key_name in _MODIFIER_KEY_MAP:
        return _MODIFIER_KEY_MAP[evdev_key_name]
    name = evdev_key_name
    if name.startswith("KEY_"):
        name = name[len("KEY_"):]
    return name.lower()


def normalize_combo(evdev_key_names: set[str]) -> str:
    """
    Turn a set of raw evdev key names (e.g. {'KEY_LEFTCTRL', 'KEY_F9'})
    into the canonical display/storage string (e.g. 'ctrl+f9').
    """
    display_names = {_display_name(k) for k in evdev_key_names}
    modifiers = [m for m in _MODIFIER_ORDER if m in display_names]
    others = sorted(display_names - set(modifiers))
    return "+".join(modifiers + others)


class ComboError(ValueError):
    pass


def parse_combo(combo_str: str) -> frozenset[str]:
    """Validate + canonicalize a user-entered or stored combo string into
    a set of display-name parts, for equality comparisons."""
    if not combo_str or not combo_str.strip():
        raise ComboError("Hotkey combo can't be empty.")
    parts = frozenset(p.strip().lower() for p in combo_str.split("+") if p.strip())
    if not parts:
        raise ComboError(f"Could not parse hotkey combo: '{combo_str}'")
    return parts


# --------------------------------------------------------------- pure state machine

@dataclass
class _Registration:
    combo_parts: frozenset[str]
    callback: Callable[[], None]


class ComboStateMachine:
    """
    Pure logic: tracks which keys are currently held (by evdev key name)
    and fires a registered callback on the key-down that COMPLETES a
    registered combo: the key just pressed is part of the combo and every
    other part of it is held (not on repeat, not on every held-set change).

    Other keys being held at the same time don't matter. This used to
    require the held set to be EXACTLY the combo, which meant a clip hotkey
    did nothing while any other key was down -- W, shift to sprint, ctrl to
    crouch, a push-to-talk key: i.e. most of the time in a game. When more
    than one registered combo is complete, the one with the most keys wins
    (ctrl+f9 beats f9 when both exist and ctrl is held).
    """

    def __init__(self):
        self._held: set[str] = set()
        self._registrations: dict[str, _Registration] = {}  # combo_str -> registration
        self._lock = threading.Lock()

    def register(self, combo_str: str, callback: Callable[[], None]) -> None:
        parts = parse_combo(combo_str)
        canonical = "+".join(
            [m for m in _MODIFIER_ORDER if m in parts] + sorted(parts - set(_MODIFIER_ORDER))
        )
        with self._lock:
            self._registrations[canonical] = _Registration(parts, callback)

    def clear_registrations(self) -> None:
        with self._lock:
            self._registrations.clear()

    def registered_combos(self) -> list[str]:
        with self._lock:
            return list(self._registrations.keys())

    def key_down(self, evdev_key_name: str, is_repeat: bool = False) -> str | None:
        """
        Feed a key-down event. Returns the combo string that fired, if any,
        else None. Repeat events (holding a key) never (re)trigger.
        """
        if is_repeat:
            return None
        with self._lock:
            self._held.add(evdev_key_name)
            pressed = _display_name(evdev_key_name)
            held_display = {_display_name(k) for k in self._held}
            best = None
            for combo_str, reg in self._registrations.items():
                if pressed in reg.combo_parts and reg.combo_parts <= held_display:
                    if best is None or len(reg.combo_parts) > len(best[1].combo_parts):
                        best = (combo_str, reg)
            if best is None:
                return None
            combo_str, callback = best[0], best[1].callback
        # Fire outside the lock so a slow callback doesn't block key processing.
        threading.Thread(target=callback, daemon=True).start()
        return combo_str

    def key_up(self, evdev_key_name: str) -> None:
        with self._lock:
            self._held.discard(evdev_key_name)

    def currently_held_display(self) -> set[str]:
        with self._lock:
            return {_display_name(k) for k in self._held}

    def release_all(self, evdev_key_names) -> None:
        """Forget these keys (their device went away while they were held:
        no key-up will ever come for them)."""
        with self._lock:
            for k in evdev_key_names:
                self._held.discard(k)


# --------------------------------------------------------------- recording (for the GUI)

class ComboRecorder:
    """
    Used by the Settings GUI's 'Record' button: capture a chord as the user
    presses it, and finalize on the first key-up (the common "press the
    combo, then let go" convention). Pure logic; the GUI/daemon feeds it
    events from whichever I/O layer is available (evdev on the daemon
    side; the GUI can either run its own tiny evdev listener while
    recording, or ask the daemon to do it -- see EvdevHotkeyListener notes
    below for why the GUI needs read access to /dev/input either way).
    """

    def __init__(self):
        self._held: set[str] = set()
        self._max_held: set[str] = set()
        self._done = False

    def key_down(self, evdev_key_name: str, is_repeat: bool = False) -> None:
        if is_repeat or self._done:
            return
        self._held.add(evdev_key_name)
        self._max_held = set(self._held)  # snapshot of the fullest chord reached

    def key_up(self, evdev_key_name: str) -> str | None:
        """Returns the finalized combo string once any key is released
        after at least one key was pressed, else None (still recording)."""
        if self._done:
            return None
        self._held.discard(evdev_key_name)
        if self._max_held:
            self._done = True
            return normalize_combo(self._max_held)
        return None

    @property
    def is_done(self) -> bool:
        return self._done


class _DebugPrintAdapter:
    """
    Sink for EvdevHotkeyListener used by debug_listen() below: prints every
    raw key event as it arrives, bypassing combo matching entirely. This is
    the fastest way to answer "does anything reach the app at all, and
    what does it look like" when hotkeys silently do nothing -- it
    isolates device access and event delivery from combo-matching logic
    entirely, and from the whole daemon/OBS/trim pipeline.
    """

    def key_down(self, evdev_key_name: str, is_repeat: bool = False) -> None:
        tag = "repeat" if is_repeat else "DOWN"
        print(f"  [{tag}] raw={evdev_key_name!r}  display={_display_name(evdev_key_name)!r}")

    def key_up(self, evdev_key_name: str) -> None:
        print(f"  [UP]   raw={evdev_key_name!r}  display={_display_name(evdev_key_name)!r}")


def debug_listen() -> None:
    """
    Prints every keyboard event from every discovered device until
    Ctrl+C. No combo matching, no daemon, no OBS -- just "is this app
    seeing my keypresses at all, and what do they look like". Run this,
    then press your hotkey (and try a few other keys too) and watch what
    prints.
    """
    print("Discovering keyboard devices...")
    paths = discover_keyboard_devices()
    if not paths:
        print(
            "No keyboard devices found. This means either:\n"
            "  - this user can't read /dev/input/event* at all (check `groups`\n"
            "    includes 'input'; if you just added it, you need to log out\n"
            "    and back in for it to take effect), or\n"
            "  - no device on this system reports both KEY_A and KEY_F1\n"
            "    capability (the heuristic this app uses to recognize a\n"
            "    'real' keyboard) -- possible if a keyboard exposes itself\n"
            "    across multiple event nodes and the main one doesn't carry\n"
            "    both, which can happen with some gaming keyboards."
        )
        return

    print(f"Found {len(paths)} device(s): {paths}")
    print("Listening for key events. Press keys now (Ctrl+C to stop)...\n")

    adapter = _DebugPrintAdapter()
    listener = EvdevHotkeyListener(adapter, device_paths=paths)
    listener.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        listener.stop()
        print("\nStopped.")


class RecorderAdapter:
    """
    Lets EvdevHotkeyListener feed a ComboRecorder instead of a
    ComboStateMachine, without EvdevHotkeyListener needing to know the
    difference -- both expose key_down(name, is_repeat)/key_up(name).
    Used by the Settings GUI's 'Record Hotkey' dialog so it can reuse the
    exact same evdev I/O layer the daemon uses, rather than a second
    hand-rolled device-reading implementation.
    """

    def __init__(self, on_recorded: Callable[[str], None]):
        self._recorder = ComboRecorder()
        self._on_recorded = on_recorded
        self._fired = False

    def key_down(self, evdev_key_name: str, is_repeat: bool = False) -> None:
        self._recorder.key_down(evdev_key_name, is_repeat=is_repeat)

    def key_up(self, evdev_key_name: str) -> None:
        result = self._recorder.key_up(evdev_key_name)
        if result is not None and not self._fired:
            self._fired = True
            self._on_recorded(result)


# --------------------------------------------------------------- evdev I/O layer
# NOT exercised in this sandbox -- no /dev/input available. Small and
# direct on purpose so the only untested part is "read evdev events and
# call state_machine.key_down/key_up", which is a thin, low-risk mapping.

def _is_keyboard_device(device) -> bool:
    import evdev
    caps = device.capabilities().get(evdev.ecodes.EV_KEY, [])
    # Require presence of common alnum + function keys to filter out
    # mice/other EV_KEY devices (e.g. power buttons) that technically
    # report EV_KEY but aren't keyboards.
    has_letters = evdev.ecodes.KEY_A in caps
    has_fkeys = evdev.ecodes.KEY_F1 in caps
    return has_letters and has_fkeys


# path -> signature of input devices found NOT to be (readable) keyboards
_not_a_keyboard: dict = {}


def _device_signature(path: str):
    """Changes when the device node is replaced or its permissions change
    (a replug creates a new node: new ctime, maybe a new device number)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_rdev, st.st_ctime_ns, st.st_mode, st.st_uid, st.st_gid)


def discover_keyboard_devices(quiet: bool = False, skip=()) -> list[str]:
    """Paths of the readable keyboard devices. `skip`: paths not to open
    (already being read). quiet=True: no log lines (the periodic rescan)."""
    import evdev
    paths = evdev.list_devices()
    keyboards = []
    permission_denied_paths = []
    for path in paths:
        if path in skip:
            continue
        sig = _device_signature(path)
        if quiet and sig is not None and _not_a_keyboard.get(path) == sig:
            # already looked at and not a keyboard: don't open it again.
            # The periodic rescan opened EVERY input device (mice, pads,
            # sensors, receivers) every 3 s; opening an evdev node wakes
            # autosuspended USB devices and starts some drivers polling.
            continue
        try:
            dev = evdev.InputDevice(path)
        except PermissionError:
            permission_denied_paths.append(path)
            if sig is not None:
                _not_a_keyboard[path] = sig    # retried when the node changes (permissions, replug)
            continue
        except OSError:
            continue
        try:
            if _is_keyboard_device(dev):
                keyboards.append(path)
                _not_a_keyboard.pop(path, None)
            elif sig is not None:
                _not_a_keyboard[path] = sig
        except OSError:
            pass
        finally:
            try:
                dev.close()      # was left open: one leaked descriptor per device per call
            except Exception:  # noqa: BLE001
                pass

    if quiet:
        return keyboards
    if permission_denied_paths:
        logger.warning(
            f"Permission denied reading {len(permission_denied_paths)} input "
            f"device(s) (e.g. {permission_denied_paths[0]}) -- these were "
            f"skipped, which may mean a real keyboard was missed. This user "
            f"likely needs to be in the 'input' group."
        )
    logger.info(f"Discovered {len(keyboards)} usable keyboard device(s): {keyboards}")
    return keyboards


class EvdevHotkeyListener:
    """
    Reads all discovered keyboard devices in background threads and feeds
    a ComboStateMachine. Does NOT grab() devices -- events pass through
    normally to the rest of the system, this is passive listening only,
    which is what we want (a clip hotkey shouldn't eat the keypress from
    whatever game/app is focused).

    Keyboards come and go: unplugged and plugged back in, a wireless
    receiver reconnecting, a KVM switch, a Bluetooth keyboard that wasn't on
    when the daemon started. Devices used to be looked up once, at start;
    a reader whose device vanished simply ended, and the hotkeys stayed dead
    for that keyboard until the daemon was restarted. Now a watcher rescans
    every RESCAN_SECONDS and starts a reader for every keyboard that isn't
    being read, and a reader whose device goes away releases the keys that
    were held on it (no key-up will come) before it ends.
    """

    RESCAN_SECONDS = 3.0

    def __init__(self, state_machine: ComboStateMachine, device_paths: list[str] | None = None,
                 watch: bool = True):
        self.state_machine = state_machine
        self._device_paths = device_paths
        self._watch = watch and device_paths is None
        self._threads: list[threading.Thread] = []
        self._stop_flag = threading.Event()
        self._active: set[str] = set()
        self._active_lock = threading.Lock()

    def start(self) -> None:
        import evdev  # noqa: F401
        paths = self._device_paths or discover_keyboard_devices()
        if not paths:
            raise RuntimeError(
                "No readable keyboard devices found. Check that this user "
                "has read access to /dev/input/event* (e.g. is in the "
                "'input' group on NixOS)."
            )
        for path in paths:
            self._start_reader(path)
        if self._watch:
            t = threading.Thread(target=self._watch_loop, daemon=True, name="afterglow-hotkey-watch")
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop_flag.set()

    def active_devices(self) -> list[str]:
        with self._active_lock:
            return sorted(self._active)

    def _start_reader(self, path: str) -> bool:
        with self._active_lock:
            if path in self._active:
                return False
            self._active.add(path)
        t = threading.Thread(target=self._read_loop, args=(path,), daemon=True)
        t.start()
        self._threads = [x for x in self._threads if x.is_alive()] + [t]
        return True

    def _watch_loop(self) -> None:
        while not self._stop_flag.wait(self.RESCAN_SECONDS):
            try:
                with self._active_lock:
                    active = set(self._active)
                for path in discover_keyboard_devices(quiet=True, skip=active):
                    if self._start_reader(path):
                        logger.info(f"Keyboard connected: {path} -- hotkeys are active on it.")
            except Exception as e:  # noqa: BLE001 -- never let the watcher die
                logger.error(f"Error while looking for new keyboards: {e}")

    def _read_loop(self, path: str) -> None:
        import select
        import evdev
        from evdev import categorize, ecodes

        held: set = set()           # keys down on THIS device (released if it disappears)
        device = None
        try:
            try:
                device = evdev.InputDevice(path)
            except (PermissionError, OSError) as e:
                logger.error(f"Could not open input device {path} for reading: {e}")
                return
            while not self._stop_flag.is_set():
                # select() with a timeout, rather than device.read_loop()'s
                # unconditional blocking read, so this thread actually wakes
                # up and exits promptly on stop() even if no key is pressed
                # on this specific device in the meantime. Without this, a
                # thread blocked in read_loop() would only ever notice
                # stop() on its *next* event -- which, for the hotkey-record
                # dialog opened and closed repeatedly, meant reader threads
                # piling up for the lifetime of the process.
                try:
                    ready, _, _ = select.select([device.fd], [], [], 0.2)
                    if not ready:
                        continue
                    events = list(device.read())
                except BlockingIOError:
                    continue
                except (OSError, ValueError) as e:
                    # the device is gone (unplugged, receiver lost, suspend/resume)
                    logger.warning(f"Keyboard disconnected: {path} ({e}). Hotkeys resume on it when it is back.")
                    return
                for event in events:
                    if event.type != ecodes.EV_KEY:
                        continue
                    try:
                        key_event = categorize(event)
                        key_name = key_event.keycode
                        # evdev's keycode reverse-mapping isn't consistently
                        # str/list -- some codes (e.g. mute) come back as a
                        # tuple. _display_name() also guards against this,
                        # but normalizing here too means key_name is a
                        # predictable single string everywhere downstream.
                        if isinstance(key_name, (list, tuple)):
                            key_name = key_name[0]

                        if key_event.keystate == key_event.key_down:
                            held.add(key_name)
                            self.state_machine.key_down(key_name, is_repeat=False)
                        elif key_event.keystate == key_event.key_hold:
                            self.state_machine.key_down(key_name, is_repeat=True)
                        elif key_event.keystate == key_event.key_up:
                            held.discard(key_name)
                            self.state_machine.key_up(key_name)
                    except Exception as e:
                        # A single malformed/unexpected event must never
                        # kill this thread -- this is exactly what happened
                        # in practice: one bad event (mute key, tuple
                        # keycode bug) took down the whole reader thread
                        # for that device permanently, silently, for the
                        # rest of the daemon's life. Log and keep reading.
                        logger.error(f"Error processing input event from {path}: {e}")
                        continue
        finally:
            if held and not self._stop_flag.is_set():
                release = getattr(self.state_machine, "release_all", None)
                if release is not None:
                    try:
                        release(held)
                    except Exception:  # noqa: BLE001
                        pass
            if device is not None:
                try:
                    device.close()
                except Exception:  # noqa: BLE001
                    pass
            with self._active_lock:
                self._active.discard(path)


if __name__ == "__main__":
    # Pure-logic smoke test -- no real devices needed.
    sm = ComboStateMachine()
    fired = []
    sm.register("ctrl+shift+f9", lambda: fired.append("ace"))
    sm.register("f10", lambda: fired.append("quick"))

    print("Combo string parsing/normalization:")
    print(" ", normalize_combo({"KEY_LEFTCTRL", "KEY_LEFTSHIFT", "KEY_F9"}))
    print(" ", normalize_combo({"KEY_RIGHTCTRL", "KEY_F9", "KEY_LEFTSHIFT"}))  # different physical keys, same combo

    print("\nSimulating ctrl+shift+f9 press:")
    sm.key_down("KEY_LEFTCTRL")
    sm.key_down("KEY_LEFTSHIFT")
    sm.key_down("KEY_F9")
    time.sleep(0.05)
    print("  fired:", fired)

    print("\nHolding (repeat) should NOT refire:")
    sm.key_down("KEY_F9", is_repeat=True)
    time.sleep(0.05)
    print("  fired:", fired)

    print("\nRelease and press f10 alone:")
    sm.key_up("KEY_F9")
    sm.key_up("KEY_LEFTSHIFT")
    sm.key_up("KEY_LEFTCTRL")
    sm.key_down("KEY_F10")
    time.sleep(0.05)
    print("  fired:", fired)

    print("\nPartial combo (just ctrl+shift, no f9) should NOT fire anything:")
    fired.clear()
    sm.key_up("KEY_F10")
    sm.key_down("KEY_LEFTCTRL")
    sm.key_down("KEY_LEFTSHIFT")
    time.sleep(0.05)
    print("  fired:", fired, "(expected empty)")

    print("\nRecorder test -- press ctrl+shift+f9 then release shift first:")
    rec = ComboRecorder()
    rec.key_down("KEY_LEFTCTRL")
    rec.key_down("KEY_LEFTSHIFT")
    rec.key_down("KEY_F9")
    result = rec.key_up("KEY_LEFTSHIFT")
    print("  recorded combo:", result)

    print("\nRegression test -- evdev's mute key (code 113) resolves to a "
          "TUPLE ('KEY_MIN_INTERESTING', 'KEY_MUTE'), not a list. This "
          "crashed the reader thread permanently in practice (mute is an "
          "easy key to hit incidentally). Confirming it's handled now:")
    try:
        import evdev
        from evdev import categorize, ecodes
        mute_event = evdev.InputEvent(0, 0, ecodes.EV_KEY, ecodes.KEY_MUTE, 1)  # value=1 -> key down
        key_event = categorize(mute_event)
        raw_keycode = key_event.keycode
        print(f"  raw keycode from evdev: {raw_keycode!r} (type: {type(raw_keycode).__name__})")
        result = _display_name(raw_keycode)
        print(f"  _display_name() result: {result!r} (no crash)")

        sm2 = ComboStateMachine()
        sm2.key_down(raw_keycode)  # this used to raise AttributeError
        print("  ComboStateMachine.key_down() with tuple keycode: OK, no crash")
    except ImportError:
        print("  (evdev not installed in this environment -- skipped)")
