import logging
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from typing import Optional

from config import Settings
from message_bus import MessageBus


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

    def run(self) -> None:
        reconnect_delay = 5
        while not self.stop_event.is_set():
            try:
                self._connect()
                self._listen_loop()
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
        raw_sock.settimeout(30)
        self._sock = raw_sock

        token = self.settings.oauth_token or "SCHMOOPIIE"
        if not token.startswith("oauth:") and token != "SCHMOOPIIE":
            token = f"oauth:{token}"
        self._send(f"PASS {token}")
        self._send(f"NICK {self.settings.nickname}")
        # Ask for tags + membership to receive user badges/roles.
        self._send("CAP REQ :twitch.tv/tags twitch.tv/membership")
        self._send(f"JOIN #{self.settings.channel}")
        self.bus.publish(
            {
                "type": "status",
                "message": f"Connected to #{self.settings.channel}",
                "timestamp": self._now_iso(),
            }
        )

    def _listen_loop(self) -> None:
        buffer = ""
        assert self._sock is not None
        while not self.stop_event.is_set():
            try:
                data = self._sock.recv(4096)
            except socket.timeout:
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

        # Publish other notices as system events for the UI.
        if "NOTICE" in line or "JOIN" in line or "PART" in line:
            info = line.split(" :", 1)
            text = info[1] if len(info) > 1 else line
            self.bus.publish(
                {"type": "status", "message": text, "timestamp": self._now_iso()}
            )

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
