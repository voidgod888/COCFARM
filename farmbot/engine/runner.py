"""Platform-neutral runner builders and restart policy shared by GUI and CLI."""

from __future__ import annotations

import threading
from typing import Any

from farmbot import bot as bot_mod
from farmbot import game as game_mod
from farmbot import vision as vision_mod
from farmbot.config import Config
from farmbot.device import Device, GameNotInstalled

RESTART_WAITS = (10 * 60, 20 * 60, 40 * 60)  # seconds before a stopped farm starts again: 1st, 2nd, 3rd time
RESTARTS_MOST = len(RESTART_WAITS)  # restarts in RESTART_WINDOW; more, and it stays stopped
RESTART_WINDOW = 2 * 3600
NEEDS_YOU = ("another COCFARM window", "was not found", "has no instance", "is not running. Start it")


def restart_wait(exc: Exception, restarts: list[float], now: float) -> float | None:
    """How long before a farm stopped by ``exc`` starts again by itself, or
    None to leave it stopped: what restarting can't fix (no login, no game, another
    farm on the account, a maintenance break that never ended), or too many
    restarts lately (``restarts``: when the earlier ones were)."""
    from farmbot import screens

    if isinstance(exc, (screens.NotLoggedIn, screens.MaintenanceBreak, bot_mod.SameAccount, GameNotInstalled)):
        return None
    # What needs you: another COCFARM on it, an emulator or instance missing,
    # or one COCFARM may not start (Open the emulator automatically is off).
    if any(words in str(exc) for words in NEEDS_YOU):
        return None
    recent = [t for t in restarts if now - t < RESTART_WINDOW]
    if len(recent) >= RESTARTS_MOST:
        return None
    return RESTART_WAITS[len(recent)]


def build_vision(config: Config) -> vision_mod.Vision:
    """Create a ``Vision`` instance configured from ``config.bot``."""
    return vision_mod.Vision(vision_mod.TemplateLibrary(config.bot.templates), config.bot.threshold)


def build_game(
    device: Device,
    config: Config,
    *,
    vision: vision_mod.Vision | None = None,
    stop_event: threading.Event | None = None,
    game_cls: Any = None,
) -> Any:
    """Create a ``Game`` facade for ``device`` and ``config``."""
    cls = game_cls if game_cls is not None else game_mod.Game
    return cls(
        device,
        vision if vision is not None else build_vision(config),
        stop_event=stop_event,
        ui_scale=config.device.ui_scale,
        window_scale=config.device.window_scale,
        picture_scales=config.device.picture_scales,
    )


def build_bot(
    device: Device,
    config: Config,
    *,
    stop_event: threading.Event | None = None,
    game: Any = None,
    bot_cls: Any = None,
    **bot_kwargs: Any,
) -> Any:
    """Create a ``Bot`` wired to ``device`` (or an already-constructed ``game``) and ``config``."""
    active_game = game if game is not None else build_game(device, config, stop_event=stop_event)
    cls = bot_cls if bot_cls is not None else bot_mod.Bot
    return cls(active_game, config, **bot_kwargs)
