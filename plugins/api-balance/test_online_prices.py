import json
import unittest
from unittest.mock import patch

import pricing_catalog


class OnlinePricesTests(unittest.TestCase):
    def lookup(self, model, *rows):
        with patch.object(pricing_catalog, "_fetch", return_value=json.dumps({"data": rows})) as fetch:
            result = pricing_catalog.lookup_model_price(model)
        return result, [call.args[0] for call in fetch.call_args_list]

    def test_prefers_exact_id_and_keeps_original_dollar_prices(self):
        pricing = {"prompt": "0.000001", "completion": "0.000004", "input_cache_read": "0"}
        rows = [
            {"id": "studio/tiny:batch", "canonical_slug": "studio/tiny", "pricing": pricing},
            {"id": "studio/tiny", "name": "Studio: Tiny", "pricing": pricing},
        ]
        for query in ("studio/tiny", "tiny", "Studio: Tiny"):
            with self.subTest(query=query):
                result, urls = self.lookup(query, *rows)
                self.assertEqual(result, {"input": 1, "cached": 0, "output": 4})
                self.assertEqual(urls, ["https://openrouter.ai/api/v1/models"])

    def test_gpt_short_names_match_only_the_named_variant(self):
        standard = {"id": "openai/gpt-6.2-sol", "pricing": {
            "prompt": "0.000002", "input_cache_read": "0.0000001", "completion": "0.00001",
        }}
        other = {"prompt": "0.0001", "completion": "0.0002"}
        rows = [
            {"id": "openai/gpt-6.2-sol-pro", "pricing": other},
            {"id": "openai/gpt-6.2-sol:batch", "pricing": other},
            standard,
        ]
        for query in ("6.2sol", "GPT 6.2 Sol", "ChatGPT 6.2 Sol", "relay/gpt-6.2-sol"):
            with self.subTest(query=query):
                result, _ = self.lookup(query, *rows)
                self.assertEqual(result, {"input": 2, "cached": 0.1, "output": 10})

    def test_separator_variants_match_the_same_full_model(self):
        standard = {"id": "anthropic/claude-haiku-5.5", "name": "Anthropic: Claude Haiku 5.5",
                    "pricing": {"prompt": "0.0000001", "completion": "0.0000005"}}
        other = {"prompt": "0.0001", "completion": "0.0002"}
        rows = [
            {"id": "anthropic/claude-haiku-5", "pricing": other},
            {"id": "anthropic/claude-haiku-55", "pricing": other},
            {"id": "anthropic/claude-haiku-5.5:free", "pricing": other},
            {"id": "anthropic/claude-haiku-5.5-fast", "pricing": other},
            standard,
        ]
        for query in ("Claude-Haiku-5-5", "CLAUDE_HAIKU_5_5", "Claude Haiku 5.5",
                      "Anthropic/claude haiku 5_5", "Anthropic: Claude Haiku 5-5"):
            with self.subTest(query=query):
                result, _ = self.lookup(query, *rows)
                self.assertEqual(result, {"input": 0.1, "output": 0.5})

    def test_nearby_names_are_suggestions_not_prices(self):
        standard = "anthropic/claude-haiku-5.5"
        rows = [
            {"id": standard, "pricing": {"prompt": "0.0000001", "completion": "0.0000005"}},
            {"id": "anthropic/claude-haiku-5.5:free", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "deepseek/deepseek-v4.1", "pricing": {"prompt": "0", "completion": "0"}},
        ]
        for query in ("Claude", "Claude Haiku", "Claude Haiku 5", "Claude Haik 5.5",
                      "Claude Haiku 55", "Claude Haiku 5.5 pro"):
            with self.subTest(query=query), patch.object(
                pricing_catalog, "_fetch", return_value=json.dumps({"data": rows}),
            ):
                self.assertEqual(pricing_catalog.lookup_model_price(query, with_candidates=True),
                                 (None, [standard]))
        with patch.object(pricing_catalog, "_fetch", return_value=json.dumps({"data": rows})):
            self.assertEqual(pricing_catalog.lookup_model_price("deepseek", with_candidates=True),
                             (None, ["deepseek/deepseek-v4.1"]))
            self.assertEqual(pricing_catalog.lookup_model_price(
                "other/claude-haiku-5-5", with_candidates=True), (None, []))

    def test_qualified_id_wins_but_unqualified_collision_never_fills(self):
        ids = ["first/a-model-5-5", "second/a-model-5.5"]
        rows = [{"id": model, "pricing": {"prompt": "0", "completion": "0"}} for model in ids]
        with patch.object(pricing_catalog, "_fetch", return_value=json.dumps({"data": rows})):
            self.assertEqual(pricing_catalog.lookup_model_price("a-model-5-5", with_candidates=True),
                             (None, ids))
            self.assertEqual(pricing_catalog.lookup_model_price("first/a-model-5-5"),
                             {"input": 0, "output": 0})

    def test_openai_documentation_can_supply_missing_standard_quote(self):
        doc = (
            "# GPT-6.2 Sol\n\nModel ID: `gpt-6.2-sol`\n\n## Pricing\n\n"
            "### Text tokens\n\n| Metric | Price | Unit |\n| --- | ---: | --- |\n"
            "| Input | $2 | 1M tokens |\n| Cached input | $0.1 | 1M tokens |\n"
            "| Cache writes | $2.5 | 1M tokens |\n| Output | $10 | 1M tokens |\n"
            "### Image tokens\n| Input | $9 | 1M tokens |\n"
        )
        with patch.object(pricing_catalog, "_fetch", side_effect=['{"data":[]}', doc]) as fetch:
            result = pricing_catalog.lookup_model_price("6.2sol")
        self.assertEqual(result, {"input": 2, "cached": 0.1, "output": 10})
        self.assertEqual(fetch.call_args.args[0],
                         "https://developers.openai.com/api/docs/models/gpt-6.2-sol.md")

    def test_does_not_guess_a_variant_or_an_ambiguous_short_name(self):
        rows = [
            {"id": "first/tiny", "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "second/tiny", "pricing": {"prompt": "0", "completion": "0"}},
        ]
        for query in ("tiny", "tiny-highspeed", "third/tiny"):
            with self.subTest(query=query):
                result, urls = self.lookup(query, *rows)
                self.assertIsNone(result)
                self.assertEqual(len(urls), 1)

    def test_missing_cache_price_is_distinct_from_free_cache(self):
        result, _ = self.lookup("tiny", {"id": "studio/tiny",
                                        "pricing": {"prompt": "0.000002", "completion": "0"}})
        self.assertEqual(result, {"input": 2, "output": 0})

    def test_invalid_price_is_rejected(self):
        for prompt in ("-1", "NaN"):
            with self.subTest(prompt=prompt):
                result, _ = self.lookup("tiny", {"id": "studio/tiny", "pricing": {
                    "prompt": prompt, "completion": "0",
                }})
                self.assertIsNone(result)
