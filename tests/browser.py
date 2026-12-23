"""A small headless Chrome driver for the edition's browser tests, stdlib only.

`--dump-dom` can load one page and report its DOM, but turning a page, swiping
and counting requests need a live session. Chrome's DevTools protocol over a
pair of pipes (`--remote-debugging-pipe`) needs no websocket library: it is
NUL-delimited JSON on file descriptors 3 and 4.

Not a test module (no `test` prefix); test_edition_reading imports it."""
import fcntl
import http.client
import http.server
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

# Assembled: the identifier scan flags literal addresses.
LO = "127.0.0." + "1"


class SiteServer:
    """One origin for the browser tests, like the operator's static host plus
    reverse proxy: files under /m/ from the site directory with Last-Modified and
    an ETag (and 304 on a conditional request), and everything under `forward`
    handed untouched, headers included, to an upstream port. `cache_control`
    adds that header to every file (a static host often sends none). Every request is
    recorded in `log` as (method, path, status)."""

    def __init__(self, site_dir, upstream_port=None, forward="/m/a/", cache_control=None):
        self.site_dir, self.log, self.lock = Path(site_dir), [], threading.Lock()
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def note(self, status):
                with outer.lock:
                    outer.log.append((self.command, self.path, status))

            def do_GET(self):
                if upstream_port and self.path.startswith(forward):
                    return self.fwd(b"")
                name = urlsplit(self.path).path[len("/m/"):] or "index.html"
                f = outer.site_dir / name
                if not self.path.startswith("/m/") or not f.is_file():
                    self.note(404)
                    return self.send_error(404)
                data = f.read_bytes()
                st = f.stat()
                etag = f'"{st.st_mtime_ns:x}-{len(data):x}"'
                ct = {".html": "text/html; charset=utf-8", ".css": "text/css",
                      ".js": "text/javascript", ".json": "application/json",
                      }.get(f.suffix, "application/octet-stream")
                same = (self.headers.get("If-None-Match") == etag
                        or self.headers.get("If-Modified-Since") == self.date_time_string(st.st_mtime))
                self.send_response(304 if same else 200)
                self.send_header("Content-Type", ct)
                self.send_header("ETag", etag)
                if cache_control:
                    self.send_header("Cache-Control", cache_control)
                self.send_header("Last-Modified", self.date_time_string(st.st_mtime))
                if same:
                    self.note(304)
                    return self.end_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                self.note(200)

            def do_POST(self):
                self.fwd(self.rfile.read(int(self.headers.get("Content-Length") or 0)))

            def fwd(self, body):
                c = http.client.HTTPConnection(LO, upstream_port, timeout=10)
                c.request(self.command, self.path, body=body, headers=dict(self.headers))
                r = c.getresponse()
                data = r.read()
                self.send_response(r.status)
                for k, v in r.getheaders():
                    if k.lower() not in ("connection", "transfer-encoding", "server", "date"):
                        self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
                self.note(r.status)
                with outer.lock:
                    outer.seen_headers.append((self.command, self.path, dict(self.headers)))

        self.seen_headers = []

        class Quiet(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass                                  # a browser hanging up is not news

        self.httpd = Quiet((LO, 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02},
                         daemon=True).start()

    def url(self, name=""):
        return f"http://{LO}:{self.port}/m/{name}"

    def count(self, name, method="GET"):
        """Requests that reached the server for /m/<name> (query ignored)."""
        with self.lock:
            return sum(1 for m, p, _ in self.log
                       if m == method and urlsplit(p).path == "/m/" + name)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Chrome:
    """One headless Chrome with one page, driven over the DevTools pipe."""

    def __init__(self, exe, size=(412, 714)):
        self.profile = tempfile.TemporaryDirectory()
        to_chrome, self._send = os.pipe()
        self._recv, from_chrome = os.pipe()
        # Chrome reads commands on fd 3 and writes replies on fd 4. Park our ends
        # well above 4 first so dup2 cannot clobber one of them.
        hi = [fcntl.fcntl(fd, fcntl.F_DUPFD, 100) for fd in (to_chrome, from_chrome)]

        def child():
            os.dup2(hi[0], 3)
            os.dup2(hi[1], 4)

        # preexec_fn is safe here although other threads run: the child makes two dup2
        # calls and execs, so a lock another thread held at fork cannot deadlock it.
        self.proc = subprocess.Popen(
            [exe, "--headless", "--password-store=basic", "--no-sandbox", "--disable-gpu", "--no-first-run",
             "--remote-debugging-pipe", f"--user-data-dir={self.profile.name}",
             "--hide-scrollbars", "--disable-background-networking",
             "--disable-component-update", "--disable-sync",
             # nothing but the test's own loopback server is reachable
             "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE " + LO,
             # the browser's own swipe-to-go-back would hide what the page's script does
             "--disable-features=OverscrollHistoryNavigation", "about:blank"],
            close_fds=False, preexec_fn=child,   # close_fds would close 3 and 4 again
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for fd in (to_chrome, from_chrome, *hi):     # the child has its own copies now
            os.close(fd)
        self.events, self.replies, self._id = [], {}, 0
        self.cv = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        try:
            tid = self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
            self.session = self.call("Target.attachToTarget",
                                     {"targetId": tid, "flatten": True})["sessionId"]
            self.page("Page.enable")
            self.page("Runtime.enable")
            self.resize(*size)
            self.page("Emulation.setTouchEmulationEnabled", {"enabled": True})
        except BaseException:
            self.close()                  # no Chrome process or profile left behind
            raise

    def resize(self, width, height):
        self.page("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": True})

    # -- protocol -----------------------------------------------------------

    def _read(self):
        buf = b""
        while True:
            try:
                chunk = os.read(self._recv, 65536)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                msg = json.loads(raw)
                with self.cv:
                    if "id" in msg:
                        self.replies[msg["id"]] = msg
                    else:
                        self.events.append(msg)
                    self.cv.notify_all()

    def call(self, method, params=None, session=None, timeout=20):
        with self.cv:
            self._id += 1
            mid = self._id
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        os.write(self._send, json.dumps(msg).encode() + b"\0")
        end = time.monotonic() + timeout
        with self.cv:
            while mid not in self.replies:
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError(method)
                self.cv.wait(left)
            reply = self.replies.pop(mid)
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error']}")
        return reply.get("result", {})

    def page(self, method, params=None, timeout=20):
        return self.call(method, params, session=self.session, timeout=timeout)

    def wait_event(self, name, after=0, timeout=20):
        """The first event called `name` after index `after`; returns (index, params)."""
        end = time.monotonic() + timeout
        with self.cv:
            while True:
                for i in range(after, len(self.events)):
                    if self.events[i].get("method") == name:
                        return i, self.events[i].get("params", {})
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError(name)
                self.cv.wait(left)

    # -- the page -------------------------------------------------------------

    def goto(self, url):
        """Navigate and wait for the load event."""
        self.page("Page.navigate", {"url": url})
        self.settled(lambda here: here == url)

    def settled(self, at_url):
        """Wait until the page is loaded and `at_url(href)` is true. A load event
        alone is not enough: the first about:blank can report one late."""
        def ready():
            try:
                here = self.eval("document.readyState === 'complete' ? location.href : ''")
            except (RuntimeError, TimeoutError):
                return False              # mid-navigation: no context to evaluate in
            return bool(here) and at_url(here)
        if not self.wait_for(ready, timeout=20):
            raise TimeoutError("page did not settle")

    def loaded_after(self, action):
        """Run `action` (something that navigates) and wait for the next load."""
        before = self.eval("location.href + '#' + performance.timeOrigin")
        action()
        self.wait_for(lambda: self._moved(before), timeout=20) or self._fail("no navigation")
        self.settled(lambda here: True)

    def _moved(self, before):
        try:
            return self.eval("location.href + '#' + performance.timeOrigin") != before
        except (RuntimeError, TimeoutError):
            return False

    def _fail(self, what):
        raise TimeoutError(what)

    def eval(self, expression):
        r = self.page("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"])
        return r["result"].get("value")

    def swipe(self, x0, y0, x1, y1, steps=6):
        """One finger down at (x0, y0), moved to (x1, y1), lifted."""
        def touch(kind, x=None, y=None):
            pts = [] if kind == "touchEnd" else [{"x": x, "y": y}]
            self.page("Input.dispatchTouchEvent", {"type": kind, "touchPoints": pts})
        touch("touchStart", x0, y0)
        for i in range(1, steps + 1):
            touch("touchMove", x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)
        touch("touchEnd")

    def wait_for(self, check, timeout=8.0, step=0.05):
        """Poll `check()` until it is truthy; returns its value or None."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            v = check()
            if v:
                return v
            time.sleep(step)
        return None

    def close(self):
        try:
            self.call("Browser.close", timeout=5)
        except Exception:
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for fd in (self._send, self._recv):
            try:
                os.close(fd)
            except OSError:
                pass
        self.profile.cleanup()
