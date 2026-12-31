#!/usr/bin/env python3
"""Minimal Chrome DevTools Protocol client + Chrome/Edge launcher - standard library only.

Used by pilot.py as the "browser tool": real navigation, screenshots, DOM clicks/fills, JS.
    python browser.py --selftest      # launches headless Chrome on a local test page and exercises it
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

DEFAULT_PORT = 9222


class BrowserError(RuntimeError):
    pass


# --------------------------------------------------------------------------- websocket (RFC 6455, text frames)


class WebSocket:
    def __init__(self, url, timeout=15.0):
        if not url.startswith("ws://"):
            raise BrowserError("only ws:// URLs are supported: " + url)
        rest = url[len("ws://"):]
        hostport, _, path = rest.partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode("ascii"))
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("websocket handshake: connection closed")
            head += chunk
        status = head.split(b"\r\n", 1)[0].decode("latin-1")
        if " 101" not in status:
            raise BrowserError("websocket handshake failed: " + status)
        self._buf = head.split(b"\r\n\r\n", 1)[1]

    def _recv_exact(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise BrowserError("websocket closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text):
        payload = text.encode("utf-8")
        header = bytearray([0x81])  # FIN + text frame
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv(self, timeout=None):
        if timeout is not None:
            self.sock.settimeout(timeout)
        message = b""
        while True:
            b0, b1 = self._recv_exact(2)
            fin = (b0 & 0x80) != 0
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            data = self._recv_exact(length)
            if masked:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x9:  # ping -> pong
                self._send_control(0xA, data)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:  # close
                return None
            message += data
            if fin:
                return message.decode("utf-8", "replace")

    def _send_control(self, opcode, data):
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes([0x80 | opcode, 0x80 | len(data)]) + mask + masked)

    def close(self):
        try:
            self._send_control(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


# --------------------------------------------------------------------------- CDP


class CDP:
    """Talks to one browser page target over the DevTools websocket."""

    def __init__(self, ws_url, timeout=20.0):
        self.ws = WebSocket(ws_url, timeout=timeout)
        self.default_timeout = timeout
        self._id = 0

    def send(self, method, params=None, timeout=None):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + (timeout or self.default_timeout)
        while time.time() < deadline:
            msg = self.ws.recv(timeout=max(0.1, deadline - time.time()))
            if msg is None:
                raise BrowserError("browser closed the connection")
            data = json.loads(msg)
            if data.get("id") == mid:
                if "error" in data:
                    raise BrowserError(str(data["error"]))
                return data.get("result", {})
        raise BrowserError("timeout waiting for " + method)

    # ---------------------------------------------------------------- page helpers

    def evaluate(self, expression, await_promise=True):
        res = self.send("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": await_promise})
        if "exceptionDetails" in res:
            raise BrowserError("JS error: " + json.dumps(res["exceptionDetails"])[:300])
        return res.get("result", {}).get("value")

    def navigate(self, url, wait=0.0):
        self.send("Page.enable")
        self.send("Page.navigate", {"url": url})
        if wait > 0:
            time.sleep(wait)

    def url(self):
        return self.evaluate("location.href")

    def title(self):
        return self.evaluate("document.title")

    def viewport(self):
        v = self.evaluate("[window.innerWidth, window.innerHeight]")
        return int(v[0]), int(v[1])

    def screenshot(self):
        res = self.send("Page.captureScreenshot", {"format": "png"}, timeout=30)
        return base64.b64decode(res["data"])

    def page_text(self, selector=None, limit=4000):
        js = ("document.body ? document.body.innerText : ''" if not selector else
              "(function(){var e=document.querySelector(%s);return e ? e.innerText : '';})()" % json.dumps(selector))
        text = self.evaluate(js) or ""
        text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
        return text[:limit]

    def elements(self, limit=30):
        """Compact map of visible clickable elements with normalized (0-1000) centres - the model's click targets."""
        js = """
        (function(){
          var vw = window.innerWidth, vh = window.innerHeight, out = [], lim = %d;
          function vis(e){ var r=e.getBoundingClientRect(); var s=getComputedStyle(e);
            return r.width>=14 && r.height>=14 && r.bottom>0 && r.right>0 && r.top<vh && r.left<vw
                   && s.visibility!=='hidden' && s.display!=='none' && s.opacity!=='0'; }
          var all = Array.from(document.querySelectorAll('button,a,input,select,textarea,[role=button],[onclick],[id]'));
          for (var i=0;i<all.length && out.length<lim;i++){
            var e=all[i]; if(!vis(e)) continue;
            var r=e.getBoundingClientRect();
            var text=(e.innerText||e.value||e.placeholder||e.id||e.tagName).toString().trim().replace(/\\s+/g,' ').slice(0,40);
            if(!text) continue;
            out.push((e.tagName.toLowerCase()) + (e.id ? '#'+e.id : '') + ' "' + text + '" centre (' +
              Math.round((r.left+r.width/2)/vw*1000) + ',' + Math.round((r.top+r.height/2)/vh*1000) + ') size (' +
              Math.round(r.width/vw*1000) + 'x' + Math.round(r.height/vh*1000) + ')');
          }
          return out;
        })()""" % int(limit)
        items = self.evaluate(js) or []
        return "\n".join("- " + s for s in items)

    def click(self, x, y):
        base = {"x": float(x), "y": float(y), "button": "left", "clickCount": 1}
        self.send("Input.dispatchMouseEvent", dict(base, type="mouseMoved", button="none", clickCount=0))
        self.send("Input.dispatchMouseEvent", dict(base, type="mousePressed"))
        self.send("Input.dispatchMouseEvent", dict(base, type="mouseReleased"))

    def mouse_down(self, x, y):
        self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": float(x), "y": float(y), "button": "none"})
        self.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": float(x), "y": float(y),
                                               "button": "left", "clickCount": 1})

    def mouse_move(self, x, y, buttons=1):
        self.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": float(x), "y": float(y),
                                               "button": "left", "buttons": buttons})

    def mouse_up(self, x, y):
        self.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": float(x), "y": float(y),
                                               "button": "left", "clickCount": 1})

    def insert_text(self, text):
        self.send("Input.insertText", {"text": text})

    def key(self, name):
        table = {
            "enter": ("Enter", "Enter", 13), "esc": ("Escape", "Escape", 27), "tab": ("Tab", "Tab", 9),
            "space": (" ", "Space", 32), "backspace": ("Backspace", "Backspace", 8),
            "delete": ("Delete", "Delete", 46), "up": ("ArrowUp", "ArrowUp", 38), "down": ("ArrowDown", "ArrowDown", 40),
            "left": ("ArrowLeft", "ArrowLeft", 37), "right": ("ArrowRight", "ArrowRight", 39),
            "page_up": ("PageUp", "PageUp", 33), "page_down": ("PageDown", "PageDown", 34),
            "home": ("Home", "Home", 36), "end": ("End", "End", 35),
        }
        if name not in table:
            raise BrowserError("browser key not supported: " + name)
        key, code, vk = table[name]
        for kind in ("keyDown", "keyUp"):
            self.send("Input.dispatchKeyEvent", {"type": kind, "key": key, "code": code,
                                                 "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk})

    def click_text(self, text, exact=False, nth=0):
        """Clicks the nth visible element whose text matches; returns a short description or ''."""
        js = """
        (function(){
          var want = %s, exact = %s, nth = %d;
          function visible(e){ var r=e.getBoundingClientRect(); var s=getComputedStyle(e);
            return r.width>0 && r.height>0 && s.visibility!=='hidden' && s.display!=='none'; }
          var all = Array.from(document.querySelectorAll('button,a,[role=button],input[type=submit],input[type=button],div,span,li,label'));
          var hits = all.filter(function(e){ if(!visible(e)) return false;
              var t=(e.innerText||e.value||'').trim();
              if(!t || t.length>80) return false;
              return exact ? t===want : t.indexOf(want)>=0; });
          hits.sort(function(a,b){ return a.innerText.length - b.innerText.length; });
          var el = hits[nth]; if(!el) return '';
          el.scrollIntoView({block:'center'}); el.click();
          return (el.tagName + ' "' + (el.innerText||el.value||'').trim().slice(0,60) + '"');
        })()"""
        r = self.evaluate(js % (json.dumps(text), "true" if exact else "false", int(nth)))
        return r or ""

    def fill(self, value, selector=None, placeholder=None, enter=False):
        """Sets the value of the matched input (CSS selector or placeholder text) and fires input/change."""
        js = """
        (function(){
          var sel = %s, ph = %s, val = %s;
          var el = null;
          if (sel) { try { el = document.querySelector(sel); } catch(e) { return 'bad selector'; } }
          if (!el && ph) { var ins=Array.from(document.querySelectorAll('input,textarea'));
            el = ins.filter(function(i){return (i.placeholder||'').toLowerCase().indexOf(ph.toLowerCase())>=0;})[0] || null; }
          if (!el) { el = Array.from(document.querySelectorAll('input:not([type=hidden]),textarea')).filter(function(i){
              var r=i.getBoundingClientRect(); return r.width>0 && r.height>0; })[0] || null; }
          if (!el) return '';
          el.focus();
          var proto = el.tagName==='TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
          var setter = Object.getOwnPropertyDescriptor(proto, 'value');
          if (setter && setter.set) setter.set.call(el, val); else el.value = val;
          el.dispatchEvent(new Event('input', {bubbles:true}));
          el.dispatchEvent(new Event('change', {bubbles:true}));
          return el.tagName + ' ' + (el.name||el.id||el.placeholder||'');
        })()"""
        r = self.evaluate(js % (json.dumps(selector), json.dumps(placeholder), json.dumps(value)))
        if enter:
            self.key("enter")
        return r or ""

    def close(self):
        self.ws.close()


# --------------------------------------------------------------------------- launching / discovery


def _http_json(url, method="GET", timeout=5.0):
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def targets(port=DEFAULT_PORT):
    try:
        return _http_json(f"http://127.0.0.1:{port}/json")
    except Exception as e:
        raise BrowserError(f"no browser with remote debugging on port {port}: {e}")


def find_browser():
    """Returns the path of an installed Chrome/Edge/Chromium executable, or None."""
    exes = []
    if sys.platform.startswith("win"):
        roots = [os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""),
                 os.environ.get("LOCALAPPDATA", "")]
        rels = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                r"Chromium\Application\chrome.exe"]
        exes = [os.path.join(r, rel) for r in roots if r for rel in rels]
    elif sys.platform == "darwin":
        exes = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    else:
        exes = [shutil.which(n) for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                                          "microsoft-edge", "microsoft-edge-stable")]
    for e in exes:
        if e and os.path.exists(e):
            return e
    return None


def launch(url=None, port=DEFAULT_PORT, headless=False, user_data_dir=None, window_size="1280,900"):
    """Starts a browser with remote debugging. Returns (Popen, port)."""
    exe = find_browser()
    if not exe:
        raise BrowserError("Chrome/Edge/Chromium not found - install one or start it yourself with "
                           f"--remote-debugging-port={port}")
    if user_data_dir is None:
        user_data_dir = os.path.join(tempfile.gettempdir(), "phonepilot-browser-profile")
    args = [exe, f"--remote-debugging-port={port}", f"--user-data-dir={user_data_dir}",
            "--no-first-run", "--no-default-browser-check", "--disable-popup-blocking",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-features=Translate,msEdgeTranslate", f"--window-size={window_size}"]
    if headless:
        args.append("--headless=new")
    args.append(url or "about:blank")
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            targets(port)
            return proc, port
        except BrowserError:
            time.sleep(0.3)
    raise BrowserError("browser did not open the debugging port in time")


def connect(port=DEFAULT_PORT, url_contains=None, timeout=20.0):
    """Attaches to a page target (newest first, optionally filtering by URL)."""
    pages = [t for t in targets(port) if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
    if url_contains:
        pages = [t for t in pages if url_contains in (t.get("url") or "")] or pages
    if not pages:
        raise BrowserError("no page target to attach to")
    page = pages[0]
    return CDP(page["webSocketDebuggerUrl"], timeout=timeout)


def open_tab(port, url, timeout=20.0):
    """Opens a new tab and attaches to it."""
    enc = urllib.request.quote(url, safe="")
    try:
        info = _http_json(f"http://127.0.0.1:{port}/json/new?{enc}", method="PUT", timeout=timeout)
    except Exception:
        info = _http_json(f"http://127.0.0.1:{port}/json/new?{enc}", method="GET", timeout=timeout)
    return CDP(info["webSocketDebuggerUrl"], timeout=timeout)


# --------------------------------------------------------------------------- selftest


def selftest():
    """Launches headless Chrome on a local test page and exercises navigate/evaluate/click/fill/screenshot."""
    import http.server
    import threading

    page = b"""<!doctype html><html><head><title>PilotTest</title></head><body>
    <h1>Pilot Test Page</h1>
    <button id="b" style="position:absolute;left:20px;top:100px;width:240px;height:80px"
      onclick="window.clicks=(window.clicks||0)+1">Start Game</button>
    <input id="name" placeholder="Enter name" style="position:absolute;left:20px;top:220px;width:240px">
    <div id="out">idle</div>
    <script>document.getElementById('name').addEventListener('input', function(e){
      document.getElementById('out').textContent = 'hello ' + e.target.value; });
    document.getElementById('b').addEventListener('click', function(){ document.title = 'started ' + window.clicks; });
    </script></body></html>"""

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    ok = True
    proc = None
    try:
        print("browser exe:", find_browser())
        proc, port = launch(url=base, port=9333, headless=True)
        time.sleep(1.0)
        page_cdp = connect(port, url_contains="127.0.0.1")
        print("title:", page_cdp.title(), "| url:", page_cdp.url())
        print("viewport:", page_cdp.viewport())
        print("evaluate 6*7 ->", page_cdp.evaluate("6*7"))
        ok = ok and page_cdp.evaluate("6*7") == 42 and "Pilot Test Page" in (page_cdp.page_text() or "")
        desc = page_cdp.click_text("Start Game")
        time.sleep(0.3)
        print("click_text ->", desc, "| title now:", page_cdp.title())
        ok = ok and "started" in (page_cdp.title() or "")
        page_cdp.click(60, 140)  # inside the button rectangle (20..260 x 100..180)
        time.sleep(0.3)
        print("coordinate click -> window.clicks =", page_cdp.evaluate("window.clicks"))
        ok = ok and (page_cdp.evaluate("window.clicks") or 0) >= 2
        page_cdp.fill("Alex", placeholder="Enter name")
        time.sleep(0.2)
        print("fill -> #out:", page_cdp.evaluate("document.getElementById('out').textContent"))
        ok = ok and page_cdp.evaluate("document.getElementById('out').textContent") == "hello Alex"
        png = page_cdp.screenshot()
        print("screenshot:", len(png) // 1024, "KB, png header ok:", png[:8] == b"\x89PNG\r\n\x1a\n")
        ok = ok and png[:8] == b"\x89PNG\r\n\x1a\n"
        page_cdp.close()
    except Exception as e:
        print("SELFTEST ERROR:", type(e).__name__, e)
        ok = False
    finally:
        try:
            if proc:
                proc.terminate()
        except Exception:
            pass
        srv.shutdown()
    print("BROWSER SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print("usage: python browser.py --selftest")
