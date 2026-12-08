import json
import os
import stat
import tempfile
import unittest
from unittest import mock

from app.config import DEFAULT_CONFIG, AppConfigStore, build_settings
from app.filters import DEFAULT_FILTERS, passes_filters
from app.storage import load_json, save_json_atomic
from app.utils import normalize_phone


class NormalizePhoneTests(unittest.TestCase):
    def test_keeps_plus_prefix(self) -> None:
        self.assertEqual(normalize_phone("+7 999 123-45-67"), "+79991234567")

    def test_converts_russian_eight(self) -> None:
        self.assertEqual(normalize_phone("89991234567"), "+79991234567")

    def test_strips_garbage(self) -> None:
        self.assertEqual(normalize_phone("  +1 (555) 0100 "), "+15550100")

    def test_empty(self) -> None:
        self.assertEqual(normalize_phone(None), "")
        self.assertEqual(normalize_phone("   "), "")


class FiltersTests(unittest.TestCase):
    def _msg(self, **overrides) -> dict:
        msg = {
            "type": "chat",
            "user": "viewer",
            "display": "Viewer",
            "message": "hello",
            "is_owner": False,
            "is_mod": False,
            "is_vip": False,
            "is_sub": False,
        }
        msg.update(overrides)
        return msg

    def test_default_filters_pass_everything(self) -> None:
        self.assertTrue(passes_filters(self._msg(), DEFAULT_FILTERS))

    def test_name_query_matches_display_or_user(self) -> None:
        filters = dict(DEFAULT_FILTERS, name_query="view")
        self.assertTrue(passes_filters(self._msg(), filters))
        self.assertFalse(passes_filters(self._msg(display="Other", user="other"), filters))

    def test_name_list_is_case_insensitive(self) -> None:
        filters = dict(DEFAULT_FILTERS, name_list=["viewer"])
        self.assertTrue(passes_filters(self._msg(), filters))
        self.assertFalse(passes_filters(self._msg(display="Other", user="other"), filters))

    def test_role_filters_are_or_combined(self) -> None:
        filters = dict(DEFAULT_FILTERS, only_mod=True, only_vip=True)
        self.assertTrue(passes_filters(self._msg(is_mod=True), filters))
        self.assertTrue(passes_filters(self._msg(is_vip=True), filters))
        self.assertFalse(passes_filters(self._msg(), filters))

    def test_owner_passes_mod_filter(self) -> None:
        filters = dict(DEFAULT_FILTERS, only_mod=True)
        self.assertTrue(passes_filters(self._msg(is_owner=True), filters))

    def test_hide_bots(self) -> None:
        filters = dict(DEFAULT_FILTERS, hide_bots=True)
        self.assertFalse(passes_filters(self._msg(user="coolbot", display="CoolBot"), filters))
        self.assertFalse(passes_filters(self._msg(user="my_bot", display="My_Bot"), filters))
        self.assertTrue(passes_filters(self._msg(), filters))


class StorageTests(unittest.TestCase):
    def test_roundtrip_and_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            save_json_atomic(path, {"accounts": [{"phone": "+79990000000"}]})
            self.assertEqual(load_json(path, None)["accounts"][0]["phone"], "+79990000000")
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)

    def test_missing_file_returns_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_json(os.path.join(tmp, "nope.json"), {"a": 1}), {"a": 1})

    def test_corrupt_file_is_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{broken")
            self.assertEqual(load_json(path, None), None)
            self.assertTrue(os.path.exists(path + ".corrupt"))
            self.assertFalse(os.path.exists(path))

    def test_read_error_does_not_rename_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write('{"ok": true}')
            with mock.patch("builtins.open", side_effect=PermissionError("denied")):
                self.assertEqual(load_json(path, "fallback"), "fallback")
            self.assertTrue(os.path.exists(path))
            self.assertFalse(os.path.exists(path + ".corrupt"))

    def test_failed_write_keeps_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            save_json_atomic(path, {"value": "original"})
            with self.assertRaises(TypeError):
                save_json_atomic(path, {"value": object()})
            self.assertEqual(load_json(path, None), {"value": "original"})


class BuildSettingsTests(unittest.TestCase):
    def test_anonymous_mode_generates_nick_and_keeps_channel(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = build_settings(nickname="mynick")
        self.assertEqual(settings.oauth_token, "SCHMOOPIIE")
        self.assertTrue(settings.nickname.startswith("justinfan"))
        self.assertEqual(settings.channel, "mynick")

    def test_anonymous_nick_uses_digits_only(self) -> None:
        # Twitch rejects justinfan nicks with letters as "Improperly formatted auth".
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = build_settings(nickname="mynick")
        self.assertRegex(settings.nickname, r"^justinfan\d+$")

    def test_anonymous_without_nick_does_not_use_generated_nick_as_channel(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = build_settings(defaults={"nickname": "your_nickname", "channel": "channel_name"})
        self.assertEqual(settings.channel, "channel_name")
        self.assertTrue(settings.nickname.startswith("justinfan"))

    def test_environment_overrides_config(self) -> None:
        env = {"TWITCH_NICK": "envnick", "TWITCH_CHANNEL": "envchannel", "TWITCH_OAUTH_TOKEN": "tok"}
        with mock.patch.dict(os.environ, env, clear=True):
            settings = build_settings(defaults={"nickname": "cfgnick", "channel": "cfgchannel", "token": "cfgtok"})
        self.assertEqual(settings.nickname, "envnick")
        self.assertEqual(settings.channel, "envchannel")
        self.assertEqual(settings.oauth_token, "tok")

    def test_explicit_values_win_over_environment(self) -> None:
        env = {"TWITCH_NICK": "envnick", "TWITCH_CHANNEL": "envchannel", "TWITCH_OAUTH_TOKEN": "envtok"}
        with mock.patch.dict(os.environ, env, clear=True):
            settings = build_settings(
                nickname="arginick",
                channel="argchannel",
                oauth_token="argtok",
            )
        self.assertEqual(settings.nickname, "arginick")
        self.assertEqual(settings.channel, "argchannel")
        self.assertEqual(settings.oauth_token, "argtok")

    def test_token_requires_nickname(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                build_settings(oauth_token="token", defaults={"nickname": "your_nickname"})

    def test_generated_justinfan_nick_is_not_reused_with_token(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                build_settings(nickname="justinfan12345678", oauth_token="token")

    def test_ssl_from_config_is_respected(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            settings = build_settings(nickname="nick", defaults={"use_ssl": False})
        self.assertFalse(settings.use_ssl)

    def test_ssl_environment_overrides_config(self) -> None:
        with mock.patch.dict(os.environ, {"TWITCH_USE_SSL": "1"}, clear=True):
            settings = build_settings(nickname="nick", defaults={"use_ssl": False})
        self.assertTrue(settings.use_ssl)


class AppConfigStoreTests(unittest.TestCase):
    def test_patch_persists_nested_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app_config.json")
            store = AppConfigStore(path)
            store.patch({"ui": {"filters": {"only_mod": True}}})
            reloaded = AppConfigStore(path)
        self.assertTrue(reloaded.config["ui"]["filters"]["only_mod"])
        self.assertEqual(reloaded.config["twitch"]["irc_host"], DEFAULT_CONFIG["twitch"]["irc_host"])

    def test_corrupt_config_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app_config.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("not json")
            store = AppConfigStore(path)
            self.assertEqual(store.config["twitch"]["irc_host"], DEFAULT_CONFIG["twitch"]["irc_host"])
            self.assertTrue(os.path.exists(path + ".corrupt"))

    def test_parallel_patches_keep_file_valid(self) -> None:
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app_config.json")
            store = AppConfigStore(path)

            def worker(index: int) -> None:
                for _ in range(20):
                    store.patch({"ui": {"filters": {"name_query": f"q{index}"}}})

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        self.assertIn("twitch", data)
        self.assertIn("ui", data)


if __name__ == "__main__":
    unittest.main()
