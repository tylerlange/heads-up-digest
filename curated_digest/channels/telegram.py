"""Telegram delivery.

R14 hangs on this file: `send` returns True only when Telegram has confirmed
it, because the caller advances "already reported" state on that return value.
Reporting success optimistically loses the finding permanently — marked seen,
never sent, never seen again.
"""
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .. import config

API_BASE = "https://api.telegram.org/bot{token}/"
API = API_BASE + "sendMessage"
CHUNK = 3900                 # Telegram hard-limits a message at 4096
RETRIES = 3

# R33: credentials outside the repo, 0600, referenced by name — never in the
# unit file, the repo, or git history.
ENV_FILE = config.env_file("telegram.env", "CURATED_DIGEST_TELEGRAM_ENV")


class DeliveryError(Exception):
    pass


def settings() -> dict:
    """telegram.env as a dict, with the process environment taking priority
    for the keys this module reads."""
    vals = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            k, _, v = line.partition("=")
            vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_ALLOWED_USER_ID"):
        if os.environ.get(k):
            vals[k] = os.environ[k]
    return vals


def _cfg() -> tuple[str, str]:
    vals = settings()
    token = vals.get("TELEGRAM_BOT_TOKEN")
    chat = vals.get("TELEGRAM_CHAT_ID")
    if config.is_placeholder(token) or config.is_placeholder(chat):
        raise DeliveryError(
            f"TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set in {ENV_FILE}")
    return token, chat


def _chunks(text: str):
    """Split on line boundaries so a bullet is never cut in half."""
    return [c for c, _ in _spans(text)]


def _spans(text: str):
    """`_chunks`, with the index of each chunk's last line."""
    out, cur = [], ""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if len(cur) + len(line) + 1 > CHUNK and cur:
            out.append((cur, i - 1))
            cur = ""
        cur += ("\n" if cur else "") + line
    if cur:
        out.append((cur, len(lines) - 1))
    return out


def _rows_per_chunk(spans, buttons, anchors) -> list:
    """Each keyboard row rides on the chunk holding its bullet's line, so
    a row is never a message away from the item it acts on. Without anchors
    (one task's digest) every row goes on the last chunk, as buttons always did."""
    per = [[] for _ in spans]
    for k, row in enumerate(buttons):
        at = anchors[k] if k < len(anchors) else None
        idx = len(spans) - 1
        if at is not None:
            idx = next((n for n, (_, last) in enumerate(spans) if at <= last), idx)
        per[idx].append(row)
    return per


def _post(token, chat_id, text, timeout, parse_mode=None, reply_markup=None) -> None:
    fields = {
        "chat_id": chat_id, "text": text,
        "disable_web_page_preview": "true",
    }
    if parse_mode:
        fields["parse_mode"] = parse_mode
    if reply_markup:
        fields["reply_markup"] = json.dumps(reply_markup)
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(API.format(token=token), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read())
    if not body.get("ok"):
        raise DeliveryError(f"telegram refused: {json.dumps(body)[:300]}")


def call(token, method, fields, timeout) -> dict:
    """Any other Bot API method (getUpdates, answerCallbackQuery). Returns
    the `result`; raises DeliveryError on a refusal or an HTTP error. The token
    is in the url, so an error message never includes the url."""
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(API_BASE.format(token=token) + method, data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise DeliveryError(f"telegram {method} {e.code}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise DeliveryError(f"telegram {method} unreachable: "
                            f"{type(e).__name__}") from None
    if not body.get("ok"):
        raise DeliveryError(f"telegram {method} refused: {json.dumps(body)[:300]}")
    return body.get("result")


def _markup(buttons) -> dict | None:
    """Artifact.buttons as Telegram's inline_keyboard."""
    if not buttons:
        return None
    return {"inline_keyboard": [[{"text": label, "callback_data": data}
                                 for label, data in row] for row in buttons]}


def send(artifact, destination=None, *, timeout=20, sleep=time.sleep) -> bool:
    """True only once every chunk is confirmed sent.

    A partial send returns False rather than True-with-a-warning, so the caller
    does not advance state on a digest the reader only half received.
    """
    token, default_chat = _cfg()
    chat_id = destination or default_chat
    # The renderer escapes its own text and emits one bullet per line, so no
    # tag ever straddles a chunk boundary. Malformed HTML is a 400, which is
    # not retried — and R14 then leaves the findings undelivered rather than
    # marking them reported.
    parse_mode = "HTML" if artifact.kind == "html" else None
    # The keyboard goes under the bullets it numbers: on the last chunk,
    # or with anchors on the chunk that holds each row's bullet.
    spans = _spans(artifact.body)
    rows = _rows_per_chunk(spans, getattr(artifact, "buttons", ()),
                           getattr(artifact, "button_lines", ()))

    for i, (chunk, _) in enumerate(spans):
        markup = _markup(tuple(rows[i]))
        if not _retrying(lambda: _post(token, chat_id, chunk, timeout, parse_mode,
                                       markup), sleep):
            return False
    return True


def _retrying(post, sleep) -> bool:
    """Run `post` under the one retry policy: True once it succeeded, False if
    every attempt was spent, DeliveryError on a refusal. Shared by text and
    media so they cannot drift."""
    for attempt in range(RETRIES):
        try:
            post()
            return True
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            # 429 carries retry_after; anything 4xx else is our bug and
            # retrying it just burns time.
            if e.code == 429 and attempt < RETRIES - 1:
                sleep(min(60, 2 ** attempt * 5))
                continue
            if 400 <= e.code < 500:
                raise DeliveryError(f"telegram {e.code}: {detail}") from e
            if attempt == RETRIES - 1:
                raise DeliveryError(f"telegram {e.code}: {detail}") from e
            sleep(2 ** attempt)
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == RETRIES - 1:
                raise DeliveryError(f"telegram unreachable: {e}") from e
            sleep(2 ** attempt)
    return False


def _multipart(fields, file_field, filename, content_type, data):
    """(body, content type header) for a multipart/form-data upload."""
    boundary = secrets.token_hex(16)
    while boundary.encode() in data:             # vanishingly rare; free to check
        boundary = secrets.token_hex(16)
    out = []
    for k, v in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; '
                   f'name="{k}"\r\n\r\n{v}\r\n'.encode())
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "file"
    out.append(f'--{boundary}\r\nContent-Disposition: form-data; '
               f'name="{file_field}"; filename="{safe}"\r\n'
               f'Content-Type: {content_type}\r\n\r\n'.encode())
    out.append(data)
    out.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def _post_media(token, chat_id, msg, timeout) -> None:
    method = {"photo": "sendPhoto", "animation": "sendAnimation"}[msg.kind]
    fields = {"chat_id": chat_id, "caption": msg.caption, "parse_mode": "HTML"}
    markup = _markup(msg.buttons)
    if markup:
        fields["reply_markup"] = json.dumps(markup)
    body, ctype = _multipart(fields, msg.kind, msg.name, msg.content_type, msg.data)
    req = urllib.request.Request(API_BASE.format(token=token) + method, data=body,
                                 headers={"Content-Type": ctype})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        resp = json.loads(r.read())
    if not resp.get("ok"):
        raise DeliveryError(f"telegram refused: {json.dumps(resp)[:300]}")


def send_media(msg, destination=None, *, timeout=60, sleep=time.sleep) -> bool:
    """One picture or clip with its caption and buttons (R87). True only when
    Telegram confirmed it; a refusal raises DeliveryError, and exhausted
    retries return False, exactly as `send` does. Error text never includes
    the request url, which carries the token."""
    token, default_chat = _cfg()
    chat_id = destination or default_chat
    return _retrying(lambda: _post_media(token, chat_id, msg, timeout), sleep)
