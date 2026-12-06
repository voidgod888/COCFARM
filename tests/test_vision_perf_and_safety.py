"""Targeted unit tests for vision caching/thread-safety, redline/deployzone/text speedups,
and crop/boundary/fallback safety guards."""

from __future__ import annotations

import threading
from pathlib import Path

import cv2
import numpy as np

from farmbot import deployzone, redline, splash, vision
from farmbot.tasks import build_list, builder, clan, donate, village
from farmbot.text import Font, Glyph


def _make_template_tree(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    tpl = np.zeros((24, 24, 3), dtype=np.uint8)
    cv2.rectangle(tpl, (4, 4), (19, 19), (20, 200, 240), -1)
    cv2.imwrite(str(root / "target.png"), tpl)

    font_dir = root / "digits"
    font_dir.mkdir(exist_ok=True)
    zero = np.zeros((20, 14), dtype=np.uint8)
    cv2.rectangle(zero, (2, 2), (11, 17), 255, 2)
    cv2.imwrite(str(font_dir / "0.png"), zero)

    one = np.zeros((20, 8), dtype=np.uint8)
    cv2.rectangle(one, (3, 2), (4, 17), 255, -1)
    cv2.imwrite(str(font_dir / "1.png"), one)


def test_template_library_and_vision_are_thread_safe(tmp_path):
    _make_template_tree(tmp_path)
    lib = vision.TemplateLibrary(tmp_path)
    vis = vision.Vision(lib, default_threshold=0.8)

    screen = np.full((120, 160, 3), 15, dtype=np.uint8)
    tpl = cv2.imread(str(tmp_path / "target.png"))
    screen[30:54, 40:64] = tpl

    errors: list[BaseException] = []
    barrier = threading.Barrier(6)

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            for _ in range(5):
                matches = vis.find_all(screen, "target")
                assert len(matches) == 1
                assert abs(matches[0].x - 52) <= 1 and abs(matches[0].y - 42) <= 1
                f = vis.font("digits")
                assert len(f.glyphs) == 2
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors


def test_weak_array_caches_hit_and_invalidate_on_inplace_mutation():
    tpl = np.zeros((40, 40, 3), dtype=np.uint8)
    cv2.rectangle(tpl, (7, 7), (35, 35), (10, 120, 220), -1)
    coarse1 = vision._template_coarse(tpl)
    coarse2 = vision._template_coarse(tpl)
    assert coarse1 is coarse2
    # Mutate sampled stride pixels in place so _array_sample detects change.
    tpl[::7, ::7] = 250
    coarse3 = vision._template_coarse(tpl)
    assert coarse3 is not coarse1
    assert not np.array_equal(coarse3[0], coarse1[0])

    img = np.zeros((30, 30, 3), dtype=np.uint8)
    r1 = vision._resized(img, 0.5)
    r2 = vision._resized(img, 0.5)
    assert r1 is r2
    img[::7, ::7] = 99
    r3 = vision._resized(img, 0.5)
    assert r3 is not r1 and not np.array_equal(r3, r1)

    mask = np.zeros((20, 20), dtype=np.uint8)
    m1 = vision._mask3(mask)
    m2 = vision._mask3(mask)
    assert m1 is m2
    mask[0, 0] = 255
    m3 = vision._mask3(mask)
    assert m3 is not m1 and m3[0, 0, 0] == 255


def test_redline_and_deployzone_detect_on_synthetic_village():
    screen = np.zeros((360, 640, 3), dtype=np.uint8)
    # Bright green grass (HSV hue ~45, high S/V in BGR).
    screen[:, :] = (40, 210, 60)
    # Central non-grass base diamond/square with neutral grey buildings and red border line.
    screen[110:250, 210:430] = (140, 140, 140)
    cv2.rectangle(screen, (95, 195), (265, 445), (0, 0, 255), 3)

    r_cfg = redline.RedLineConfig()
    rl = redline.detect(screen, r_cfg)
    assert rl is None or isinstance(rl, redline.RedLine)

    z_cfg = deployzone.ZoneConfig()
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    zone_fast = deployzone.detect(screen, z_cfg)
    og1 = deployzone.open_ground(screen, z_cfg)
    og2 = deployzone.open_ground(screen, z_cfg, hsv=hsv)
    assert np.array_equal(og1, og2)
    bo1 = deployzone.base_outline(screen, z_cfg)
    bo2 = deployzone.base_outline(screen, z_cfg, hsv=hsv)
    if bo1 is None:
        assert bo2 is None
    else:
        assert bo2 is not None and np.array_equal(bo1[0], bo2[0]) and bo1[1] == bo2[1]
    assert zone_fast is None or isinstance(zone_fast, redline.RedLine)


def test_font_classify_and_in_place_glyph_mutation():
    zero = np.zeros((24, 16), dtype=np.uint8)
    cv2.rectangle(zero, (2, 2), (13, 21), 255, 2)
    one = np.zeros((24, 8), dtype=np.uint8)
    cv2.rectangle(one, (2, 2), (5, 21), 255, -1)

    font = Font([Glyph.from_mask("0", zero), Glyph.from_mask("1", one)])
    c0, s0 = font.classify(zero)
    c1, s1 = font.classify(one)
    assert c0 == "0" and s0 > 0.9
    assert c1 == "1" and s1 > 0.9

    # Add a third glyph via in-place list mutation; _compiled() must rebuild.
    plus = np.zeros((24, 18), dtype=np.uint8)
    cv2.line(plus, (9, 3), (9, 20), 255, 2)
    cv2.line(plus, (2, 11), (15, 11), 255, 2)
    font.glyphs.append(Glyph.from_mask("+", plus))
    c_plus, s_plus = font.classify(plus)
    assert c_plus == "+" and s_plus > 0.9


def test_crop_and_boundary_safety_guards():
    screen = np.zeros((100, 120, 3), dtype=np.uint8)
    # Completely out-of-bounds crop in clan.bubble should return empty (0, 0) instead of throwing.
    empty = clan.bubble(screen, (-200, -200))
    assert empty.shape == (0, 0) and empty.dtype == np.uint8

    # Donate columns/cards with out-of-bounds y / extreme dy must safely return [].
    assert donate._columns(screen, -50, -10) == []
    assert donate._columns(screen, 500, 600) == []
    assert donate.read_cards(screen, [(20, 60)], [], dy=500) == []

    # builder._is_green safely clamps boxes extending past edges.
    green_screen = np.zeros((40, 40, 3), dtype=np.uint8)
    green_screen[:, :] = (0, 200, 50)  # BGR green (hue ~45-60, high saturation)
    edge_match = vision.Match("pay", 38, 38, 0.9, 20, 20)
    assert builder._is_green(green_screen, edge_match) is True
    offscreen_match = vision.Match("pay", 100, 100, 0.9, 10, 10)
    assert builder._is_green(green_screen, offscreen_match) is False


def test_donate_name_card_handles_multiple_template_sizes():
    card = np.zeros((80, 60, 3), dtype=np.uint8)
    cv2.circle(card, (30, 35), 14, (200, 180, 50), -1)
    gray_small = cv2.resize(cv2.cvtColor(donate._art(card), cv2.COLOR_BGR2GRAY), (20, 24))
    wrong = np.zeros((16, 16), dtype=np.uint8)
    wrong[2:6, 2:6] = 255
    pictures = [("wrong", wrong), ("target_unit", gray_small)]
    # Ensure name_card accepts arbitrary sizes & returns best match via local resize cache.
    assert donate.name_card(card, pictures) == "target_unit"


def test_collect_resources_reuses_refresh_when_nothing_tapped():
    refreshes = 0
    screen = np.zeros((200, 300, 3), dtype=np.uint8)

    class StubGame:
        def __init__(self) -> None:
            self.screen = screen

        def refresh(self):
            nonlocal refreshes
            refreshes += 1
            return self.screen

        def has(self, _name: str) -> bool:
            return False

    assert village.collect_resources(StubGame()) == []
    assert refreshes == 1


def test_confirm_wall_window_branches(monkeypatch):
    tapped: list[tuple[int, int]] = []
    gems_seen: list[str] = []

    class FakeGame:
        def __init__(self, target):
            self.t = 0.0
            self.screen = np.zeros((300, 400, 3), dtype=np.uint8)
            self._target = target

        def clock(self) -> float:
            return self.t

        def refresh(self):
            return self.screen

        def wait(self, s: float) -> None:
            self.t += s

        def tap(self, x: int, y: int) -> None:
            tapped.append((x, y))

        def tap_match(self, m: vision.Match) -> None:
            tapped.append((m.x, m.y))

    # 1. Normal confirm with Match
    monkeypatch.setattr(build_list, "asks_for_gems", lambda game, y: False)
    m = vision.Match("ok", 120, 240, 0.95, 20, 20)
    assert build_list.confirm_wall_window(FakeGame(m), lambda g: g._target, 1.0, 0.2, "Walls") is True
    assert tapped == [(120, 240)]

    # 2. Gems popup with custom callback & return value
    monkeypatch.setattr(build_list, "asks_for_gems", lambda game, y: True)
    assert (
        build_list.confirm_wall_window(
            FakeGame((50, 60)),
            lambda g: g._target,
            1.0,
            0.2,
            "Walls",
            on_gems=lambda g: gems_seen.append("saw_gems"),
            gems_result=None,
        )
        is None
    )
    assert gems_seen == ["saw_gems"]

    # 3. Timeout returns False
    assert build_list.confirm_wall_window(FakeGame(None), lambda g: None, 0.3, 0.2, "Walls") is False


def test_splash_ask_empty_buttons_returns_none():
    assert splash.ask("Anything?", []) is None
