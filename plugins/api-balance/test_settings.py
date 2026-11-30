import copy
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import widget_v2 as widget


class SettingsTests(unittest.TestCase):
    def test_api_key_actions_use_live_value_without_saving(self):
        app = widget.Widget.__new__(widget.Widget)
        entry = Mock()
        entry.cget.side_effect = [widget.SECRET_MASK, ""]
        entry.get.return_value = "unsaved-test-key"
        app._entries = {"relay_key": entry}
        app.root = Mock()
        app._render = Mock()

        with patch.object(widget, "write_config") as save:
            app._invoke("key_visibility")
            entry.configure.assert_called_with(show="")
            app._invoke("key_visibility")
            entry.configure.assert_called_with(show=widget.SECRET_MASK)
            app._invoke("key_copy")
            save.assert_not_called()
        app.root.clipboard_clear.assert_called_once()
        app.root.clipboard_append.assert_called_once_with("unsaved-test-key")

    def test_theme_toggle_saves_preference_without_replacing_unsaved_entries(self):
        app = widget.Widget.__new__(widget.Widget)
        app.theme = "dark"
        entry = Mock()
        entry.get.return_value = "unsaved"
        app._entries = {"relay_base": entry}
        app.menu = Mock()
        app._render = Mock()

        with tempfile.TemporaryDirectory() as directory, \
                patch.object(widget, "CONFIG_PATH", os.path.join(directory, "config.json")):
            config = {"ui": {"follow": False}, "relay": {"base_url": "https://example.com"}}
            widget.write_config(config)
            app._toggle_theme()
            config["ui"]["theme"] = "light"
            self.assertEqual(widget.read_config(), config)
            self.assertEqual(app.theme, "light")
            self.assertIs(app._entries["relay_base"], entry)
            self.assertEqual(entry.get(), "unsaved")
            entry.configure.assert_called_once()
            app._toggle_theme()
            self.assertEqual(widget.read_config()["ui"]["theme"], "dark")
            self.assertEqual(app.theme, "dark")

    def test_theme_toggle_does_not_overwrite_invalid_config(self):
        app = widget.Widget.__new__(widget.Widget)
        app.theme = "dark"
        app.root = Mock()
        app.menu = Mock()
        app._entries = {}
        app._render = Mock()

        with tempfile.TemporaryDirectory() as directory, \
                patch.object(widget.messagebox, "showerror") as show_error:
            path = os.path.join(directory, "config.json")
            for broken in ('{"relay":', '[]', '{"ui": []}'):
                with self.subTest(broken=broken), patch.object(widget, "CONFIG_PATH", path):
                    app.theme = "dark"
                    with open(path, "w", encoding="utf-8") as handle:
                        handle.write(broken)
                    app._toggle_theme()
                    app._persist_ui()
                    with open(path, encoding="utf-8") as saved:
                        self.assertEqual(saved.read(), broken)
                    self.assertEqual(app.theme, "dark")
            self.assertEqual(show_error.call_count, 3)

    def test_saving_other_platform_keeps_custom_api_in_menu(self):
        for provider in ("", "dashscope", "custom"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, "config.json")
                profile = {
                    "name": "Saved API",
                    "base_url": "https://api.example.com/v1",
                    "multiplier": 0.15,
                    "models": {"saved-model": {"input": 2, "cached": 0.2, "output": 8}},
                }
                config = {
                    "relay": {"base_url": profile["base_url"], "api_key": "test-token"},
                    "aliyun": {"access_key_id": "test-id", "access_key_secret": "test-secret"},
                    "pricing": {
                        "provider": provider,
                        "profile": "api.example.com" if provider == "custom" else "",
                        "profiles": {"api.example.com": copy.deepcopy(profile)},
                        "multiplier": 0.15,
                        "models": {},
                    },
                }
                app = widget.Widget.__new__(widget.Widget)
                inputs = {
                    "relay_base": profile["base_url"], "relay_key": "test-token",
                    "multiplier": "0.15", "price_input": "2", "price_cached": "0.2",
                    "price_output": "8", "refresh_sec": "2", "balance_refresh_sec": "8",
                    "profile_name": "Saved API",
                }
                app._entries = {
                    key: SimpleNamespace(get=lambda value=value: value)
                    for key, value in inputs.items()
                }
                app.idle_windows, app.idle_weekend, app.idle_enabled = [], False, False
                app.follow, app.texture, app.compact, app.view = False, True, False, "settings"
                app.position, app.compact_pos = [20, 20], [30, 20]
                app.root = SimpleNamespace(after=Mock())
                app._settings_values = lambda: ({"provider_key": provider}, "current-model")
                app.apply_config = Mock()
                app._hits = []
                app._rrect, app._text, app._line = Mock(), Mock(), Mock()
                app._fit_text = lambda text, *args: text
                with patch.object(widget, "CONFIG_PATH", path):
                    widget.write_config(config)
                    app.save_settings()
                    saved = widget.read_config()
                    self.assertIn("api.example.com", saved["pricing"].get("profiles", {}))
                    self.assertEqual(saved["pricing"]["profiles"]["api.example.com"]["name"],
                                     "Saved API")
                    self.assertEqual(saved["pricing"]["profiles"]["api.example.com"]["models"]
                                     ["saved-model"], profile["models"]["saved-model"])
                    self.assertEqual(saved["aliyun"], config["aliyun"])
                    self.assertEqual(saved["relay"]["api_key"], "test-token")
                    app._draw_provider_menu(None, widget.WIDTH, widget.HEIGHT)
                    actions = [hit[-1] for hit in app._hits]
                    self.assertIn("provider_pick:custom:api.example.com", actions)
                    self.assertIn("profile_delete:api.example.com", actions)


if __name__ == "__main__":
    unittest.main()
