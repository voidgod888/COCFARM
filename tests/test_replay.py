"""Unit tests for farmbot.replay (rolling ring buffer, annotation overlays, ZIP export, and Bot hook)."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime

import numpy as np

from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.game import Game
from farmbot.replay import ReplayRecorder
from farmbot.vision import TemplateLibrary, Vision


def test_recorder_throttling_pruning_and_zip_export(tmp_path):
    now = [0.0]
    rec = ReplayRecorder(max_seconds=5.0, max_frames=4, min_interval=0.5, clock=lambda: now[0])

    # Empty buffer produces None without writing files.
    assert rec.save_bundle(tmp_path) is None

    frame = np.full((240, 320, 3), 60, dtype=np.uint8)
    assert rec.record_frame(frame) is True
    # Throttled within min_interval (0.5s).
    now[0] = 0.2
    assert rec.record_frame(frame) is False
    rec.record_event("status", detail="Stale")  # pruned once now=7.0 (cutoff=2.0)

    for t in (1.0, 2.0, 3.0):
        now[0] = t
        assert rec.record_frame(frame) is True
    now[0] = 3.5
    rec.record_event("tap", point=(160, 120))
    rec.record_event("slide", points=[(50, 50), (200, 150)], detail="300ms")
    rec.record_event("status", detail="Attacking")
    now[0] = 7.0
    assert rec.record_frame(frame) is True

    # t=0.0 and t=1.0 are pruned (< 7.0 - 5.0 = 2.0); remaining frames <= max_frames.
    dest = rec.save_bundle(tmp_path, reason="Deploy stalled", keep=2, now_dt=datetime(2026, 6, 1, 12, 0, 1))
    assert dest is not None and dest.is_file()
    with zipfile.ZipFile(dest) as zf:
        names = set(zf.namelist())
        assert "events.jsonl" in names
        assert "index.html" in names
        frame_entries = sorted(n for n in names if n.startswith("frames/") and n.endswith(".jpg"))
        assert len(frame_entries) == 3  # t=0.0 and t=1.0 pruned (< 7.0 - 5.0 = 2.0); t=2.0, 3.0, 7.0 remain
        html_text = zf.read("index.html").decode()
        assert "Deploy stalled" in html_text
        raw_events = [json.loads(line) for line in zf.read("events.jsonl").decode().splitlines() if line]
        assert any(e["kind"] == "status" and e["detail"] == "Attacking" for e in raw_events)
        assert not any(e.get("detail") == "Stale" for e in raw_events)

    # Verify keep pruning retains only latest `keep` archives.
    for sec in (2, 3):
        now[0] += 1.0
        rec.record_frame(frame)
        rec.save_bundle(tmp_path, reason="Again", keep=2, now_dt=datetime(2026, 6, 1, 12, 0, sec))
    zips = sorted(tmp_path.glob("replay-*.zip"))
    assert len(zips) == 2 and zips[-1].name == "replay-20260601-120003.zip"


def test_game_and_bot_error_replay_integration(tmp_path):
    screen = np.full((360, 640, 3), 80, dtype=np.uint8)

    class StubDevice:
        def __init__(self) -> None:
            self.taps: list[tuple[int, int]] = []

        def screenshot(self) -> np.ndarray:
            return screen

        def tap(self, x: int, y: int) -> None:
            self.taps.append((x, y))

        def foreground_package(self) -> str:
            return ""

    cfg = Config()
    cfg.bot.error_replay = True
    cfg.bot.error_replay_seconds = 20.0
    cfg.bot.error_screens = str(tmp_path / "errors")
    cfg.home = tmp_path

    clock_t = [100.0]
    vis = Vision(TemplateLibrary(tmp_path / "tpl"))
    game = Game(StubDevice(), vis, clock=lambda: clock_t[0])
    bot = Bot(game, cfg, now=lambda: datetime(2026, 6, 1, 12, 30, 0))
    assert game.recorder is not None

    game.refresh()
    clock_t[0] = 101.0
    game.tap(100, 150)
    bot.status("Searching for a base")
    bot._save_error_screen()

    errors_dir = tmp_path / "errors"
    assert (errors_dir / "20260601-123000.png").is_file()
    bundle = errors_dir / "replay-20260601-123000.zip"
    assert bundle.is_file()
    with zipfile.ZipFile(bundle) as zf:
        events = [json.loads(line) for line in zf.read("events.jsonl").decode().splitlines() if line]
        assert any(
            e["kind"] == "tap" and abs(e["point"][0] - 100) <= 15 and abs(e["point"][1] - 150) <= 15
            for e in events
        )
        assert any(e["kind"] == "status" and e["detail"] == "Searching for a base" for e in events)
