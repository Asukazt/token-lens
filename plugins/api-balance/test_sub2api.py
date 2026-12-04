import copy
import io
import json
import unittest
import urllib.error
import urllib.response
from email.message import Message
from unittest.mock import patch

import server


GATEWAY = "http://127.0.0.1:57321/gw/codex/v1"
BASE = "https://api.example.test"
MODEL = "test-model"
PROVIDER = {"base_url": GATEWAY, "api_key": "gateway-token"}


class Sub2APITests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "relay": {"base_url": BASE + "/v1", "api_key": "unused-key"},
            "pricing": {
                "sub2api_profile": "standard",
                "profiles": {
                    name: {
                        "name": name, "base_url": BASE + "/v1", "sub2api_key": "test-" + name,
                        "multiplier": 0.8,
                        "models": {MODEL: {"input": 2, "cached": 0, "output": 8}},
                    }
                    for name in ("standard", "discount")
                },
            },
        }
        self.now = 10
        self.requests = []
        self.billing_path = "/v1/sub2api/billing"
        self.usage_path = "/v1/usage"
        self.rates = {"test-standard": 0.25, "test-discount": 0.05}
        self.wallets = {"test-standard": 8, "test-discount": 0}
        self.redirect = False
        for target in (
            patch.object(server, "_codex_provider", return_value=PROVIDER),
            patch.object(server, "_read_json", side_effect=lambda _: copy.deepcopy(self.config)),
            patch.object(server.pricing_catalog, "load", return_value={}),
            patch.object(server.time, "monotonic", side_effect=lambda: self.now),
            patch.object(server, "_SUB2API_CACHE", {}, create=True),
            patch.object(server.urllib.request.HTTPSHandler, "https_open", self.open),
        ):
            target.start()
            self.addCleanup(target.stop)

    def open(self, request, **_):
        key = request.get_header("Authorization").removeprefix("Bearer ")
        self.requests.append((request.get_method(), request.full_url, key))
        if request.full_url == BASE + self.billing_path:
            if self.redirect:
                headers = Message()
                headers["Location"] = "https://other.example.test/billing"
                response = urllib.response.addinfourl(io.BytesIO(), headers, request.full_url, 302)
                response.msg = "Found"
                return response
            rate = self.rates[key]
            if rate is None:
                raise urllib.error.HTTPError(request.full_url, 404, "fake error", {}, None)
            payload = {"object": "sub2api.key_billing", "schema_version": 1,
                       "billing_scope": "token", "effective_rate_multiplier": rate,
                       "resolved_rate_multiplier": 0.9, "group_rate_multiplier": 1.0}
        elif request.full_url == BASE + self.usage_path:
            payload = {"mode": "unrestricted", "isValid": True, "unit": "USD",
                       "remaining": self.wallets[key], "balance": self.wallets[key]}
        else:
            self.fail("Unexpected URL")
        response = urllib.response.addinfourl(
            io.BytesIO(json.dumps(payload).encode()), Message(), request.full_url, 200
        )
        response.msg = "OK"
        return response

    def pricing(self):
        return server._price_config(fetch_sub2api=True)

    def test_selected_same_host_group_uses_its_own_key_for_balance_and_cost(self):
        self.assertEqual(self.pricing()["multiplier"], 0.25)
        self.assertEqual(server.cached_balance()[1]["relay"]["remaining"], 8)
        self.config["pricing"]["sub2api_profile"] = "discount"
        price = self.pricing()
        self.assertEqual(server.cached_balance()[1]["relay"]["remaining"], 0)
        self.assertEqual(server._estimate_cost({"input_tokens": 1_000_000}, MODEL, price)[0], 0.1)
        self.assertEqual(self.requests, [
            ("GET", BASE + path, key)
            for key in ("test-standard", "test-discount")
            for path in (self.billing_path, self.usage_path)
        ])

    def test_caches_both_endpoints_even_on_failure_and_retries_after_one_minute(self):
        self.rates["test-standard"] = None
        self.assertEqual(self.pricing()["multiplier"], 0.8)
        self.assertEqual(server.cached_balance(force=True)[1]["relay"]["remaining"], 8)
        self.now += 59
        self.assertEqual(self.pricing()["multiplier"], 0.8)
        self.assertEqual(len(self.requests), 2)
        self.now += 1
        self.rates["test-standard"] = 0
        self.assertEqual(self.pricing()["multiplier"], 0)
        self.assertEqual(len(self.requests), 4)

    def test_custom_paths_stay_at_the_saved_https_origin(self):
        self.billing_path, self.usage_path = "/alt/billing?client=widget", "/alt/usage"
        self.config["sub2api"] = {"billing_path": self.billing_path, "usage_path": self.usage_path}
        self.assertEqual(self.pricing()["multiplier"], 0.25)
        self.assertEqual(server.cached_balance()[1]["relay"]["remaining"], 8)
        self.config["sub2api"]["billing_path"] = "//other.example.test/leak"
        self.assertEqual(self.pricing()["multiplier"], 0.8)
        self.assertFalse(any("other.example" in request[1] for request in self.requests))

    def test_unselected_group_and_gateway_token_are_never_probed(self):
        self.config["pricing"]["profile"] = self.config["pricing"].pop("sub2api_profile")
        self.pricing()
        self.assertNotIn("relay", server.report_balance()[1])
        self.assertEqual(self.requests, [])

    def test_official_provider_uses_its_catalog_without_custom_group_rates(self):
        for provider in ("deepseek", "dashscope", "ark"):
            with self.subTest(provider=provider):
                self.config["pricing"]["gateway_provider"] = provider
                catalog = {"models": {provider + ":" + MODEL: {"input": 3, "cached": 1, "output": 6}}}
                with patch.object(server.pricing_catalog, "load", return_value=catalog):
                    price = self.pricing()
                self.assertEqual(price["provider"], provider)
                self.assertEqual(price["profile_key"], "")
                self.assertIsNone(price["auto_multiplier"])
                self.assertEqual(server._estimate_cost({"input_tokens": 1_000_000}, MODEL, price)[0], 3)
        self.assertEqual(self.requests, [])

    def test_deepseek_official_balance_uses_only_its_own_key(self):
        self.config["pricing"]["gateway_provider"] = "deepseek"
        with patch.dict(server.os.environ, {"DEEPSEEK_API_KEY": ""}), patch.object(
            server, "http_json", return_value=(200, {"balance_infos": [
                {"currency": "CNY", "total_balance": "12", "granted_balance": "0", "topped_up_balance": "12"},
            ]}, ""),
        ) as query:
            self.assertNotIn("relay", server.report_balance()[1])
            query.assert_not_called()
            self.config["deepseek"] = {"api_key": "test-deepseek"}
            self.assertEqual(server.report_balance()[1]["relay"]["remaining"], 12)
            self.assertEqual(query.call_args.args[0], "https://api.deepseek.com/user/balance")
            self.assertEqual(query.call_args.args[1]["Authorization"], "Bearer test-deepseek")
        self.assertEqual(self.requests, [])

    def test_cloud_balance_switch_does_not_reuse_another_platform_result(self):
        self.config["pricing"]["gateway_provider"] = "dashscope"
        with patch.object(server, "_BALANCE_CACHE", {"at": 0, "text": "", "data": None}), \
                patch.object(server, "aliyun_config", return_value={"access_key_id": "ali-test"}), \
                patch.object(server, "volcengine_config", return_value={"access_key_id": "ark-test"}), \
                patch.object(server, "aliyun_balance", return_value={"cash": 5, "available": 5, "currency": "CNY"}), \
                patch.object(server, "aliyun_coupons", return_value=[]), \
                patch.object(server, "volcengine_balance", return_value={"remaining": 2, "cash": 2, "currency": "CNY"}):
            self.assertEqual(server.cached_balance()[1]["aliyun"]["available"], 5)
            self.config["pricing"]["gateway_provider"] = "ark"
            data = server.cached_balance()[1]
            self.assertEqual(data["relay"]["remaining"], 2)
            self.assertNotIn("aliyun", data)
        self.assertEqual(self.requests, [])

    def test_redirect_does_not_forward_key_and_balance_can_still_be_read(self):
        self.redirect = True
        self.assertEqual(self.pricing()["multiplier"], 0.8)
        self.assertEqual(server.cached_balance()[1]["relay"]["remaining"], 8)
        self.assertEqual([url for _, url, _ in self.requests], [
            BASE + self.billing_path, BASE + self.usage_path,
        ])

    def test_invalid_payload_fields_do_not_override_manual_multiplier_or_report_balance(self):
        self.rates["test-standard"] = True
        self.wallets["test-standard"] = "NaN"
        self.assertEqual(self.pricing()["multiplier"], 0.8)
        self.assertNotIn("relay", server.report_balance()[1])
