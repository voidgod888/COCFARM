# COCFARM refactor notes

Phase 1: a map of the code as it is at `d06db0b` (COCFARM 1.10.0), before any refactor.
Nothing has been changed yet. This work is on the `refactor` branch, in its own worktree.

## 0. Things that change the plan

Read these first. Some of them change what Phase 3 should do, and section 7 asks questions about them.

1. **The platform layer already exists.**
   - `farmbot/device.py` defines a `Device` Protocol: `screenshot`, `tap`, `swipe`, `type_text`, `start_app`, `stop_app` and `foreground_package`.
   - Three classes implement it:
     - `AdbDevice` (`device.py`, ADB, used by every emulator);
     - `WindowDevice` (`window.py`, BlueStacks through Win32 window capture and clicks);
     - `AndroidDevice`, which lives in the Android repo (`cocfarm_android.py`).
   - The bot does not click Windows windows. It drives emulators over ADB.
   - What step 2 still has to do is formalise the **unofficial** part of the surface (see 4.3), not build a new layer.
2. **The Android app ships this `farmbot/` folder by path.**
   - The Android repo copies all of `farmbot/` except `android/app/bot-excludes.txt`. It imports `farmbot.bot.Bot`, `farmbot.game` (`Game`, `Stopped`, `REFERENCE_HEIGHT`), `farmbot.vision`, `farmbot.geometry.Rect`, `farmbot.config.load_config`, `farmbot.friendly`, `farmbot.notify`, `farmbot.accounts`, `farmbot.catalog`, `farmbot.history`, `farmbot.redact`, `farmbot.instances` and `farmbot.townhall`.
   - It also patches module globals at start-up: `redact.reader`, `accounts.hud_height`, `accounts.name_ui_scale`, and a `device.clipboard` attribute.
   - Moving or renaming any of these breaks the phone app.
   - `android/check_imports.py` is the guard that catches that.
3. **Steps 1 and 6 are smaller than the plan assumes.**
   - There are no bare `except:` anywhere.
   - There are 13 `except …: pass` sites, most of them deliberate (`queue.Empty`, `OSError` on cleanup).
   - Logging is already set up in one place (`cli.py`, with a daily rotating file). Modules use `logging.getLogger(__name__)`.
   - Most timings, thresholds and screen regions are already named module constants: `game.py` has 37, `tasks/attack.py` 66, `tasks/build_list.py` 80 and `tasks/capital.py` 64.
   - Coordinates are in a fixed 860×672 → normalised 920-high reference frame (`standard.py`, `game.REFERENCE_HEIGHT`).
4. **The user's uncommitted work overlaps the files Phase 3 would restructure most.**
   - The main checkout has uncommitted changes to `gui.py`, `tasks/attack.py`, `tasks/village.py`, `game.py`, `config.py`, `plan.py`, `human.py`, `form.py`, `catalog.py` and `whatsnew.py`: the battle-loop experiments.
   - A refactor of those files on this branch would conflict with that work line by line.
   - A planned history rewrite (to remove an email from commit metadata) would also change every commit ID under this branch.
5. **Some "duplicates" behave differently.** For example, `village._confirm_walls` and `builder._confirm_walls` look alike, but:
   - one returns `None` on a gems prompt and the other returns `False`;
   - they find the button differently (template vs a green-colour search under a title).
   Merging them is not behaviour-neutral unless the differences are kept as parameters. Section 3 marks each pair as identical or as differing.
6. **Detection screenshots are local only.**
   - `tests/fixtures/` is gitignored. The main checkout has 231 screenshots there, and this worktree has none, so those tests skip here.
   - Tests that need a missing screenshot call `pytest.skip` (`tests/conftest.py`).

## 1. Module map

Sizes are line counts. "Uses" lists `farmbot` modules only.

### Entry points and app shell
| File | Lines | What it does | Uses |
|---|---|---|---|
| `__main__.py`, `cli.py` | 3 / 340 | Command line: run the bot, open the GUI, calibrate from screenshots. Sets up logging (`basicConfig` + daily rotating file). | accounts, bot, config, device, game, gui, inspect, vision |
| `gui.py` | 9376 | The whole PySide6 / Fluent window. Settings pages, farms page, history, pictures, the AI panel and the web dashboard toggle. Also **builds and supervises the bot** (`_run_bot`: device, Game, Bot, restarts, the emulator slot queue). | almost everything |
| `form.py` | 497 | The GUI's settings model, kept testable without Qt. | config, castle, human, units, thplans |
| `splash.py`, `tour.py`, `onboarding.py`, `whatsnew.py`, `glyphs.py`, `icons.py`, `gui_wake.py` | 400 / 761 / 116 / 505 / 114 / 74 / 34 | Loading screen, first-run tour, version notes, drawn icons, single-instance wake. | Qt |
| `web.py` | 166 | Optional read-only browser dashboard. | — |
| `update.py`, `installed.py`, `carry.py` | 381 / 198 / 94 | In-app updater (PowerShell installer), Start-menu entry, bringing settings over from another install (registry). | — |
| `logshare.py`, `diag.py`, `redact.py` | 441 / 183 / 376 | Log made shareable; failure diagnostics; screenshots with names blacked out (Windows OCR through `ocr_lines.ps1`, swappable through `redact.reader`). | cli, vision |

### Engine: the farming loop
| File | Lines | What it does | Uses |
|---|---|---|---|
| `bot.py` | 2829 | `Bot`: the main loop (`run` → `cycle` / `builder_cycle`), breaks, schedule, account switching, upgrades, clan, raids, war, ranked and AI suggestions. Talks to the UI only through `on_*` callbacks. | game, config, device, history, notify, timings, all tasks |
| `game.py` | 1214 | `Game` facade: screenshot → normalise → find templates → tap. Zoom and pan, view-shift tracking, the `T` template-name registry and the find thread pool. | device, vision, geometry, text, timings |
| `screens.py` | 187 | Which screen is showing; getting back to a village. | game, tasks |
| `human.py`, `timings.py` | 552 / 138 | Human-like irregularity (pauses, jitter, habits); round timing. | — |
| `friendly.py` | 267 | Status and error text in plain words. | — |

### Engine: tasks (one per game feature)
| File | Lines | What it does |
|---|---|---|
| `tasks/attack.py` | 2287 | Home-village battle: read the bar, place troops, spells, heroes, funnels and quakes; see the battle through; read the result. |
| `tasks/walk.py` | 826 | Hero walks (Queen with Healers, Champion). |
| `tasks/search.py` | 688 | Find a base: read loot, judge it, Next. |
| `tasks/village.py` | 1038 | Home chores: popups, collection, walls, chests, loot cart, treasury. |
| `tasks/builder.py` | 1590 | Builder Base: sail over, collect, walls, clock tower, both battle stages. |
| `tasks/capital.py` | 1105 | Raid Weekend: district pick, deploy, heal miners, results. |
| `tasks/build_list.py`, `upgrade.py`, `equipment.py`, `helpers.py`, `row_names.py` | 1259 / 890 / 300 / 110 / 197 | Build list reading and upgrading (buildings, heroes, research, pets, equipment, apprentice). |
| `tasks/clan.py`, `donate.py`, `war.py`, `ranked.py`, `clan_games.py` | 402 / 602 / 364 / 93 / 1137 | Clan Castle requests and donations, war, ranked, Clan Games. |
| `tasks/browse.py`, `snacks.py`, `super_troops.py`, `export.py` | 122 / 216 / 85 / 222 | Idle browsing, snacks, super-troop boosts, the village export. `export.py` reads the Windows clipboard through a `Clipboard` Protocol. |

### Detection and planning (no device, no Qt)
| File | Lines | What it does |
|---|---|---|
| `vision.py` | 417 | Template library and matching, multi-scale search. |
| `text.py`, `wordbuttons.py`, `language.py` | 269 / 80 / 70 | Number reading by glyphs; buttons found by their words; is the game in English. |
| `redline.py`, `deployzone.py`, `lootspots.py`, `basescore.py`, `buildings.py`, `plan.py` | 307 / 279 / 242 / 63 / 43 / 109 | Red line, deploy zone without a red line, where the loot is, base scoring, taught buildings, star-battle placement. |
| `armybar.py`, `roles.py`, `result.py`, `starbonus.py`, `bubbles.py` | 428 / 140 / 177 / 108 / 71 | Troop bar, card roles, result screen, Star Bonus strip, building bubbles. |
| `geometry.py`, `imagefile.py` | 82 / 36 | `Rect` and point helpers; unicode-path image IO. |
| `catalog.py`, `inspect.py`, `gamecheck.py`, `compat.py`, `gameupdate.py` | 442 / 54 / 46 / 72 / 177 | Picture catalogue, "what the bot sees", installed-game check, post-update check, the game's update window. |

### Data and settings
| File | Lines | What it does |
|---|---|---|
| `config.py` | 1367 | Dataclass settings (TOML), validation, migrations (`REMOVED_SETTINGS`, `DONATE_MOVED`). **Save format: don't touch.** |
| `accounts.py`, `setups.py` | 358 / 79 | Per-account profiles, picked by the player name (Windows OCR through `ocr.ps1`); saved attack setups. |
| `history.py`, `starlog.py` | 269 / 106 | CSV attack log and star-battle log. **File formats: don't touch.** |
| `gamedata.py`, `townhall.py`, `upgradable.py`, `thplans.py`, `units.py`, `castle.py`, `strategies.py`, `advice.py` | 338 / 354 / 199 / 80 / 126 / 94 / 125 / 191 | Game data: ids, Town Hall unlocks, upgrade plans, units, built-in strategies, upgrade advice. |
| `ai.py`, `aiadvice.py`, `aicommand.py` | 145 / 131 / 194 | Optional local Ollama model. |
| `notify.py` | 422 | Discord and Telegram alerts, plus Windows toasts. |

### Platform: Windows and emulators
| File | Lines | What it does |
|---|---|---|
| `device.py` | 818 | `Device` Protocol and `AdbDevice`: adb subprocess, minitouch-style `TouchScreen`, fast taps, pinch zoom. Port discovery uses netstat and tasklist. |
| `window.py` | 287 | `WindowDevice`: Win32 `PrintWindow` and `SendMessage` capture and clicks (ctypes). |
| `bluestacks.py`, `ldplayer.py`, `mumu.py` | 551 / 708 / 407 | Find, configure, start and stop each emulator; `open_device`. |
| `instances.py`, `claims.py`, `portmap.py`, `ports.py`, `open_now.py`, `display.py`, `standard.py`, `wakeup.py` | 815 / 153 / 116 / 66 / 65 / 94 / 32 / 191 | Multi-farm instances; the cross-process claim of each instance (ctypes `OpenProcess`); ADB port map; open instances; the Android display check; the one standard set-up; the Windows Task Scheduler wake-up. |

### Outside `farmbot/`
- `templates/` holds the button and number pictures (about 450). `farmbot/profiles/` holds the emulator profile.
- `packaging/build.py` is the PyInstaller build.
  - It adds `assets`, `profiles`, `ocr.ps1` and `ocr_lines.ps1` by path, and runs `--collect-submodules farmbot`.
  - Moving those files means changing it, and it isn't covered by tests.
- `.github/workflows/windows-exe.yml` builds the exe on `v*` tags.
- `tests/` has 120 files and about 1,800 tests. They are public: no screenshots and no personal names.

## 2. The 10 worst hotspots, ranked

1. **`gui.py`: 9,376 lines, with one 6,000-line class (`FarmbotWindow`, from line 3196 to the end).**
   - It has 17 functions over 60 lines: `_picker` 242, `__init__` 179, `_run_bot` 163, `_clan_tab` 135, `_advanced` 127, `_poll` 122 and `_show_history` 107.
   - It mixes engine work into the UI:
     - `_run_bot` opens the device, builds `Vision`, `Game` and `Bot`, runs the restart and back-off policy and the emulator-slot queue;
     - it reaches into the Bot's private fields (`bot._left_selected`, `bot._fresh_at`, `bot._check_display()`);
     - the picture tools call `open_device`, `normalize_screen` and `Vision` directly (around lines 6899, 7665 and 8563).
2. **`bot.py`: a 2,829-line `Bot` class with about 150 methods.** It owns the loop, schedule, breaks, accounts, upgrades, clan, raids, war, ranked and AI. Its long functions are `builder_cycle` 181, `__init__` 163, `cycle` 137, `run` 125 and `_leave_for_upgrades` 84. `cycle` and `builder_cycle` call each other recursively to switch village or account.
3. **`tasks/attack.py`: 2,287 lines.** `attack()` alone is 353 lines. `finish_battle` is 129, `deploy_card` 111 and `deploy_edges` 68. These are also the functions the uncommitted battle experiments are changing now.
4. **Copied logic between home village, Builder Base and Raid Weekend.** None of these pairs share code. For each pair, merging is safe only if what differs is kept.
   - **Wall upgrades** (`village.upgrade_walls` / `_upgrade_walls` / `_confirm_walls` and `builder.upgrade_walls` / `_upgrade_walls` / `_confirm_walls`): they differ in the gems return value, how the button is found, and the budget logic.
   - **Resource collection** (`village.collect_resources`, `builder.collect_resources`): they differ in the collector templates and the map regions they scan.
   - **Troop-bar slot positions** (`builder.slot_x`, `capital.slot_x`, `armybar`): the same idea with different constants.
   - **Battle pacing** (`attack._rhythm` / `_wait` / `_beat`, `builder._rhythm_wait`): similar, with different timings.
   - **Hero abilities** (`attack.fire_abilities_*`, `builder._fire_abilities`): similar, with different triggers.
5. **The `bot.py` → task → `game.py` call graph has no mode boundary.** Mode switching is ad hoc (`playing()`, `_games_building()`, auto mode) and spread across `cycle`, `builder_cycle`, `_leave_for_upgrades` and `_bb_go_home`.
6. **Other giant files over 1,000 lines:**
   - `tasks/builder.py` (1,590), `config.py` (1,367; `validate` is 82 lines), `tasks/build_list.py` (1,259), `game.py` (1,214), `tasks/clan_games.py` (1,137; `play` is 130) and `tasks/capital.py` (1,105).
   - In total, 21 files are over 500 lines and about 50 functions are over 60 lines.
   - `tasks/walk.py`'s `_watch` is 184 lines.
7. **Global module state:**
   - `instances.active`, `instances.connected` and `instances.hooks` are mutable dicts that the GUI writes and the bot reads;
   - module caches: `game._find_pool`, `game._view_features`, `vision._halves`, `vision._scale_executor`, `device._ports`, `device._announced`, `capital._counts`, `clan_games._scroll`, `ldplayer._ad_watch` and `diag._said`;
   - Android's patch points: `redact.reader`, `accounts.hud_height` and `accounts.name_ui_scale`.
   - They make tests order-dependent and are the hidden coupling to the phone app.
8. **An informal device surface.** On top of the Protocol, the engine probes the device with `getattr(device, name, None)` for `press`, `drag`, `tap_many`, `zoom_out`, `back`, `shell`, `refocus_app`, `stop_fast_taps` and `serial`, and stashes `_android_language` and `_language_warned` on it. The Protocol does not say which of these each implementation has.
9. **Windows-only code imported by engine modules:**
   - `bot.py` imports `accounts`, which runs `ocr.ps1` through PowerShell, and `tasks.export`, which reads the Win32 clipboard through ctypes (lazily, behind a Protocol);
   - it imports `instances` (emulator lookups, imported lazily) and `display`, which can restart an emulator.
   - All of these are guarded at runtime, so the Android app runs today. But nothing *enforces* "no Windows imports in the engine" except the Android repo's `check_imports.py`.
10. **Broad exception catches that hide failures:**
    - `except Exception` appears 23 times in `gui.py`, 14 in `bot.py` and 8 in `gameupdate.py`; two `gameupdate.py` sites `pass` silently.
    - Most do log, but several log at `info` with no context of what was being tried.
    - The 13 `except …: pass` sites are listed in section 6.

Not hotspots after all:
- **Bare excepts:** there are none.
- **Raw tap coordinates:** there are no `tap(123, 456)` literals. Coordinates live in named constants or tables, such as `capital.DISTRICTS` (pixel positions per district) and `game.VIEW_AREA`.
- **Literal sleeps:** about 200 `wait(0.5)`-style calls remain (`builder.py` 32, `village.py` 25, `capital.py` 20). These are step 1's real target.

## 3. Duplicates, labelled

| Pair | Verdict |
|---|---|
| `village._confirm_walls` / `builder._confirm_walls` | **Differs.** Return value on gems (`None` / `False`), how the button is found, and whether it saves the screen. |
| `village.upgrade_walls` / `builder.upgrade_walls` (+ `_upgrade_walls`) | **Differs.** Budget, selection (Upgrade More vs cheapest wall), templates. A shared "select → confirm → verify" skeleton is possible. |
| `village.collect_resources` / `builder.collect_resources` | **Differs.** Templates, regions, the cart. |
| `builder.slot_x` / `capital.slot_x` | **Differs.** Different config sources and spacing. The same formula shape is worth one helper. |
| `attack._rhythm` / `builder._rhythm_wait` | Needs a line-by-line check in Phase 3. |
| Bot callbacks set up in `gui._run_bot` and in Android's `cocfarm_android.run` | **The same wiring written twice.** A single `engine.start(...)` would serve both. |

## 4. Platform-specific vs platform-neutral

### 4.1 Windows or emulator only
- **Device back-ends:** `window.py` (Win32), and the ADB server, port and process discovery in `device.py` (netstat, tasklist, `CREATE_NO_WINDOW`).
- **Emulators:** `bluestacks.py`, `ldplayer.py`, `mumu.py`, `instances.py` (discovery part), `portmap.py`, `ports.py`, `open_now.py`, `claims.py` (ctypes).
- **Windows OS:** `wakeup.py` (Task Scheduler), `installed.py`, `carry.py` (registry), `update.py` (PowerShell installer), `notify.py` (toast part only), `accounts.py` and `redact.py` (PowerShell OCR, behind swappable hooks), and `tasks/export.py`'s `WindowsClipboard`.
- **UI:** `gui.py`, `splash.py`, `tour.py`, `glyphs.py`, `icons.py`, `gui_wake.py`, `whatsnew.py` (Qt).

### 4.2 Platform-neutral (numpy and OpenCV only)
- **Vision:** `vision.py`, `text.py`, `redline.py`, `deployzone.py`, `lootspots.py`, `armybar.py`, `roles.py`, `result.py`, `starbonus.py`, `bubbles.py`, `basescore.py`, `buildings.py`, `geometry.py`, `plan.py`.
- **Engine:** `game.py`, `screens.py`, `bot.py`, and everything in `tasks/` except the clipboard class.
- **Settings and data:** `config.py`, `form.py`, `history.py`, `gamedata.py`, `townhall.py`, `human.py`, `timings.py`, `friendly.py`.

### 4.3 The real platform interface today
- **The formal Protocol:** `screenshot`, `tap`, `swipe`, `type_text`, `start_app`, `stop_app` and `foreground_package`.
- **Optional capabilities found by `getattr`:** `press`, `drag`, `tap_many`, `zoom_out`, `back`, `shell`, `refocus_app`, `stop_fast_taps`, `serial` and `clipboard`.
- **Hooks set from outside:** `redact.reader` (OCR), `accounts.hud_height` and `accounts.name_ui_scale`.

## 5. Proposed target structure

It keeps every import path the Android app and `packaging/build.py` use: old modules stay as thin re-export shims where something moves.

```
farmbot/
  platform/            # NEW: the one interface + its implementations
    base.py            #   Device Protocol (formal), optional-capability Protocols
                       #   (Pinch, Press, Drag, FastTaps, Shell, Clipboard, TextReader)
    adb.py             #   AdbDevice   (moved from device.py; device.py re-exports)
    win32_window.py    #   WindowDevice (moved from window.py; window.py re-exports)
    win_clipboard.py   #   WindowsClipboard (from tasks/export.py)
    win_ocr.py         #   PowerShell OCR used by accounts/redact (hooks stay)
    emulators/         #   bluestacks, ldplayer, mumu, instances discovery, ports
  engine/              # NEW: what the UI and Android call
    runner.py          #   build Device→Game→Bot, restarts/back-off, slot queue
                       #   (lifted out of gui._run_bot; cocfarm_android can use it)
    events.py          #   the status/base/attack/... event types the UI listens to
  core/                # shared mode logic: battle pacing, walls skeleton,
                       #   collection skeleton, troop-bar slot maths
  modes/               # (later) home.py, builder.py, capital.py: thin wrappers
  tasks/               # stays (paths kept); mode-specific code moves to modes/ only via shims
  vision/ ...          # NOT moved: vision.py, redline.py, etc. stay where they are
  gui/                 # gui.py split into pages: farms, settings, history, pictures,
                       #   clan, advanced, dialogs, widgets. gui.py keeps the public
                       #   names (FarmbotWindow, create_app, run_gui)
  bot.py, game.py, config.py, ...   # same paths; bot.py split into mixins/helpers
```

Rules for the structure:
- No module under `engine/`, `core/`, `tasks/`, `bot.py` or `game.py` may import `platform/win*`, `platform/emulators`, `ctypes`, `winreg` or Qt at module level.
- A new test enforces this: import the engine with those modules blocked, the same way `check_imports.py` does.

## 6. Silent and broad catches, for step 6

The `except …: pass` sites:
- `claims.py:130`
- `cli.py:302`
- `device.py:730`
- `gameupdate.py:69`, `:140`
- `gui.py:8877` (`queue.Empty`, correct as it is)
- `gui.py:9315`
- `language.py:69`
- `splash.py:49`
- `tasks/export.py:136`
- `tasks/village.py:192`
- `wakeup.py:166`
- `window.py:58`

The `except Exception` counts are in hotspot 10. Each one gets a log line saying what the bot was trying to do. None will be turned into a raise, so behaviour stays the same.

## 7. Open questions (answers needed before Phase 2 and 3)

1. **Android import paths.** Should every current import path stay, with shims where code moves? Or should the refactor change paths and list the edits the `android` branch needs (`cocfarm_android.py`, `bot-excludes.txt`)? *My recommendation: keep the paths and use shims.*
2. **Order with your uncommitted work.** Your battle experiments change `gui.py`, `attack.py`, `village.py`, `game.py` and `config.py`. Should they be committed to `main` first, so this branch rebases onto them? Or should the refactor go ahead on `d06db0b` and leave you to merge? *I recommend you land them first. Otherwise steps 3–5 on these files will conflict badly.* The history rewrite plan also changes commit IDs, so this branch would need rebasing after it.
3. **Fixtures.** May I copy the 231 screenshots from the main checkout's `tests/fixtures/` into this worktree's (gitignored) `tests/fixtures/`? They would never be committed. Without them, the detection baseline covers nothing.
4. **"App launches" check.** I plan to start the GUI from this worktree with no farm started, check that the window loads, then close it. Your live loop must not be disturbed. Is it OK if a second COCFARM window opens briefly? Its single-instance wake (`gui_wake.py`) may hand off to your running COCFARM instead of opening. If so, I'll launch with an isolated working folder.
5. **Scope of dedupe (step 3).** Given section 3, I'd extract only shared *skeletons and helpers* (battle pacing, slot maths, the confirm loop with the differences as parameters), not merge the mode functions. Is that acceptable?

### Decisions (user, 2026-12-01)
1. Keep every current import path; moved code leaves a re-export shim.
2. The user lands the battle-loop work on `main` first; this branch rebases onto it. Until then, Phase 2 pins only files that work doesn't touch (not `gui`, `attack`, `village`, `game`, `config`, `plan`, `human`, `form`, `catalog`, `whatsnew`), and the rest is pinned after the rebase.
3. Screenshots are copied into this worktree's gitignored `tests/fixtures/`; never committed.
4. Launch check: the worktree's GUI started with a temporary working folder, no farm started, no emulator contact.
5. Dedupe: shared helpers and skeletons only, differences as parameters; each mode keeps its own functions.

## Phase 2: safety net

Three new pinning tests, plus a local-only recording.

### Detection baseline
- **Files:** `tests/detection_baseline.py` and `tests/test_detection_baseline.py`.
- **Coverage:** every screenshot in `tests/fixtures/`, subfolders included, 280 images. For each one it records the answer of:
  - every `T.*` template (fonts and donate cards are left out: they aren't screen pictures);
  - `screens.identify`;
  - the loot and own-resource reads, and the Star Bonus;
  - red line, deploy zone and busy deploy zone;
  - bubbles, troop-bar cards (spent and hero health), and the result screen;
  - the Builder Base detectors: full tags, bubbles, Clock Tower, card states, hero health, charges and kind, base centre, corner;
  - the Raid Weekend detectors: card positions, enemy and own health bars, drop points, deploy area, lightning spots.
- **Exceptions:** a detector that raises is recorded by its exception type.
- **Where the recording lives:** `tests/fixtures/_baseline.json`. It is gitignored and never committed, because it is keyed by screenshot names.
- **Running it:** it is opt-in because it takes minutes. Record with `python tests/detection_baseline.py --record`, then compare with `COCFARM_BASELINE=1 pytest tests/test_detection_baseline.py -n 6`.

### Pure-logic snapshot
- **Files:** `tests/test_pure_logic_golden.py` and `tests/golden/pure_logic.json`, which is committed. Its inputs are synthetic and seeded.
- **Pinned to exact outputs:**
  - geometry: `Rect` and points;
  - `redline.spread` and `text.digit_groups`;
  - card roles and order;
  - castle and unit parsing, timing text;
  - loot heaps and layout, and the search judges (`loot_value`, `is_worth_attacking`, `eased`, `closeness`, `full_by_amount`, `unboosted`);
  - Builder Base slot maths and tap order;
  - Raid Weekend slot maths, weekend window and miner heading.

### Engine import guard
- **File:** `tests/test_engine_imports.py`.
- It imports each engine module (48 of them) in a fresh Python with Qt, `winreg`, pywin32 and COCFARM's window and emulator modules blocked. All 48 pass today, so this is the "no Windows imports in bot logic" check.

### Still to pin after the battle work lands
The files the battle-loop work changes: zoom and pan maths in `game.py` (`view_shift`, `view_scale`, `pinch_slid`), deploy-point planning in `tasks/attack.py`, `plan.py`, the `human.py` draws, and the `config.py` minimums.

### Results
Full suite with screenshots present: 1795 passed and 0 skipped (11m50s, `-n 6`).

## Phase 3, step 1: magic numbers (first part, files the battle work doesn't touch)

### What changed
- Commits `77a787d` and `eec0e07` cover 18 files: `bot.py` and these task modules:
  - `builder`, `capital`, `build_list`, `clan_games`, `clan`, `search`, `war`, `snacks`, `export`;
  - `equipment`, `helpers`, `super_troops`, `ranked`, `donate`, `browse`, `upgrade`, `walk`.
- Every literal number in a `wait`, `wait_for`, `click_when_visible` or `sleep` call is now a named constant near the top of its file, 136 in all. Each constant has a comment saying what it waits for.
- Where two waits share a meaning, they share a name (for example `STOP_APP_WAIT` in `bot.py`). Where the same number means different things, they get different names.
- Where a call had a comment describing its wait, the comment moved onto the constant.

### How it was checked
- **Code identity:** every file's code is AST-identical to before once the new constants are put back in place (a scratch checker, run per file).
- **Full suite with the detection baseline:** 2134 passed, 1 skipped. The skip is the golden file's record-only switch. In the first run the flaky splash test failed once; it passes when run alone.
- **Launch:** the worktree's GUI opened to the Dashboard in an isolated home and working folder, with no errors. The emulator scans and update check were stubbed for this, no farm was started, and the window was then closed.

### What was deleted
Nothing.

### What's risky
Very little: values and control flow are unchanged. One thing to watch: a name added at module level could shadow a later import of the same name. The AST check would not catch that, but the full suite would.

### Left for after the rebase
- The files the battle work touches: `game.py`, `tasks/attack.py`, `village.py`, `plan.py`, `human.py`, `config.py`, `gui.py` and the rest.
- Coordinates and colours: most of these in the untouched files are already named (`Rect`s, HSV ranges). A few inline tap offsets remain (for example `equipment.py`'s `w - 280` and `capital.py`'s swipe). They are left until the battle files are done, so step 1 can be finished in one sweep.

## Baseline

- **Branch:** `refactor`, from `d06db0b`.
- **Test suite in this worktree (no screenshots present):** 1325 passed, 465 skipped and 1 failed, with `-n 6`.
  - The failure is the known timing-flaky `test_splash_ask.py` test. It passes when run alone.
  - Most of the 465 skips are detection tests whose screenshots are missing in this worktree (see question 3).

## Phase 3, step 2: the platform layer (first part, before the rebase)

### What changed (commit `5100d61`)
- **New `farmbot/platform/base.py`:** the one interface. It holds:
  - the `Device` Protocol and the device errors, moved from `device.py`;
  - Protocols naming each optional capability the bot probes with `getattr`: `tap_many`, `press`, `drag`, `zoom_out`, `back`, `shell`, `refocus_app` and `stop_fast_taps`;
  - the `Clipboard` Protocol, moved from `tasks/export.py`.
- **New `farmbot/platform/win_clipboard.py`:** `WindowsClipboard`, moved from `tasks/export.py`. Its Windows APIs still load only when it is used.
- **New `farmbot/platform/__init__.py`:**
  - `open_device(cfg, retry=False)` is the one door to a device. It calls `bluestacks.open_device` or `open_device_retrying`, looked up at call time, so existing test patches still reach them.
  - `default_clipboard()` gives the village export its clipboard when none is passed.
- **Kept working:** `device.py` and `tasks/export.py` import the moved names, so every old import path works. `cli.py` now opens devices through `platform.open_device`.
- **Removed:** unused imports only (`Protocol` in `device.py`; `sys` and `Protocol` in `tasks/export.py`).

### How it was checked
- **Moved code:** every moved class is AST-identical to the original at HEAD. `Clipboard` gained only a docstring.
- **Full suite with the detection baseline:** 2137 passed and 1 skipped. The flaky splash test failed once; it passes when run alone.
- **Import guard:** the engine import test now also covers `platform`, `platform.base`, `platform.win_clipboard` and `device`.
- **Android:** I ran a copy of the Android repo's `check_imports.py`, pointed at this worktree's `farmbot/` with the same exclude list and the same blocked modules. All 85 shipped modules import. That covers only the `farmbot` modules, not the app's own modules, which are written against the Android repo's own copy.
- **Launch:** the GUI launch check passes, and `python -m farmbot --help` runs.

### Where this departs from section 5
- **The Windows back-ends did not move into `platform/`.** The Android build leaves files out by name, through `bot-excludes.txt`. A Windows-only file at a new path such as `platform/win32_window.py` would ship to Android and fail its import check. So `window.py`, `bluestacks.py`, `ldplayer.py`, `mumu.py` and `ports.py` stay where they are, and `platform/__init__.py` reaches them lazily.
- **`AdbDevice` stays in `device.py` for now.** Tests patch `device` module globals (`_ports`, `SERVER_PORT`). A re-export shim wouldn't pass those patches on to code that has moved. `device.py` was 787 lines. Step 5 cut it to 452 by moving the pure parts out, and for that reason it kept `AdbDevice` in place.

### What's risky
- `DeviceError`, `Device` and the other moved classes now report `farmbot.platform.base` as their module. Nothing in COCFARM uses class module names; the detection baseline records exception names only.
- A package named `platform` inside `farmbot` doesn't shadow the standard library's `platform`: imports are absolute, and `diag.py` and `logshare.py` still get the standard library. It would shadow it only if `farmbot/` itself were put on `sys.path`, and nothing does that today.

### Left for after the rebase
- **`gui.py` opens devices itself, in four places** (`bluestacks.open_device`, `open_device_retrying` and `restart_emulator`). These move to `platform.open_device` once `gui.py` can be edited.
- **`bot.py` imports `instances`.** That module mixes neutral helpers (farm folders, `resolve`, `claim_account`) with emulator discovery, whose emulator imports are lazy. The final check that bot logic imports no Windows code has to settle this: either split `instances`, or record why it's acceptable.
- **OCR still runs PowerShell inside `accounts.read_name` and `redact.read_text`,** at call time. That is the last Windows-only call in engine code.

### Found: the Android repo's `farmbot/` has drifted from this one
`clashfarmer-android` keeps its own copy of `farmbot/` and builds the app from it. That copy has hooks this repo lacks:
- `redact.reader`, an OCR hook;
- `accounts.hud_height` and `accounts.name_ui_scale`;
- `export.copy_village`, which reads `device.clipboard` before falling back to `WindowsClipboard`.

Adding them here would add behaviour, so I didn't. They would fit the platform layer as a `TextReader` hook and as `default_clipboard(device)`, and adding them would bring the two copies back together. That's for you to decide.

## Phase 3, steps 3 and 4: nothing to do before the rebase

### Step 3 (dedupe)
- **Why it waits:** every real duplicate pair in section 3 has one half in a battle file:
  - walls, resource collection and battle pacing: `tasks/village.py` or `tasks/attack.py` against `tasks/builder.py`;
  - hero abilities: `tasks/attack.py` against `tasks/builder.py`.
- **What else I checked:** whether Builder Base and Raid Weekend share anything on their own.
  - Only two function names appear in both files, `slot_x` and `_drop`.
  - The two `_drop` functions do unrelated things.
  - The two `slot_x` functions are two-line formulas with different inputs. One takes the hero card and float spacing from config; the other uses fixed integer spacing. A shared helper would tie the two modes together for nothing.
- **What it needs:** step 3 waits for the battle work to land.

### Step 4 (UI from engine)
- **Why it waits:** the mixing is all in `gui.py` (`_run_bot`, the picture tools, and reaching into `Bot`'s private fields).
- **Already true:** no engine module imports the UI. The engine import test checks this.
- **Not done on purpose:** an `engine/runner.py` used only by `cli.py` would be designed without its main user. It would likely need reshaping once `gui.py` moves onto it. It waits for the rebase.

## Phase 3, step 5: long functions and files (first part, files the battle work doesn't touch)

### The rules I split by
- Only files the battle work doesn't touch. I rechecked the main checkout before starting on `bot.py`; the list hadn't changed.
- Only code a test runs. I measured line coverage per function with a small `sys.settrace` tracer, since `coverage` isn't installed. Functions with little coverage were left as they are and are listed below.
- Code moves as written: the same statements, only dedented, and comments kept. New helpers live in the same module, or as private methods on `Bot`. Every name a test patches (`setattr(module, …)`, `setattr(Bot, …)`) is still looked up where it was, so those patches still apply.
- A block moves only if it has a single kind of exit (it always falls through, or always returns), no `break` or `continue`, and about four inputs or fewer. A block that would need many locals threaded through, or a sentinel return, stays.

### What changed
- **`device.py` (787 → 452 lines), commit `5a3efcb`:**
  - screencap decoding and the touch-event encoders moved to `farmbot/touch.py`;
  - the adb server's socket protocol moved to `farmbot/adb_server.py`;
  - `device.py` imports both back, so `from farmbot.device import …` still works;
  - `AdbDevice` and the module globals tests patch (`_ports`, `SERVER_PORT`) stay in `device.py`;
  - both new modules are in the engine import test, and they ship to Android (neither is Windows-only).
- **Functions split into helpers:**
  - `armybar.hero_bar`: row picking and bar reading (`0f5c1c0`).
  - `townhall.parse`: buildings, upgrades under way, levels and builder base timers (`3dd7824`).
  - `advice.recommend`: idle builders, idle lab, copies behind, and the rest of the Build list (`97a8f3e`).
  - `search.search`: the loot read with its zoom-out retry, and the verdict with its log line (`0223926`).
  - `capital._heal_miners`: when to heal and when to drag the view, as pure helpers (`4665bb9`).
  - `upgrade.upgrade`: dropping locked kinds and counting the home builders (`4b5ba70`).
  - `clan_games.play`: the challenge-going branch and the pick-from-the-board branch (`90d4fda`).
  - `war.attacks`: the no-attacks-left probe and the no-base-left message (`8da79b2`).
  - `build_list.dearest_affordable`: the look back up the list (`02ce136`).
  - `instances.create_instance`: an LDPlayer copy and a MuMu copy (`7e82449`).
  - `Bot._leave_for_upgrades`: closing or pausing until the next upgrade (`be95a9f`).
  - `Bot.builder_cycle`: builder base collecting, and the battle (`be95a9f`).
  - `Bot.cycle`: the storage-full stop (`343963b`).
  - `Bot.run`: a failed round's count, alert and restart (`343963b`).

### How it was checked
- Each commit: pyflakes, and the tests for that module (for `bot.py`, also the flow and window tests, since `gui.py` reaches into `Bot`).
- At `7e82449`: the full suite with the detection baseline, 2140 passed and 1 skipped (the golden-recording switch).
- At the end of the step (`940568c`, which includes step 6's `d26d9a9`): the full suite with the detection baseline, 2139 passed, 1 skipped and 1 failed. The failure is `test_splash_ask.py::test_the_card_asks_takes_the_click_and_goes_back_to_loading`. Its 20 ms timer looks at the card before `ask` has shown it when six workers load the machine. Run alone, it passed three times out of three. Neither step changed `splash.ask`; step 6 only logs the taskbar app-id failure in `splash.application`.
- Android: a copy of its `check_imports.py` pointed at this worktree imports all 87 shipped modules.
- Launch: the window opens in an isolated folder with no errors.
- Line endings: every changed file is still LF in git and CRLF on disk, with none mixed.

### What was deleted
Nothing. `device.py` lost the `socket`, `struct` and `dataclass` imports, which only the moved code used.

### What's risky
- **`create_instance` imports differently.** It used to import both `ldplayer` and `mumu` before looking at the mode. Now each branch imports only its own module, and BlueStacks or manual mode imports neither. Neither module does anything on import, so nothing changes in practice, but it is a difference.
- **Patches on a moved block now go through a helper.** A test that patched a module name the moved code reads still reaches it, because the helpers live in the same module. A test that stubs `self` with a plain object and calls an unbound `Bot` method (as `test_restart.py` does with `Bot.recover`) would lack the new `_…` methods. No test does that for the methods split here.

### Left as they are, and why
- **Too little coverage to move safely:**
  - `builder._upgrade_walls`: 0% covered.
  - `builder.deploy_stage`: the second pass of its troop send never runs in a test.
  - `builder.attack`: 68% covered, and its inner loop shares six pieces of state.
- **Timing-sensitive tap loops** (moving them buys little and risks the rhythm): `walk._watch` and `donate._give`.
- **One piece, splitting would only hide its order:**
  - `friendly.describe_status`: a flat, ordered chain of matches.
  - `Bot.__init__`: a flat list of fields that `gui.py` reads.
- **Would need many locals threaded through, or a sentinel return:**
  - `upgrade._buildings` (its inner loop needs about 14 locals);
  - `upgrade.upgrade_builder_base`;
  - the upgrades-and-walls part of `Bot.builder_cycle` (closures sharing `nonlocal` state);
  - the search part of `Bot.cycle`;
  - the pause and builder-extra branches of `Bot.run`.
- **Borderline length:** `donate.donate_open_window` (62 lines).
- **Windows-only modules the Android build leaves out by name:**
  - `bluestacks.open_device`, `ldplayer.open_device`, `mumu.open_device` and `ldplayer.clear_port`: each is one connect sequence, and the only blocks that would move cleanly are small.
  - `splash.ask`, `tour.__init__` and `tour._emulator`: flat widget setup.
  - These could only be split in place in any case, never into new files.

### Files over 500 lines: not split yet
These are `bot.py` (about 2860 lines), `tasks/builder.py`, `tasks/build_list.py`, `tasks/clan_games.py`, `tasks/capital.py`, `tasks/upgrade.py`, `tasks/walk.py`, `instances.py`, `tour.py`, `ldplayer.py`, `tasks/search.py`, `tasks/donate.py` and `bluestacks.py`.

They wait for a reason. Tests patch these modules' globals heavily: `setattr(builder, "_find_now")`, `setattr(upgrade, "_list_open")`, `setattr(walk, "find")`, `setattr(capital, "_drop")` and dozens more. Code moved to a new module would read the new module's globals, so those patches would stop applying without any test failing. A split has to move only clusters that read no patched name, or update the tests to patch the new home.

`bot.py` splits best together with step 4, after the rebase, when `gui.py` stops reaching into `Bot`'s private fields. `instances.py` belongs with the step 2 question of splitting its neutral helpers from emulator discovery.

### Expect conflicts on rebase
None of the files changed in this step is touched by the battle work as it stands in the main checkout. If that work changes `townhall`, `advice`, `search`, `capital`, `upgrade`, `clan_games`, `war`, `build_list`, `instances`, `bot`, `armybar` or `device` before it lands, expect conflicts there.

## Phase 3, step 6: logged errors instead of silent failures (first part)

### What changed (commit `d26d9a9`)
- Logging was already set up in one place: `cli.main` calls `basicConfig` (INFO, or DEBUG with `--verbose`) and `log_to_file`. Every module takes `logging.getLogger(__name__)`. This step didn't change that.
- Fallbacks that swallowed an exception without a word now log it at debug level, with the exception: 22 lines in `claims`, `tasks/export`, `wakeup`, `gameupdate`, `language`, `onboarding`, `device`, `tasks/clan_games`, `window`, `splash`, `diag`, `display`, `ldplayer` and `notify`. `onboarding` and `splash` gained a module logger for it.
- Debug level on purpose: the user's log panel and daily log show INFO and up, so what users see is unchanged. The lines show with `--verbose`.
- `cli._DailyLog.rotate` stays silent, with a comment saying why: it runs inside the log's own handler, so a line logged there would come back to it.

### How it was checked
- pyflakes, and the tests for each changed module; the full suite at the end of step 5 included this commit.
- No handled exception changed what the code does next: each site still returns or carries on as before.
- Launch: checked at the end of step 7 (see there), since `splash.application`, `window` and `display` run when the app starts.

### What was deleted
Nothing.

### What's risky
- A debug line that formats an odd exception could in principle raise. `%s` formatting is lazy and the logging module catches formatting errors, so this can't break a run.

### Left as they are, and why
- `logshare` and `screens`: their silent catches are expected absences, each already commented (no user name to take out, no registry key or log folder; in `screens`, a stand-in game that takes no new attributes), and nothing went wrong to log.
- `gui.py` adds its log-panel handler and calls `setLevel(INFO)` itself: that is a second logging setup, but `gui.py` is battle-touched, so it waits for the rebase.

## Phase 3, step 7: type hints and docstrings (first part, files the battle work doesn't touch)

### What "core" and "platform" mean here
- **Core**: the 87 modules the Android app ships (the ones its `bot-excludes.txt` doesn't leave out), less the files the battle work touches. That's the code an Android port reuses, so the two lists agree.
- **Platform**: `platform/base.py` (the `Device` and `Clipboard` protocols), `platform/win_clipboard.py`, `AdbDevice` in `device.py`, and `WindowDevice` in `window.py` (a `Device` back-end, even though Android leaves the module out).
- Every public function and method in those now has a docstring and full hints. `hints.py` lists none missing.

### What changed
- `15088aa`: docstrings on the platform layer.
- `611ec64`: hints on 22 core functions, among them `loot` as `Loot`, `library` as `TemplateLibrary`, `vision` as `Vision`, and `run` as `Runner` (an alias, `Callable[[list[str]], str]`, now named in `instances`).
- `8ad89b1`, `3b4b748`, `9412e48`: docstrings on 136 functions (detection with `WindowDevice`, the tasks and `Bot`, the rest).
- `351fd4b`: hints on 54 more functions in 21 files, among them `game` as `Game`, `device` as `Device`, `cfg` as its section's config class, `Match` returns, and `font` as `Font`.
- Type-only imports sit behind `if TYPE_CHECKING:`. Every module already had `from __future__ import annotations`, so no hint is evaluated at runtime. Nothing in `farmbot` or `tests` reads `__annotations__` or calls `get_type_hints`.
- Where a name was imported for real, its module was already loaded: `TemplateLibrary` (redact), `Point` (roles), `BotConfig` (bot), `Vision` (builder), `Font` (donate) and `UpgradeConfig` (upgrade). `thplans` takes `plans: object`, because it reads whatever a hand-edited file holds and checks its shape itself.

### How it was checked
- **Code unchanged.** A script parses each changed file at `95253d8` (the step's base) and now. It strips docstrings, argument and return annotations, and `if TYPE_CHECKING:` blocks, then compares the ASTs. Every file in the step is the same apart from the added imports. The one exception is `instances`, which gains the `Runner` alias line.
- **Docstring readers.** `cli` passes its module's `__doc__` to argparse (module docstrings weren't touched). `test_ai` reads `bot.py`'s source for `aicommand` and `ai.chat`, and no new docstring says either.
- pyflakes on every changed file: nothing new.
- Android: the copy of `check_imports.py` imports all 87 shipped modules.
- Line endings: CRLF on disk for every file in `farmbot`, LF in git. The three `platform/` files made in step 2 had been written LF on disk and are now CRLF like the rest, with no content change.
- **Full suite with the detection baseline**, at the end of the step: 2140 passed and 1 skipped (the golden-recording switch). The splash test that failed once under load at the end of step 5 passed this time.
- **Launch**: the window opens in an isolated folder ("COCFARM 1.10.0") with no errors. This run also covers step 6, whose changes to `splash.application`, `window` and `display` run at launch.

### What was deleted
Nothing.

### What's risky
- Very little: no statement changed. A hint can be wrong without anything failing, since nothing checks them. Each type was taken from the function's call sites. The `device` parameters that only use `shell` through `getattr` are typed `Device`, whose protocol doesn't list `shell` (it's an optional capability, `Shell`).

### Left for after the rebase, and why
- Battle-touched files still lacking docstrings or hints: `game` (13), `tasks/attack` (14), `tasks/village` (8), `human` (8), `config` (8), `catalog` (4), `plan` (3) and `gui` (102). Editing them now would conflict with the battle work.
- Windows-only and UI modules the Android app leaves out are not core: `cli` (12), `tour` (9), `ldplayer` (7), `bluestacks` (6), `mumu` (5), `glyphs` (4), `splash` (3), `installed` (2) and `icons` (1). `ldplayer`, `mumu` and `bluestacks` are emulator management (finding, starting and copying instances), not the `Device` interface; the device their `open_device` functions hand back is an `AdbDevice` or a `WindowDevice`, both documented.

## After the rebase onto the battle work (main at b1c4a85)

The branch was rebased onto main's two new commits (`29e7408` What's new check, `b1c4a85` the battle work) with no conflicts. The battle-touched files became editable for the refactor from here on.

### What changed
- **Safety net re-pinned on main's code** (`b3d4938`):
  - The detection baseline (`tests/fixtures/_baseline.json`, local only) was recorded again from main's own pre-refactor tree (`b1c4a85`, copied out to a scratch folder), since the battle work changed detection (the loot-reading cap, roles, new card pictures). The refactor matches it on all 280 screenshots.
  - New `tests/test_battle_logic_golden.py` and `tests/golden/battle_logic.json` (committed, synthetic inputs) pin what Phase 2 left for after the rebase: deploy-point planning in `tasks/attack` (cycle and deploy points, spell and quake spots, funnels, rims, the rage plan, role spots, batches, loot shares, league settings), `plan`, the `human` draws, `game`'s view maths (`pinch_slid`, `view_shift`, `view_scale`) and `config`'s search minimums. It was recorded on `b1c4a85` and the refactor matches it.
  - **It pins the attack defaults**, so a deliberate change on main (the battle loop) will fail it. Record it again on the new code: `set COCFARM_RECORD_GOLDEN=1` then `python -m pytest tests/test_battle_logic_golden.py`.
- **Step 1** (`4ce0717`): the literal waits in `game` (5), `gui` (2) and `tasks/village` (37) are named constants with comments. Checked as before: identical by AST once the constants are put back.
- **Step 7** (`1602b98`, `c8c56cb`): docstrings on 41 public functions and hints on 20 in `game`, `tasks/attack`, `tasks/village`, `human`, `config`, `catalog` and `plan`. `hints.py` lists none missing in those files. Code unchanged by AST apart from type-only imports.
- **Step 6** (`62d5c6d`): the silent fallbacks left in battle files now log at debug level: `village._keep_screen`, `gui`'s theme-signal disconnect, and `gui`'s "no farm folder yet" catches (three).
- **Step 4** (`b697335`): `Bot.use_device(device)` is the one public way to hand the bot a reopened device. `gui.py`'s farm hand-off no longer sets `Bot`'s private fields (`_left_selected`, `_left_zoomed_in`, `_fresh_at`, `_check_display`); the method runs the same statements in the same order. `tests/test_use_device.py` covers it. `gui.py` now reaches no `bot._…` field.
- **Step 2** (`5186e1f`): `gui.py` opens devices through `platform.open_device` (four places, `retry=True` where it used `open_device_retrying`). The platform function looks `bluestacks.open_device…` up at call time, so tests that patch those still reach them.
- **`bot.py` split** (`b411e63`, steps 4 and 5): 2875 → 2213 lines. 35 methods moved, as written, into mixins `Bot` inherits, in the new package `farmbot/botparts/`:
  - `schedule.ScheduleMixin`: `pause_reason`, `_off_the_hour`, `daily_limit`, `_seed`, `_day_factor`, `_go_offline`, `_tire`.
  - `clan.ClanMixin`: `_shows`, `_clan_visit`, `_clan_check`, `_close_chat`, `_request_troops`, `_donate_due`, `_donate`, `_browse`, `_capital`.
  - `clan_games.ClanGamesMixin`: `_games_fighting`, `_games_building`, `_loot_per_battle`, `_games_stuck`, `_fight_for_games`, `_clan_games`, `_games_note`, `_note_battle`; with `GAMES_QUIET`.
  - `wars.WarsMixin`: `raid_capital`, `ranked_attacks`, `_war_config`, `war_attacks`; with `WAR_LOOK`, `RANKED_LOOK` and `raid_report`.
  - `builder_base.BuilderBaseMixin`: `_village_full`, `_clock_tower`, `_elixir_cart`, `builder_cycle`, `_bb_collect`, `_builder_battle`, `_no_battle`.

### How the split was kept safe
- Only clusters that read no `bot.py` name a test replaces (`BLOCKED_WAIT`, `IDLE_LOOK`, `BOOT_SETTLE`, `ERROR_SCREENS_KEPT` and the rest stay with the methods that read them in `bot.py`). Every alias tests use for the module (`bot`, `bot_module`, `botmod`, `botmodule`) was checked: the only name replaced on the module itself is `ERROR_SCREENS_KEPT`, which no moved method reads. Other patches change attributes of shared modules (`war.attacks`, `screens.settle`, `village.clear_popups`), which reach the moved code too.
- Each moved method's AST is identical to the original's; so are the moved constants and `raid_report`.
- Each part logs through `logging.getLogger("farmbot.bot")`, so log lines keep the name the log panel, the daily log and `logshare` see.
- `bot.py` imports back everything that moved or that it no longer uses itself (`GAMES_QUIET`, `WAR_LOOK`, `RANKED_LOOK`, `raid_report`, and the modules `capital`, `clan`, `ranked`, `war`, `strategies`, `timezone`): `farmbot.bot.<name>` still works. A first try without the modules failed `test_strategies`, which reaches `farmbot.bot.war`.
- The exe build collects all of `farmbot`'s submodules (`--collect-submodules farmbot`), so `botparts` ships. Android: the copy of `check_imports.py` imports all 93 shipped modules (the six new ones included).

### How it was checked
- Full suite with the detection baseline at `b411e63`: 2181 passed, 2 skipped, 1 failed: the known splash timing test, which passed when run alone right after.
- After the hints (`c8c56cb`): the golden, import-guard and battle tests pass.
- Launch: the window opens in an isolated folder ("COCFARM 1.10.0") with no errors.
- Line endings: CRLF on disk, LF in git, for every new and changed file.

### What was deleted
Nothing. `bot.py` keeps importing the names that moved.

### What's risky
- **The moved constants and `raid_report` are re-exports now.** Reading `farmbot.bot.GAMES_QUIET` still works, but setting it (a test patch) no longer reaches the moved code: patch `farmbot.botparts.clan_games.GAMES_QUIET` instead. No test does this today.
- **Rebasing onto main from now on:** a change on main to one of the 35 moved methods lands in `bot.py` on main and must be carried over by hand into its `botparts` file.
- `Bot.use_device` is new public surface; the Android app doesn't call it (it has no hand-off).

### Left, and why
- **`tasks/attack.py`'s 11 literal waits and the `read_result` font catch:** the battle loop is changing `_wait_for_result` and `finish_battle` on main (the reconnect at the end of a battle, not committed yet). They wait for that change to land and be rebased.
- **Splitting `attack()`, `finish_battle`, `deploy_card`, `deploy_edges`:** main is still changing them, and only their pure helpers are pinned.
- **Step 3 (dedupe):** each pair has a half in `tasks/attack` or `tasks/village`; it waits with the above.
- **`gui.py`:** 102 public functions without docstrings, and the split into pages (section 5). Both are large and mechanical; the second needs `gui.py` to stop changing on main for a while.
- **`gui.py`'s `setLevel(INFO)`** (its second logging setup) stays. It is behaviour: with `--verbose`, the window still cuts logging back to INFO when it opens. Removing it would change what the log panel and the daily log show, so that's the user's call.
- **The rest of `bot.py`** (the game and recovery, village chores, upgrades, the round): these read the module constants tests patch, so they move only with those tests updated to patch the new home.
- **Other files over 500 lines** (section "Files over 500 lines"): unchanged.

---

### Done after that (follow-up pass)

- **`tasks/attack.py`:** replaced all literal waits with 13 named timing constants (`COUNT_SETTLE_POLL`, `STOP_GAME_WAIT`, `END_CONFIRM_BEAT`, `END_OK_TIMEOUT`, `RESULT_INITIAL_WAIT`, `RECONNECT_SETTLE`, `RESULT_POLL`, `RETURN_GONE_POLL`, `RESULT_READ_POLL`, `BAR_SCROLL_WAIT`, `INTO_BATTLE_POLL`, `ABILITY_TAP_WAIT`, `HURT_ABILITY_TAP_WAIT`), added `log.debug` visibility on font-load errors in `read_result`, and extracted `_end_battle_now`, `_locate_battlefield`, and `_select_attack_front`.
- **Wall confirmation dedupe (`tasks/build_list.py`, `tasks/village.py`, `tasks/builder.py`):** added shared `build_list.confirm_wall_window` and routed both `village._confirm_walls` and `builder._confirm_walls` through it (preserving `on_gems` screenshot capture vs `gems_result=False`).
- **Platform-neutral runner (`farmbot/engine/runner.py`):** extracted `RESTART_WAITS`, `RESTARTS_MOST`, `RESTART_WINDOW`, `NEEDS_YOU`, `restart_wait`, `build_vision`, `build_game`, and `build_bot` so `cli.py` and `gui.py` share runner wiring without Qt/Windows imports (`tests/test_engine_imports.py` and `tests/test_engine_runner.py` enforce the boundary and monkeypatch compatibility).
- **Reliability, OpenCV/OCR performance, CI & web dashboard:** added `RLock` + bounded `WeakArrayCache` in `vision.py`; LUT indexing, cached morphology kernels, single-pass HSV reuse, and vectorized `Font.classify` across `redline.py`, `deployzone.py`, and `text.py`; safe crop/bound clamping across `donate.py`, `clan.py`, `builder.py`, `village.py`, and `splash.py`; bounded cached reads, atomic CSV header upgrades, and analytics helpers (`star_distribution`, `daily_series`, `efficiency`) in `history.py`; upgraded `web.py` (CSP header, `X-COCFARM-Token` / `Authorization: Bearer` header support, status pills, 7-day SVG chart, star bar, efficiency strip, table filters, and live `/api` polling); and added `.github/workflows/tests.yml`.
- **Harvester/Vision additions (`progressbase.py`, `ml.py`, `replay.py`):** added vectorized progress-base wall-grid and collector-layout scoring (`BotConfig.progress_base_override`); lazy ONNXRuntime segmentation, YOLO building detection, and 4-pass CTC digit OCR fallback (`MLConfig` + `buildings.find`/`attack`/`search`); thread-safe rolling failure replay ZIP recorder (`BotConfig.error_replay`); and zoom-out endpoint verification in `tasks/attack.py`.
