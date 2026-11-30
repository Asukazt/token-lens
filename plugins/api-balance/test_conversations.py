import unittest
from unittest.mock import Mock

import widget_v2 as widget


class ConversationCostTests(unittest.TestCase):
    def test_ledger_uses_raw_cost_instead_of_highlighting_current_conversation(self):
        app = widget.Widget.__new__(widget.Widget)
        app.compact = False
        app._text, app._line, app._rrect, app._dot = Mock(), Mock(), Mock(), Mock()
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
            ("¥0.184 CNY", widget.TEXT),
            ("¥15.477 CNY", widget.BAD),
            ("¥10.000 CNY", widget.TEXT),
            ("¥10.000 CNY", widget.BAD),
            ("未设价", widget.MUTED),
        ])

    def test_currency_thresholds_are_strict(self):
        for currency, limit in (("CNY", 10), ("USD", 1.5), ("EUR", 5)):
            with self.subTest(currency=currency):
                self.assertEqual(widget._cost_color(limit, currency), widget.TEXT)
                self.assertEqual(widget._cost_color(limit + 0.0001, currency), widget.BAD)

    def test_overview_keeps_foreign_balance_and_suppresses_mixed_estimates(self):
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
        self.assertIn("币种不同", labels)
        self.assertFalse(any("¥" in label for label in labels))
        self.assertNotIn("¥", app._draw_chart.call_args.args[-1])
        self.assertEqual(widget.server.format_money(7.5, "EUR"), "7.50 EUR")
