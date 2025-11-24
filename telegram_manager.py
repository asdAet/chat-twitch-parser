from __future__ import annotations

import asyncio
import json
import os
import threading
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional

from telethon import TelegramClient
from telethon.errors import PhoneCodeExpiredError, PhoneCodeInvalidError, SessionPasswordNeededError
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
        if not phone.startswith("+"):
            raise ValueError("Телефон должен быть в формате +7999...")
        account = self._get_or_create_account(api_id, api_hash, phone, persist=False)
        fut = asyncio.run_coroutine_threadsafe(self._send_code(account), self.loop)
        fut.result()
        return "Код отправлен"

    def confirm_code(self, phone: str, code: str, password: Optional[str] = None) -> str:
        phone = self._normalize_phone(phone)
        account = self._get_account_any(phone)
        fut = asyncio.run_coroutine_threadsafe(self._do_confirm(account, code, password), self.loop)
        fut.result()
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
        if api_id is not None:
            account.api_id = api_id
        if api_hash is not None:
            account.api_hash = api_hash
        if chat_id is not None:
            account.chat_id = chat_id
        if chat_type is not None:
            account.chat_type = chat_type
        if send_enabled is not None:
            account.send_enabled = send_enabled
        if send_plain is not None:
            account.send_plain = send_plain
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
        client = await self._ensure_client(account)
        await client.connect()
        await client.send_code_request(account.phone)
        self._publish_status(f"Код отправлен на {account.phone}")

    async def _do_confirm(self, account: TelegramAccount, code: str, password: Optional[str]) -> None:
        client = await self._ensure_client(account)
        await client.connect()
        try:
            await client.sign_in(phone=account.phone, code=code)
        except SessionPasswordNeededError:
            if not password:
                raise
            await client.sign_in(password=password)
        except (PhoneCodeInvalidError, PhoneCodeExpiredError) as exc:
            raise ValueError("Неверный или просроченный код") from exc
        account.is_authorized = await client.is_user_authorized()
        if account.is_authorized:
            account.session_string = client.session.save()
            self._publish_status(f"Телеграм {account.phone} авторизован")
        else:
            self._publish_status(f"Не удалось авторизовать {account.phone}")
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
                account.api_id = api_id
                account.api_hash = api_hash
                if account.phone in self._accounts:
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

    def _get_client_lock(self, phone: str) -> threading.Lock:
        with self._lock:
            lock = self._client_locks.get(phone)
            if not lock:
                lock = threading.Lock()
                self._client_locks[phone] = lock
            return lock

    def _normalize_phone(self, phone: str) -> str:
        return (phone or "").strip().replace(" ", "")

    def _publish_status(self, text: str) -> None:
        try:
            self.bus.publish({"type": "status", "message": text})
        except Exception:
            pass

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
