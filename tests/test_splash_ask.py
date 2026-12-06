"""The carry-over question is asked on the loading card, not in a box."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QLabel, QPushButton  # noqa: E402

from farmbot import splash  # noqa: E402


def _when_asking(words: str, before_click=None, timeout: float = 5.0) -> None:
    """Wait until the loading card is showing ``words`` (and its labels), run
    ``before_click`` if given, then click the button."""
    deadline = time.monotonic() + timeout

    def poll() -> None:
        card = splash._splash
        if card is not None and card.asking:
            buttons = [b for b in card.findChildren(QPushButton) if b.text() == words and b.isVisible()]
            if buttons:
                if before_click is not None:
                    before_click(card)
                buttons[0].click()
                return
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {words!r} on the loading card")
        QTimer.singleShot(5, poll)

    QTimer.singleShot(5, poll)


def test_no_card_asks_nothing(monkeypatch):
    monkeypatch.setattr(splash, "_splash", None)
    assert splash.ask("Bring them over?", ["Yes", "No"]) is None


def test_the_card_asks_takes_the_click_and_goes_back_to_loading():
    card = splash.show()
    assert card is not None
    seen = {}

    def look(c):
        seen["texts"] = [label.text() for label in c.findChildren(QLabel) if label.isVisible()]
        seen["click_through"] = bool(c.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        seen["asking"] = c.asking

    try:
        _when_asking("Start fresh", before_click=look)
        assert splash.ask("Your farms are in another folder. Bring them over?",
                          ["Bring them over", "Start fresh"], detail=r"C:\old\COCFARM") == 1
        assert seen == {"texts": ["Your farms are in another folder. Bring them over?", r"C:\old\COCFARM"],
                        "click_through": False, "asking": True}
        # Back to the loading card: click-through again, its question gone.
        assert card.windowFlags() & Qt.WindowType.WindowTransparentForInput
        assert not card.asking and card.mask().isEmpty()
        _when_asking("Bring them over")
        assert splash.ask("Again?", ["Bring them over", "Start fresh"]) == 0
    finally:
        splash.close()
