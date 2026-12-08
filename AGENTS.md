# AGENTS.md

Twitch IRC chat → Telegram relay desktop app (Flet + Telethon). Application code lives in the `app/` package; Russian UI.

## Run & setup
- Python 3.12+. Dependencies are pinned by lower bounds in `requirements.txt` (`flet>=1.1`, `telethon>=1.36`); install with `python -m pip install -r requirements.txt`.
- Run from the repo root: `python main.py` (Windows: `py main.py`). The root `main.py` is only an entrypoint that imports `app.main`.
- Twitch does **not** connect on launch. The user must click "Подключить / Переподключить" in Settings.
- `python -m app.gen_session` is a standalone Telegram login bootstrap. It uses hardcoded `api_id`/`api_hash`/`phone` at the top of the file and merges into `accounts.json` through `storage`/`utils`.
- Tests: `python -m unittest discover -s tests -v`. Compile check: `python -m compileall -q app tests main.py`. Manual smoke test = launch and watch the Console tab.

## Package layout
```
app/
  main.py          # wiring and lifecycle
  config.py        # Settings + AppConfigStore
  bus.py           # MessageBus
  filters.py       # shared chat filters
  storage.py       # atomic JSON storage
  utils.py         # phone normalization
  gen_session.py   # standalone StringSession CLI
  twitch/
    client.py      # TwitchChatClient (IRC thread)
    manager.py     # TwitchClientManager
  telegram/
    manager.py     # TelegramManager
    relay.py       # TelegramRelay
  ui/
    flet_app.py    # run_flet_app
main.py            # thin entrypoint: from app.main import main
tests/, docs/
```
Use relative imports inside `app` (`from ..config import Settings`); tests import `app.*` from the repo root. State paths (`app_config.json`, `accounts.json`, `sessions/`) stay relative to the working directory, so run from the repo root.

## Architecture / threading
- `app/main.py` wires `MessageBus`, `TwitchClientManager` (IRC thread), `TelegramManager` (own asyncio loop in a daemon thread), `TelegramRelay` (bridge thread), then the Flet UI.
- Data flow: Twitch thread → `MessageBus.publish` (bounded queue, drops oldest) → (a) Flet UI pump task, (b) `TelegramRelay` → `TelegramManager.enqueue_message` → `run_coroutine_threadsafe` onto the Telegram loop.
- Bus payloads are plain dicts with `{"type": "chat", ...}` or `{"type": "status", ...}`. Field changes affect `twitch/client.py`, `filters.py`, and UI rendering.
- Never call `page.update()` from worker threads. Use `page.run_task`, `page.loop.call_soon_threadsafe`, or the existing `_safe_update` / `_show_snackbar` helpers. Flet throws "destroyed session" after window close; that case is already guarded.
- `TelegramManager` exposes a synchronous public API designed for UI/relay threads; async internals must stay on `self.loop`. Account snapshots crossing to UI come from `list_accounts()` as copies.
- Telethon sends are serialized per account with `asyncio.Lock`; clients stay on the Telegram loop. `enqueue_message` is bounded (200 in-flight) and never raises into the relay thread.
- Anonymous Twitch mode normalizes the token to `SCHMOOPIIE` and generates a `justinfan<digits>` nickname in `app/config.build_settings`. Twitch rejects letters after `justinfan` with `Improperly formatted auth`, so the generator stays digits-only. The generated nick is never persisted. Anonymous chat reads need no token; a `chat:read` token is only for reading as an account.
- Chat filters live only in `app/filters.py` (`passes_filters`); both `app/ui/flet_app.py` and `app/telegram/relay.py` must use it. Add new filter fields to `DEFAULT_FILTERS`, the UI controls, and `current_filters`/`push_filters`.

## Persistence & secrets
- `app_config.json` stores Twitch/UI settings; `accounts.json` stores Telegram accounts including StringSession; `sessions/` holds legacy Telethon sessions. All are gitignored — never log or commit tokens/session strings.
- Write config/state only through `app/storage.save_json_atomic` (temp + `os.replace`, mode `0600`) and partial config updates through `AppConfigStore.patch` (single `RLock`). Do not reintroduce direct `open(..., "w")` writes.
- `TelegramAccount` is serialized with `asdict`; `_load_state` filters unknown keys by `dataclasses.fields`, normalizes the phone, resets `awaiting_password`, and logs skipped records. Preserve compatibility with existing `accounts.json` when changing fields.
- A corrupt JSON file is renamed to `*.corrupt[-timestamp]` instead of being overwritten; a transient `OSError` is not treated as corruption. `*.corrupt*` is gitignored.
- `.gitignore` ignores `*.json` and `*.session` globally. Add explicit `!` exceptions if a tracked JSON file is ever needed.
- Env vars (`TWITCH_*`, `CHAT_LOG_LEVEL`) are read directly via `os.environ`; there is no `.env` loader. Startup precedence is CLI > environment > `app_config.json` > built-in defaults.

## Conventions
- Application modules live under `app/`; do not add new top-level Python modules (only the root `main.py` entrypoint).
- Run only from the repo root: state paths (`app_config.json`, `accounts.json`, `sessions/`) are relative to the working directory.
- UI text, comments, and status strings are Russian; identifiers and docstrings are English. Keep that split.
- `docs/CODE_REVIEW.md` records severity-ranked findings; `docs/MICROARCHITECTURE.md` describes threads, ownership, and invariants. Keep both in sync with behavior and path changes.
