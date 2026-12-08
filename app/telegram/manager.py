from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
import time
from concurrent.futures import TimeoutError
from dataclasses import asdict, dataclass, fields, replace
from typing import Any, Dict, List, Optional

from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    AuthKeyUnregisteredError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeHashEmptyError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberUnoccupiedError,
    SessionPasswordNeededError,
    SessionRevokedError,
    UserDeactivatedError,
)
from telethon.sessions import StringSession

from ..storage import load_json, save_json_atomic
from ..utils import normalize_phone


STATE_FILE = "accounts.json"
LEGACY_STATE_FILES = [
    os.path.join("tg_sessions", "accounts.json"),
    "telegram_accounts.json",
]


@dataclass
class TelegramAccount:
    phone: str
    api_id: int
    api_hash: str
    chat_id: str = ""
    chat_type: str = "auto"  # auto | channel | user
    send_enabled: bool = True
    send_plain: bool = False
    is_authorized: bool = False
    title: str | None = None
    session_string: str | None = None
    phone_code_hash: str | None = None
    awaiting_password: bool = False


class TelegramManager:
    """Async Telethon manager with per-account clients and global loop."""

    def __init__(self, bus: Any) -> None:
        self.bus = bus
        self._accounts: Dict[str, TelegramAccount] = {}
        self._clients: Dict[str, TelegramClient] = {}
        self._peer_cache: Dict[str, Dict[str, Any]] = {}
        self._client_locks: Dict[str, asyncio.Lock] = {}
        self._inflight: set[concurrent.futures.Future] = set()
        self._flood_until: Dict[str, float] = {}
        self._no_accounts_notified = False
        self._inflight_limit_notified = False
        self._max_inflight = 200
        self._lock = threading.RLock()
        self._closed = False
        self._session_dir = "sessions"
        os.makedirs(self._session_dir, exist_ok=True)
        try:
            os.chmod(self._session_dir, 0o700)
        except OSError:
            pass

        self.loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._loop_thread.start()

        self._load_state()

    def stop(self) -> None:
        """Gracefully stop Telethon clients and the loop."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            clients = list(self._clients.values())
            self._clients.clear()
            inflight = list(self._inflight)
            self._inflight.clear()
        try:
            # Cancel pending send/broadcast tasks before stopping loop.
            for fut in inflight:
                try:
                    fut.cancel()
                except Exception:
                    pass
            if inflight:
                try:
                    concurrent.futures.wait(inflight, timeout=3)
                except Exception:
                    pass
            fut = asyncio.run_coroutine_threadsafe(self._graceful_shutdown(clients), self.loop)
            fut.result(timeout=10)
        except Exception:
            try:
                self.loop.call_soon_threadsafe(self.loop.stop)
            except Exception:
                pass
        if self._loop_thread.is_alive():
            self._loop_thread.join(timeout=3)
        try:
            self.loop.close()
        except Exception:
            pass

    # ---------- Public API ----------
    def list_accounts(self) -> List[TelegramAccount]:
        # Snapshots prevent the UI from reading fields while the Telegram loop mutates them.
        with self._lock:
            return [replace(account) for account in self._accounts.values()]

    def request_code(self, api_id: int, api_hash: str, phone: str) -> str:
        phone = self._normalize_phone(phone)
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not phone.startswith("+") or len(digits) < 10:
            raise ValueError("Телефон должен быть в формате +7999... (мин. 10 цифр)")
        if not api_id or api_id <= 0:
            raise ValueError("API ID должен быть положительным числом")
        if not api_hash or len(str(api_hash).strip()) < 10:
            raise ValueError("API Hash указан некорректно")

        account = self._get_or_create_account(api_id, api_hash, phone)
        # Сбрасываем старую сессию, если была, чтобы выдать новый код.
        self._drop_client(account.phone)
        self._clear_session_artifacts(account.phone)
        with self._lock:
            account.session_string = None
            account.phone_code_hash = None
            account.awaiting_password = False
            account.is_authorized = False
            self._save_state()
        # Сразу покажем статус, чтобы не казалось, что «молчит».
        self._publish_status(f"Запрос кода для {phone}...")
        # Выполняем отправку синхронно (как в TEST.py), без отдельного event-loop потока.
        self._send_code_blocking(account)
        return "Код отправлен"
 
    def import_session_string(self, api_id: int, api_hash: str, phone: str, session_string: str) -> str:
        """Принять готовый StringSession вручную (например, скопированный из другого клиента)."""
        phone = self._normalize_phone(phone)
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not phone.startswith("+") or len(digits) < 10:
            raise ValueError("Телефон должен быть в формате +7999... (мин. 10 цифр)")
        if not api_id or api_id <= 0:
            raise ValueError("API ID должен быть положительным числом")
        if not api_hash or len(str(api_hash).strip()) < 10:
            raise ValueError("API Hash указан некорректно")
        if not session_string or len(session_string.strip()) < 10:
            raise ValueError("Пустая или некорректная строка сессии")

        account = self._get_or_create_account(api_id, api_hash, phone)
        self._drop_client(account.phone)
        self._clear_session_artifacts(account.phone)
        with self._lock:
            account.session_string = session_string.strip()
            account.phone_code_hash = None
            account.awaiting_password = False
            account.is_authorized = False
            self._save_state()
        self._publish_status(f"Проверка StringSession для {phone}...")

        fut = asyncio.run_coroutine_threadsafe(self._verify_imported_session(account), self.loop)
        try:
            fut.result(timeout=45)
        except TimeoutError:
            fut.cancel()
            msg = "Проверка сессии зависла, попробуйте ещё раз"
            self._publish_status(msg)
            raise TimeoutError("Проверка сессии истекла по таймауту (45s)")

        return "Сессия сохранена"

    def confirm_code(self, phone: str, code: str, password: Optional[str] = None) -> str:
        phone = self._normalize_phone(phone)
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not phone.startswith("+") or len(digits) < 10:
            raise ValueError("Телефон должен быть в формате +7999... (мин. 10 цифр)")

        account = self._get_account_any(phone)
        fut = asyncio.run_coroutine_threadsafe(self._do_confirm(account, code, password), self.loop)
        try:
            fut.result(timeout=45)
        except TimeoutError:
            fut.cancel()
            msg = "Подтверждение кода зависло, попробуйте ещё раз"
            self._publish_status(msg)
            raise TimeoutError("Подтверждение кода истекло по таймауту (45s)")
        return "Авторизовано"

    def update_chat(self, phone: str, chat_id: str, chat_type: Optional[str] = None) -> None:
        phone = self._normalize_phone(phone)
        with self._lock:
            account = self._require_account(phone)
            account.chat_id = chat_id
            if chat_type:
                account.chat_type = chat_type
            self._peer_cache.pop(phone, None)
            self._save_state()

    def set_send_enabled(self, phone: str, enabled: bool) -> None:
        phone = self._normalize_phone(phone)
        with self._lock:
            account = self._require_account(phone)
            account.send_enabled = enabled
            if enabled:
                self._flood_until.pop(phone, None)
                self._no_accounts_notified = False
            self._save_state()

    def update_account(
        self,
        phone: str,
        api_id: Optional[int] = None,
        api_hash: Optional[str] = None,
        chat_id: Optional[str] = None,
        chat_type: Optional[str] = None,
        send_enabled: Optional[bool] = None,
        send_plain: Optional[bool] = None,
    ) -> TelegramAccount:
        phone = self._normalize_phone(phone)
        api_changed = False
        with self._lock:
            account = self._require_account(phone)
            if api_id is not None:
                api_changed = api_changed or account.api_id != api_id
                account.api_id = api_id
            if api_hash is not None:
                api_changed = api_changed or account.api_hash != api_hash
                account.api_hash = api_hash
            if chat_id is not None:
                account.chat_id = chat_id
                self._peer_cache.pop(phone, None)
            if chat_type is not None:
                account.chat_type = chat_type
                self._peer_cache.pop(phone, None)
            if send_enabled is not None:
                account.send_enabled = send_enabled
                if send_enabled:
                    self._flood_until.pop(phone, None)
                    self._no_accounts_notified = False
            if send_plain is not None:
                account.send_plain = send_plain
            self._save_state()
            snapshot = replace(account)
        if api_changed:
            self._drop_client(phone)
        return snapshot

    def delete_account(self, phone: str, remove_session_file: bool = False) -> None:
        phone = self._normalize_phone(phone)
        with self._lock:
            self._accounts.pop(phone, None)
            self._peer_cache.pop(phone, None)
            self._flood_until.pop(phone, None)
            self._client_locks.pop(phone, None)
            self._no_accounts_notified = False
        self._drop_client(phone)
        if remove_session_file:
            self._clear_session_artifacts(phone)
        self._save_state()
        self._publish_status(f"Аккаунт {phone} удален")

    def refresh_missing_titles(self, timeout_per_account: int = 8) -> bool:
        """Fetch and persist nicknames for authorized accounts without title."""
        with self._lock:
            phones = [
                acc.phone
                for acc in self._accounts.values()
                if not (acc.title or "").strip()
                and (
                    acc.is_authorized
                    or bool(acc.session_string)
                    or os.path.exists(self._session_path(acc.phone))
                )
            ]
        changed = False
        for phone in phones:
            fut = asyncio.run_coroutine_threadsafe(self._refresh_account_title(phone), self.loop)
            try:
                changed = bool(fut.result(timeout=timeout_per_account)) or changed
            except Exception:
                fut.cancel()
                continue
        return changed

    def enqueue_message(self, msg: dict) -> None:
        if self._closed or self.loop.is_closed():
            return
        with self._lock:
            if len(self._inflight) >= self._max_inflight:
                notify = not self._inflight_limit_notified
                self._inflight_limit_notified = True
            else:
                notify = False
                self._inflight_limit_notified = False
        if notify:
            self._publish_status("Очередь Telegram переполнена, часть сообщений пропущена")
            return
        try:
            future = asyncio.run_coroutine_threadsafe(self._broadcast_message(msg), self.loop)
        except RuntimeError:
            # The loop may be stopped between the check above and this call.
            return
        self._track_future(future)

    # ---------- Async internals ----------
    def _send_code_blocking(self, account: TelegramAccount) -> None:
        """Send a login code using a fresh client in the current worker thread."""

        async def send_once() -> None:
            # Fresh StringSession so we can persist it after the code request.
            client = TelegramClient(StringSession(), account.api_id, account.api_hash)
            try:
                await client.connect()
                sent = await asyncio.wait_for(
                    client.send_code_request(account.phone),
                    timeout=30,
                )
                account.phone_code_hash = getattr(sent, "phone_code_hash", None)
                if not account.phone_code_hash:
                    raise ValueError("Telegram не вернул phone_code_hash")
                self._maybe_store_session_string(account, client)
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass

        try:
            asyncio.run(send_once())
        except FloodWaitError as exc:
            msg = f"Flood wait {exc.seconds}s — попробуйте позже"
            self._publish_status(msg)
            logging.warning(msg)
            raise ValueError(msg) from exc
        except PhoneNumberBannedError as exc:
            msg = "Номер заблокирован Telegram"
            self._publish_status(msg)
            logging.warning(msg)
            raise ValueError(msg) from exc
        except PhoneNumberUnoccupiedError as exc:
            msg = "Номер не привязан к Telegram"
            self._publish_status(msg)
            logging.warning(msg)
            raise ValueError(msg) from exc
        except ApiIdInvalidError as exc:
            msg = "API ID/Hash некорректны"
            self._publish_status(msg)
            logging.warning(msg)
            raise ValueError(msg) from exc
        except Exception as exc:
            self._publish_status(f"Не удалось отправить код: {exc}")
            logging.exception("Не удалось отправить код для %s: %s", account.phone, exc)
            raise

        with self._lock:
            account.is_authorized = False
            account.awaiting_password = False
            self._accounts[account.phone] = account
            self._save_state()
        self._publish_status(f"Код отправлен на {account.phone}")
        logging.info("Код отправлен на %s", account.phone)

    async def _verify_imported_session(self, account: TelegramAccount) -> None:
        """Validate provided StringSession and mark account as authorized if valid."""
        client = TelegramClient(StringSession(account.session_string), account.api_id, account.api_hash, loop=self.loop)
        try:
            await self._connect_with_timeout(client)
            authorized = await client.is_user_authorized()
            if not authorized:
                raise ValueError("Сессия не авторизована или истекла")
            me = await client.get_me()
            with self._lock:
                account.is_authorized = True
                account.awaiting_password = False
                self._update_account_title_from_me(account, me)
                self._maybe_store_session_string(account, client)
                self._save_state()
            self._publish_status(f"Сессия для {account.phone} импортирована")
            logging.info("Сессия для %s импортирована", account.phone)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def _do_confirm(self, account: TelegramAccount, code: str, password: Optional[str]) -> None:
        lock = self._get_client_lock(account.phone)
        async with lock:
            client = await self._ensure_client(account)
            if not client.is_connected():
                await self._connect_with_timeout(client)

            if account.awaiting_password:
                if not password:
                    raise ValueError("Нужен пароль 2FA")
                try:
                    await asyncio.wait_for(client.sign_in(password=password), timeout=30)
                except PasswordHashInvalidError as exc:
                    msg = "Неверный пароль 2FA"
                    self._publish_status(msg)
                    raise ValueError(msg) from exc
            else:
                phone_code_hash = (account.phone_code_hash or "").strip()
                if not phone_code_hash:
                    msg = "Сначала запросите код заново"
                    self._publish_status(msg)
                    raise ValueError(msg)
                if not code:
                    raise ValueError("Введите код из Telegram")
                try:
                    await asyncio.wait_for(
                        client.sign_in(phone=account.phone, code=code, phone_code_hash=phone_code_hash),
                        timeout=30,
                    )
                except SessionPasswordNeededError:
                    with self._lock:
                        account.awaiting_password = True
                        self._save_state()
                    if not password:
                        raise ValueError("Нужен пароль 2FA") from None
                    try:
                        await asyncio.wait_for(client.sign_in(password=password), timeout=30)
                    except PasswordHashInvalidError as exc:
                        msg = "Неверный пароль 2FA"
                        self._publish_status(msg)
                        raise ValueError(msg) from exc
                except (PhoneCodeInvalidError, PhoneCodeExpiredError, PhoneCodeHashEmptyError) as exc:
                    msg = "Неверный или просроченный код"
                    self._publish_status(msg)
                    logging.warning("%s для %s", msg, account.phone)
                    raise ValueError(msg) from exc

            authorized = await client.is_user_authorized()
            with self._lock:
                account.is_authorized = authorized
            if not authorized:
                msg = f"Не удалось авторизовать {account.phone}"
                self._publish_status(msg)
                raise ValueError(msg)

            me = await client.get_me()
            with self._lock:
                account.phone_code_hash = None
                account.awaiting_password = False
                self._update_account_title_from_me(account, me)
                self._maybe_store_session_string(account, client)
                self._save_state()
            self._publish_status(f"Телеграм {account.phone} авторизован")
            logging.info("Телеграм %s авторизован", account.phone)

    async def _broadcast_message(self, msg: dict) -> None:
        if self._closed or self.loop.is_closed():
            return
        text_raw = msg.get("message") or ""
        channel = msg.get("channel") or ""
        display = msg.get("display") or msg.get("user") or "anon"
        with self._lock:
            eligible = [
                acc
                for acc in self._accounts.values()
                if acc.send_enabled
                and acc.is_authorized
                and acc.chat_id
                and time.time() >= self._flood_until.get(acc.phone, 0)
            ]
            if eligible:
                self._no_accounts_notified = False
            notify_empty = not eligible and not self._no_accounts_notified
            if notify_empty:
                self._no_accounts_notified = True
        if not eligible:
            if notify_empty:
                self._publish_status("Нет доступных аккаунтов для отправки")
            return

        # Send to all eligible accounts in parallel; each account has its own lock.
        task_accounts = [
            (acc, self._send_to_account(acc, text_raw, channel, display))
            for acc in eligible
        ]
        results = await asyncio.gather(*(task for _, task in task_accounts), return_exceptions=True)
        for (acc, _), res in zip(task_accounts, results):
            if isinstance(res, Exception):
                self._publish_status(f"Ошибка отправки для {acc.phone}: {res}")
                logging.error("Ошибка отправки Telegram-сообщения: %s", res)

    async def _send_to_account(self, acc: TelegramAccount, text_raw: str, channel: str, display: str) -> None:
        with self._lock:
            if self._accounts.get(acc.phone) is not acc:
                return  # account was deleted after the broadcast snapshot
        lock = self._get_client_lock(acc.phone)
        async with lock:
            try:
                client = await self._ensure_client(acc)
                if not client.is_connected():
                    await self._connect_with_timeout(client)
                entity = await self._resolve_entity(client, acc, acc.chat_id)
                payload = text_raw if acc.send_plain else f"[{channel}] {display}: {text_raw}"
                await client.send_message(entity, payload)
            except FloodWaitError as exc:
                with self._lock:
                    self._flood_until[acc.phone] = time.time() + exc.seconds
                self._publish_status(f"FloodWait {exc.seconds}s для {acc.phone}. Пропускаем до истечения.")
            except (AuthKeyUnregisteredError, UserDeactivatedError, SessionRevokedError) as exc:
                # The saved session is dead; stop retrying it on every chat message.
                with self._lock:
                    acc.send_enabled = False
                    acc.is_authorized = False
                    acc.awaiting_password = False
                    self._no_accounts_notified = False
                    self._save_state()
                self._drop_client(acc.phone)
                self._publish_status(
                    f"Сессия {acc.phone} недействительна, отправка отключена. "
                    f"Войдите заново ({exc.__class__.__name__})."
                )
            except Exception:
                # Do not retry automatically: a timeout may happen after Telegram already
                # accepted the message, and a retry would create a duplicate post.
                self._drop_client(acc.phone)
                raise

    async def _ensure_client(self, account: TelegramAccount) -> TelegramClient:
        if account.phone in self._clients:
            return self._clients[account.phone]
        if self._closed or self.loop.is_closed():
            raise RuntimeError("TelegramManager остановлен")

        client = TelegramClient(self._build_session_obj(account), account.api_id, account.api_hash, loop=self.loop)
        await self._connect_with_timeout(client)
        self._maybe_store_session_string(account, client)
        self._secure_session_file(account.phone)
        self._clients[account.phone] = client
        return client

    async def _refresh_account_title(self, phone: str) -> bool:
        phone = self._normalize_phone(phone)
        with self._lock:
            account = self._accounts.get(phone)
        if not account:
            return False
        try:
            client = await self._ensure_client(account)
            if not client.is_connected():
                await self._connect_with_timeout(client)
            me = await client.get_me()
        except Exception:
            return False
        with self._lock:
            old_title = account.title
            old_auth = account.is_authorized
            account.is_authorized = True
            self._update_account_title_from_me(account, me)
            changed = (account.title != old_title) or (account.is_authorized != old_auth)
            if changed:
                self._save_state()
        return changed

    def _update_account_title_from_me(self, account: TelegramAccount, me: Any) -> None:
        title = self._resolve_account_title(me)
        if title:
            account.title = title

    def _resolve_account_title(self, me: Any) -> str | None:
        username = (getattr(me, "username", "") or "").strip()
        if username:
            return f"@{username}"
        first_name = (getattr(me, "first_name", "") or "").strip()
        last_name = (getattr(me, "last_name", "") or "").strip()
        full_name = f"{first_name} {last_name}".strip()
        if full_name:
            return full_name
        user_id = getattr(me, "id", None)
        if user_id is not None:
            return f"id{user_id}"
        return None

    async def _resolve_entity(self, client: TelegramClient, account: TelegramAccount, chat_id: str):
        phone = account.phone
        if chat_id in self._peer_cache.get(phone, {}):
            return self._peer_cache[phone][chat_id]
        cid = (chat_id or "").strip()
        try_ids = []
        chat_type = (account.chat_type or "auto").lower()

        def add_candidate(v: Any) -> None:
            if v not in try_ids:
                try_ids.append(v)

        if cid.startswith(("https://t.me/", "http://t.me/")):
            add_candidate(cid)
            short = cid.split("t.me/", 1)[1].strip("/")
            if short and not short.startswith("+"):
                add_candidate(short if short.startswith("@") else f"@{short}")
        elif cid.startswith("@"):
            add_candidate(cid)

        is_numeric = cid.lstrip("-").isdigit()
        is_negative = cid.startswith("-") and is_numeric
        if chat_type == "channel":
            if is_negative:
                add_candidate(int(cid))
            elif is_numeric:
                # Explicit channel mode allows a bare -100... id without the prefix.
                add_candidate(int(f"-100{cid}"))
                add_candidate(int(cid))
        elif chat_type == "auto":
            if is_negative:
                add_candidate(int(cid))
            elif is_numeric:
                # Do not guess -100... here: a wrong guess may post to another channel.
                add_candidate(int(cid))
        elif chat_type == "user" and is_numeric:
            add_candidate(int(cid))

        if not try_ids:
            add_candidate(cid)

        last_exc: Exception | None = None
        for candidate in try_ids:
            try:
                entity = await client.get_entity(candidate)
                self._peer_cache.setdefault(phone, {})[chat_id] = entity
                return entity
            except Exception as exc:
                last_exc = exc
                continue
        if chat_type == "user":
            raise ValueError("Не удалось найти пользователя. Укажите @username или ссылку t.me.") from last_exc
        raise last_exc or ValueError("Не удалось определить чат")

    # ---------- Persistence ----------
    def _load_state(self) -> None:
        data = load_json(STATE_FILE, None)
        if data is None:
            for legacy in LEGACY_STATE_FILES:
                legacy_data = load_json(legacy, None)
                if legacy_data is not None:
                    data = legacy_data
                    break
        if not isinstance(data, dict):
            return

        known_fields = {field.name for field in fields(TelegramAccount)}
        with self._lock:
            for item in data.get("accounts", []):
                if not isinstance(item, dict):
                    continue
                filtered = {key: value for key, value in item.items() if key in known_fields}
                filtered.setdefault("chat_type", "auto")
                filtered.setdefault("send_plain", False)
                filtered.setdefault("send_enabled", True)
                filtered.setdefault("session_string", None)
                filtered.setdefault("phone_code_hash", None)
                # A pending 2FA state lives in the Telethon client, not on disk.
                filtered["awaiting_password"] = False
                filtered["phone"] = self._normalize_phone(filtered.get("phone", ""))
                try:
                    account = TelegramAccount(**filtered)
                except Exception as exc:
                    logging.warning("Пропущена некорректная запись accounts.json: %s", exc)
                    continue
                self._accounts[account.phone] = account

    def _save_state(self) -> None:
        with self._lock:
            data = {"accounts": [asdict(acc) for acc in self._accounts.values()]}
            save_json_atomic(STATE_FILE, data)

    # ---------- Utils ----------
    def _get_or_create_account(self, api_id: int, api_hash: str, phone: str) -> TelegramAccount:
        phone = self._normalize_phone(phone)
        drop_client = False
        with self._lock:
            account = self._accounts.get(phone)
            if account is None:
                account = TelegramAccount(phone=phone, api_id=api_id, api_hash=api_hash)
                self._accounts[phone] = account
            else:
                drop_client = (account.api_id != api_id) or (account.api_hash != api_hash)
                account.api_id = api_id
                account.api_hash = api_hash
            self._save_state()
        if drop_client:
            self._drop_client(phone)
        return account

    def _require_account(self, phone: str) -> TelegramAccount:
        with self._lock:
            phone = self._normalize_phone(phone)
            if phone not in self._accounts:
                raise ValueError("Аккаунт не найден, сначала запросите код")
            return self._accounts[phone]

    def _get_account_any(self, phone: str) -> TelegramAccount:
        with self._lock:
            phone = self._normalize_phone(phone)
            account = self._accounts.get(phone)
            if account is None:
                raise ValueError("Сначала запросите код для этого номера")
            return account

    def _get_client_lock(self, phone: str) -> asyncio.Lock:
        with self._lock:
            phone = self._normalize_phone(phone)
            lock = self._client_locks.get(phone)
            if not lock:
                lock = asyncio.Lock()
                self._client_locks[phone] = lock
            return lock

    def _normalize_phone(self, phone: str) -> str:
        """Normalize phone to a canonical +XXXXXXXX format (best effort)."""
        return normalize_phone(phone)

    def _session_path(self, phone: str) -> str:
        sanitized = "".join(ch for ch in phone if ch.isdigit() or ch == "+").replace("+", "")
        return os.path.join(self._session_dir, f"{sanitized or 'session'}.session")

    def _build_session_obj(self, account: TelegramAccount):
        """Return a session object for Telethon (StringSession preferred)."""
        if account.session_string:
            return StringSession(account.session_string)
        session_file = self._session_path(account.phone)
        # Для старых сессий сохраняем совместимость с файловым форматом.
        if os.path.exists(session_file):
            try:
                os.makedirs(os.path.dirname(session_file), exist_ok=True)
            except Exception:
                pass
            return session_file
        # Новые логины — сразу в StringSession, чтобы сохранять в accounts.json.
        return StringSession()

    def _clear_session_artifacts(self, phone: str) -> None:
        phone = self._normalize_phone(phone)
        try:
            os.remove(self._session_path(phone))
        except FileNotFoundError:
            return
        except Exception:
            logging.debug("Не удалось удалить файл сессии для %s", phone)

    def _secure_session_file(self, phone: str) -> None:
        path = self._session_path(phone)
        if os.path.exists(path):
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass

    def _maybe_store_session_string(self, account: TelegramAccount, client: TelegramClient) -> None:
        """Persist StringSession to accounts.json if available."""
        try:
            if isinstance(client.session, StringSession):
                session_str = client.session.save()
                if session_str and session_str != account.session_string:
                    account.session_string = session_str
                    self._save_state()
            self._secure_session_file(account.phone)
        except Exception:  # pragma: no cover
            logging.warning("Не удалось сохранить StringSession для %s", account.phone)

    async def _connect_with_timeout(self, client: TelegramClient, timeout: int = 15) -> None:
        try:
            await asyncio.wait_for(client.connect(), timeout=timeout)
        except Exception as exc:
            msg = f"Не удалось подключиться к Telegram: {exc}"
            self._publish_status(msg)
            logging.warning(msg)
            raise

    def _drop_client(self, phone: str) -> None:
        """Disconnect and forget a cached client without blocking indefinitely."""
        phone = self._normalize_phone(phone)
        client = self._clients.pop(phone, None)
        if not client:
            return
        if threading.current_thread() is self._loop_thread:
            # Already on the Telegram loop: schedule without waiting.
            self.loop.create_task(client.disconnect())
            return
        if self._closed or self.loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(client.disconnect(), self.loop).result(timeout=5)
        except Exception as exc:
            logging.debug("Не удалось отключить Telegram-клиент %s: %s", phone, exc)

    def _publish_status(self, text: str) -> None:
        try:
            self.bus.publish({"type": "status", "message": text})
        except Exception:
            pass
        # Status text can contain phone numbers; keep it out of INFO logs.
        logging.debug(text)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)

        def handle_exception(loop, context):
            logging.error("Ошибка в Telegram event loop: %s", context.get("message"), exc_info=context.get("exception"))

        self.loop.set_exception_handler(handle_exception)
        self.loop.run_forever()

    async def _graceful_shutdown(self, clients: list[TelegramClient]) -> None:
        """Disconnect clients, cancel pending tasks, stop loop."""
        async def _disc(client: TelegramClient) -> None:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except Exception:
                pass

        if clients:
            try:
                await asyncio.gather(*[_disc(c) for c in clients], return_exceptions=True)
            except Exception:
                pass

        current = asyncio.current_task()
        tasks = [t for t in asyncio.all_tasks() if t is not current and not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            except Exception:
                pass
        self._clear_inflight()
        try:
            await self.loop.shutdown_asyncgens()
        except Exception:
            pass
        try:
            await self.loop.shutdown_default_executor()
        except Exception:
            pass
        self.loop.stop()

    def _track_future(self, fut: concurrent.futures.Future) -> None:
        with self._lock:
            if self._closed:
                fut.cancel()
                return
            self._inflight.add(fut)

        def _done(_):
            with self._lock:
                self._inflight.discard(fut)

        fut.add_done_callback(_done)

    def _clear_inflight(self) -> None:
        with self._lock:
            inflight = list(self._inflight)
            self._inflight.clear()
        for fut in inflight:
            try:
                fut.cancel()
            except Exception:
                pass
