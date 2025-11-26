from __future__ import annotations

import asyncio
import logging
import json
import os
import threading
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional
from concurrent.futures import TimeoutError

from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    FloodWaitError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberUnoccupiedError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession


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


class TelegramManager:
    """Async Telethon manager with per-account clients and global loop."""

    def __init__(self, bus: Any) -> None:
        self.bus = bus
        self._accounts: Dict[str, TelegramAccount] = {}
        self._pending: Dict[str, TelegramAccount] = {}
        self._clients: Dict[str, TelegramClient] = {}
        self._peer_cache: Dict[str, Dict[str, Any]] = {}
        self._client_locks: Dict[str, asyncio.Lock] = {}
        self._lock = threading.Lock()

        self.loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._loop_thread.start()

        self._load_state()

    # ---------- Public API ----------
    def list_accounts(self) -> List[TelegramAccount]:
        with self._lock:
            return list(self._accounts.values())

    def request_code(self, api_id: int, api_hash: str, phone: str) -> str:
        phone = self._normalize_phone(phone)
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not phone.startswith("+") or len(digits) < 10:
            raise ValueError("Телефон должен быть в формате +7999... (мин. 10 цифр)")
        if not api_id or api_id <= 0:
            raise ValueError("API ID должен быть положительным числом")
        if not api_hash or len(str(api_hash).strip()) < 10:
            raise ValueError("API Hash указан некорректно")

        account = self._get_or_create_account(api_id, api_hash, phone, persist=True)
        fut = asyncio.run_coroutine_threadsafe(self._send_code(account), self.loop)
        try:
            fut.result(timeout=45)
        except TimeoutError:
            msg = "Отправка кода зависла, попробуйте ещё раз"
            self._publish_status(msg)
            raise TimeoutError("Отправка кода истекла по таймауту (45s)")
        return "Код отправлен"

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
            msg = "Подтверждение кода зависло, попробуйте ещё раз"
            self._publish_status(msg)
            raise TimeoutError("Подтверждение кода истекло по таймауту (45s)")
        return "Авторизовано"

    def update_chat(self, phone: str, chat_id: str, chat_type: Optional[str] = None) -> None:
        phone = self._normalize_phone(phone)
        account = self._require_account(phone)
        account.chat_id = chat_id
        if chat_type:
            account.chat_type = chat_type
        self._peer_cache.pop(phone, None)
        self._save_state()

    def set_send_enabled(self, phone: str, enabled: bool) -> None:
        phone = self._normalize_phone(phone)
        account = self._require_account(phone)
        account.send_enabled = enabled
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
        account = self._require_account(phone)
        api_changed = False
        if api_id is not None:
            api_changed = api_changed or account.api_id != api_id
            account.api_id = api_id
        if api_hash is not None:
            api_changed = api_changed or account.api_hash != api_hash
            account.api_hash = api_hash
        if chat_id is not None:
            account.chat_id = chat_id
        if chat_type is not None:
            account.chat_type = chat_type
        if send_enabled is not None:
            account.send_enabled = send_enabled
        if send_plain is not None:
            account.send_plain = send_plain
        if api_changed:
            self._drop_client(phone)
        self._save_state()
        return account

    def delete_account(self, phone: str, remove_session_file: bool = False) -> None:
        phone = self._normalize_phone(phone)
        with self._lock:
            acc = self._accounts.pop(phone, None)
            self._pending.pop(phone, None)
            self._peer_cache.pop(phone, None)
        client = self._clients.pop(phone, None)
        if client:
            asyncio.run_coroutine_threadsafe(client.disconnect(), self.loop).result()
        self._save_state()
        self._publish_status(f"Аккаунт {phone} удален")

    def enqueue_message(self, msg: dict) -> None:
        asyncio.run_coroutine_threadsafe(self._broadcast_message(msg), self.loop)

    # ---------- Async internals ----------
    async def _send_code(self, account: TelegramAccount) -> None:
        lock = self._get_client_lock(account.phone)
        async with lock:
            # Сбрасываем старый клиент/сессию перед новой отправкой кода.
            await self._reset_client_session(account)
            client = await self._ensure_client(account)
            await client.connect()
            self._publish_status(f"Запрос кода для {account.phone}...")
            try:
                try:
                    await asyncio.wait_for(client.send_code_request(account.phone), timeout=30)
                except Exception:
                    # Fallback: force SMS if первый запрос не прошёл (иногда Telegram предпочитает app code).
                    await asyncio.wait_for(client.send_code_request(account.phone, force_sms=True), timeout=30)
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
            except Exception as exc:  # pragma: no cover
                self._publish_status(f"Не удалось отправить код: {exc}")
                logging.exception("Не удалось отправить код для %s: %s", account.phone, exc)
                raise

            # Ensure account is persisted and visible in UI right after code request.
            account.is_authorized = False
            with self._lock:
                self._accounts[account.phone] = account
            self._save_state()
            self._publish_status(f"Код отправлен на {account.phone}")
            logging.info("Код отправлен на %s", account.phone)

    async def _do_confirm(self, account: TelegramAccount, code: str, password: Optional[str]) -> None:
        lock = self._get_client_lock(account.phone)
        async with lock:
            client = await self._ensure_client(account)
            await client.connect()
            try:
                await asyncio.wait_for(client.sign_in(phone=account.phone, code=code), timeout=30)
            except SessionPasswordNeededError:
                if not password:
                    self._publish_status("Нужен пароль 2FA")
                    logging.warning("Нужен пароль 2FA для %s", account.phone)
                    raise
                await asyncio.wait_for(client.sign_in(password=password), timeout=30)
            except (PhoneCodeInvalidError, PhoneCodeExpiredError) as exc:
                msg = "Неверный или просроченный код"
                self._publish_status(msg)
                logging.warning("%s для %s", msg, account.phone)
                raise ValueError(msg) from exc
            account.is_authorized = await client.is_user_authorized()
            if account.is_authorized:
                account.session_string = client.session.save()
                self._publish_status(f"Телеграм {account.phone} авторизован")
                logging.info("Телеграм %s авторизован", account.phone)
            else:
                msg = f"Не удалось авторизовать {account.phone}"
                self._publish_status(msg)
                logging.warning(msg)
            self._promote_pending(account.phone, account)

    async def _broadcast_message(self, msg: dict) -> None:
        text_raw = msg.get("message") or ""
        channel = msg.get("channel") or ""
        display = msg.get("display") or msg.get("user") or "anon"
        async with asyncio.Lock():
            accounts = list(self._accounts.values())
        tasks = []
        for acc in accounts:
            if not acc.send_enabled or not acc.is_authorized:
                continue
            if not acc.chat_id:
                self._publish_status(f"Пропуск {acc.phone}: не задан ID чата")
                continue
            tasks.append(self._send_to_account(acc, text_raw, channel, display))
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _send_to_account(self, acc: TelegramAccount, text_raw: str, channel: str, display: str) -> None:
        lock = self._get_client_lock(acc.phone)
        async with lock:
            try:
                client = await self._ensure_client(acc)
                if not client.is_connected():
                    await client.connect()
                entity = await self._resolve_entity(client, acc, acc.chat_id)
                payload = text_raw if acc.send_plain else f"[{channel}] {display}: {text_raw}"
                await client.send_message(entity, payload)
            except Exception as exc:  # pragma: no cover
                self._publish_status(f"Ошибка отправки для {acc.phone}: {exc}")

    async def _ensure_client(self, account: TelegramAccount) -> TelegramClient:
        if account.phone in self._clients:
            return self._clients[account.phone]
        session = StringSession(account.session_string or "")
        client = TelegramClient(session, account.api_id, account.api_hash, loop=self.loop)
        await client.connect()
        self._clients[account.phone] = client
        return client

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

        if cid.startswith("@") or cid.startswith("https://t.me/") or cid.startswith("http://t.me/"):
            add_candidate(cid)
        if chat_type in {"channel", "auto"}:
            if cid.startswith("-100") and cid[4:].isdigit():
                add_candidate(int(cid))
            elif cid.lstrip("-").isdigit():
                add_candidate(int(f"-100{cid.lstrip('-')}"))
                try:
                    add_candidate(int(cid))
                except ValueError:
                    pass
        if chat_type in {"user", "auto"}:
            if cid.startswith("@") or cid.startswith("https://t.me/") or cid.startswith("http://t.me/"):
                add_candidate(cid)
            elif cid.lstrip("-").isdigit() and chat_type == "user":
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
        data = None
        if os.path.exists(STATE_FILE):
            try:
                with open(STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                data = None
        else:
            for legacy in LEGACY_STATE_FILES:
                if os.path.exists(legacy):
                    try:
                        with open(legacy, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        break
                    except Exception:
                        data = None
        with self._lock:
            if not data:
                return
            for item in data.get("accounts", []):
                try:
                    item.setdefault("chat_type", "auto")
                    item.setdefault("send_plain", False)
                    item.setdefault("send_enabled", True)
                    item.setdefault("session_string", None)
                    item["phone"] = self._normalize_phone(item.get("phone", ""))
                    acc = TelegramAccount(**item)
                    self._accounts[acc.phone] = acc
                except Exception:
                    continue

    def _save_state(self) -> None:
        with self._lock:
            data = {"accounts": [asdict(acc) for acc in self._accounts.values()]}
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _promote_pending(self, phone: str, account: TelegramAccount) -> None:
        with self._lock:
            if phone in self._pending:
                self._pending.pop(phone, None)
            # Always persist latest auth/session info.
            self._accounts[phone] = account
            self._save_state()

    # ---------- Utils ----------
    def _get_or_create_account(self, api_id: int, api_hash: str, phone: str, persist: bool = True) -> TelegramAccount:
        phone = self._normalize_phone(phone)
        with self._lock:
            account = self._accounts.get(phone) or self._pending.get(phone)
            if account is None:
                account = TelegramAccount(phone=phone, api_id=api_id, api_hash=api_hash)
                if persist:
                    self._accounts[phone] = account
                    self._save_state()
                else:
                    self._pending[phone] = account
            else:
                api_changed = (account.api_id != api_id) or (account.api_hash != api_hash)
                account.api_id = api_id
                account.api_hash = api_hash
                if account.phone in self._accounts:
                    if api_changed:
                        self._drop_client(account.phone)
                    self._save_state()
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
            account = self._accounts.get(phone) or self._pending.get(phone)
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
        raw = (phone or "").strip().replace(" ", "")
        if not raw:
            return ""
        if raw.startswith("+"):
            return raw
        digits = "".join(ch for ch in raw if ch.isdigit())
        if not digits:
            return ""
        # Heuristic: convert Russian 8XXXXXXXXXX to +7XXXXXXXXXX
        if len(digits) == 11 and digits.startswith("8"):
            return "+7" + digits[1:]
        return f"+{digits}"

    async def _reset_client_session(self, account: TelegramAccount) -> None:
        """Drop cached client/session for this account (used on auth failures)."""
        phone = account.phone
        client = self._clients.pop(phone, None)
        if client:
            try:
                await asyncio.wait_for(client.log_out(), timeout=10)
            except Exception:
                try:
                    await asyncio.wait_for(client.disconnect(), timeout=5)
                except Exception:
                    pass
        account.session_string = None
        account.is_authorized = False

    def _drop_client(self, phone: str) -> None:
        """Disconnect and forget cached client for a phone (e.g., when API keys change)."""
        phone = self._normalize_phone(phone)
        client = self._clients.pop(phone, None)
        if client:
            try:
                if asyncio.get_running_loop() is self.loop:
                    fut = client.disconnect()
                    if asyncio.iscoroutine(fut):
                        self.loop.create_task(fut)
                else:
                    asyncio.run_coroutine_threadsafe(client.disconnect(), self.loop).result()
            except Exception:
                pass

    def _publish_status(self, text: str) -> None:
        try:
            self.bus.publish({"type": "status", "message": text})
        except Exception:
            pass
        logging.info(text)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
