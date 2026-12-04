"""Desktop notifications (Windows toast via plyer), with a safe fallback.

If plyer is missing or the OS refuses, the message is only logged: a failed
notification must never stop the tracker.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, app_name: str = "Work Wellness"):
        self.app_name = app_name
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
