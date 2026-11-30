import unittest
from unittest.mock import Mock

import widget_v2 as widget


class UsageChartTests(unittest.TestCase):
    def draw_chart(self, *values):
        app = widget.Widget.__new__(widget.Widget)
        app.compact = False
        app._hover_hit = ""
        app._hits = []
        app._line, app._rrect, app._text = Mock(), Mock(), Mock()
        series = [
            {"total_tokens": value or 0, "turns": int(value is not None), "weekday": str(index)}
            for index, value in enumerate(values)
        ]
        app._draw_chart(None, 18, 212, 354, 128, series, "每日消耗")
        return app

    @staticmethod
    def bar_heights(app):
        return [
            call.args[4] - call.args[2]
            for call in app._rrect.call_args_list
            if call.args[4] - call.args[2] >= widget.CHART_MIN_BAR_HEIGHT
        ]

    def test_linear_chart_labels_axis_and_keeps_short_positive_bar_visible(self):
        app = self.draw_chart(0, 2_790_000, 135_000_000, 270_000_000)
        labels = [call.args[3] for call in app._text.call_args_list]
        self.assertIn("每日消耗", labels)
        self.assertIn("2.8M", labels)
        self.assertIn("135.0M", labels)
        self.assertIn("270.0M", labels)
        grids = [call for call in app._line.call_args_list
                 if call.args[1][-1][0] - call.args[1][0][0] > 250]
        self.assertEqual(len(grids), 3)
        axis = [call.args[3] for call in app._text.call_args_list if call.kwargs.get("anchor") == "rm"]
        self.assertEqual(axis, ["0", "135.0M", "270.0M"])
        small, half, full = self.bar_heights(app)
        self.assertEqual(small, 3)
        self.assertAlmostEqual(half * 2, full)

    def test_logarithmic_scale_requires_a_ratio_strictly_above_100(self):
        for values, expected_title in (
            ((0, 1_000_000, 100_000_000), "每日消耗"),
            ((0, 1_000_000, 101_000_000), "每日消耗（对数刻度）"),
            ((0, 0, 101_000_000), "每日消耗"),
        ):
            with self.subTest(values=values):
                app = self.draw_chart(*values)
                self.assertEqual(app._text.call_args_list[0].args[3], expected_title)

    def test_logarithmic_chart_spaces_tenfold_increases_equally(self):
        app = self.draw_chart(0, 1_000_000, 10_000_000, 100_000_000, 1_000_000_000)
        small, first, second, third = self.bar_heights(app)
        self.assertEqual(small, 3)
        self.assertAlmostEqual(second - first, third - second)

    def test_recorded_zero_gets_a_short_bar_but_missing_today_has_dashes(self):
        app = self.draw_chart(0, None)
        (short_bar,) = app._rrect.call_args_list
        self.assertEqual(short_bar.args[4] - short_bar.args[2], 2)
        today = next(call for call in app._text.call_args_list if call.args[3] == "今")
        self.assertEqual(today.args[5], widget.DIM)
        zero_day = next(call for call in app._text.call_args_list if call.args[3] == "0"
                        and call.kwargs.get("anchor") == "mm")
        self.assertEqual(zero_day.args[5], widget.MUTED)
        self.assertTrue(any(
            0 < today.args[1] - call.args[1][0][0] < 15
            and call.args[1][0][0] == call.args[1][1][0]
            for call in app._line.call_args_list
        ))

    def test_model_cost_shares_group_the_tail_and_allocate_all_points(self):
        models = [{"model_name": str(cost), "cost": cost} for cost in (1, 0.01, 2, 5, 3, 8)]
        rows = widget._model_cost_shares(models)
        self.assertEqual([item["model_name"] for item, _, _ in rows], ["8", "5", "3", "2", "其他"])
        self.assertEqual([share for _, _, share in rows], [42, 26, 16, 11, 5])
        self.assertEqual(widget._model_cost_shares([{"cost": 0}, {"cost": None}]), [])
