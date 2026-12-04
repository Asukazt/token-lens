import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import widget_v2 as widget


class ConversationCostTests(unittest.TestCase):
    def test_tracked_conversation_keeps_its_model_when_other_chat_is_newer(self):
        now = datetime.now(timezone.utc)
        bailian = "阿里云/deepseek-v4.1-flash-1017"
        model = "deepseek-v4.1-flash-1017"
        files = {
            thread: {"thread_id": thread, "thread_source": "user", "turns": {
                "turn": {"at": (now - timedelta(minutes=minutes)).isoformat(), "model": name,
                         "usage": {"input_tokens": 1_000_000, "total_tokens": 1_000_000}},
            }}
            for thread, name, minutes in (("other", "gpt-6.2-sol", 1), ("selected", bailian, 2))
        }
        price = {"provider": "dashscope", "official": {model: {"input": 2, "cached": 0.2, "output": 8}},
                 "models": {}, "reference": {}, "multiplier": 1, "catalog": {}}
        server = widget.server
        with patch.object(server, "_scan_sessions", return_value=files), \
                patch.object(server, "_read_session_titles", return_value=({}, {})), \
                patch.object(server, "_price_config", return_value=price), \
                patch.object(server, "cached_balance", return_value=("", {"gateway": True})), \
                patch.object(server, "_read_json", return_value={"ui": {"tracked_thread": "selected"}}):
            recent = server.usage_report()
            tracked = server.widget_snapshot()["usage"]
            absent = server.usage_report(tracked_thread="not-found")
        self.assertEqual(recent["current"]["model"], "gpt-6.2-sol")
        self.assertEqual(tracked["current"]["model"], bailian)
        self.assertEqual(tracked["current"]["cost"], 2)
        self.assertEqual(tracked["pricing"]["current_source"], "official")
        self.assertEqual(tracked["today"], recent["today"])
        self.assertIsNone(absent["current"])
        app = widget.Widget.__new__(widget.Widget)
        app.snapshot = {"usage": absent}
        self.assertEqual(app._usage_parts()[3], "")

    def test_ledger_uses_raw_cost_instead_of_highlighting_current_conversation(self):
        app = widget.Widget.__new__(widget.Widget)
        app.compact = False
        app._text, app._line, app._rrect, app._dot, app._hit = (Mock() for _ in range(5))
        threads = [
            {"id": "current", "cost": 0.184},
            {"id": "expensive", "cost": 15.477},
            {"id": "exact", "cost": 10},
            {"id": "above", "cost": 10.0001},
            {"id": "unpriced", "cost": 11, "cost_known": False},
        ]
        app.snapshot = {"usage": {"current": threads[0], "threads": threads}}

        app._draw_conversations(None, widget.WIDTH, widget.HEIGHT)

        amounts = [
            (call.args[3], call.args[5])
            for call in app._text.call_args_list
            if call.args[4] == 12
        ]
        self.assertEqual(amounts, [
            ("¥0.18 CNY", widget.TEXT),
            ("¥15.48 CNY", widget.BAD),
            ("¥10.00 CNY", widget.TEXT),
            ("¥10.00 CNY", widget.BAD),
            ("未设价", widget.MUTED),
        ])

    def test_currency_thresholds_are_strict(self):
        for currency, limit in (("CNY", 10), ("USD", 1.5), ("EUR", 5)):
            with self.subTest(currency=currency):
                self.assertEqual(widget._cost_color(limit, currency), widget.TEXT)
                self.assertEqual(widget._cost_color(limit + 0.0001, currency), widget.BAD)

    def test_overview_keeps_foreign_balance_and_shows_yuan_estimates(self):
        app = widget.Widget.__new__(widget.Widget)
        app.compact = app.fetching = False
        app.last_error = app._hover_hit = ""
        app.last_data = {}
        app._text, app._line, app._rrect, app._hit, app._draw_chart = (Mock() for _ in range(5))
        estimate = {"cost": 5, "cost_known": True}
        app.snapshot = {"relay": {"remaining": 7.5, "currency": "USD", "usd_rate": 7},
                        "usage": {"current": estimate, "today": estimate, "week": estimate,
                                  "recent_turns": [estimate]}}
        app._draw_overview(None, widget.WIDTH, widget.HEIGHT)
        labels = [call.args[3] for call in app._text.call_args_list]
        self.assertIn("$7.50", labels)
        self.assertIn("USD", labels)
        self.assertNotIn("币种不同", labels)
        self.assertEqual(labels.count("¥5.00 CNY"), 3)
        self.assertIn("¥5.00 CNY", app._draw_chart.call_args.args[-1])
        self.assertEqual(widget.server.format_money(7.5, "EUR"), "7.50 EUR")
