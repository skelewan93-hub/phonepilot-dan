#!/usr/bin/env python3
"""Simulated iPhone running WebDriverAgent - a stand-in device so the iPhone backend can be demoed and
tested without a real phone attached.

Implements the same HTTP endpoints as WebDriverAgent (GET /status, /window/size, /screenshot, /source,
/wda/activeAppInfo; POST /wda/touch/perform, /wda/keys, /wda/homescreen, /wda/apps/launch) and runs a
tiny portrait game ("Pilot Clicker": tap START, then tap the red target 10 times) whose screen is drawn
as a real PNG and whose accessibility tree is real WDA-style XML.

    python iphone_sim.py --port 8101          # serve until Ctrl+C (point pilot.py --iphone-url here)
    python iphone_sim.py --selftest           # scripted taps prove the device works
"""
from __future__ import annotations

import base64
import json
import random
import sys
import threading
import time

W, H = 390, 844
SCREEN_W, SCREEN_H = W, H


class Device:
    def __init__(self, seed=None):
        self.rng = random.Random(seed)
        self.screen = "home"          # home -> start -> play -> over
        self.score = 0
        self.target = (0, 0)
        self.taps = []
        self.hits = 0
        self.misses = 0

    # ---------------------------------------------------------------- game logic

    def _place_target(self):
        self.target = (self.rng.randint(70, W - 70), self.rng.randint(170, H - 150))

    def elements(self):
        """[(kind, label, x, y, w, h)] of visible, interactable elements in the current screen."""
        els = []
        if self.screen == "home":
            els.append(("Button", "Pilot Clicker", 135, 330, 120, 120))
        elif self.screen == "start":
            els.append(("StaticText", "Pilot Clicker", 95, 250, 200, 34))
            els.append(("StaticText", "Tap the red target 10 times", 55, 300, 280, 24))
            els.append(("Button", "START", 95, 480, 200, 54))
        elif self.screen == "play":
            els.append(("StaticText", "Score: %d / 10" % self.score, 20, 48, 200, 28))
            cx, cy = self.target
            els.append(("Other", "red target", cx - 45, cy - 45, 90, 90))
        elif self.screen == "over":
            els.append(("StaticText", "You win!" if self.score >= 10 else "Game over", 110, 300, 170, 34))
            els.append(("StaticText", "Final score: %d" % self.score, 110, 344, 170, 26))
            els.append(("Button", "PLAY AGAIN", 95, 480, 200, 54))
        return els

    def source_xml(self):
        kids = []
        for kind, label, x, y, w, h in self.elements():
            kids.append(f'<XCUIElementType{kind} type="XCUIElementType{kind}" name="{label}" label="{label}" '
                        f'x="{x}" y="{y}" width="{w}" height="{h}" visible="true"/>')
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<AppiumAUT>'
                '<XCUIElementTypeApplication type="XCUIElementTypeApplication" label="Pilot Clicker" '
                'x="0" y="0" width="%d" height="%d" visible="true">%s'
                '</XCUIElementTypeApplication></AppiumAUT>' % (W, H, "".join(kids)))

    def active_app(self):
        return "com.phonepilot.demo.clicker"

    def tap(self, x, y):
        self.taps.append((round(x), round(y)))
        hit = None
        for kind, label, ex, ey, ew, eh in self.elements():
            if kind in ("Button", "Other") and ex <= x <= ex + ew and ey <= y <= ey + eh:
                if hit is None or ew * eh < hit[2]:
                    hit = (kind, label, ew * eh)
        if hit is None:
            self.misses += 1
            return
        label = hit[1]
        if self.screen == "home" and label == "Pilot Clicker":
            self.screen = "start"
        elif self.screen == "start" and label == "START":
            self.score = 0
            self.screen = "play"
            self._place_target()
        elif self.screen == "play" and label == "red target":
            self.hits += 1
            self.score += 1
            if self.score >= 10:
                self.screen = "over"
            else:
                self._place_target()
        elif self.screen == "over" and label == "PLAY AGAIN":
            self.score = 0
            self.screen = "play"
            self._place_target()

    def home(self):
        self.screen = "home"

    # ---------------------------------------------------------------- screenshot (pure python PNG)

    def screenshot_png(self):
        from pilot import encode_png

        buf = bytearray([14, 17, 22] * W * H)

        def rect(x, y, w, h, color):
            for yy in range(max(0, y), min(H, y + h)):
                start = (yy * W + max(0, x)) * 3
                row = bytes(color) * (min(W, x + w) - max(0, x))
                buf[start:start + len(row)] = row

        def circle(cx, cy, r, color, inner=None, inner_r=0):
            for dy in range(-r, r + 1):
                yy = cy + dy
                if yy < 0 or yy >= H:
                    continue
                dx = int((r * r - dy * dy) ** 0.5)
                rect(cx - dx, yy, 2 * dx + 1, 1, color)
            if inner is not None:
                circle(cx, cy, inner_r, inner)

        rect(0, 0, W, 42, (22, 27, 36))                        # status bar
        for i in range(min(self.score, 10)):                   # score blocks in the status bar
            rect(14 + i * 22, 14, 16, 14, (39, 174, 96))
        if self.screen == "home":
            circle(W // 2, 390, 62, (30, 136, 229))
            circle(W // 2, 390, 26, (255, 255, 255))
        elif self.screen == "start":
            rect(95, 250, 200, 34, (30, 60, 110))
            rect(55, 300, 280, 24, (40, 48, 60))
            rect(95, 480, 200, 54, (39, 174, 96))
        elif self.screen == "play":
            rect(20, 48, 200, 28, (30, 60, 110))
            cx, cy = self.target
            circle(cx, cy, 45, (229, 57, 53), (255, 255, 255), 20)
        elif self.screen == "over":
            rect(110, 300, 170, 34, (39, 174, 96) if self.score >= 10 else (120, 60, 60))
            rect(110, 344, 170, 26, (40, 48, 60))
            rect(95, 480, 200, 54, (47, 128, 237))
        rows = [bytes(buf[y * W * 3:(y + 1) * W * 3]) for y in range(H)]
        return encode_png(rows, W, H)


def make_handler(device):
    import http.server

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/status":
                self._send({"value": {"ready": True, "message": "PhonePilot iPhone simulator"}})
            elif path == "/window/size":
                self._send({"value": {"width": SCREEN_W, "height": SCREEN_H}})
            elif path == "/screenshot":
                png = device.screenshot_png()
                self._send({"value": base64.b64encode(png).decode("ascii")})
            elif path == "/source":
                self._send({"value": device.source_xml()})
            elif path == "/wda/activeAppInfo":
                self._send({"value": {"bundleId": device.active_app(), "name": "Pilot Clicker"}})
            else:
                self._send({"value": {"error": "unknown endpoint"}}, 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
            path = self.path.split("?")[0]
            if path == "/wda/touch/perform":
                for a in body.get("actions", []):
                    opts = a.get("options", {})
                    if a.get("action") == "tap":
                        device.tap(float(opts.get("x", 0)), float(opts.get("y", 0)))
            elif path == "/wda/homescreen":
                device.home()
            elif path in ("/wda/keys", "/wda/apps/launch"):
                pass
            self._send({"value": None})

    return H


def serve(port=8101, seed=None, quiet=False):
    """Starts the simulated device in a background thread; returns (httpd, device)."""
    device = Device(seed=seed)
    httpd = __import__("http.server").server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(device))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    if not quiet:
        print(f"[iphone-sim] simulated iPhone with WebDriverAgent on http://127.0.0.1:{port}")
    return httpd, device


def selftest():
    import http.server
    device = Device(seed=7)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(device))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    ok = True
    try:
        import iphone as iphone_tool
        w = iphone_tool.connect(url)
        print("status:", w.status()["value"]["message"])
        print("window:", w.window_size())
        png = w.screenshot()
        print("screenshot:", len(png) // 1024, "KB, png ok:", png[:8] == b"\x89PNG\r\n\x1a\n")
        ok = ok and png[:8] == b"\x89PNG\r\n\x1a\n"
        els = w.elements()
        print("home elements:\n" + els)
        ok = ok and 'Button "Pilot Clicker"' in els
        # tap the icon via its listed centre
        els2 = w.elements()
        cx = int(els2.split("centre (")[1].split(",")[0]) / 1000.0 * (W - 1)
        cy = int(els2.split("centre (")[1].split(",")[1].split(")")[0]) / 1000.0 * (H - 1)
        w.tap(cx, cy)
        print("after icon tap -> screen:", device.screen)
        ok = ok and device.screen == "start"
        w.tap(195, 507)   # START
        print("after START tap -> screen:", device.screen, "score:", device.score)
        ok = ok and device.screen == "play"
        for _ in range(10):
            cx, cy = device.target
            w.tap(cx, cy)
        print("after 10 target taps -> screen:", device.screen, "score:", device.score, "hits:", device.hits, "misses:", device.misses)
        ok = ok and device.score == 10 and device.screen == "over"
        print("over elements:\n" + w.elements())
        w.home()
        ok = ok and device.screen == "home"
    except Exception as e:
        print("SELFTEST ERROR:", type(e).__name__, e)
        ok = False
    finally:
        httpd.shutdown()
    print("IPHONE-SIM SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    port = 8101
    if "--port" in sys.argv:
        port = int(sys.argv[sys.argv.index("--port") + 1])
    httpd, device = serve(port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        httpd.shutdown()
