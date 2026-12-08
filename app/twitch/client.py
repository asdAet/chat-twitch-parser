import logging
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from typing import Optional

from config import Settings
from message_bus import MessageBus


class TwitchAuthError(RuntimeError):
    """Raised when Twitch explicitly rejects IRC authentication."""


class TwitchChatClient(threading.Thread):
    """Minimal Twitch IRC client that forwards messages to the message bus."""

    def __init__(
        self,
        settings: Settings,
        bus: MessageBus,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        super().__init__(daemon=True)
        self.settings = settings
        self.bus = bus
        self.stop_event = stop_event or threading.Event()
        self._sock: Optional[socket.socket] = None
        self._anonymous_attempt = False

    def run(self) -> None:
        reconnect_delay = 5
        while not self.stop_event.is_set():
            try:
                self._connect()
                self._listen_loop()
            except TwitchAuthError as exc:
                logging.warning("Twitch auth error: %s", exc)
                self._publish_status(str(exc))
                break
            except Exception as exc:  # pylint: disable=broad-except
                logging.warning("Twitch client error: %s", exc)
                time.sleep(reconnect_delay)
            finally:
                self._close_socket()

    def _connect(self) -> None:
        logging.info(
            "Connecting to Twitch IRC %s:%s (ssl=%s)",
            self.settings.irc_host,
            self.settings.irc_port,
            self.settings.use_ssl,
        )
        token = self._format_pass_token(self.settings.oauth_token)
        self._anonymous_attempt = token is None
        raw_sock = socket.create_connection(
            (self.settings.irc_host, self.settings.irc_port), timeout=20
        )
        try:
            raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        if self.settings.use_ssl:
            context = ssl.create_default_context()
            raw_sock = context.wrap_socket(raw_sock, server_hostname=self.settings.irc_host)
        raw_sock.settimeout(8 if self._anonymous_attempt else 30)
        self._sock = raw_sock

        if token:
            self._send(f"PASS {token}")
        else:
            self._publish_status(
                "OAuth токен не указан, пробую подключиться без авторизации. "
                "Если Twitch отклонит вход, нужен токен со scope chat:read."
            )
        self._send(f"NICK {self.settings.nickname}")
        # Ask for tags + membership to receive user badges/roles.
        self._send("CAP REQ :twitch.tv/tags twitch.tv/membership")
        self._send(f"JOIN #{self.settings.channel}")

    def _listen_loop(self) -> None:
        buffer = ""
        assert self._sock is not None
        while not self.stop_event.is_set():
            try:
                data = self._sock.recv(4096)
            except socket.timeout:
                if self._anonymous_attempt:
                    raise TwitchAuthError(self._auth_error_message())
                # Keepalive to avoid idle disconnects.
                self._send("PING :keepalive")
                continue
            if not data:
                raise ConnectionError("Disconnected from Twitch IRC")
            buffer += data.decode("utf-8", errors="ignore")
            while "\r\n" in buffer:
                line, buffer = buffer.split("\r\n", 1)
                self._handle_line(line)

    def _handle_line(self, line: str) -> None:
        if line.startswith("PING"):
            self._send(line.replace("PING", "PONG", 1))
            return

        if "PRIVMSG" in line:
            message_payload = self._parse_privmsg(line)
            if message_payload:
                self.bus.publish(message_payload)
            return

        if line.startswith(":"):
            prefix, rest = line[1:].split(" ", 1)
            user = prefix.split("!", 1)[0]

            # Parse IRC command token.
            cmd = rest.split(" ", 1)[0]
            cmd_lower = cmd.lower()

            # Show only important notices; skip noisy JOIN/PART/NAMES spam.
            if cmd_lower == "join" or cmd_lower == "part":
                # Only show our own join/part to confirm presence.
                if user.lower() == self.settings.nickname.lower():
                    channel = rest.split()[1].lstrip("#") if len(rest.split()) > 1 else self.settings.channel
                    action = "зашёл" if cmd_lower == "join" else "вышел"
                    self._publish_status(f"{user} {action} в #{channel}")
                return

            if cmd_lower == "notice" or " NOTICE " in rest:
                text = rest.split(" :", 1)[1] if " :" in rest else rest
                self._publish_status(text)
                if self._is_auth_failure(text):
                    raise TwitchAuthError(self._auth_error_message())
                return

            # IRC numerics: show only warnings/errors (4xx/5xx), suppress MOTD/NAMES/etc.
            if cmd.isdigit():
                if cmd.startswith(("4", "5")):
                    # Include the trailing message after the code.
                    text = rest.split(" :", 1)[1] if " :" in rest else rest
                    self._publish_status(text or rest)
                    if self._is_auth_failure(text or rest):
                        raise TwitchAuthError(self._auth_error_message())
                return

        # Ignore everything else to keep console clean.

    def _parse_privmsg(self, line: str) -> Optional[dict]:
        # Format with tags: @tags :user!user@... PRIVMSG #channel :message
        try:
            tags: dict[str, str] = {}
            rest = line
            if rest.startswith("@"):
                tags_part, rest = rest[1:].split(" ", 1)
                for item in tags_part.split(";"):
                    if "=" in item:
                        k, v = item.split("=", 1)
                        tags[k] = v
                    else:
                        tags[item] = ""

            if rest.startswith(":"):
                prefix, payload = rest[1:].split(" ", 1)
            else:
                return None

            user = prefix.split("!", 1)[0]
            if " :" in payload:
                meta, text = payload.split(" :", 1)
            else:
                meta, text = payload, ""
            parts = meta.split()
            channel_name = parts[1].lstrip("#") if len(parts) > 1 else self.settings.channel

            display_name = tags.get("display-name") or user
            badges_raw = tags.get("badges", "")
            badges = [b.split("/", 1)[0] for b in badges_raw.split(",") if b]
            is_mod = tags.get("mod") == "1" or "moderator" in badges
            room_id = tags.get("room-id")
            user_id = tags.get("user-id")
            is_owner = bool(
                ("broadcaster" in badges)
                or (room_id and user_id and room_id == user_id)
                or user.lower() == channel_name.lower()
            )
            is_vip = "vip" in badges
            is_sub = tags.get("subscriber") == "1" or "subscriber" in badges

            return {
                "type": "chat",
                "user": user,
                "display": display_name,
                "channel": channel_name,
                "message": text,
                "timestamp": self._now_iso(),
                "color": tags.get("color"),
                "badges": badges,
                "is_mod": is_mod,
                "is_owner": is_owner,
                "is_vip": is_vip,
                "is_sub": is_sub,
            }
        except Exception:  # pylint: disable=broad-except
            logging.debug("Failed to parse line: %s", line)
            return None

    def _send(self, command: str) -> None:
        if not self._sock:
            raise RuntimeError("Socket is not connected.")
        data = f"{command}\r\n".encode("utf-8")
        self._sock.sendall(data)

    def _close_socket(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _format_pass_token(raw: Optional[str]) -> Optional[str]:
        """Normalize token to Twitch-required 'oauth:' format; None means anonymous attempt."""
        token = (raw or "").strip()
        if not token or token.upper() == "SCHMOOPIIE":
            return None
        if token.lower().startswith("oauth:"):
            # Normalize prefix to lowercase while keeping the actual secret intact.
            return f"oauth:{token.split(':', 1)[1]}"
        return f"oauth:{token}"

    def _publish_status(self, message: str) -> None:
        self.bus.publish({"type": "status", "message": message, "timestamp": self._now_iso()})

    def _auth_error_message(self) -> str:
        if self._format_pass_token(self.settings.oauth_token):
            return (
                "Twitch отклонил OAuth токен. Проверьте, что токен не истек, "
                "имеет scope chat:read и ник совпадает с аккаунтом токена."
            )
        return (
            "Twitch отклонил вход без OAuth токена. "
            "Для чтения IRC-чата нужен токен со scope chat:read."
        )

    @staticmethod
    def _is_auth_failure(message: str) -> bool:
        text = message.lower()
        return "login authentication failed" in text or "improperly formatted auth" in text
