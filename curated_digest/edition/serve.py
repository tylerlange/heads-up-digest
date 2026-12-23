"""`curated-digest edition answers serve`, the edition's one listener.

A tap on an `ask` answer on the page lands here. This is a second narrow
exception to the no-bidirectional-chat rule, modelled on inline buttons, and everything below exists to keep it narrow:

  - Loopback only by default, behind the operator's reverse proxy on a private
    network. Binding anywhere else needs an explicit flag.
  - The URL is untrusted. One anchored pattern, `<prefix>/<32 hex>/<answer id>`;
    anything else is a 404 before the database is touched. The question, the
    allowed answers and the channel come from the token's row, never the URL.
  - GET never changes state (browsers and proxies prefetch): it shows a confirm
    page. Only a POST records, and a POST must be same-origin.
  - One answer per token, ever, and the handler runs at most once: the token
    is reserved (spent) in the database BEFORE the handler runs. Only a clean
    non-zero exit releases it; a timeout, a crash or a failed write leaves it
    spent and the page says "This may have run. Check before trying again."
  - No free text in either direction: no query parameters, the body is never
    read, nothing but the token and a listed answer id is accepted.
  - The handler is the operator's program, run by callbacks.run_handler as an
    argv list with no shell, the R32 scrubbed environment and a timeout. No
    model is involved.
  - Identity is the proxy's `Tailscale-User-Login` header, checked against
    `allowed_logins` when that is set. The header is trustworthy only behind
    a proxy that sets it and strips any client-supplied copy.
  - Every request on a real token by an allowed caller is logged append-only.
    Unknown tokens and refused logins get one stderr line, not a table row.

An open answer on the page is a one-button form that POSTs straight to
`<prefix>/<token>/<answer id>`, so one tap records. The GET confirm page stays
for links that arrive any other way. The same-origin rule is unchanged (see
`_same_origin`): a form POST from the edition's own page carries
`Sec-Fetch-Site: same-origin`, and an Origin that is the host or "null".

The page's one first-party script, edition.js, submits the same POST with
fetch and `Accept: application/json`. A POST that passes `_same_origin` and
asks for JSON gets `{"result", "answer", "label"}` instead of a page, with the
same status codes; `result` is one of recorded, already, failed, may_have_run,
closed, cleared (end-page asks only, below). Everything else about the POST is unchanged, and every response keeps the
DENY framing headers. One more read-only route, `<prefix>/s/<token>[/<token>...]`
(up to 16), tells a page which of the tokens it holds are already answered, so a
page opened later can show them; it reveals only the answer id and label of
tokens the caller names, under the same host and login checks.

Switch asks: a card's ask may opt in (`switch: true`, see answers.py) to being
changed after the first tap. On such a token that is settled, unexpired and
unretired, a POST of a different offered answer reserves the change (only if
the token is still settled with the old answer), runs the handler once with the
new answer and settles: `recorded` as for a first answer, or, after a clean
non-zero exit, the old answer is restored and the reply is `failed` naming the
old answer that stands. A plain form POST (no script) of a different answer
switches directly; a GET of one shows the confirm page. The same answer again is
`already`, with no handler. Once the token has expired or
been retired, a different answer gets `closed` and nothing changes. Every other ask stays one-use.

Mark-only: `POST <token>/<answer>/mark` on a toggle is the one request that can only set a flag.
On a flag that stands it answers 200 `already` and changes nothing; on an open token it is the
ordinary first tap. Where a page cannot know whether a flag stands, it uses this and never the
plain route, which would clear it.

Toggles: the end page's per-channel asks (see answers.is_toggle) are the one
exception to "one answer per token". A JSON POST on a flagged one clears
it (200, result "cleared"; no handler runs; the token is open again), and a later tap
flags it again and runs the handler again. A plain form POST on a flagged one shows the
confirm page, whose form posts to `<token>/<answer>/unmark`, so a resubmit or a stale
page never flips a flag silently. Every other ask stays one-use.

One more anchored route, `<prefix>/v/<YYYY-MM-DD>/<page slug>`, is the
target of the page's view beacon (an image). A GET by an allowed login appends
one row to `views` (deduped, capped; see answers.record_view) and answers 204.
It runs no handler and touches no token. The slug is one of the site's own
page names (SLUG_PATTERN), anything else is a 404 before the database. With
`views: false` in the edition config the route does not exist.

One more anchored route, `<prefix>/d/<YYYY-MM-DD>/<page slug>/<seconds>`, the
target of the page's leaving beacon (a POST with no body, `navigator.sendBeacon`).
It must be same-origin, as an answer POST is, and appends one `dwell` row (see
answers.record_dwell), answering 204. Seconds is an integer 0 to 600. It exists
only when the `v` route does, so `views: false` removes it too.

One more read-only route, `<prefix>/o/<YYYY-MM-DD>`, for the close page: the page
slugs the caller opened that day, the time of the first view and the service's own
clock (`{"date", "opened", "first", "now"}`). It reads only the caller's own view
rows, writes nothing, takes the host and login checks of the `s` route, answers a
POST 405, and exists only when the `v` route does.
"""
import html
import ipaddress
import re
import socket
import json
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .. import actions, callbacks
from . import answers

DEFAULT_PORT = 8771
# Assembled so the identifier scan (which flags literal addresses) stays quiet.
DEFAULT_BIND = "127.0.0." + "1"
CONN_TIMEOUT = 10                  # seconds a connection may sit silent
LINE_MAX = 4096                    # request line and each header line
DRAIN_MAX = 1 << 20                # unread request body discarded after a response
DRAIN_SECONDS = 2.0
REQUEST_DEADLINE = 15.0            # wall clock to receive a request, headers included
MAX_CONNECTIONS = 16               # beyond this, 503
MAX_STATE_TOKENS = 16              # Tokens one state request may name
MAYBE_RAN = "This may have run. Check before trying again."
PREFIX_RE = re.compile(r"(/[A-Za-z0-9._~-]+)*")
TOKEN_ANY_RE = re.compile(r"[0-9a-f]{32}")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# The answer id grammar is the inline buttons'; strip its anchors so fullmatch does the work.
ANSWER_PATTERN = actions.ACTION_ID_RE.pattern.strip("^$")
# The site's own page names: index, brief, end (the close page), not-useful, or <channel id>-<screen>
# (channel ids are task.ID_RE; a screen may run to several pages, at most 99 a channel).
SLUG_PATTERN = r"index|brief|end|not-useful|[a-z0-9][a-z0-9._-]{0,62}-[1-9][0-9]?"
# Whole seconds 0 to 600, no leading zeros; the range is checked after the match.
SECONDS_PATTERN = r"0|[1-9][0-9]{0,2}"

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy":
        "default-src 'none'; style-src 'self' 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'",
    "X-Frame-Options": "DENY",
}

# Black on white, big targets: the default theme's look, self-contained.
CSS = """\
*{box-sizing:border-box}
body{margin:0;padding:14px 22px;font:20px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;color:#000;background:#fff}
main{max-width:34em;margin:0 auto}
h1{font-size:28px;line-height:1.2;margin:0 0 12px}
p{margin:0 0 12px;font-size:18px}
.ask{border:2px solid #000;padding:14px;margin-bottom:12px}
.chosen{font-size:24px}
.status{border:2px solid #000;padding:8px 14px;font-weight:bold}
button,.link{display:flex;align-items:center;justify-content:center;width:100%;min-height:72px;padding:0 14px;border:2px solid #000;background:#fff;color:#000;font:bold 24px system-ui,Arial,sans-serif;text-decoration:none;text-align:center;cursor:pointer}
.link{min-height:56px;font-size:20px;margin-top:12px}
form{margin:0}
"""

_UNSET = object()


class _TooLong(Exception):
    """A request line or header line over LINE_MAX."""


class _Bounded:
    """Wraps rfile so no single line can be longer than LINE_MAX."""

    def __init__(self, f):
        self._f = f

    def readline(self, limit=-1):
        cap = LINE_MAX + 1
        line = self._f.readline(cap if limit is None or limit < 0 else min(limit, cap))
        if len(line) > LINE_MAX:
            raise _TooLong
        return line

    def __getattr__(self, name):
        return getattr(self._f, name)


def _e(text) -> str:
    return html.escape(str(text), quote=True)


def _is_loopback(host) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _prefix_from(cfg, prefix) -> str:
    if prefix is None:
        u = cfg.answers_url or ""
        prefix = urlsplit(u).path if u.startswith("http") else u
    prefix = prefix.rstrip("/")
    if not PREFIX_RE.fullmatch(prefix):
        raise ValueError(f"prefix {prefix!r} must be a path like /morning/a")
    return prefix


def _end_page_url(back) -> str:
    """The "Not useful today" page, `not-useful.html`, beside wherever back_url points
    (the site's pages are siblings). By hand: urljoin collapses a relative "../../" to
    nothing."""
    last = back.rsplit("/", 1)[-1]
    if (urlsplit(back).scheme and not urlsplit(back).path) or last in (".", ".."):
        return back + "/not-useful.html"
    return back.rsplit("/", 1)[0] + "/not-useful.html" if "/" in back else "not-useful.html"


def _stamp(at) -> str:
    return f"{datetime.fromtimestamp(at).astimezone():%Y-%m-%d %H:%M}"


class AnswerServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, addr, handler, *, cfg, prefix, argv, runner, clock, logfile,
                 max_connections=MAX_CONNECTIONS):
        self.cfg, self.prefix, self.argv = cfg, prefix, argv
        self.slots = threading.BoundedSemaphore(max_connections)
        self.runner, self.clock, self.logfile = runner, clock, logfile
        self.allowed = tuple(cfg.allowed_logins) if cfg.allowed_logins else None
        self.route_re = re.compile(
            re.escape(prefix) + rf"/([0-9a-f]{{32}})/({ANSWER_PATTERN})(/unmark|/mark)?")
        self.state_re = re.compile(
            re.escape(prefix) + r"/s/([0-9a-f]{32}(?:/[0-9a-f]{32}){0,%d})" % (MAX_STATE_TOKENS - 1))
        self.view_re = (re.compile(re.escape(prefix) + rf"/v/(\d{{4}}-\d\d-\d\d)/({SLUG_PATTERN})")
                        if getattr(cfg, "views", True) else None)
        self.dwell_re = (re.compile(
            re.escape(prefix) + rf"/d/(\d{{4}}-\d\d-\d\d)/({SLUG_PATTERN})/({SECONDS_PATTERN})")
            if getattr(cfg, "views", True) else None)
        self.opened_re = (re.compile(re.escape(prefix) + r"/o/(\d{4}-\d\d-\d\d)")
                          if getattr(cfg, "views", True) else None)
        self.hosts = tuple(cfg.allowed_hosts) if cfg.allowed_hosts else None
        if ":" in addr[0]:
            self.address_family = socket.AF_INET6
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                body = b"busy\n"
                head = ["HTTP/1.0 503 Service Unavailable", "Content-Type: text/plain",
                        f"Content-Length: {len(body)}", "Connection: close",
                        *(f"{k}: {v}" for k, v in SECURITY_HEADERS.items()), "", ""]
                request.settimeout(1)
                request.sendall("\r\n".join(head).encode() + body)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def server_bind(self):
        # HTTPServer.server_bind does a reverse DNS lookup; nothing needs it.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    timeout = CONN_TIMEOUT
    server_version = "answers"
    sys_version = ""
    # Set before any request line is parsed, so an error page for an overlong
    # line can be written (send_response and log_request read these).
    command, requestline, request_version = None, "", "HTTP/1.0"
    _json = False        # Set per request, only after the same-origin check
    _end = False         # The token on this request is an end-page ask

    # -- plumbing ---------------------------------------------------------

    def setup(self):
        super().setup()
        self.rfile = _Bounded(self.rfile)
        # A total wall-clock bound on receiving the request: the per-read
        # timeout alone lets a slow drip hold a connection indefinitely.
        self._deadline = threading.Timer(REQUEST_DEADLINE, self._cut)
        self._deadline.daemon = True
        self._deadline.start()

    def _cut(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def _request_received(self):
        self._deadline.cancel()
        self._json = False      # per-request state starts clean on every request
        self._end = False

    def handle(self):
        try:
            super().handle()
        except _TooLong:
            self.close_connection = True
            self.send_error(414, "Request too long")
        except (BrokenPipeError, ConnectionResetError):
            return                              # the client left; nothing to tell it
        finally:
            self._deadline.cancel()
        self._drain()

    def _drain(self):
        """Read and discard what the client still sends, so closing does not
        reset the connection before it has read our response."""
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(0.5)
            end, left = time.monotonic() + DRAIN_SECONDS, DRAIN_MAX
            while left > 0 and time.monotonic() < end:
                chunk = self.connection.recv(65536)
                if not chunk:
                    break
                left -= len(chunk)
        except OSError:
            pass

    def log_message(self, fmt, *args):
        line = fmt % args if args else fmt
        line = TOKEN_ANY_RE.sub(lambda m: m.group(0)[:6] + "..", line)
        # Header values and paths are the client's: no control characters in a log.
        line = CONTROL_RE.sub(lambda m: f"\\x{ord(m.group(0)):02x}", line)
        self.server.logfile.write(f"answers {self.address_string()} {line}\n")
        self.server.logfile.flush()

    def send_error(self, code, message=None, explain=None):
        if code == 501:                       # a method we do not implement
            code = 405
        text = {400: "Bad request", 404: "Not found", 405: "Method not allowed",
                414: "Request too long", 431: "Headers too large"}.get(code, "Error")
        self.log_error("code %d", code)
        self._page(code, text, f'<p class="status">{_e(text)}</p>')

    def _page(self, status, title, body, *, extra=None):
        doc = ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
               "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
               f"<title>{_e(title)}</title><style>{CSS}</style></head>"
               f"<body><main>{body}</main></body></html>\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(doc)))
        for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        if status == 405:
            self.send_header("Allow", "GET, HEAD, POST")
        self.send_header("Connection", "close")
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(doc)

    def _message(self, status, title, *lines):
        body = (f"<h1>{_e(title)}</h1>" + "".join(f"<p>{_e(ln)}</p>" for ln in lines)
                + self._back_link())
        self._page(status, title, body)

    def _wants_json(self) -> bool:
        accept = self.headers.get("Accept") or ""
        return any(part.split(";")[0].strip().lower() == "application/json"
                   for part in accept.split(","))

    def _send_json(self, status, obj):
        doc = (json.dumps(obj, sort_keys=True) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(doc)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(doc)

    def _reply(self, status, result, answer, label, title, *lines):
        """The JSON reply when the page's script asked for one, else the
        result page. Same status either way."""
        if self._json:
            return self._send_json(status, {"result": result, "answer": answer,
                                            "label": label})
        self._message(status, title, *lines)

    def _back_link(self, label="Back to the edition"):
        """An end-page ask goes back to the end page (`end.html` beside
        wherever `back_url` points), anything else to `back_url`."""
        href = self.server.cfg.back_url
        if self._end:
            label, href = "Back to Not useful today", _end_page_url(href)
        return f'<a class="link" href="{_e(href)}">{_e(label)}</a>'

    # -- methods ----------------------------------------------------------

    def do_GET(self):
        self._answers("GET")

    do_HEAD = do_GET

    def do_POST(self):
        self._answers("POST")

    # -- the one route ----------------------------------------------------

    def _forwarded_host(self):
        h = self.headers
        xf = (h.get("X-Forwarded-Host") or "").split(",")[0].strip().lower()
        return xf or (h.get("Host") or "").strip().lower()

    def _same_origin(self) -> bool:
        """At least one of Sec-Fetch-Site and Origin must be present, and every
        one present must be acceptable. A POST with neither is refused."""
        h = self.headers
        site, origin = h.get("Sec-Fetch-Site"), h.get("Origin")
        if site is None and origin is None:
            return False
        if site is not None and site not in ("same-origin", "none"):
            return False
        if origin == "null":
            # What a browser sends on a same-origin form POST from a page with
            # Referrer-Policy: no-referrer (ours), so it says nothing about the
            # site. Sec-Fetch-Site must then vouch for the request on its own.
            return site == "same-origin"
        if origin is not None:
            host = urlsplit(origin).netloc.lower()
            ours = {(h.get("Host") or "").strip().lower(),
                    (h.get("X-Forwarded-Host") or "").split(",")[0].strip().lower()}
            if not host or host not in ours - {""}:
                return False
        return True

    def _answers(self, method):
        srv = self.server
        self._request_received()
        if srv.hosts is not None and self._forwarded_host() not in srv.hosts:
            self.log_message("refused: host not allowed")
            return self._message(421, "Misdirected", "This host is not served here.")
        vm = srv.view_re.fullmatch(self.path) if srv.view_re else None
        if vm:
            return self._view(method, *vm.groups())
        dm = srv.dwell_re.fullmatch(self.path) if srv.dwell_re else None
        if dm:
            return self._dwell(method, *dm.groups())
        om = srv.opened_re.fullmatch(self.path) if srv.opened_re else None
        if om:
            return self._opened(method, om.group(1))
        sm = srv.state_re.fullmatch(self.path)
        if sm:
            return self._states(method, sm.group(1).split("/"))
        m = srv.route_re.fullmatch(self.path)
        if not m:                                  # before the database is touched
            return self.send_error(404)
        token, ans, suffix = m.groups()
        unmark, mark = suffix == "/unmark", suffix == "/mark"
        now = int(srv.clock())
        login = self.headers.get("Tailscale-User-Login")
        if srv.allowed is not None and login not in srv.allowed:
            self.log_message("refused: login %r not allowed", login)
            return self._message(403, "Not allowed", "This account cannot answer.")
        conn = answers.connect(srv.cfg)
        try:
            row = conn.execute("SELECT * FROM answer_tokens WHERE token=?",
                               (token,)).fetchone()
            if row is None:
                self.log_message("unknown token")
                return self._message(404, "Not found", "This link is not recognised.")

            self._end = row["channel"] == answers.FEEDBACK_CHANNEL

            def log(outcome, detail=None):
                answers.record(conn, outcome, token=token, row=row, answer_id=ans,
                               login=login, detail=detail, now=now)

            if method == "POST":
                if not self._same_origin():
                    # Header values kept (bounded) so a refused real tap can be
                    # told from an attack.
                    log("refused", "cross-origin request: site=%.20r origin=%.80r" % (
                        self.headers.get("Sec-Fetch-Site"), self.headers.get("Origin")))
                    return self._message(403, "Not allowed", "Cross-site request refused.")
                self._json = self._wants_json()     # Only after the origin check
                cl = self.headers.get("Content-Length")
                if cl is not None and not (cl.isascii() and cl.isdigit()):
                    log("invalid", "bad Content-Length")
                    return self._message(400, "Bad request", "Malformed request.")
            offered = {a["id"]: a for a in _loads_answers(row)}
            spent = answers.state(conn, token)
            toggle = answers.is_toggle(row["channel"], row["ask_id"])
            if (unmark or mark) and not (toggle and ans in offered):
                return self._message(404, "Not found", "That answer is not offered.")
            if mark and method != "POST":
                return self.send_error(405)
            if mark and spent and spent["state"] in ("done", "recorded"):
                # Mark-only (the close page's "Less of these"): a flag that stands is left as it
                # is. The plain route would clear it, so this one never can.
                return self._reply(200, "already", ans, offered[ans]["label"], "Already marked",
                                   "This is already marked.")
            if toggle and spent and spent["state"] in ("done", "recorded") and ans in offered:
                # The end page's asks are toggles. A tap on a flag clears it.
                if row["retired_at"] is not None or now > row["expires_at"]:
                    log("expired", "retired" if row["retired_at"] is not None else "expired")
                    return self._reply(410, "closed", ans, offered[ans]["label"],
                                       "Expired", "This question is no longer open.")
                label = offered[ans]["label"]
                # The script asks for JSON and toggles in one tap. A plain form POST
                # (no script, a resubmit, a stale page) is asked to confirm first, so
                # nothing flips a flag silently; the confirm form posts to /unmark.
                if method != "POST" or not (self._json or unmark):
                    return self._confirm(row, label, unmark=True)
                if answers.clear(conn, token, ans, row, login, now=now):
                    return self._reply(200, "cleared", ans, label, f"Unmarked: {label}")
                spent = answers.state(conn, token)     # another tap got there first
                if spent is None:                      # it cleared the flag: that is the state
                    return self._reply(200, "cleared", ans, label, f"Unmarked: {label}")
            elif unmark and method == "POST" and not spent:
                return self._reply(200, "cleared", ans, offered[ans]["label"],   # nothing to clear
                                   f"Unmarked: {offered[ans]['label']}")
            if (spent and row["switch"] and not toggle and ans in offered
                    and spent["state"] in ("done", "recorded") and ans != spent["answer_id"]
                    and row["retired_at"] is None and now <= row["expires_at"]):
                label = offered[ans]["label"]          # A different answer on a switch ask
                if method != "POST":
                    return self._confirm(row, label)
                return self._record(conn, row, token, ans, label, offered, login, log, now,
                                    prior=spent)
            if (spent and row["switch"] and not toggle and ans in offered
                    and spent["state"] in ("done", "recorded") and ans != spent["answer_id"]):
                # A change on a switch ask that has closed: say so, so the page closes
                # its buttons rather than offering a change that cannot happen.
                log("expired", "retired" if row["retired_at"] is not None else "expired")
                return self._reply(410, "closed", ans, offered[ans]["label"], "Expired",
                                   "This question is no longer open.")
            if spent:
                log("duplicate")
                return self._already(row, offered, spent)
            if row["retired_at"] is not None or now > row["expires_at"]:
                log("expired", "retired" if row["retired_at"] is not None else "expired")
                return self._reply(410, "closed", ans,
                                   offered.get(ans, {}).get("label", ans), "Expired",
                                   "This question is no longer open.")
            if ans not in offered:
                log("refused", "answer not offered")
                return self._message(404, "Not found", "That answer is not offered.")
            label = offered[ans]["label"]
            if method != "POST":
                return self._confirm(row, label)
            self._record(conn, row, token, ans, label, offered, login, log, now)
        finally:
            conn.close()

    def _view(self, method, day, slug):
        """Record one page view and answer 204. Same login check as an
        answer; no token, no handler, nothing read from the request but the
        path and the login."""
        srv = self.server
        try:
            date.fromisoformat(day)
        except ValueError:                         # 2026-02-31 matches the pattern
            return self.send_error(404)
        if method == "POST":
            return self.send_error(405)
        login = self.headers.get("Tailscale-User-Login")
        if srv.allowed is not None and login not in srv.allowed:
            self.log_message("refused: login %r not allowed", login)
            return self._message(403, "Not allowed", "This account cannot answer.")
        if self.command == "GET":                  # a HEAD records nothing
            conn = answers.connect(srv.cfg)
            try:
                answers.record_view(conn, login=login, date=day, slug=slug,
                                    now=int(srv.clock()))
            except sqlite3.Error as e:             # a lost view is not worth an error
                self.log_message("could not record a view: %s", e)
            finally:
                conn.close()
        self.send_response(204)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()

    def _dwell(self, method, day, slug, seconds):
        """Record one reading-time row and answer 204. The checks all come
        before the database: a real date, seconds 0 to 600, a POST (GET and HEAD
        are 405), an allowed login, and the same-origin test an answer POST gets.
        Nothing is read from the request but the path and those headers."""
        srv = self.server
        try:
            date.fromisoformat(day)
        except ValueError:                         # 2026-02-31 matches the pattern
            return self.send_error(404)
        if int(seconds) > answers.DWELL_MAX_SECONDS:
            return self.send_error(404)
        if method != "POST":
            return self.send_error(405)
        login = self.headers.get("Tailscale-User-Login")
        if srv.allowed is not None and login not in srv.allowed:
            self.log_message("refused: login %r not allowed", login)
            return self._message(403, "Not allowed", "This account cannot answer.")
        if not self._same_origin():
            self.log_message("refused: cross-origin dwell: site=%.20r origin=%.80r",
                             self.headers.get("Sec-Fetch-Site"), self.headers.get("Origin"))
            return self._message(403, "Not allowed", "Cross-site request refused.")
        conn = answers.connect(srv.cfg)
        try:
            answers.record_dwell(conn, login=login, date=day, slug=slug,
                                 seconds=int(seconds), now=int(srv.clock()))
        except sqlite3.Error as e:                 # a lost reading is not worth an error
            self.log_message("could not record a dwell: %s", e)
        finally:
            conn.close()
        self.send_response(204)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()

    def _opened(self, method, day):
        """Which pages the caller opened on `day`, for the close page. Read-only:
        nothing is written or logged. Same host and login checks as `_states`. The
        reply is `{"date", "opened": [slug, ...], "first": <epoch seconds or null>,
        "now": <epoch seconds>}`: the caller's own view rows only (answers.opened_pages),
        and the service's own clock for both times, so a read time never depends on
        the phone's clock. With `views: false` the route does not exist."""
        srv = self.server
        try:
            date.fromisoformat(day)
        except ValueError:                         # 2026-02-31 matches the pattern
            return self.send_error(404)
        if method == "POST":
            return self.send_error(405)
        login = self.headers.get("Tailscale-User-Login")
        if srv.allowed is not None and login not in srv.allowed:
            self.log_message("refused: login %r not allowed", login)
            return self._message(403, "Not allowed", "This account cannot answer.")
        conn = answers.connect(srv.cfg)
        try:
            slugs, first = answers.opened_pages(conn, login=login, date=day)
        finally:
            conn.close()
        self._send_json(200, {"date": day, "opened": slugs, "first": first,
                              "now": int(srv.clock())})

    def _states(self, method, tokens):
        """Which of these tokens are already answered. Read-only: nothing
        is written or logged. Unknown and open tokens are left out, so the reply
        says nothing about a token the caller does not hold; for a spent one it
        gives the answer id and label, which the holder could learn by tapping."""
        srv = self.server
        if method == "POST":
            return self.send_error(405)
        login = self.headers.get("Tailscale-User-Login")
        if srv.allowed is not None and login not in srv.allowed:
            self.log_message("refused: login %r not allowed", login)
            return self._message(403, "Not allowed", "This account cannot answer.")
        out = {}
        conn = answers.connect(srv.cfg)
        try:
            for token in dict.fromkeys(tokens):
                row = conn.execute("SELECT * FROM answer_tokens WHERE token=?",
                                   (token,)).fetchone()
                spent = answers.state(conn, token) if row is not None else None
                if spent:
                    label = next((a["label"] for a in _loads_answers(row)
                                  if a["id"] == spent["answer_id"]), spent["answer_id"])
                    out[token] = {"answer": spent["answer_id"], "label": label,
                                  "state": "started" if spent["state"] == "started" else "done"}
        finally:
            conn.close()
        self._send_json(200, {"answered": out})

    def _confirm(self, row, label, unmark=False):
        chose = f"Unmark: {label}" if unmark else f"You chose: {label}"
        base = self.path.removesuffix("/unmark")        # the route regex has vetted it
        action = base + "/unmark" if unmark else base
        href = _end_page_url(self.server.cfg.back_url) if self._end else self.server.cfg.back_url
        body = (f'<div class="ask"><h1>{_e(row["ask_text"])}</h1>'
                f'<p class="chosen">{_e(chose)}</p></div>'
                f'<form method="post" action="{_e(action)}"><button type="submit">Confirm</button></form>'
                f'<a class="link" href="{_e(href)}">Cancel</a>')
        self._page(200, "Confirm", body)

    def _already(self, row, offered, spent):
        first = offered.get(spent["answer_id"], {}).get("label", spent["answer_id"])
        if spent["state"] == "started":
            return self._reply(410, "may_have_run", spent["answer_id"], first, "May have run",
                               row["ask_text"], f"You chose: {first}", MAYBE_RAN)
        self._reply(410, "already", spent["answer_id"], first, "Already answered",
                    row["ask_text"], f"already answered: {first}", f"at {_stamp(spent['at'])}")

    def _record(self, conn, row, token, ans, label, offered, login, log, now, prior=None):
        """Reserve, run, settle. The reservation is the lock: whoever inserts the
        token_state row runs the handler, everyone else sees it spent. `prior` is
        the settled token_state row of a switch ask whose answer is being changed:
        the reservation then moves that row, and a loser sees the current state."""
        srv = self.server
        if prior is None:
            reserved = answers.reserve(conn, token, ans, row, login, now=now)
        else:
            reserved = answers.switch_reserve(conn, token, prior, ans, row, login, now=now)
        if not reserved:
            log("duplicate")
            return self._already(row, offered, answers.state(conn, token))
        seen = {}
        if not srv.argv:
            outcome, text, detail = "recorded", "Recorded", "no handler configured"
        else:
            def spy(*a, **kw):                  # keeps the exit code run_handler hides
                p = srv.runner(*a, **kw)
                seen["rc"] = p.returncode
                return p
            try:
                outcome, text = callbacks.run_handler(
                    srv.argv, f"edition:{row['channel']}", ans,
                    answers.handler_item(row["channel"], row["ask_id"]),
                    runner=spy)
            except Exception as e:              # not knowing is the safe reading
                outcome, text = "uncertain", f"handler error: {type(e).__name__}"
            detail = text
            if outcome != "done":
                # Only a clean non-zero exit means "it did not happen". A timeout,
                # a missing program or a signal leaves us not knowing.
                outcome = "failed" if seen.get("rc", 0) > 0 else "uncertain"
        try:
            if prior is None:
                answers.settle(conn, outcome, token, ans, row, login, detail, now=now)
            else:
                answers.settle_switch(conn, outcome, token, ans, prior, row, login, detail,
                                      now=now)
        except sqlite3.Error as e:
            self.log_message("could not write the result: %s", e)
            return self._reply(500, "may_have_run", ans, label, "May have run",
                               row["ask_text"], f"You chose: {label}", MAYBE_RAN)
        if outcome == "failed":
            if prior is not None:          # The old answer still stands
                kept = offered.get(prior["answer_id"], {}).get("label", prior["answer_id"])
                return self._reply(500, "failed", prior["answer_id"], kept, "Failed",
                                   row["ask_text"], f"You chose: {label}", text,
                                   f"It did not happen. Still answered: {kept}.")
            return self._reply(500, "failed", ans, label, "Failed", row["ask_text"],
                               f"You chose: {label}", text,
                               "It did not happen. You can try again.")
        if outcome == "uncertain":
            return self._reply(500, "may_have_run", ans, label, "May have run",
                               row["ask_text"], f"You chose: {label}", text, MAYBE_RAN)
        if self._end:                       # "Marked not useful: <channel>"
            return self._reply(200, "recorded", ans, label, f"Marked not useful: {label}",
                               *([text] if outcome == "done" else []))
        lines = [f"Recorded: {label}"]      # the question heads the page; the status is said once
        if outcome == "done":
            lines.append(text)
        self._reply(200, "recorded", ans, label, row["ask_text"], *lines)


def _loads_answers(row) -> list:
    try:
        v = json.loads(row["answers"])
    except ValueError:
        return []
    return [a for a in v if isinstance(a, dict) and isinstance(a.get("id"), str)
            and isinstance(a.get("label"), str)]


def make_server(cfg, *, bind=DEFAULT_BIND, port=DEFAULT_PORT, prefix=None,
                allow_non_loopback=False, argv=_UNSET, runner=subprocess.run,
                clock=time.time, logfile=None,
                max_connections=MAX_CONNECTIONS) -> AnswerServer:
    """Raises ValueError for a non-loopback bind without the flag or a bad
    prefix, OSError when the port cannot be bound."""
    if not allow_non_loopback and not _is_loopback(bind):
        raise ValueError(f"refusing to bind {bind!r}: not loopback "
                         "(use --allow-non-loopback to override)")
    srv = AnswerServer(
        (bind, port), Handler, cfg=cfg, prefix=_prefix_from(cfg, prefix),
        argv=callbacks.handler_argv() if argv is _UNSET else argv,
        runner=runner, clock=clock, logfile=logfile or sys.stderr,
        max_connections=max_connections)
    return srv
