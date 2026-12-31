#!/usr/bin/env python3
"""Unit tests for the desktop PhonePilot (stdlib only):  python desktop/test_pilot.py"""
import json
import os
import sys
import threading
import time
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pilot  # noqa: E402


class ActionParsing(unittest.TestCase):
    def test_tap(self):
        a = pilot.parse_action('{"thought":"go","action":"tap","x":512,"y":833}')
        self.assertEqual((a["type"], a["x"], a["y"], a["thought"]), ("tap", 512.0, 833.0, "go"))
        self.assertEqual(pilot.describe_action(a), "tap(512,833)")

    def test_fences_and_chatter_and_synonyms(self):
        a = pilot.parse_action('Sure!\n```json\n{"action":"click","x":"50%","y":1000}\n```\nbye')
        self.assertEqual((a["type"], a["x"], a["y"]), ("tap", 50.0, 1000.0))

    def test_clamping(self):
        a = pilot.parse_action('{"action":"tap","x":1500,"y":-20}')
        self.assertEqual((a["x"], a["y"]), (1000.0, 0.0))

    def test_swipe(self):
        a = pilot.parse_action('{"action":"drag","x":500,"y":800,"x2":500,"y2":200}')
        self.assertEqual(pilot.describe_action(a), "swipe(500,800 -> 500,200)")
        self.assertEqual(pilot.describe_action(pilot.parse_action('{"action":"swipe","x":1,"y":2,"to_x":3,"to_y":4}')),
                         "swipe(1,2 -> 3,4)")

    def test_swipe_direction(self):
        a = pilot.parse_action('{"action":"swipe","direction":"up"}')
        self.assertEqual(a["type"], "swipe")
        self.assertLess(a["y2"], a["y"])

    def test_long_press(self):
        self.assertEqual(pilot.parse_action('{"action":"hold","x":10,"y":20}')["type"], "long_press")

    def test_type(self):
        self.assertEqual(pilot.parse_action('{"action":"type","text":"hello world"}')["text"], "hello world")

    def test_keys(self):
        self.assertEqual(pilot.parse_action('{"action":"key","key":"Key_Escape"}')["key"], "esc")
        self.assertEqual(pilot.parse_action('{"action":"key","key":"alt+tab"}')["key"], "alt_tab")
        self.assertEqual(pilot.parse_action('{"action":"key","key":"pgdn"}')["key"], "page_down")

    def test_wait(self):
        self.assertEqual(pilot.parse_action('{"action":"wait"}')["ms"], 1500)
        self.assertEqual(pilot.parse_action('{"action":"wait","ms":99999}')["ms"], 15000)

    def test_done(self):
        a = pilot.parse_action('{"action":"finish","message":"level cleared"}')
        self.assertEqual((a["type"], a["message"]), ("done", "level cleared"))

    def test_args_nesting(self):
        a = pilot.parse_action('{"action":"tap","args":{"x":1,"y":2}}')
        self.assertEqual(a["y"], 2.0)

    def test_invalid(self):
        for bad in ['no json', '{"action":"fly","x":1,"y":2}', '{"action":"tap"}',
                    '{"action":"swipe","x":1,"y":2}', '{"action":"type"}', '{"action":"key","key":"nope"}',
                    '{"action":"tap","x":"abc","y":1}', '{"action":', None, '']:
            with self.assertRaises(pilot.ActionError, msg=str(bad)):
                pilot.parse_action(bad)


class Images(unittest.TestCase):
    def _bgra(self, w, h, pixel):
        row = bytes(pixel) * w
        return row * h

    def test_downscale_rgb(self):
        bgra = self._bgra(4, 4, (10, 20, 30, 255))  # B=10 G=20 R=30
        w, h, rows = pilot.downscale_rgb(bgra, 4, 4, 2)
        self.assertEqual((w, h), (2, 2))
        self.assertEqual(len(rows), 2)
        self.assertEqual(list(rows[0]), [30, 20, 10, 30, 20, 10])

    def test_downscale_keeps_full_size_when_small(self):
        w, h, rows = pilot.downscale_rgb(self._bgra(4, 2, (1, 2, 3, 255)), 4, 2, 1024)
        self.assertEqual((w, h), (4, 2))

    def test_decode_png_roundtrip(self):
        rows = [bytes([255, 0, 0, 0, 255, 0]), bytes([0, 0, 255, 255, 255, 255])]
        png = pilot.encode_png(rows, 2, 2, level=1)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        # IHDR: width, height, bit depth 8, colour type 2 (RGB)
        self.assertEqual(int.from_bytes(png[16:20], "big"), 2)
        self.assertEqual(int.from_bytes(png[20:24], "big"), 2)
        self.assertEqual((png[24], png[25]), (8, 2))
        # find IDAT and decompress
        pos, raw = 8, b""
        while pos < len(png):
            length = int.from_bytes(png[pos:pos + 4], "big")
            tag = png[pos + 4:pos + 8]
            data = png[pos + 8:pos + 8 + length]
            crc = int.from_bytes(png[pos + 8 + length:pos + 12 + length], "big")
            self.assertEqual(crc, zlib.crc32(tag + data) & 0xFFFFFFFF, "crc")
            if tag == b"IDAT":
                raw += data
            pos += 12 + length
        decoded = zlib.decompress(raw)
        self.assertEqual(decoded, b"\x00" + rows[0] + b"\x00" + rows[1])

    def test_signature_detects_change(self):
        rows = [bytes([10, 10, 10] * 24) for _ in range(24)]
        sig = pilot.screen_signature(rows)
        self.assertEqual(len(sig), 144)
        self.assertTrue(pilot.signatures_similar(sig, pilot.screen_signature(rows)))
        bright = [bytes([200, 200, 200] * 24) for _ in range(24)]
        self.assertFalse(pilot.signatures_similar(sig, pilot.screen_signature(bright)))


class StubHandler(BaseHTTPRequestHandler):
    mode = "ok"
    last_body = None
    last_auth = None
    last_path = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8")
        StubHandler.last_body, StubHandler.last_auth = body, self.headers.get("Authorization")
        StubHandler.last_path = self.path
        mode = StubHandler.mode
        code, resp = 200, {"choices": [{"message": {"content": '{"action":"tap","x":300,"y":400}'}}],
                           "usage": {"prompt_tokens": 200, "completion_tokens": 20}}
        if mode == "reject_json_mode" and "response_format" in body:
            code, resp = 400, {"error": {"message": "response_format unsupported"}}
        elif mode == "reject_json_mode":
            resp = {"choices": [{"message": {"content": '{"action":"tap","x":10,"y":20}'}}]}
        elif mode == "error500":
            code, resp = 500, {"error": {"message": "boom"}}
        elif mode == "list_content":
            resp = {"choices": [{"message": {"content": [{"type": "text", "text": '{"action":"wait","ms":500}'}]}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2}}
        elif mode == "bad_json":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"not json")
            return
        data = json.dumps(resp).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class LLMClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), StubHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/v1/"
        cls.cfg = {"base_url": cls.base, "model": "vision-x", "api_key": "sk-test", "timeout": 10}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_happy_path(self):
        StubHandler.mode = "ok"
        res = pilot.llm_act(self.cfg, "SYS", "USER", b"\x89PNG fake")
        self.assertTrue(res.ok, res.error)
        self.assertEqual((res.prompt_tokens, res.completion_tokens), (200, 20))
        self.assertEqual(pilot.parse_action(res.content)["x"], 300.0)
        self.assertEqual(StubHandler.last_path, "/v1/chat/completions")
        self.assertEqual(StubHandler.last_auth, "Bearer sk-test")
        body = json.loads(StubHandler.last_body)
        self.assertEqual(body["model"], "vision-x")
        self.assertIn("response_format", body)
        parts = body["messages"][1]["content"]
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[1]["type"], "image_url")
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_json_mode_fallback(self):
        StubHandler.mode = "reject_json_mode"
        res = pilot.llm_act(self.cfg, "SYS", "USER", None)
        self.assertTrue(res.ok, res.error)
        self.assertNotIn("response_format", json.loads(StubHandler.last_body))

    def test_http_error(self):
        StubHandler.mode = "error500"
        res = pilot.llm_act(self.cfg, "SYS", "USER", None)
        self.assertFalse(res.ok)
        self.assertIn("HTTP 500", res.error)

    def test_list_content(self):
        StubHandler.mode = "list_content"
        res = pilot.llm_act(self.cfg, "SYS", "USER", None)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(pilot.parse_action(res.content)["ms"], 500)

    def test_bad_json(self):
        StubHandler.mode = "bad_json"
        res = pilot.llm_act(self.cfg, "SYS", "USER", None)
        self.assertFalse(res.ok)

    def test_unreachable(self):
        cfg = dict(self.cfg, base_url="http://127.0.0.1:1/v1", timeout=5)
        res = pilot.llm_act(cfg, "SYS", "USER", None)
        self.assertFalse(res.ok)


class WebLinks(unittest.TestCase):
    def test_normalize_url(self):
        self.assertEqual(pilot.normalize_url("poki.com/game"), "https://poki.com/game")
        self.assertEqual(pilot.normalize_url("  http://x.test/a  "), "http://x.test/a")
        self.assertEqual(pilot.normalize_url(""), "")
        self.assertEqual(pilot.normalize_url(None), "")

    def test_open_url_opens_browser_and_waits(self):
        opened, slept = [], []
        orig_open, orig_sleep = pilot.webbrowser.open, pilot.time.sleep
        pilot.webbrowser.open, pilot.time.sleep = opened.append, slept.append
        try:
            pilot.open_url("crazygames.com/game/x", wait=3.0, out=lambda *a, **k: None)
            pilot.open_url("", wait=3.0, out=lambda *a, **k: None)
        finally:
            pilot.webbrowser.open, pilot.time.sleep = orig_open, orig_sleep
        self.assertEqual(opened, ["https://crazygames.com/game/x"])
        self.assertEqual(slept, [3.0])

    def test_prompt_mentions_web_games(self):
        self.assertIn("web-game link", pilot.system_prompt())
        self.assertIn("page area", pilot.system_prompt())


class AgentLoop(unittest.TestCase):
    def setUp(self):
        self._capture = pilot.capture_screen
        self._llm = pilot.llm_act
        self.frames = []

    def tearDown(self):
        pilot.capture_screen = self._capture
        pilot.llm_act = self._llm

    def _fake_capture(self):
        # every capture returns a different brightness so the screen counts as "changed"
        self.frame = getattr(self, "frame", 0) + 1
        v = 20 * self.frame
        return 64, 32, bytes([v, v, v, 255]) * 64 * 32

    def test_autopilot_runs_until_done(self):
        pilot.capture_screen = lambda: self._fake_capture()
        replies = iter(['{"thought":"click play","action":"tap","x":500,"y":500}',
                        '{"thought":"wait for load","action":"wait","ms":100}',
                        '{"thought":"all done","action":"done","message":"level cleared"}'])
        seen = []

        def fake_llm(cfg, system, user, png, json_mode=True):
            seen.append(user)
            return pilot.LLMResult(content=next(replies))

        pilot.llm_act = fake_llm
        logs = []
        cfg = {"goal": "Win level 1", "mode": "autopilot", "delay": 0, "max_side": 64}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: logs.append(m))
        turns = p.run()
        self.assertEqual(turns, 3)
        self.assertEqual(len(seen), 3)
        self.assertIn("Win level 1", seen[0])
        self.assertIn("Turn 1", seen[0])
        self.assertIn("turn 1: tap(500,500) — screen changed", seen[1])
        self.assertTrue(any("level cleared" in l for l in logs))

    def test_copilot_skip_then_do(self):
        pilot.capture_screen = lambda: self._fake_capture()
        replies = iter(['{"thought":"tap A","action":"tap","x":100,"y":100}',
                        '{"thought":"tap B","action":"tap","x":200,"y":200}',
                        '{"thought":"stop","action":"done","message":"ok"}'])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (seen.append(user) or pilot.LLMResult(content=next(replies)))
        answers = iter(["s", "", ""])  # skip first suggestion, do the next two (tap, then done)
        cfg = {"goal": "g", "mode": "copilot", "delay": 0, "max_side": 64}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None, ask=lambda prompt: next(answers))
        turns = p.run(max_steps=2)
        # first suggestion skipped (no turn used), second executed, then done -> 2 turns
        self.assertEqual(turns, 2)
        self.assertIn("user skipped suggestion tap(100,100)", seen[1])
        self.assertIn("user rejected your last suggestion", seen[1])

    def test_model_errors_stop_after_three(self):
        pilot.capture_screen = lambda: self._fake_capture()
        calls = []

        def failing(cfg, system, user, png, json_mode=True):
            calls.append(1)
            return pilot.LLMResult(error="HTTP 500: boom")

        pilot.llm_act = failing
        cfg = {"goal": "g", "mode": "autopilot", "delay": 0, "max_side": 64}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
        self.assertEqual(p.run(), 0)
        self.assertEqual(len(calls), 3)

    def test_invalid_reply_retries_with_note(self):
        pilot.capture_screen = lambda: self._fake_capture()
        replies = iter(["I think you should click play", '{"action":"done","message":"x"}'])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (seen.append(user) or pilot.LLMResult(content=next(replies)))
        cfg = {"goal": "g", "mode": "autopilot", "delay": 0, "max_side": 64}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
        self.assertEqual(p.run(), 1)
        self.assertIn("Your previous reply was rejected", seen[1])
        self.assertIn("invalid reply rejected", seen[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
