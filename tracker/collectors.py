"""Where activity readings come from.

Collector is the interface; WindowsCollector is the real implementation.
Keeping OS calls behind this interface lets the tracker logic be tested on
any machine with FakeCollector, and makes a macOS/Linux collector a drop-in.

Privacy by design: key *identity* is never stored. The only key we look at
is whether it was Backspace/Delete, to count corrections. Nothing typed,
no window titles, no screenshots.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Protocol

MOVE_THROTTLE_SEC = 0.1  # count at most 10 mouse-move events per second


@dataclass
class Reading:
    app: str
    keys: int = 0
    backspaces: int = 0
    clicks: int = 0
    scrolls: int = 0
    moves: int = 0
    locked: bool = False


class Collector(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def read(self) -> Reading:
        """Return counts since the previous read (and reset them) plus the foreground app."""
        ...


class _Counters:
    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        self.keys = self.backspaces = self.clicks = self.scrolls = self.moves = 0
        self._last_move = 0.0

    def add(self, field: str):
        with self._lock:
            setattr(self, field, getattr(self, field) + 1)

    def add_move(self):
        now = time.monotonic()
        with self._lock:
            if now - self._last_move >= MOVE_THROTTLE_SEC:
                self.moves += 1
                self._last_move = now

    def take(self) -> tuple[int, int, int, int, int]:
        with self._lock:
            values = (self.keys, self.backspaces, self.clicks, self.scrolls, self.moves)
            self.reset()
            return values


class WindowsCollector:
    """Foreground app via the Win32 API; input counts via pynput hooks."""

    def __init__(self):
        # Imported here so the rest of the project (and tests) run on any OS.
        import psutil
        import win32gui
        import win32process
        from pynput import keyboard, mouse

        self._psutil, self._win32gui, self._win32process = psutil, win32gui, win32process
        self._counters = _Counters()
        correction_keys = {keyboard.Key.backspace, keyboard.Key.delete}

        def on_press(key):
            self._counters.add("keys")
            if key in correction_keys:
                self._counters.add("backspaces")

        self._keyboard = keyboard.Listener(on_press=on_press)
        self._mouse = mouse.Listener(
            on_move=lambda *_: self._counters.add_move(),
            on_click=lambda _x, _y, _b, pressed: self._counters.add("clicks") if pressed else None,
            on_scroll=lambda *_: self._counters.add("scrolls"),
        )

    def start(self) -> None:
        self._keyboard.start()
        self._mouse.start()

    def stop(self) -> None:
        self._keyboard.stop()
        self._mouse.stop()

    def _foreground(self) -> tuple[str, bool]:
        try:
            hwnd = self._win32gui.GetForegroundWindow()
            if not hwnd:
                return "none", True  # no foreground window: usually the lock screen
            _, pid = self._win32process.GetWindowThreadProcessId(hwnd)
            name = self._psutil.Process(pid).name()
            return name, name.lower() in ("lockapp.exe", "logonui.exe")
        except Exception:
            return "unknown", False

    def read(self) -> Reading:
        keys, backspaces, clicks, scrolls, moves = self._counters.take()
        app, locked = self._foreground()
        return Reading(app, keys, backspaces, clicks, scrolls, moves, locked)


class FakeCollector:
    """Scripted readings for tests and dry runs."""

    def __init__(self, readings: list[Reading]):
        self._readings = list(readings)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def read(self) -> Reading:
        return self._readings.pop(0) if self._readings else Reading("idle")
