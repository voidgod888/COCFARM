"""Tests for farmbot.progressbase (repeating collector layouts & isometric wall grids)."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import cv2
import numpy as np

from farmbot import progressbase
from farmbot.config import Config, SearchConfig
from farmbot.tasks import search
from farmbot.tasks.search import Loot


def _collector_scene(aligned: bool = True) -> np.ndarray:
    screen = np.full((540, 960, 3), (40, 140, 50), dtype=np.uint8)
    # Magenta domes in HSV space: H ~ 155 -> BGR around (220, 40, 200)
    color = (220, 40, 200)
    if aligned:
        for r in range(2):
            for c in range(4):
                x0 = 320 + c * 32
                y0 = 210 + r * 26
                cv2.rectangle(screen, (x0, y0), (x0 + 14, y0 + 14), color, -1)
    else:
        pts = [(220, 190), (410, 210), (590, 240), (300, 340), (520, 360), (670, 310)]
        for x0, y0 in pts:
            cv2.rectangle(screen, (x0, y0), (x0 + 14, y0 + 14), color, -1)
    return screen


def _wall_grid_scene() -> np.ndarray:
    screen = np.full((540, 960, 3), (45, 130, 55), dtype=np.uint8)
    # Paint an isometric diamond block of walls repeating along (dx=8, dy=6) & (-8, 6).
    y, x = np.ogrid[150:420, 260:680]
    u = ((x - 470) * 6 + (y - 160) * 8) / 96.0
    v = (-(x - 470) * 6 + (y - 160) * 8) / 96.0
    inside = (u >= 0) & (u < 14) & (v >= 0) & (v < 14)
    tile = 130 + 95 * np.sin(2.0 * np.pi * u) * np.sin(2.0 * np.pi * v)
    patch = screen[150:420, 260:680]
    for ch, mul in ((0, 0.7), (1, 0.9), (2, 1.0)):
        patch[..., ch] = np.where(inside, np.clip(tile * mul, 0, 255).astype(np.uint8), patch[..., ch])
    return screen


def test_collector_layout_detects_aligned_grid_and_rejects_scattered():
    aligned = progressbase.score(_collector_scene(aligned=True))
    assert aligned.collector_layout is True
    assert aligned.hit is True
    assert aligned.aligned >= 5
    assert "repeating layout" in aligned.reason

    scattered = progressbase.score(_collector_scene(aligned=False))
    assert scattered.collector_layout is False
    assert scattered.hit is False


def test_wall_grid_detects_isometric_repeating_walls_and_ignores_plain_bg():
    walls = progressbase.score(_wall_grid_scene())
    assert walls.wall_grid is not None
    assert walls.hit is True
    assert "densely packed walls" in walls.reason

    plain = progressbase.score(np.full((540, 960, 3), (45, 130, 55), dtype=np.uint8))
    assert plain.wall_grid is None
    assert plain.hit is False


def test_confirm_requires_consistent_hits():
    s1 = _collector_scene(aligned=True)
    s2 = _collector_scene(aligned=True)
    assert progressbase.confirm([s1, s2], required=2) is not None

    w = _wall_grid_scene()
    plain = np.full((540, 960, 3), (45, 130, 55), dtype=np.uint8)
    assert progressbase.confirm([w, plain], required=2) is None
    assert progressbase.confirm([s1, w], required=2) is None


def test_search_judge_progress_base_override(caplog):
    game = SimpleNamespace(rng=None)
    cfg = SearchConfig(min_gold=1_000_000, min_elixir=1_000_000, min_dark=0)
    below_half = Loot(400_000, 400_000, 0)
    above_half = Loot(600_000, 600_000, 0)
    hit = progressbase.ProgressScore(cluster=1.0, blobs=8, group=8, aligned=8, wall_grid=None)

    # Below progress_base_share is never overridden even on a progress base hit.
    assert search._judge(game, 1, below_half, 1, cfg, False, None, lambda: hit, 0.5) is False

    # Disabled (progress_judge=None) never overrides.
    assert search._judge(game, 2, above_half, 1, cfg, False, None, None, 0.5) is False

    # Enabled + >= share + confirmed progress hit overrides and logs reason.
    with caplog.at_level(logging.INFO):
        assert search._judge(game, 3, above_half, 1, cfg, False, None, lambda: hit, 0.5) is True
    assert "progress base:" in caplog.text

    default_cfg = Config()
    assert default_cfg.bot.progress_base_override is False
    assert default_cfg.bot.progress_base_share == 0.5
    default_cfg.bot.progress_base_share = 1.5
    try:
        default_cfg.validate()
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
