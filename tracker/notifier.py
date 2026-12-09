"""Desktop notifications (Windows toast via plyer), with a safe fallback.

If plyer is missing or the OS refuses, the message is only logged: a failed
notification must never stop the tracker.

Why the pop-ups said "Python": Windows names a notification after the
process's AppUserModelID, and pythonw.exe has none of its own, so Windows
falls back to "Python". We give the process an explicit ID and register a
display name for it under HKEY_CURRENT_USER (no admin rights needed).
"""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)

APP_ID = "WorkWellness.Tracker"


def set_windows_app_identity(display_name: str, app_id: str = APP_ID) -> bool:
    """Make Windows show display_name (not "Python") on this process's notifications."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{app_id}") as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display_name)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        return True
    except Exception:
        log.exception("could not set the notification app name")
        return False


class Notifier:
    def __init__(self, app_name: str = "Work Wellness"):
        self.app_name = app_name
        set_windows_app_identity(app_name)
        try:
            from plyer import notification

            self._notification = notification
        except ImportError:
            self._notification = None
            log.warning("plyer is not installed: notifications will only be logged")

    def notify(self, title: str, message: str) -> bool:
        log.info("notify: %s | %s", title, message)
        if self._notification is None:
            return False
        try:
            # Windows balloon text is limited to ~256 characters.
            self._notification.notify(title=title[:63], message=message[:250],
                                      app_name=self.app_name, timeout=12)
            return True
        except Exception:
            log.exception("notification failed")
            return False


class MemoryNotifier:
    """Collects notifications in a list (tests)."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []

    def notify(self, title: str, message: str) -> bool:
        self.sent.append((title, message))
        return True
