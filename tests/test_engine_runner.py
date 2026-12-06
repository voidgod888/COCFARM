"""Unit tests for the platform-neutral farmbot.engine.runner module."""

from __future__ import annotations

import threading

from farmbot import bot as bot_mod
from farmbot import game as game_mod
from farmbot import gui, screens
from farmbot import vision as vision_mod
from farmbot.config import Config
from farmbot.device import GameNotInstalled
from farmbot.engine import runner


def test_gui_reexports_runner_restart_policy():
    assert gui.restart_wait is runner.restart_wait
    assert gui.RESTART_WAITS == runner.RESTART_WAITS
    assert gui.RESTARTS_MOST == runner.RESTARTS_MOST
    assert gui.RESTART_WINDOW == runner.RESTART_WINDOW


def test_runner_builders_wire_config_and_respect_monkeypatches(monkeypatch):
    calls: dict[str, tuple] = {}

    class StubLibrary:
        def __init__(self, root):
            calls["lib"] = (root,)

    class StubVision:
        def __init__(self, library, threshold):
            self.library = library
            self.threshold = threshold
            calls["vision"] = (library, threshold)

    class StubGame:
        def __init__(self, device, vision, **kw):
            self.device = device
            self.vision = vision
            calls["game"] = (device, vision, kw)

    class StubBot:
        def __init__(self, game, config, **kw):
            self.game = game
            self.config = config
            calls["bot"] = (game, config, kw)

    monkeypatch.setattr(vision_mod, "TemplateLibrary", StubLibrary)
    monkeypatch.setattr(vision_mod, "Vision", StubVision)
    monkeypatch.setattr(game_mod, "Game", StubGame)
    monkeypatch.setattr(bot_mod, "Bot", StubBot)

    cfg = Config()
    cfg.bot.threshold = 0.77
    cfg.device.ui_scale = 1.25
    cfg.device.window_scale = 0.9
    cfg.device.picture_scales = [1.0, 0.8]
    stop = threading.Event()
    device = object()

    vis = runner.build_vision(cfg)
    assert isinstance(vis, StubVision)
    assert calls["lib"] == (cfg.bot.templates,)
    assert calls["vision"][1] == 0.77

    game = runner.build_game(device, cfg, stop_event=stop)
    assert isinstance(game, StubGame)
    assert calls["game"][0] is device
    assert calls["game"][2] == {
        "stop_event": stop,
        "ui_scale": 1.25,
        "window_scale": 0.9,
        "picture_scales": [1.0, 0.8],
    }

    bot = runner.build_bot(device, cfg, game=game, custom_flag="yes")
    assert isinstance(bot, StubBot)
    assert calls["bot"][0] is game
    assert calls["bot"][1] is cfg
    assert calls["bot"][2] == {"custom_flag": "yes"}


def test_restart_wait_policy_handles_fatal_needs_you_and_backoff():
    assert runner.restart_wait(screens.NotLoggedIn(), [], 100.0) is None
    assert runner.restart_wait(screens.MaintenanceBreak(), [], 100.0) is None
    assert runner.restart_wait(bot_mod.SameAccount("same"), [], 100.0) is None
    assert runner.restart_wait(GameNotInstalled("com.supercell.clashofclans"), [], 100.0) is None

    for phrase in runner.NEEDS_YOU:
        assert runner.restart_wait(RuntimeError(f"prefix {phrase} suffix"), [], 100.0) is None

    err = RuntimeError("transient connection drop")
    assert runner.restart_wait(err, [], 1000.0) == runner.RESTART_WAITS[0]
    assert runner.restart_wait(err, [900.0], 1000.0) == runner.RESTART_WAITS[1]
    assert runner.restart_wait(err, [800.0, 900.0], 1000.0) == runner.RESTART_WAITS[2]
    assert runner.restart_wait(err, [700.0, 800.0, 900.0], 1000.0) is None
    # Old restarts outside RESTART_WINDOW age out cleanly.
    old = 1000.0
    later = old + runner.RESTART_WINDOW + 1.0
    assert runner.restart_wait(err, [old - 30, old - 20, old - 10], later) == runner.RESTART_WAITS[0]
