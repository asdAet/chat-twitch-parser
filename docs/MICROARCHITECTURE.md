# Микроархитектура

## 1. Компоненты

| Модуль | Ответственность | Поток/loop |
| --- | --- | --- |
| `app/main.py` | CLI, загрузка конфига, сборка графа объектов, остановка | главный поток |
| `app/config.py` | `Settings`, `AppConfigStore`, precedence CLI/env/config | любой (под `RLock`) |
| `app/storage.py` | атомарное JSON-хранилище, права `0600`, backup битого файла | любой (вызывается под lock владельца) |
| `app/utils.py` | нормализация телефона | любой |
| `app/filters.py` | единственная реализация фильтров чата | вызывающий поток (read-only snapshot) |
| `app/bus.py` | pub/sub с ограниченной очередью на подписчика | издатели — любые потоки |
| `app/twitch/client.py` | IRC-соединение, парсинг тегов/PRIVMSG, публикация в шину | собственный `threading.Thread` |
| `app/twitch/manager.py` | lifecycle Twitch-клиента (`restart`/`shutdown`) | вызывающий поток, под `Lock` |
| `app/telegram/relay.py` | подписка на шину → фильтр → `TelegramManager.enqueue_message` | собственный `threading.Thread` |
| `app/telegram/manager.py` | Telethon: аккаунты, вход, отправка, StringSession, persistence | свой asyncio-loop в daemon-потоке + синхронный API |
| `app/ui/flet_app.py` | composition root: тема, сборка вкладок, запуск pump, cleanup | Flet event loop |
| `app/ui/theme.py` | палитра `Palette`, page shell, фабрики контролов | Flet event loop |
| `app/ui/page_ops.py` | единственная точка `page.update`, marshal в loop, snackbar/clipboard/scroll | любой поток (UI-мутации — через `post_ui`) |
| `app/ui/chat_view.py` | вкладки чата/консоли, буферы `messages`/`shown_history`, строки | Flet event loop |
| `app/ui/filters_view.py` | фильтр-контролы, nick-list, debounce `config.patch`, snapshot в relay | Flet event loop + Timer |
| `app/ui/twitch_settings_view.py` | форма Twitch, `build_settings`, restart, `config.patch` | Flet event loop + worker thread |
| `app/ui/pump.py` | подписка на шину, батчи, вызов `ChatView.handle_message` | Flet event loop |
| `app/ui/telegram/controller.py` | cross-tab state, операции `tg_manager` в worker threads, debounce карточек | Flet loop + worker threads |
| `app/ui/telegram/auth_view.py` | форма входа, 2FA, импорт StringSession | Flet event loop |
| `app/ui/telegram/accounts_view.py` | карточки аккаунтов, bulk switch, refresh | Flet event loop |
| `app/ui/textfmt.py` | чистые форматтеры времени, ролей и счётчиков | любой |
| `app/gen_session.py` | отдельный CLI для получения StringSession (`python -m app.gen_session`) | свой процесс |

## 2. Потоки и владение состоянием

```
main thread
  └─ Flet event loop (page.update, page.run_task)
       ├─ MessagePump._run: читает MessageBus subscriber queue
       ├─ TelegramUiController: threading.Thread для блокирующих вызовов
       └─ cleanup() → daemon thread: manager.shutdown(), tg_manager.stop()

Twitch thread (TwitchChatClient)
  └─ MessageBus.publish({type: chat|status})

TelegramRelay thread
  └─ MessageBus subscriber queue → TelegramManager.enqueue_message()

Telegram loop thread (asyncio)
  └─ _broadcast_message → _send_to_account (per-account asyncio.Lock)
       └─ Telethon client per account
```

Правила владения:

1. **Flet-дерево контролов** меняется только в Flet event loop. Из рабочих потоков
   используется `page.loop.call_soon_threadsafe` (обёртка `post_ui`),
   `page.run_task` или `safe_update` из `app/ui/page_ops.py` (последний — только
   из loop-потока).
2. **`MessageBus`** — единственная точка передачи между Twitch и UI/релеем.
   Издатель не блокируется: при переполнении очереди подписчика выбрасывается
   самое старое сообщение.
3. **`TelegramManager._accounts`** читается/меняется под `threading.RLock`.
   Наружу отдаются копии (`dataclasses.replace`), чтобы UI не видел
   промежуточные состояния.
4. **Telethon-клиенты** живут только в Telegram loop. Синхронные методы менеджера
   маршалят работу через `asyncio.run_coroutine_threadsafe`; отправки одного
   аккаунта сериализуются `asyncio.Lock`.
5. **Файлы** `app_config.json`, `accounts.json`, `sessions/*.session` пишутся
   атомарно через `app/storage.save_json_atomic`; частичные обновления конфига — через
   `AppConfigStore.patch`.
6. **Фильтры** вычисляются один раз в `filters.passes_filters`; UI и релей
   передают одинаковый словарь.

## 3. Основные потоки данных

### 3.1. Сообщение Twitch → UI

```
Twitch IRC
  → TwitchChatClient._listen_loop (incremental UTF-8 decoder)
  → _parse_privmsg → dict {type: chat, user, display, ...}
  → MessageBus.publish
  → subscriber queue UI
  → MessagePump._run (batch до 250)
  → ChatView.handle_message: FiltersView.passes → chat_list.controls
  → safe_update(page) + scroll_to(offset=-1)
```

`ChatView.messages` и `ChatView.shown_history` — параллельные списки (до 400).
Инвариант: `len(messages) == len(shown_history)` и `shown_history[i]`
соответствует `messages[i]`. `ChatView.clear` очищает оба списка и контролы.

### 3.2. Сообщение Twitch → Telegram

```
MessageBus → TelegramRelay.run
  → filters.passes_filters(msg, snapshot)
  → TelegramManager.enqueue_message(msg)
  → run_coroutine_threadsafe(_broadcast_message)
  → snapshot eligible accounts под RLock
  → asyncio.gather(_send_to_account ...)
  → per-account lock → ensure_client → send_message
```

Ошибки:

| Ошибка | Поведение |
| --- | --- |
| `FloodWaitError` | аккаунт пропускает сообщения до `now + seconds`, статус в UI |
| `AuthKeyUnregistered/UserDeactivated/SessionRevoked` | отправка и авторизация выключаются, клиент сбрасывается, нужен повторный вход |
| Любая другая | клиент сбрасывается, ошибка показывается; автоматического ретрая нет (защита от дублей) |
| In-flight задач ≥ 200 | сообщение отбрасывается, однократное предупреждение |

### 3.3. Вход в Telegram

```
UI thread: request_code(api_id, api_hash, phone)
  → normalize_phone
  → _get_or_create_account + save
  → _send_code_blocking (asyncio.run, свежий StringSession)
  → phone_code_hash + session_string сохраняются
UI: confirm_code(phone, code, password)
  → run_coroutine_threadsafe(_do_confirm)
  → sign_in(code) → SessionPasswordNeededError?
        да: account.awaiting_password=True, нужен password
        повторный confirm: сразу sign_in(password)
  → is_user_authorized → get_me → title → save
```

`awaiting_password` не сериализуется как активное состояние: при загрузке
`accounts.json` он принудительно `False`, потому что pending-сессия живёт в
Telegram-клиенте, а не на диске.

### 3.4. Вход по StringSession

`import_session_string` создаёт временный клиент, проверяет
`is_user_authorized()`, сохраняет title и сессию, затем отключается. Ошибка
валидации возвращается в UI, аккаунт остаётся в списке с `is_authorized=False`.

### 3.5. Сохранение UI-настроек

| Что | Когда | Механизм |
| --- | --- | --- |
| Фильтры | изменение поля/чекбокса | `FiltersView.push` → relay snapshot + `threading.Timer(0.35)` → `config.patch` |
| Карточка аккаунта | изменение чата/флагов | `threading.Timer(0.4)` на телефон → `update_account` |
| Настройки Twitch | кнопка «Подключить» | `config.patch` сразу после `build_settings` |
| StringSession | вход/импорт | `_maybe_store_session_string` → `_save_state` |

## 4. Lifecycle

### Twitch

```
startup: settings есть, клиент НЕ запущен (осознанно)
«Подключить/Переподключить» → TwitchClientManager.restart(settings)
  → _stop_client_locked: client.stop() (shutdown+close) → join(5s)
  → _start_client: новый поток + status в шину
«Отключиться» → shutdown() → stop + join
закрытие окна → cleanup() → relay.stop() + daemon shutdown thread
```

### Telegram

```
__init__: новый asyncio loop, daemon thread, _load_state()
stop(): идемпотентен, отменяет in-flight, disconnect клиентов,
        cancel tasks, shutdown_asyncgens, loop.stop, join(3s), loop.close()
```

## 5. Персистентность

```
app_config.json   — Twitch/UI, права 0600
accounts.json     — список TelegramAccount, права 0600
sessions/         — 0700, legacy .session файлы 0600
*.corrupt*        — сохранённые повреждённые файлы, в git не попадают
```

`TelegramAccount` (dataclass): `phone`, `api_id`, `api_hash`, `chat_id`,
`chat_type`, `send_enabled`, `send_plain`, `is_authorized`, `awaiting_password`,
`title`, `phone_code_hash`, `session_string`.

Контракт загрузки: неизвестные ключи отбрасываются, отсутствующие получают
значения по умолчанию, телефон нормализуется, `awaiting_password=False`.
Повреждённый JSON переименовывается в `*.corrupt[-timestamp]`, приложение
продолжает работу со значениями по умолчанию.

## 6. Фильтры

Единственный источник истины — `app/filters.py`:

```python
DEFAULT_FILTERS = {
    "name_query": "", "name_list": [],
    "only_owner": False, "only_mod": False, "only_vip": False,
    "only_sub": False, "hide_bots": False,
}
```

Семантика:
- `name_query` — подстрока в `display`/`user` без регистра;
- `name_list` — точное совпадение `display`/`user` без регистра;
- роли объединяются через **OR**; владелец проходит фильтр «Моды»;
- `hide_bots` — `bot` в имени пользователя.

UI строит словарь из контролов при каждом сообщении; релей хранит неизменяемый
snapshot и заменяет его целиком.

## 7. Инварианты и точки отказа

1. `page.update()` не вызывается из Twitch/Telegram/relay-потоков.
2. `accounts.json` всегда валидный JSON: запись только temp + `os.replace`.
3. Один аккаунт — один Telethon-клиент и один `asyncio.Lock`.
4. Одно сообщение Twitch → максимум одна отправка на аккаунт (без авторетрая).
5. Мёртвая сессия не спамит сетью: после первой ошибки авторизации отправка
   выключается.
6. Очередь шины и in-flight Telegram ограничены; память не растёт неограниченно.
7. Секреты (`token`, `api_hash`, `session_string`) не логируются на INFO и не
   коммитятся (`.gitignore`).

Точки отказа:
- Twitch IRC недоступен → exponential backoff 5…60 с, статус в UI;
- Telegram недоступен → `_connect_with_timeout(15s)`, ошибка в UI, следующее
  сообщение попробует снова;
- закрытие окна → фоновый shutdown, процесс не ждёт `join` в UI-потоке.

## 8. Границы расширения

- Новый фильтр: поле в `DEFAULT_FILTERS`, логика в `filters.passes_filters`,
  контрол в `FiltersView` и ключ в `FiltersView.current_filters`.
- Новый канал доставки: подписчик шины + свой поток/loop, без изменения
  Twitch-клиента.
- Новый тип аккаунта: поле в `TelegramAccount` (загрузка терпима к неизвестным
  ключам), обработка в `TelegramManager`.
- Новый формат конфига: `_deep_merge` + `AppConfigStore.patch`, миграция в
  `load()`.
