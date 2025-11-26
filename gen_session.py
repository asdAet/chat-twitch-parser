import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession
import json
import os

# Путь до файла аккаунтов
STATE_FILE = "accounts.json"

# Заполните свои данные. Телефон ОБЯЗАТЕЛЬНО как строка с плюсом.
api_id = 32822982
api_hash = "cb899d53e77c06047bb145619d119617"
phone = "+79225506227"


async def main() -> None:
    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        await client.start(phone=phone)  # попросит код и, если нужно, пароль 2FA
        print("\nВаша StringSession:\n")
        session_str = client.session.save()
        print(session_str)
        _persist_account(session_str)


def _persist_account(session_str: str) -> None:
    """Сохранить/обновить запись в accounts.json автоматически."""
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    data = {"accounts": []}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {"accounts": []}
    if not isinstance(data, dict) or "accounts" not in data:
        data = {"accounts": []}

    def norm_phone(val: str) -> str:
        raw = (val or "").strip().replace(" ", "")
        if raw.startswith("+"):
            return raw
        digits = "".join(ch for ch in raw if ch.isdigit())
        return f"+{digits}" if digits else raw

    phone_norm = norm_phone(phone)

    # Обновляем/добавляем запись по номеру.
    updated = False
    for acc in data["accounts"]:
        if norm_phone(acc.get("phone", "")) == phone_norm:
            acc.update(
                {
                    "phone": phone_norm,
                    "api_id": api_id,
                    "api_hash": api_hash,
                    "chat_id": acc.get("chat_id", ""),
                    "chat_type": acc.get("chat_type", "auto"),
                    "send_enabled": acc.get("send_enabled", True),
                    "send_plain": acc.get("send_plain", False),
                    "is_authorized": True,
                    "title": acc.get("title"),
                    "session_string": session_str,
                }
            )
            updated = True
            break

    if not updated:
        data["accounts"].append(
            {
                "phone": phone_norm,
                "api_id": api_id,
                "api_hash": api_hash,
                "chat_id": "",
                "chat_type": "auto",
                "send_enabled": True,
                "send_plain": False,
                "is_authorized": True,
                "title": None,
                "session_string": session_str,
            }
        )

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\nСессия сохранена в {STATE_FILE} для телефона {phone_norm}")


if __name__ == "__main__":
    asyncio.run(main())
