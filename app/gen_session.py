import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession

from .storage import load_json, save_json_atomic
from .utils import normalize_phone

# Путь до файла аккаунтов
STATE_FILE = "accounts.json"

# Заполните свои данные. Телефон ОБЯЗАТЕЛЬНО как строка с плюсом.
api_id = 00000000
api_hash = ""
phone = "+00000000000"


async def main() -> None:
    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        await client.start(phone=phone)  # попросит код и, если нужно, пароль 2FA
        print("\nВаша StringSession:\n")
        session_str = client.session.save()
        print(session_str)
        _persist_account(session_str)


def _persist_account(session_str: str) -> None:
    """Сохранить/обновить запись в accounts.json автоматически."""
    data = load_json(STATE_FILE, {"accounts": []})
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), list):
        data = {"accounts": []}

    phone_norm = normalize_phone(phone)
    if not phone_norm:
        raise ValueError("Укажите телефон в формате +7999...")

    # Обновляем/добавляем запись по номеру.
    for acc in data["accounts"]:
        if not isinstance(acc, dict):
            continue
        if normalize_phone(acc.get("phone", "")) == phone_norm:
            acc.update(
                {
                    "phone": phone_norm,
                    "api_id": api_id,
                    "api_hash": api_hash,
                    "is_authorized": True,
                    "awaiting_password": False,
                    "session_string": session_str,
                }
            )
            break
    else:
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
                "awaiting_password": False,
                "title": None,
                "phone_code_hash": None,
                "session_string": session_str,
            }
        )

    save_json_atomic(STATE_FILE, data)
    print(f"\nСессия сохранена в {STATE_FILE} для телефона {phone_norm}")


if __name__ == "__main__":
    asyncio.run(main())
