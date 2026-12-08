# Code review: Twitch chat → Telegram relay

Дата ревью: 2026-12-07. Область: пакет `app/` (`app/main.py`, `app/config.py`,
`app/bus.py`, `app/twitch/client.py`, `app/twitch/manager.py`, `app/telegram/manager.py`,
`app/telegram/relay.py`, `app/ui/` (`flet_app`, `theme`, `page_ops`, `chat_view`,
`filters_view`, `twitch_settings_view`, `pump`, `telegram/*`, `textfmt`), `app/gen_session.py`),
плюс корневой `main.py` как entrypoint. Ревью выполнено в режиме read-only, затем все
найденные проблемы исправлены; ниже отмечено фактическое состояние после правок.

Severity: **Critical** — потеря данных/секретов, **High** — неверное поведение или
гонки с пользовательским эффектом, **Medium** — деградация/зависания, **Low** —
гигиена и PII.

## Critical

### C1. Неатомарная запись `accounts.json` без единого писателя
- Было: `_save_state()` снимал снапшот под `threading.RLock`, а `open(..., "w")` +
  `json.dump` выполнял уже вне блокировки. Вызовы шли из UI-потока, loop-потока и
  рабочих потоков (`update_account`, `_maybe_store_session_string`,
  `_refresh_account_title`). Два `json.dump` в один файл перетирали друг друга,
  обрыв процесса между truncate и записью уничтожал все StringSession/api_hash.
- Исправлено: `storage.save_json_atomic()` (temp-файл в том же каталоге, `fsync`,
  `os.replace`, права `0600`), запись выполняется под тем же `RLock`, что и снапшот
  (`app/telegram/manager.py:682`). Битый JSON при чтении сохраняется как
  `*.corrupt*`, а не затирается (`app/storage.py:14`).

## High

### H1. Рестарт/стоп Twitch оставлял старый клиент жить
- Было: `_stop_client_locked()` ставил `stop_event` и делал `join(timeout=3)`, но
  поток мог висеть в `socket.create_connection()` или `recv()`; сокет извне не
  закрывался. Новый клиент стартовал, старый продолжал публиковать в шину — дубли
  строк и постов в Telegram.
- Исправлено: публичный `TwitchChatClient.stop()` закрывает сокет через
  `shutdown(SHUT_RDWR)` + `close()` под `_sock_lock`; менеджер вызывает `stop()` и
  `join(timeout=5)` (`app/twitch/client.py:34`, `app/twitch/manager.py:38`).
- Заодно: повторный `wrap_socket` при ошибке TLS больше не теряет raw-сокет
  (`app/twitch/client.py:60`), а `time.sleep` заменён на `stop_event.wait()` с
  экспоненциальным backoff (`app/twitch/client.py:39`).

### H2. 2FA-вход зацикливался на «неверный код»
- Было: после `SessionPasswordNeededError` повторный `confirm_code` снова вызывал
  `sign_in(phone, code, phone_code_hash)` с уже использованным кодом и получал
  `PHONE_CODE_EXPIRED`; корректный пароль 2FA не применялся.
- Исправлено: в `TelegramAccount` добавлен `awaiting_password`; при повторном
  подтверждении сразу выполняется `sign_in(password=...)`
  (`app/telegram/manager.py:403`). Флаг не переживает перезапуск (сбрасывается при
  загрузке), потому что pending-состояние живёт в клиенте Telethon.

### H3. UI мутировался из рабочего потока
- Было: `_disconnect()` в отдельном потоке делал `console_list.controls.append` и
  `page.update()`.
- Исправлено: изменения контролов и `update` переносятся в loop через
  `page.loop.call_soon_threadsafe` (`app/ui/twitch_settings_view.py:218`,
  `app/ui/page_ops.py:27`). Остановка при закрытии
  окна также вынесена в фоновый поток, чтобы не блокировать event loop на
  `join`/`result(timeout=10)` (`app/ui/flet_app.py:101`).

### H4. Потеря аккаунтов при изменении схемы `accounts.json`
- Было: `TelegramAccount(**item)` в `try/except: continue`; лишнее поле или
  несовпадение типа тихо выбрасывало аккаунт, следующая запись затирала его в
  файле.
- Исправлено: неизвестные ключи отфильтровываются по `dataclasses.fields`, ошибки
  логируются, аккаунт не теряется (`app/telegram/manager.py:650`).

### H5. Гонка read-modify-write в `AppConfigStore`
- Было: UI-поток и `threading.Timer` одновременно делали
  `config.setdefault(...).update(...)` + `save()`; `_deep_merge` мог упасть с
  `RuntimeError: dictionary changed size during iteration`, изменения терялись.
- Исправлено: единый `RLock`, метод `patch()` для частичных обновлений, атомарная
  запись (`app/config.py:154`). UI использует `config_store.patch(...)`
  (`app/ui/filters_view.py:111`, `app/ui/twitch_settings_view.py:203`).

## Medium

### H6. Анонимный ник с буквами → Twitch отвечал `Improperly formatted auth`
- Было: `_anonymous_nick()` собирал 8 символов из цифр и латинских букв обоих
  регистров. С таким ником Twitch отклонял анонимный вход NOTICE
  `Improperly formatted auth`, клиент считал это фатальной ошибкой и отправлял
  пользователя за OAuth-токеном, хотя публичный чат читается без авторизации.
- Исправлено: после `justinfan` только цифры (`app/config.py:40`), проверено на
  живом IRC. Клиент больше не запрашивает удалённый CAP `twitch.tv/membership`,
  не пишет статус про отсутствующий токен и не требует токен в тексте ошибки
  анонимного входа (`app/twitch/client.py`).

### M1. `enqueue_message` мог уронить поток релея
- Было: проверка `loop.is_closed()` и `run_coroutine_threadsafe` не были
  атомарны; `RuntimeError` из релея убивал поток навсегда, шина продолжала
  копиться.
- Исправлено: `RuntimeError` перехватывается, тело цикла релея обёрнуто в
  `try/except` с логированием, фильтры заменяются одним снапшотом
  (`app/telegram/relay.py:23`, `app/telegram/manager.py:302`). Добавлен предел
  in-flight задач (200) с однократным предупреждением — backpressure вместо
  неограниченного роста памяти.

### M2. `_ensure_client` подключался без таймаута под per-account lock
- Было: `await client.connect()` без `wait_for`; зависшая сеть блокировала все
  отправки аккаунта, а `confirm_code`/`import_session_string` падали по внешнему
  таймауту, оставляя корутину жить.
- Исправлено: всегда `_connect_with_timeout()` (`app/telegram/manager.py:540`),
  future отменяется по таймауту (`app/telegram/manager.py:178`,
  `app/telegram/manager.py:200`).

### M3. Блокирующие `.result()` без таймаута
- Было: `delete_account` и `_drop_client` могли вешать UI-поток неограниченно,
  иногда удерживая `RLock`.
- Исправлено: `result(timeout=5)`, `delete_account` не вызывает `_drop_client` под
  `_lock`, lock-объекты аккаунта удаляются (`app/telegram/manager.py:265`,
  `app/telegram/manager.py:790`).

### M4. Автосохранение карточки аккаунта на каждое нажатие
- Было: новый поток + полная запись `accounts.json` на каждый символ, исключения
  глотались.
- Исправлено: debounce 0.4 с на аккаунт (`app/ui/telegram/controller.py:185`), ошибка показывается в
  UI и логируется, запись атомарная.

### M5. `clear_chat` не сбрасывал `shown_history`
- Было: при переполнении истории флаг старого сообщения удалял актуальную строку
  из UI.
- Исправлено: `shown_history.clear()` вместе с `messages`
  (`app/ui/chat_view.py:99`).

### M6. Сгенерированный `justinfan…` ник сохранялся в конфиг
- Было: после анонимного подключения ник попадал в `app_config.json`; при
  следующем входе с токеном он отправлялся как `NICK`, Twitch отклонял вход.
- Исправлено: в конфиг пишется только реальный ник пользователя, `justinfan…`
  отбрасывается и при загрузке, и при сохранении (`app/ui/twitch_settings_view.py:203`,
  `app/config.py:73`). При токене без ника теперь явная ошибка.

### M7. SSL и переменные окружения игнорировались при старте
- Было: `use_ssl=not args.no_ssl if args.no_ssl is not None else cfg[...]` —
  `args.no_ssl` всегда `bool`, ветка конфига мертва. `DEFAULT_CONFIG` с
  плейсхолдерами перекрывал `TWITCH_*`.
- Исправлено: `app/main.py:28` передаёт `use_ssl=None` без `--no-ssl`, а
  `build_settings` соблюдает порядок **CLI > env > config > default**
  (`app/config.py:73`).

### M8. `on_disconnect` блокировал loop и не останавливал релей
- Было: синхронные `manager.shutdown()` + `tg_manager.stop()` до ~19 с, релей не
  останавливался до возврата из Flet.
- Исправлено: `relay.stop()` вызывается сразу, тяжёлый shutdown уходит в
  daemon-поток (`app/ui/flet_app.py:101`).

### M9. Ветка «Повреждена сессия» была недостижима
- Было: проверялось `ValueError("Повреждена сессия")`, которое нигде не
  создавалось; мёртвая сессия спамила ошибками на каждое сообщение.
- Исправлено: обрабатываются `AuthKeyUnregisteredError`,
  `UserDeactivatedError`, `SessionRevokedError`: отправка и авторизация
  отключаются, клиент сбрасывается, статус показывается один раз
  (`app/telegram/manager.py:504`).

### M10. Статус «Нет доступных аккаунтов» на каждое сообщение
- Было: строка публиковалась для каждой реплики Twitch.
- Исправлено: уведомление один раз до изменения состояния
  (`app/telegram/manager.py:490`).

### M11. UTF-8 по кускам `recv` и неограниченный буфер
- Было: `data.decode("utf-8", errors="ignore")` терял многобайтные символы на
  границе чанка; буфер рос без предела.
- Исправлено: инкрементальный декодер `codecs.getincrementaldecoder("utf-8")` и
  лимит 1 MiB (`app/twitch/client.py:111`).

### M12. Аккаунты не обновлялись во второй вкладке Telegram
- Было: вкладки «Телеграм» и «Аккаунты» имели независимые колонки и
  `refresh_accounts`; после входа список во второй вкладке оставался пустым.
- Исправлено: общий `TelegramUiController` с реестром refresher-колбэков и общим
  флагом синхронизации заголовков (`app/ui/telegram/controller.py:31`,
  `app/ui/telegram/accounts_view.py:30`).

### M13. Таймаут сокета в анонимном режиме трактовался как отказ авторизации
- Было: `socket.timeout` → `TwitchAuthError` → клиент останавливался навсегда.
- Исправлено: по таймауту отправляется keepalive `PING`, реальный отказ
  определяется по NOTICE/числовому ответу (`app/twitch/client.py:111`).

### M14. Дубли постов при ретрае
- Было: после любой ошибки клиент пересоздавался и сообщение отправлялось снова,
  включая таймаут после фактической доставки.
- Исправлено: автоматический ретрай удалён; ошибка логируется и показывается,
  клиент сбрасывается только для следующего сообщения
  (`app/telegram/manager.py:504`).

## Low

- `zip(eligible, results)` рассинхронизировался при втором фильтре по
  `_flood_until` → теперь пары «аккаунт-задача» строятся списком
  (`app/telegram/manager.py:499`).
- `_flood_until` читается/пишется под `RLock` (`app/telegram/manager.py:519`).
- `_resolve_entity` больше не синтезирует `-100…` в режиме `auto` — неверный
  ввод не уводит посты в чужой канал (`app/telegram/manager.py:595`).
- `is_owner` определяется только по badge `broadcaster`/`room-id`, а не по
  совпадению ника с каналом (`app/twitch/client.py:185`).
- `list_accounts` отдаёт копии `dataclasses.replace`, UI не читает поля, которые
  мутирует loop (`app/telegram/manager.py:123`).
- `session_field` скрыт как пароль (`app/ui/telegram/auth_view.py:30`).
- Телефоны больше не пишутся в INFO-лог: статусы логируются на DEBUG
  (`app/telegram/manager.py:807`).
- `AppConfigStore.load` сохраняет битый файл как `.corrupt` (`app/config.py:154`).
- `_send_code_blocking` больше не делает второй запрос с `force_sms=True` при
  любой ошибке; `client.connect()` внутри `try/finally` (`app/telegram/manager.py:323`).
- `refresh_missing_titles` отменяет future по таймауту
  (`app/telegram/manager.py:279`).
- Совместимость с Flet 1.x: `ft.run(...)` вместо удалённого `ft.app`,
  `ft.FilledButton` вместо `ElevatedButton`, `ft.Padding/Margin/Border` вместо
  модулей `ft.padding/margin/border`, `ft.DropdownOption` вместо
  `ft.dropdown.Option` (`app/ui/theme.py`, `app/ui/telegram/accounts_view.py`,
  `app/ui/flet_app.py`).
- `requirements.txt` поднимает нижнюю границу до `flet>=1.1`, потому что
  используемый entrypoint `ft.run` появился в 1.x.
- Удалён мёртвый код: `_send_code`, `_reset_client_session`, `_pending`,
  `persist`, `_rr_index`, `TwitchClientManager.start`, дублирующий статус в
  `_apply_settings`.
- `_drop_client` определяет поток по `threading.current_thread()`, поэтому вызов
  из UI-потока действительно отключает клиент (`app/telegram/manager.py:790`).
- `load_json` сохраняет файл при `OSError` и делает `.corrupt`-бэкап только при
  реально битом JSON (`app/storage.py:28`).
- `app/gen_session.py` использует общий `storage`/`utils`, не перезаписывает файл
  частично и не теряет поля существующего аккаунта.
- `app/main.py` при ошибке конфигурации возвращает код 1 (`app/main.py:28`).
- `.gitignore` дополнен `*.corrupt*`.

## Проверка

- `python -m compileall -q app tests main.py` — OK.
- `python -m unittest discover -s tests -v` — 27 тестов, OK.
- Тесты покрывают: фильтры (общий модуль), нормализацию телефона, атомарное
  хранилище и права файла, backup битого JSON, отсутствие переименования при
  ошибке чтения, приоритет CLI/env/config, анонимный режим (цифровой
  `justinfan`-ник), SSL, параллельные `patch()` конфига.
