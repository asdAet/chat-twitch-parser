# Twitch Chat Relay (Flet UI)

Легкий ридер чата Twitch с интерфейсом на Flet (Material). Авторизация не нужна — достаточно указать ник и канал.

## Быстрая настройка без аргументов
Откройте `config.py` и укажите в начале файла:
```python
DEFAULT_NICKNAME = "your_nickname"
DEFAULT_CHANNEL = "channel_name"  # можно оставить таким же, как ник
```
После этого достаточно запустить `python3 main.py` без параметров.

## Запуск
1. Установите зависимости:
   ```bash
   pip install flet
   ```
2. Запустите с параметрами (если не заполнили `config.py`):
   ```bash
   python3 main.py --nick ваш_ник --channel канал
   ```
   Откроется десктопное окно Flet (не браузер). OAuth не требуется; при желании можно передать `--token` для подключения от имени аккаунта.

Параметры среды (опционально):
- `TWITCH_NICK` — ник.
- `TWITCH_CHANNEL` — канал (если не указан, используется ник).
- `TWITCH_OAUTH_TOKEN` — OAuth токен, если нужен.
- `TWITCH_IRC_HOST` / `TWITCH_IRC_PORT` / `TWITCH_USE_SSL` — параметры IRC.

## Структура
- `main.py` — точка входа, запуск Twitch клиента и Flet UI.
- `twitch_client.py` — подключение к Twitch IRC и публикация событий.
- `message_bus.py` — минимальный pub/sub.
- `ui_flet.py` — интерфейс на Flet (Material).
