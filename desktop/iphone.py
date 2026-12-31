#!/usr/bin/env python3
"""iPhone tool: drives a tethered iPhone through WebDriverAgent (WDA) - standard library only.

Apple gives apps no way to control other apps on iOS, so the iPhone is driven from this computer:
WebDriverAgent runs on the iPhone (once, signed with your Apple ID) and exposes an HTTP API on
localhost:8100 (via `tidevice wdaproxy` / `iproxy` / pymobiledevice3). This module is the client:

    GET  /status, /window/size, /screenshot, /source, /wda/activeAppInfo
    POST /wda/touch/perform  (tap / longpress / drag)
    POST /wda/keys           (type text)
    POST /wda/homescreen, /wda/apps/launch

    python iphone.py --selftest        # exercises the client against a local mock WDA server
"""
from __future__ import annotations

import base64
import html
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8100"


class WDAError(RuntimeError):
    pass


# --------------------------------------------------------------------------- pure parsing


_ATTR_RE = re.compile(r'([a-zA-Z_][\w-]*)\s*=\s*"([^"]*)"')
_TAG_RE = re.compile(r"<(XCUIElementType\w+)\b([^>]*?)/?>", re.DOTALL)


def parse_elements(xml, width, height, limit=30, min_size=8.0):
    """Turns a WebDriverAgent page-source XML dump into a compact click-target map.

    Returns one line per visible labelled element with its centre in normalized 0-1000 coordinates,
    e.g.:  - Button "START" centre (500,571) size (640x52)
    """
    out = []
    for m in _TAG_RE.finditer(xml or ""):
        kind = m.group(1)[len("XCUIElementType"):]
        attrs = dict(_ATTR_RE.findall(m.group(2)))
        if attrs.get("visible") == "false":
            continue
        try:
            x = float(attrs.get("x", "nan"))
            y = float(attrs.get("y", "nan"))
            w = float(attrs.get("width", "0"))
            h = float(attrs.get("height", "0"))
        except ValueError:
            continue
        if not (w >= min_size and h >= min_size and width > 0 and height > 0):
            continue
        label = (attrs.get("label") or attrs.get("name") or attrs.get("value") or "").strip()
        label = html.unescape(" ".join(label.split()))[:40]
        if not label:
            continue
        cx = round((x + w / 2.0) / width * 1000)
        cy = round((y + h / 2.0) / height * 1000)
        cw = round(w / width * 1000)
        ch = round(h / height * 1000)
        out.append(f'- {kind} "{label}" centre ({cx},{cy}) size ({cw}x{ch})')
        if len(out) >= limit:
            break
    return "\n".join(out)


def visible_text(xml, limit=800):
    """All distinct labels on screen, in order - a lightweight 'screen text' for the model."""
    seen = []
    for m in _TAG_RE.finditer(xml or ""):
        attrs = dict(_ATTR_RE.findall(m.group(2)))
        if attrs.get("visible") == "false":
            continue
        label = html.unescape(" ".join((attrs.get("label") or attrs.get("value") or "").split()))
        if label and label not in seen:
            seen.append(label[:60])
        if sum(len(s) + 3 for s in seen) > limit:
            break
    return " | ".join(seen)[:limit]


# --------------------------------------------------------------------------- WDA client


class WDA:
    def __init__(self, base_url=DEFAULT_URL, timeout=30.0):
        self.base = (base_url or DEFAULT_URL).rstrip("/")
        self.timeout = timeout

    def _call(self, method, path, payload=None, timeout=None):
        data = None
        req = urllib.request.Request(self.base + path, method=method)
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            req.data = data
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                body = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise WDAError(f"HTTP {e.code} {path}: {detail}")
        except Exception as e:
            raise WDAError(f"{type(e).__name__}: {e}")
        try:
            return json.loads(body) if body else {}
        except Exception:
            raise WDAError("bad JSON from WDA: " + body[:200])

    def status(self):
        return self._call("GET", "/status")

    def window_size(self):
        v = self._call("GET", "/window/size").get("value") or {}
        return float(v.get("width", 0)), float(v.get("height", 0))

    def screenshot(self):
        """Returns PNG bytes of the iPhone screen."""
        v = self._call("GET", "/screenshot", timeout=60).get("value")
        if not isinstance(v, str):
            raise WDAError("no screenshot data")
        return base64.b64decode(v)

    def source(self):
        v = self._call("GET", "/source?format=description", timeout=60).get("value")
        return v if isinstance(v, str) else ""

    def elements(self, limit=30):
        w, h = self.window_size()
        xml = self.source()
        return parse_elements(xml, w, h, limit=limit)

    def text(self, limit=800):
        return visible_text(self.source(), limit=limit)

    def active_app(self):
        v = self._call("GET", "/wda/activeAppInfo").get("value") or {}
        return v.get("bundleId") or v.get("name") or ""

    def _touch(self, actions):
        self._call("POST", "/wda/touch/perform", {"actions": actions})

    def tap(self, x, y):
        self._touch([{"action": "tap", "options": {"x": float(x), "y": float(y)}}])

    def long_press(self, x, y, duration=0.7):
        self._touch([{"action": "longpress", "options": {"x": float(x), "y": float(y), "duration": float(duration)}}])

    def swipe(self, x1, y1, x2, y2, duration=0.4):
        self._touch([{"action": "drag", "options": {"fromX": float(x1), "fromY": float(y1),
                                                    "toX": float(x2), "toY": float(y2), "duration": float(duration)}}])

    def type_text(self, text):
        self._call("POST", "/wda/keys", {"value": list(text)})

    def home(self):
        self._call("POST", "/wda/homescreen", {})

    def launch(self, bundle_id):
        self._call("POST", "/wda/apps/launch", {"bundleId": bundle_id})


def connect(base_url=DEFAULT_URL):
    """Attaches and checks WDA is ready."""
    w = WDA(base_url)
    w.status()
    return w


# --------------------------------------------------------------------------- selftest (mock WDA)

STATE = {"taps": [], "typed": [], "home": 0, "launched": []}

MOCK_XML = """<?xml version="1.0" encoding="UTF-8"?>
<AppiumAUT>
  <XCUIElementTypeApplication type="XCUIElementTypeApplication" label="Pilot Game" x="0" y="0" width="390" height="844" visible="true">
    <XCUIElementTypeButton type="XCUIElementTypeButton" name="START" label="START" x="95" y="400" width="200" height="50" visible="true"/>
    <XCUIElementTypeStaticText type="XCUIElementTypeStaticText" label="Score: 3 / 10" x="20" y="60" width="150" height="24" visible="true"/>
    <XCUIElementTypeOther type="XCUIElementTypeOther" name="target" label="red target" x="150" y="300" width="90" height="90" visible="true"/>
    <XCUIElementTypeButton type="XCUIElementTypeButton" label="hidden one" x="0" y="0" width="100" height="40" visible="false"/>
  </XCUIElementTypeApplication>
</AppiumAUT>"""


def selftest():
    import http.server

    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/status":
                self._send({"value": {"ready": True, "message": "mock WDA"}})
            elif self.path == "/window/size":
                self._send({"value": {"width": 390, "height": 844}})
            elif self.path == "/screenshot":
                self._send({"value": base64.b64encode(png).decode("ascii")})
            elif self.path.startswith("/source"):
                self._send({"value": MOCK_XML})
            elif self.path == "/wda/activeAppInfo":
                self._send({"value": {"bundleId": "com.example.game", "name": "Pilot Game"}})
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if self.path == "/wda/touch/perform":
                for a in body.get("actions", []):
                    STATE["taps"].append((a.get("action"), a.get("options", {})))
            elif self.path == "/wda/keys":
                STATE["typed"].extend(body.get("value", []))
            elif self.path == "/wda/homescreen":
                STATE["home"] += 1
            elif self.path == "/wda/apps/launch":
                STATE["launched"].append(body.get("bundleId"))
            self._send({"value": None})

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    ok = True
    try:
        w = connect(url)
        print("status:", w.status()["value"].get("message"))
        ww, wh = w.window_size()
        print("window:", ww, wh)
        shot = w.screenshot()
        print("screenshot:", len(shot), "bytes, png:", shot[:8] == b"\x89PNG\r\n\x1a\n")
        els = w.elements()
        print("elements:\n" + els)
        print("text:", w.text())
        w.tap(100, 200)
        w.long_press(50, 60, 0.8)
        w.swipe(100, 700, 100, 200)
        w.type_text("hi")
        w.home()
        w.launch("com.example.game")
        print("active app:", w.active_app())
        print("taps recorded:", STATE["taps"])
        ok = (
            shot[:8] == b"\x89PNG\r\n\x1a\n" and ww == 390 and wh == 844
            and 'Button "START" centre (500,504)' in els
            and 'Other "red target" centre (500,409)' in els
            and "hidden one" not in els
            and STATE["taps"][0][0] == "tap" and STATE["taps"][0][1]["x"] == 100.0
            and STATE["taps"][1][0] == "longpress"
            and STATE["taps"][2][0] == "drag" and STATE["taps"][2][1]["toY"] == 200.0
            and STATE["typed"] == ["h", "i"] and STATE["home"] == 1
            and STATE["launched"] == ["com.example.game"]
            and w.active_app() == "com.example.game"
        )
    except Exception as e:
        print("SELFTEST ERROR:", type(e).__name__, e)
        ok = False
    finally:
        srv.shutdown()
    print("IPHONE SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    print("usage: python iphone.py --selftest")
