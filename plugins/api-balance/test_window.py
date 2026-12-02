import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import widget_v2 as widget


class WindowTests(unittest.TestCase):
    def test_open_reports_hidden_widget_as_an_error(self):
        replies = {"ping": "pong", "visibility": "no-host"}
        with patch.object(widget.server, "_widget_command",
                          side_effect=lambda command, timeout: replies[command]), \
                patch.object(widget.server.time, "sleep"), \
                patch.object(widget.server.time, "monotonic", side_effect=range(30)), \
                patch.object(widget.server.subprocess, "Popen"):
            result = widget.server.run_tool("open_widget", {})
        self.assertTrue(result.get("isError"))
        self.assertIn("widget.cmd", result["content"][0]["text"])

    def test_open_waits_for_a_new_widget_to_become_visible(self):
        replies = {"ping": iter(("", "pong")), "visibility": iter(("hidden", "visible"))}
        with patch.object(widget.server, "_widget_command",
                          side_effect=lambda command, timeout: next(replies[command])), \
                patch.object(widget.server.time, "sleep"), \
                patch.object(widget.server.subprocess, "Popen"):
            self.assertTrue(widget.server.open_widget()[0])
        self.assertEqual(list(replies["visibility"]), [])

    def test_manual_launch_replaces_widget_without_a_host(self):
        for host, visibility, replaced in (
            (100, "no-host", True), (None, "no-host", False), (100, "hidden", False),
        ):
            with self.subTest(host=host, visibility=visibility):
                app = Mock()
                control = Mock()
                replies = {"ping": "pong", "visibility": visibility, "quit": "bye"}
                with patch.object(sys, "argv", ["widget_v2.py", "--recover-hidden"]), \
                        patch.object(widget, "acquire_control_socket", side_effect=[None, control]), \
                        patch.object(widget, "_ask_running", side_effect=replies.__getitem__), \
                        patch.object(widget, "find_host_hwnd", return_value=host), \
                        patch.object(widget.time, "sleep"), \
                        patch.object(widget.server.pricing_catalog, "ensure_fresh"), \
                        patch.object(widget, "write_state"), \
                        patch.object(widget, "Widget", return_value=app):
                    self.assertEqual(widget.main(), 0)
                self.assertEqual(app.root.mainloop.called, replaced)

    def test_visibility_requires_a_host_and_a_visible_native_window(self):
        app = self.make_widget()
        app._window_hwnd = 200
        for host, shown, expected in (
            (False, True, b"no-host"), (True, False, b"hidden"), (True, True, b"visible"),
        ):
            with self.subTest(host=host, shown=shown), \
                    patch.object(widget, "host_alive", return_value=host), \
                    patch.object(widget, "find_host_hwnd", return_value=None), \
                    patch.object(widget.user32, "IsWindowVisible", return_value=shown):
                self.assertEqual(app._visibility(), expected)

    def test_failed_refresh_reaches_the_deferred_ui_callback(self):
        app = self.make_widget()
        app.balance_refresh_sec = 8
        app._apply = Mock()

        with patch.object(widget.server, "widget_snapshot", side_effect=RuntimeError("offline")):
            app._fetch()

        callback = app.root.after.call_args.args[1]
        callback()
        app._apply.assert_called_once_with(None, "offline")

    def test_small_main_window_is_recognized_but_helpers_are_not(self):
        for case, expected in (
            ("small", 100), ("owned", None), ("tool", None),
            ("untitled", None), ("minimized", None),
        ):
            with self.subTest(case=case):
                api = Mock()
                api.IsWindowVisible.return_value = True
                api.IsIconic.return_value = case == "minimized"
                api.GetWindow.return_value = 200 if case == "owned" else 0
                api.GetWindowLongPtrW.return_value = 0x80 if case == "tool" else 0
                api.GetWindowTextLengthW.return_value = 0 if case == "untitled" else 7
                api.GetWindowThreadProcessId.side_effect = (
                    lambda hwnd, pid: setattr(pid._obj, "value", 123)
                )
                api.EnumWindows.side_effect = lambda callback, _: callback(100, 0)
                rect = (0, 0, 620, 360) if case == "small" else (0, 0, 1000, 800)
                with patch.object(widget, "user32", api), \
                        patch.object(widget, "_rect", return_value=rect), \
                        patch.object(widget, "_process_name", return_value="ChatGPT.exe"):
                    self.assertEqual(widget.find_host_hwnd(), expected)

    def test_tick_keeps_live_host_when_scan_temporarily_misses_it(self):
        app = self.make_widget()
        with patch.object(widget, "host_alive", return_value=True), \
                patch.object(widget, "find_host_hwnd", return_value=None), \
                patch.object(widget, "_rect", return_value=(0, 0, 1000, 800)), \
                patch.object(widget, "_foreground_pid", return_value=900), \
                patch.object(widget, "log_exc") as errors:
            app.tick()
        errors.assert_not_called()
        app._hide.assert_not_called()
        app._show_at.assert_called_once_with(20, 20)
        self.assertEqual(app._host_hwnd, 100)

    def test_other_app_focus_does_not_stop_host_layer_correction(self):
        app = self.make_widget()
        with patch.object(widget, "host_alive", return_value=True), \
                patch.object(widget, "find_host_hwnd", return_value=100), \
                patch.object(widget, "_rect", return_value=(0, 0, 1000, 800)), \
                patch.object(widget, "_foreground_pid", return_value=900), \
                patch.object(widget, "log_exc") as errors:
            app.tick()
        errors.assert_not_called()
        app._place_above_host.assert_called_once_with(100)

    def test_missing_or_minimized_host_hides_immediately(self):
        app = self.make_widget()
        with patch.object(widget, "host_alive", return_value=False), \
                patch.object(widget, "find_host_hwnd", return_value=None), \
                patch.object(widget, "log_exc") as errors:
            app.tick()
        errors.assert_not_called()
        app._hide.assert_called_once_with()
        app._show_at.assert_not_called()

    def test_compact_clamp_does_not_overwrite_saved_position(self):
        app = self.make_widget()
        app.position = [250, 20]
        app.compact_pos = [250, 20]
        app.size = (widget.COMPACT_WIDTH, widget.COMPACT_HEIGHT)
        app._clamp = widget.Widget._clamp.__get__(app, widget.Widget)
        with patch.object(widget, "host_alive", return_value=True), \
                patch.object(widget, "find_host_hwnd", return_value=100), \
                patch.object(widget, "_rect", return_value=(0, 0, 300, 300)), \
                patch.object(widget, "_foreground_pid", return_value=900):
            app.tick()
        self.assertEqual(app.position, [250, 20])
        self.assertEqual(app.compact_pos, [250, 20])
        app._show_at.assert_called_once_with(175, 20)

    def test_layer_correction_stays_below_other_apps_without_activating(self):
        app = widget.Widget.__new__(widget.Widget)
        app._host_hwnd, app.visible = 100, True
        app.root = SimpleNamespace(winfo_id=lambda: 400)
        api = Mock()
        api.GetAncestor.return_value = 400
        api.GetWindow.side_effect = lambda hwnd, _: {100: 200, 200: 300}[hwnd]
        api.GetWindowLongPtrW.side_effect = lambda hwnd, _: 8 if hwnd == 200 else 0
        with patch.object(widget, "user32", api):
            app._place_above_host()
        api.SetWindowPos.assert_called_once_with(400, 300, 0, 0, 0, 0, 0x13)

    @staticmethod
    def make_widget():
        app = widget.Widget.__new__(widget.Widget)
        app.plugin_config = None
        app._host_hwnd, app._host_scan_at = 100, 0
        app._host_origin, app.follow, app._dragging = (0, 0), False, False
        app.position, app.compact, app.visible = [20, 20], True, True
        app._front_pid, app._front_name, app._last_z_order = 900, "other.exe", 0
        app._tick_count, app._tick_window = 0, widget.time.monotonic()
        app._clamp = lambda x, y, rect: (x, y)
        app._hide, app._show_at, app._place_above_host = Mock(), Mock(), Mock()
        app._set_timer_resolution = Mock()
        app.root = SimpleNamespace(after=Mock())
        return app


if __name__ == "__main__":
    unittest.main()
