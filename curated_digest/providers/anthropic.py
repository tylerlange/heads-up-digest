"""Anthropic via the Messages API. A plain HTTPS call has no tools by
construction (R20), the same property that makes the Gemini adapter safe for
fetched feed content. This is the API-billed route; the `claude` adapter is the
subscription route, and the two must not be confused (see _api_key)."""
import json
import random
import time
import urllib.error
import urllib.request

from .. import config

from . import register
from .base import Completion, ProviderError, RateLimited

ENDPOINT = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"

# R33: credentials live outside the repo, 0600, referenced by name. Like the
# Gemini key, this one is scoped to curated-digest.
KEY_FILE = config.env_file("anthropic.env", "CURATED_DIGEST_ANTHROPIC_KEY_FILE")

# R43/R44: USD per million tokens (input, output, input for prompts over
# LONG_PROMPT_TOKENS, output for the same). List prices; they drift, so this is
# a ceiling input, not an invoice. An unknown model falls back to the most
# expensive entry so a pricing change cannot make the ceiling silently
# permissive. Matching is startswith in dict order.
LONG_PROMPT_TOKENS = 100_000
PRICING = {
    "claude-haiku-5-5": (0.10, 0.50, 0.50, 2.50),
    "claude-sonnet-5-5": (2.00, 10.00, 2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00, 4.00, 20.00),
}


def estimate_cost(model: str, usage: dict) -> float:
    rates = max(PRICING.values(), key=lambda p: p[3])
    for name, r in PRICING.items():
        if model.startswith(name):
            rates = r
            break
    # Cache tokens are billed as input at some multiple; counting them at the
    # base rate under-reads slightly, but this adapter never requests caching.
    tin = sum(usage.get(k, 0) or 0 for k in (
        "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    tout = usage.get("output_tokens", 0) or 0
    rate_in, rate_out = rates[2:] if tin > LONG_PROMPT_TOKENS else rates[:2]
    return (tin * rate_in + tout * rate_out) / 1_000_000


def _api_key() -> str:
    # File only, deliberately. The `claude` adapter shells out to `claude -p`,
    # which switches from subscription to API billing the moment
    # ANTHROPIC_API_KEY is present in the process environment. Reading that
    # variable here would make exporting it for any other reason silently move
    # the claude adapter onto the API meter, so this adapter never consults it.
    try:
        for line in KEY_FILE.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == "ANTHROPIC_API_KEY":
                v = v.strip().strip('"').strip("'")
                if config.is_placeholder(v):
                    raise ProviderError(
                        f"ANTHROPIC_API_KEY in {KEY_FILE} is still the placeholder; "
                        "put your key in that file (mode 0600)")
                return v
    except OSError:
        pass
    raise ProviderError(f"no ANTHROPIC_API_KEY in {KEY_FILE}; "
                        "run `bin/curated-digest init` and fill it in")


# Same shape as the Gemini adapter: a 5xx that clears on immediate retry is not
# a wall, so retry in-process first and yield only if it persists. 529
# (overloaded) is Anthropic's explicit capacity signal and yields at once.
INLINE_RETRIES = 4
RETRYABLE = (500, 502, 503, 504)


def _retry_after(headers, default: int) -> int:
    try:
        return max(1, int(float(headers.get("retry-after"))))
    except (AttributeError, TypeError, ValueError):
        return default


def _thinking_params(model: str) -> dict:
    """Thinking control differs by model and a wrong value is a 400. Haiku
    accepts disabled; Sonnet takes between_tools; Opus (and any model not
    known here) rejects both, so it omits `thinking` and asks for low effort."""
    if model.startswith("claude-haiku-5-5"):
        return {"thinking": {"type": "disabled"}}
    if model.startswith("claude-sonnet-5-5"):
        return {"thinking": {"type": "between_tools"}}
    return {"output_config": {"effort": "low"}}


class AnthropicProvider:
    name = "anthropic"

    def _call(self, req, timeout):
        for attempt in range(INLINE_RETRIES):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code not in RETRYABLE or attempt == INLINE_RETRIES - 1:
                    raise
                time.sleep((2 ** attempt) * 0.5 + random.random() * 0.3)
        raise AssertionError("unreachable")

    def complete(self, prompt, model, *, system=None, max_tokens=2048, timeout=180):
        # No temperature or top_p: Haiku 5.5 answers 400 to non-default
        # sampling.
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        body.update(_thinking_params(model))
        if system:
            body["system"] = system

        req = urllib.request.Request(
            ENDPOINT,
            data=json.dumps(body).encode(),
            headers={"content-type": "application/json",
                     "x-api-key": _api_key(),
                     "anthropic-version": API_VERSION},
        )
        try:
            out = self._call(req, timeout)
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            # Same contract as the Gemini adapter (D38): a capacity or billing
            # wall is a yield, never a failure, so it never burns a retry.
            if e.code == 400 and "credit balance is too low" in detail.lower():
                raise RateLimited(f"anthropic {e.code}: {detail}", "billing",
                                  int(time.time() + 6 * 3600)) from e
            if e.code in (429, 529) or e.code in RETRYABLE or "overloaded_error" in detail:
                wait = _retry_after(e.headers, 3600 if e.code == 429 else 600)
                raise RateLimited(f"anthropic {e.code}: {detail}", "provider_quota",
                                  int(time.time() + wait)) from e
            raise ProviderError(f"anthropic {e.code}: {detail}") from e
        except urllib.error.URLError as e:
            raise ProviderError(f"anthropic unreachable: {e.reason}") from e

        stop = out.get("stop_reason")
        if stop == "refusal":
            raise ProviderError("anthropic refused the request (stop_reason=refusal)")
        if stop == "max_tokens":
            raise ProviderError(
                f"anthropic output hit max_tokens={max_tokens} and was truncated; "
                "raise the budget rather than judging a cut-off answer")
        try:
            text = "".join(b.get("text", "") for b in out["content"]
                           if b.get("type") == "text")
        except (KeyError, TypeError, AttributeError) as e:
            raise ProviderError(
                f"anthropic returned no usable content: {json.dumps(out)[:300]}") from e
        return Completion(text=text, model=model,
                          cost_usd=estimate_cost(model, out.get("usage", {})))


register("anthropic", AnthropicProvider)
