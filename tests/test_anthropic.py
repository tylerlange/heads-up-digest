"""The Anthropic adapter: request shape, file-only key, error mapping, cost.
No network: every test patches urlopen."""
import io
import json
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from curated_digest.providers import resolve  # noqa: E402
from curated_digest.providers import anthropic as A  # noqa: E402
from curated_digest.providers.base import ProviderError, RateLimited  # noqa: E402


def _resp(payload):
    r = unittest.mock.MagicMock()
    r.__enter__.return_value.read.return_value = json.dumps(payload).encode()
    return r


def _ok(text="hi", stop="end_turn", usage=None):
    return {"content": [{"type": "text", "text": text}], "stop_reason": stop,
            "usage": usage or {"input_tokens": 10, "output_tokens": 5}}


def _http(code, body=b"{}", headers=None):
    return urllib.error.HTTPError("u", code, "x", headers or {}, io.BytesIO(body))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.keyfile = Path(self.tmp.name) / "anthropic.env"
        self.keyfile.write_text("ANTHROPIC_API_KEY=sk-test\n")
        for p in (unittest.mock.patch.object(A, "KEY_FILE", self.keyfile),
                  unittest.mock.patch("time.sleep")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_with(self, **kw):
        with unittest.mock.patch("urllib.request.urlopen", **kw) as up:
            try:
                out = A.AnthropicProvider().complete("p", "claude-haiku-5-5")
            except Exception as e:  # noqa: BLE001
                return up, e
        return up, out


class Request(Base):
    def test_resolves_by_name(self):
        prov, model = resolve("anthropic:claude-haiku-5-5")
        self.assertEqual((prov.name, model), ("anthropic", "claude-haiku-5-5"))

    def test_body_and_headers(self):
        with unittest.mock.patch("urllib.request.urlopen",
                                 return_value=_resp(_ok())) as up:
            A.AnthropicProvider().complete("the prompt", "claude-haiku-5-5",
                                           system="sys", max_tokens=77)
        req = up.call_args[0][0]
        self.assertEqual(req.full_url, "https://api.anthropic.com/v1/messages")
        body = json.loads(req.data)
        self.assertEqual(body, {
            "model": "claude-haiku-5-5", "max_tokens": 77, "system": "sys",
            "messages": [{"role": "user", "content": "the prompt"}],
            "thinking": {"type": "disabled"}})
        for banned in ("temperature", "top_p", "top_k"):
            self.assertNotIn(banned, body)
        h = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(h["x-api-key"], "sk-test")
        self.assertEqual(h["anthropic-version"], "2023-06-01")
        self.assertEqual(h["content-type"], "application/json")

    def _body_for(self, model):
        with unittest.mock.patch("urllib.request.urlopen",
                                 return_value=_resp(_ok())) as up:
            A.AnthropicProvider().complete("p", model)
        return json.loads(up.call_args[0][0].data)

    def test_thinking_params_per_model(self):
        b = self._body_for("claude-sonnet-5-5")
        self.assertEqual(b["thinking"], {"type": "between_tools"})
        self.assertNotIn("output_config", b)
        for m in ("claude-opus-5-5", "claude-future-9"):
            b = self._body_for(m)
            self.assertNotIn("thinking", b)
            self.assertEqual(b["output_config"], {"effort": "low"})
        b = self._body_for("claude-haiku-5-5")
        self.assertEqual(b["thinking"], {"type": "disabled"})
        self.assertNotIn("output_config", b)

    def test_system_omitted_when_not_given(self):
        with unittest.mock.patch("urllib.request.urlopen",
                                 return_value=_resp(_ok())) as up:
            A.AnthropicProvider().complete("p", "m")
        self.assertNotIn("system", json.loads(up.call_args[0][0].data))

    def test_text_and_cost_returned(self):
        up, out = self.run_with(return_value=_resp(_ok(
            "answer", usage={"input_tokens": 100_000, "output_tokens": 100_000})))
        self.assertEqual(out.text, "answer")
        self.assertEqual(out.model, "claude-haiku-5-5")
        self.assertAlmostEqual(out.cost_usd, 0.06, places=6)


class Key(Base):
    def test_env_var_is_ignored(self):
        self.keyfile.unlink()
        with unittest.mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "from-env"}), \
             unittest.mock.patch("urllib.request.urlopen") as up:
            with self.assertRaises(ProviderError):
                A.AnthropicProvider().complete("p", "m")
        up.assert_not_called()

    def test_file_wins_over_env(self):
        with unittest.mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "from-env"}), \
             unittest.mock.patch("urllib.request.urlopen",
                                 return_value=_resp(_ok())) as up:
            A.AnthropicProvider().complete("p", "m")
        self.assertEqual(up.call_args[0][0].get_header("X-api-key"), "sk-test")

    def test_quotes_comments_and_other_keys_are_parsed(self):
        self.keyfile.write_text('# note\nOTHER=x\nANTHROPIC_API_KEY = "sk-q"\n')
        self.assertEqual(A._api_key(), "sk-q")

    def test_placeholder_is_refused(self):
        self.keyfile.write_text("ANTHROPIC_API_KEY=replace-me\n")
        with self.assertRaises(ProviderError) as c:
            A._api_key()
        self.assertIn("placeholder", str(c.exception))

    def test_relocatable_by_override_var(self):
        from curated_digest import config
        with unittest.mock.patch.dict(
                "os.environ", {"CURATED_DIGEST_ANTHROPIC_KEY_FILE": "/x/y.env"}):
            self.assertEqual(config.env_file("anthropic.env",
                                             "CURATED_DIGEST_ANTHROPIC_KEY_FILE"),
                             Path("/x/y.env"))


class Errors(Base):
    def test_quota_and_overload_yield_with_default_wait(self):
        for code in (429, 529, 500, 502, 503, 504):
            with self.subTest(code=code):
                _, e = self.run_with(side_effect=_http(code))
                self.assertIsInstance(e, RateLimited)
                self.assertEqual(e.kind, "provider_quota")
                self.assertGreater(e.resume_after, time.time())

    def test_overloaded_error_body_on_any_status_yields(self):
        body = b'{"type":"error","error":{"type":"overloaded_error"}}'
        _, e = self.run_with(side_effect=_http(408, body))
        self.assertIsInstance(e, RateLimited)

    def test_retry_after_header_is_used(self):
        _, e = self.run_with(side_effect=_http(429, headers={"retry-after": "42"}))
        self.assertLessEqual(abs(e.resume_after - (time.time() + 42)), 3)

    def test_transient_5xx_retries_then_succeeds(self):
        up, out = self.run_with(side_effect=[_http(503), _resp(_ok("ok"))])
        self.assertEqual(out.text, "ok")
        self.assertEqual(up.call_count, 2)

    def test_credit_balance_is_a_billing_yield(self):
        body = (b'{"type":"error","error":{"type":"invalid_request_error",'
                b'"message":"Your credit balance is too low to access the API"}}')
        _, e = self.run_with(side_effect=_http(400, body))
        self.assertIsInstance(e, RateLimited)
        self.assertEqual(e.kind, "billing")

    def test_other_400_is_a_real_failure_with_trimmed_detail(self):
        _, e = self.run_with(side_effect=_http(400, b"x" * 2000))
        self.assertIsInstance(e, ProviderError)
        self.assertNotIsInstance(e, RateLimited)
        self.assertLess(len(str(e)), 600)

    def test_auth_failure_is_a_real_failure(self):
        _, e = self.run_with(side_effect=_http(401))
        self.assertNotIsInstance(e, RateLimited)
        self.assertIsInstance(e, ProviderError)

    def test_network_failure_is_a_provider_error(self):
        _, e = self.run_with(side_effect=urllib.error.URLError("dns"))
        self.assertIsInstance(e, ProviderError)
        self.assertNotIsInstance(e, RateLimited)

    def test_refusal_is_an_error(self):
        _, e = self.run_with(return_value=_resp(_ok("", stop="refusal")))
        self.assertIsInstance(e, ProviderError)
        self.assertIn("refus", str(e))

    def test_max_tokens_is_an_error(self):
        _, e = self.run_with(return_value=_resp(_ok("cut", stop="max_tokens")))
        self.assertIsInstance(e, ProviderError)
        self.assertIn("max_tokens", str(e))

    def test_malformed_body_is_an_error(self):
        _, e = self.run_with(return_value=_resp({"type": "error"}))
        self.assertIsInstance(e, ProviderError)


class Cost(unittest.TestCase):
    def test_haiku_short_and_long_prompt_tiers(self):
        short = A.estimate_cost("claude-haiku-5-5",
                                {"input_tokens": 100_000, "output_tokens": 0})
        long_ = A.estimate_cost("claude-haiku-5-5",
                                {"input_tokens": 100_001, "output_tokens": 0})
        self.assertAlmostEqual(short, 0.01, places=6)
        self.assertAlmostEqual(long_, 0.0500005, places=6)

    def test_sonnet_and_opus(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
        self.assertAlmostEqual(A.estimate_cost("claude-sonnet-5-5", u), 12.0)
        self.assertAlmostEqual(A.estimate_cost("claude-opus-5-5", u), 24.0)

    def test_unknown_model_prices_at_the_most_expensive(self):
        u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
        self.assertAlmostEqual(A.estimate_cost("claude-future-9", u), 24.0)

    def test_missing_usage_is_zero(self):
        self.assertEqual(A.estimate_cost("claude-haiku-5-5", {}), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
