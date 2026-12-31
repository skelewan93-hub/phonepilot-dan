#!/usr/bin/env python3
"""Unit tests for the desktop PhonePilot (stdlib only):  python desktop/test_pilot.py"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pilot  # noqa: E402
import iphone  # noqa: E402
import docs as docs_tool  # noqa: E402
import mailbox as mailbox_tool  # noqa: E402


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
        sp = pilot.system_prompt()
        self.assertIn("runs inside a web browser", sp)
        self.assertIn("page area", sp)


class AgentLoop(unittest.TestCase):
    def setUp(self):
        self._capture = pilot.capture_screen
        self._llm = pilot.llm_act
        self.frames = []
        self.mem = os.path.join(tempfile.mkdtemp(), "pilot_memory.txt")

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
        cfg = {"goal": "Win level 1", "mode": "autopilot", "delay": 0, "max_side": 64, "memory_file": self.mem}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: logs.append(m))
        turns = p.run()
        self.assertEqual(turns, 3)
        self.assertEqual(len(seen), 3)
        self.assertIn("Win level 1", seen[0])
        self.assertIn("Turn 1", seen[0])
        self.assertIn("turn 1: tap(500,500) - screen changed", seen[1])
        self.assertTrue(any("level cleared" in l for l in logs))

    def test_copilot_skip_then_do(self):
        pilot.capture_screen = lambda: self._fake_capture()
        replies = iter(['{"thought":"tap A","action":"tap","x":100,"y":100}',
                        '{"thought":"tap B","action":"tap","x":200,"y":200}',
                        '{"thought":"stop","action":"done","message":"ok"}'])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (seen.append(user) or pilot.LLMResult(content=next(replies)))
        answers = iter(["s", "", ""])  # skip first suggestion, do the next two (tap, then done)
        cfg = {"goal": "g", "mode": "copilot", "delay": 0, "max_side": 64, "memory_file": self.mem}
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
        cfg = {"goal": "g", "mode": "autopilot", "delay": 0, "max_side": 64, "memory_file": self.mem}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
        self.assertEqual(p.run(), 0)
        self.assertEqual(len(calls), 3)

    def test_invalid_reply_retries_with_note(self):
        pilot.capture_screen = lambda: self._fake_capture()
        replies = iter(["I think you should click play", '{"action":"done","message":"x"}'])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (seen.append(user) or pilot.LLMResult(content=next(replies)))
        cfg = {"goal": "g", "mode": "autopilot", "delay": 0, "max_side": 64, "memory_file": self.mem}
        p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
        self.assertEqual(p.run(), 1)
        self.assertIn("Your previous reply was rejected", seen[1])
        self.assertIn("invalid reply rejected", seen[1])

class FakePage:
    """Stands in for browser.CDP in loop tests."""
    def __init__(self):
        self.events = []
        self.url_value = "https://game.test/play"
        self.title_value = "Fake Game"
        self.text = "Score 0\nPlay"
    def viewport(self):
        return 320, 200
    def screenshot(self):
        rows = [bytes([10, 20, 30] * 16) for _ in range(8)]
        return pilot.encode_png(rows, 16, 8)
    def page_text(self, selector=None, limit=4000):
        return self.text[:limit]
    def elements(self, limit=30):
        return '- div#target "target" centre (500,500) size (80x80)' 
    def url(self):
        return self.url_value
    def title(self):
        return self.title_value
    def click(self, x, y):
        self.events.append(("click", round(x), round(y)))
    def mouse_down(self, x, y):
        self.events.append(("down", round(x), round(y)))
    def mouse_move(self, x, y, buttons=1):
        self.events.append(("move", round(x), round(y)))
    def mouse_up(self, x, y):
        self.events.append(("up", round(x), round(y)))
    def insert_text(self, text):
        self.events.append(("type", text))
    def key(self, name):
        self.events.append(("key", name))
    def navigate(self, url, wait=0.0):
        self.url_value = url
        self.events.append(("nav", url))
    def fill(self, value, selector=None, placeholder=None, enter=False):
        self.events.append(("fill", value, selector, placeholder, enter))
        return "INPUT name"
    def click_text(self, text, exact=False, nth=0):
        self.events.append(("click_text", text))
        return 'BUTTON "%s"' % text if text.lower() in self.text.lower() else ""
    def evaluate(self, js):
        self.events.append(("js", js[:60]))
        return "js-result"
class ReasoningModels(unittest.TestCase):
    def test_defaults_point_to_deepseek_flash(self):
        self.assertEqual(pilot.DEFAULT_BASE, "https://api.deepseek.com")
        self.assertEqual(pilot.DEFAULT_MODEL, "deepseek-v4-flash")
        self.assertEqual(pilot.DEFAULT_REASONING_EFFORT, "low")
        self.assertEqual(pilot.DEFAULT_MAX_TOKENS, 1200)
    def test_body_carries_reasoning_effort_and_budget(self):
        body = json.loads(pilot.build_body("deepseek-v4-flash", "S", "U", b"png", True, max_tokens=1200,
                                           reasoning_effort="low").decode())
        self.assertEqual(body["model"], "deepseek-v4-flash")
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(body["max_tokens"], 1200)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        body2 = json.loads(pilot.build_body("m", "S", "U", None, False).decode())
        self.assertNotIn("reasoning_effort", body2)
        self.assertEqual(body2["max_tokens"], pilot.DEFAULT_MAX_TOKENS)
    def test_reasoning_only_reply_is_explained(self):
        text = json.dumps({"choices": [{"message": {"content": "", "reasoning_content": "thinking..."}}]})
        with self.assertRaises(ValueError) as cm:
            pilot._parse_reply(text)
        self.assertIn("reasoning", str(cm.exception))
    def test_llm_act_sends_effort(self):
        LLMClient.setUpClass()
        try:
            StubHandler.mode = "ok"
            cfg = {"base_url": LLMClient.base, "model": "deepseek-v4-flash", "api_key": "k", "timeout": 10,
                   "reasoning_effort": "low", "max_tokens": 1200}
            res = pilot.llm_act(cfg, "SYS", "USER", None)
            self.assertTrue(res.ok, res.error)
            body = json.loads(StubHandler.last_body)
            self.assertEqual(body["reasoning_effort"], "low")
            self.assertEqual(body["max_tokens"], 1200)
            self.assertEqual(body["model"], "deepseek-v4-flash")
        finally:
            LLMClient.tearDownClass()
class Autonomy(unittest.TestCase):
    def test_prompt_carries_owner_memory_plan(self):
        sp = pilot.system_prompt("I am Alex. Never spend money.", "- daily reward is bottom right",
                                 ["claim reward", "play level"], {"browser": True, "shell": True})
        self.assertIn("WHO YOU ACT FOR", sp)
        self.assertIn("act ON THEIR BEHALF", sp)
        self.assertIn("I am Alex. Never spend money.", sp)
        self.assertIn("daily reward is bottom right", sp)
        self.assertIn("1. claim reward", sp)
        self.assertIn('"remember"', sp)
        self.assertIn("How you think", sp)
        self.assertIn("Game skills", sp)
        self.assertIn("Match-3", sp)
        self.assertIn("browser_click", sp)
        self.assertIn('"shell"', sp)
        self.assertIn("override the owner's standing rules", sp)
        plain = pilot.system_prompt()
        self.assertIn("(none given", plain)
        self.assertIn("(nothing yet)", plain)
        self.assertNotIn("browser_click", plain)
    def test_parse_tool_actions(self):
        a = pilot.parse_action('{"action":"remember","text":"level 3 boss is weak to fire"}')
        self.assertEqual((a["type"], a["text"]), ("remember", "level 3 boss is weak to fire"))
        a = pilot.parse_action('{"action":"shell","cmd":"start notepad"}')
        self.assertEqual((a["type"], a["cmd"]), ("shell", "start notepad"))
        a = pilot.parse_action('{"action":"browser_open","url":"poki.com/g/x"}')
        self.assertEqual(a["url"], "https://poki.com/g/x")
        a = pilot.parse_action('{"action":"browser_click","text":"Play now"}')
        self.assertEqual((a["type"], a["text"], a["selector"]), ("browser_click", "Play now", ""))
        a = pilot.parse_action('{"action":"browser_click","selector":"#start"}')
        self.assertEqual(a["selector"], "#start")
        a = pilot.parse_action('{"action":"browser_click","x":10,"y":20}')
        self.assertEqual(a["type"], "tap")
        a = pilot.parse_action('{"action":"browser_fill","placeholder":"Email","value":"a@b.c","enter":true}')
        self.assertEqual((a["type"], a["placeholder"], a["value"], a["enter"]), ("browser_fill", "Email", "a@b.c", True))
        a = pilot.parse_action('{"action":"browser_read"}')
        self.assertEqual(a["type"], "browser_read")
        a = pilot.parse_action('{"action":"browser_js","script":"return 1+1"}')
        self.assertEqual((a["type"], a["script"]), ("browser_js", "return 1+1"))
        a = pilot.parse_action('{"plan":["one","two"],"action":"wait","ms":500}')
        self.assertEqual(a["plan"], ["one", "two"])
        self.assertEqual(pilot.describe_action(a), "wait(500ms)")
        for bad in ['{"action":"shell"}', '{"action":"browser_open"}', '{"action":"browser_fill"}',
                    '{"action":"browser_js"}', '{"action":"browser_click"}', '{"action":"remember"}']:
            with self.assertRaises(pilot.ActionError):
                pilot.parse_action(bad)
    def test_trading_mode_prompt(self):
        tr = pilot.system_prompt(tools={"trading": True})
        self.assertIn("Trading mode", tr)
        self.assertIn("Trading rules", tr)
        self.assertIn("NEVER transfer or withdraw money", tr)
        self.assertIn("login, password, PIN, 2FA", tr)
        self.assertIn("order preview", tr)
        self.assertIn("margin, leverage, options", tr)
        self.assertIn("Market expertise", tr)
        self.assertIn("Forex", tr)
        self.assertIn("Crypto", tr)
        self.assertIn("1 standard lot = 100,000 units", tr)
        self.assertIn("Never send coins", tr)
        self.assertNotIn("Trading rules", pilot.system_prompt())
        p = pilot.Pilot({"goal": "buy 5 AAPL", "allow_trading": True, "memory_file": os.path.join(tempfile.mkdtemp(), "m.txt")})
        self.assertTrue(p.tools["trading"])
        p2 = pilot.Pilot({"goal": "x", "memory_file": os.path.join(tempfile.mkdtemp(), "m.txt")})
        self.assertFalse(p2.tools["trading"])
    def test_study_mode_prompt(self):
        st = pilot.system_prompt(tools={"study": True, "browser": True})
        self.assertIn("Study & assignments mode", st)
        self.assertIn("timed exam", st)
        self.assertIn("browser_fill", st)
        self.assertIn("doc_write", st)
        self.assertNotIn("Study & assignments mode", pilot.system_prompt())
        p = pilot.Pilot({"goal": "do my assignment", "allow_study": True, "memory_file": os.path.join(tempfile.mkdtemp(), "m.txt")})
        self.assertTrue(p.tools["study"])
        self.assertFalse(pilot.Pilot({"goal": "x", "memory_file": os.path.join(tempfile.mkdtemp(), "m.txt")}).tools["study"])
    def test_engineer_mode_prompt_and_parse(self):
        sp = pilot.system_prompt(tools={"code": True, "shell": True})
        self.assertIn("Engineer mode", sp)
        self.assertIn("full-stack engineer", sp)
        self.assertIn("file_write", sp)
        self.assertIn("file_read", sp)
        self.assertNotIn("Engineer mode", pilot.system_prompt())
        a = pilot.parse_action('{"action":"file_write","path":"app.py","content":"print(1)"}')
        self.assertEqual((a["type"], a["path"], a["text"]), ("file_write", "app.py", "print(1)"))
        a = pilot.parse_action('{"action":"write_file","path":"a/b.js","code":"let x=1"}')
        self.assertEqual((a["type"], a["text"]), ("file_write", "let x=1"))
        a = pilot.parse_action('{"action":"file_read","path":"app.py"}')
        self.assertEqual(a["type"], "file_read")
        a = pilot.parse_action('{"action":"ls"}')
        self.assertEqual((a["type"], a["path"]), ("file_list", "."))
        for bad in ['{"action":"file_write","path":"x.py"}', '{"action":"file_write","content":"x"}', '{"action":"file_read"}']:
            with self.assertRaises(pilot.ActionError):
                pilot.parse_action(bad)
    def test_engineer_loop_writes_reads_runs_and_stays_sandboxed(self):
        saved = pilot.llm_act
        work = tempfile.mkdtemp()
        replies = iter([
            '{"thought":"write the script","action":"file_write","path":"hello.py","content":"print(6*7)"}',
            '{"thought":"run it","action":"shell","cmd":"python hello.py"}',
            '{"thought":"list","action":"file_list","path":"."}',
            '{"thought":"read it back","action":"file_read","path":"hello.py"}',
            '{"thought":"escape attempt","action":"file_write","path":"../evil.txt","content":"x"}',
            '{"thought":"done","action":"done","message":"script prints 42"}',
        ])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (seen.append((system, user)) or pilot.LLMResult(content=next(replies)))
        try:
            cfg = {"goal": "Write and run a python script that prints 6*7", "mode": "autopilot", "delay": 0,
                   "work_dir": work, "allow_shell": True, "memory_file": os.path.join(work, "mem.txt")}
            p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
            p.page = FakePage()
            turns = p.run()
        finally:
            pilot.llm_act = saved
        self.assertEqual(turns, 6)
        self.assertIn("Engineer mode", seen[0][0])
        self.assertIn("wrote", seen[1][1])
        self.assertTrue(os.path.exists(os.path.join(work, "hello.py")))
        self.assertIn("42", seen[2][1])                 # shell ran the script in the work folder
        self.assertIn("hello.py", seen[3][1])           # file_list output
        self.assertIn("print(6*7)", seen[4][1])         # file_read fed the code back
        self.assertIn("must stay inside the work folder", seen[5][1])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(work), "evil.txt")))
    def test_memory_roundtrip(self):
        path = os.path.join(tempfile.mkdtemp(), "mem.txt")
        self.assertEqual(pilot.load_memory(path), "")
        pilot.append_memory(path, "prefers skipping ads")
        pilot.append_memory(path, "  daily   reward is bottom right  ")
        pilot.append_memory(path, "")
        mem = pilot.load_memory(path)
        self.assertEqual(mem.splitlines(), ["- prefers skipping ads", "- daily reward is bottom right"])
        self.assertIn("daily reward", mem)
        many = os.path.join(tempfile.mkdtemp(), "mem2.txt")
        for i in range(80):
            pilot.append_memory(many, "note %d" % i)
        lines = pilot.load_memory(many).splitlines()
        self.assertEqual(len(lines), 25)
        self.assertIn("note 79", lines[-1])
    def test_shell_tool(self):
        self.assertIn("disabled", pilot.run_shell("echo hi", allow=False))
        self.assertIn("refused", pilot.run_shell("shutdown /s /t 0", allow=True))
        self.assertIn("refused", pilot.run_shell("del /f /q C:\\*", allow=True))
        out = pilot.run_shell("echo pilot-shell-ok", allow=True)
        self.assertIn("pilot-shell-ok", out)
    def _run(self, replies, cfg_extra=None, page=None, answers=None, dry_run=True):
        pilot.capture_screen = lambda: (64, 32, bytes([50, 50, 50, 255]) * 64 * 32)
        it = iter(replies)
        seen = []
        def fake_llm(cfg, system, user, png, json_mode=True):
            seen.append((system, user))
            return pilot.LLMResult(content=next(it))
        pilot.llm_act = fake_llm
        mem = os.path.join(tempfile.mkdtemp(), "pilot_memory.txt")
        cfg = {"goal": "Play the web game", "mode": "autopilot", "delay": 0, "max_side": 64, "memory_file": mem,
               "owner": "I am Alex. Never spend money."}
        cfg.update(cfg_extra or {})
        self.pages = []
        p = pilot.Pilot(cfg, dry_run=dry_run, out=lambda m, **k: None, ask=(lambda pr: next(answers)) if answers else input)
        p.page = page
        turns = p.run()
        return turns, seen, p, mem
    def tearDown(self):
        pilot.capture_screen = self._orig_capture
        pilot.llm_act = self._orig_llm
    def setUp(self):
        self._orig_capture = pilot.capture_screen
        self._orig_llm = pilot.llm_act
    def test_remember_shell_and_owner_in_loop(self):
        replies = [
            '{"thought":"note it","action":"remember","text":"the green button scores points"}',
            '{"thought":"check files","action":"shell","cmd":"echo hello-from-shell"}',
            '{"thought":"all done","action":"done","message":"played well"}',
        ]
        turns, seen, p, mem = self._run(replies, {"allow_shell": True})
        self.assertEqual(turns, 3)
        self.assertIn("I am Alex. Never spend money.", seen[0][0])       # owner rules in the system prompt
        self.assertIn("green button scores points", pilot.load_memory(mem))  # remember wrote memory
        self.assertIn("hello-from-shell", seen[2][1])                   # shell output reached the next prompt
        self.assertIn("played well", pilot.load_memory(mem))            # done result stored in memory
        self.assertIn("result: exit 0", seen[2][1])
    def test_shell_disabled_by_default(self):
        replies = ['{"action":"shell","cmd":"echo nope"}', '{"action":"done","message":"x"}']
        turns, seen, p, mem = self._run(replies)
        self.assertIn("disabled", seen[1][1])
    def test_browser_loop_dom_actions(self):
        page = FakePage()
        replies = [
            '{"plan":["click Play","done"],"thought":"start the game","action":"browser_click","text":"Play"}',
            '{"thought":"fill name","action":"browser_fill","placeholder":"Name","value":"Alex"}',
            '{"thought":"look","action":"browser_read"}',
            '{"thought":"tap the canvas","action":"tap","x":500,"y":500}',
            '{"thought":"read text","action":"browser_js","script":"window.score"}',
            '{"thought":"done","action":"done","message":"score settled"}',
        ]
        turns, seen, p, mem = self._run(replies, page=page, dry_run=False)  # FakePage receives the events
        self.assertEqual(turns, 6)
        self.assertIn(("click_text", "Play"), page.events)
        self.assertIn(("fill", "Alex", None, "Name", False), page.events)
        self.assertIn(("click", 160, 100), page.events)   # 500/1000 of a 320x200 viewport -> (159.5, 99.5)
        self.assertIn(("js", "window.score"), page.events)
        self.assertIn('clicked BUTTON "Play"', seen[1][1])
        self.assertIn("1. click Play", seen[1][0])        # plan carried into the next system prompt
        self.assertIn("Score 0", seen[1][1])              # page text shown to the model
        self.assertIn("CLICKABLE ELEMENTS ON PAGE", seen[0][1])   # DOM map with exact click targets
        self.assertIn("div#target", seen[0][1])
        self.assertIn("js-result", seen[5][1])            # browser_js result reaches the prompt
        self.assertEqual(p.plan, ["click Play", "done"])  # plan kept when replies omit it
    def test_browser_tool_reports_when_missing(self):
        replies = ['{"action":"browser_click","text":"Play"}', '{"action":"done","message":"x"}']
        turns, seen, p, mem = self._run(replies)
        self.assertIn("browser tool is not available", seen[1][1])
class FakeIphone:
    """Stands in for iphone.WDA in loop tests."""
    def __init__(self):
        self.calls = []
        self.frame = 0
    def window_size(self):
        return 390.0, 844.0
    def screenshot(self):
        self.frame += 1
        rows = [bytes([(self.frame * 25) % 255, 40, 80] * 16) for _ in range(8)]
        return pilot.encode_png(rows, 16, 8)
    def elements(self, limit=30):
        return '- Button "START" centre (500,504) size (513x59)'
    def text(self, limit=400):
        return "Pilot Game | START | Score: 3 / 10"
    def active_app(self):
        return "com.example.game"
    def tap(self, x, y):
        self.calls.append(("tap", x, y))
    def long_press(self, x, y, duration=0.7):
        self.calls.append(("long", x, y, duration))
    def swipe(self, x1, y1, x2, y2, duration=0.4):
        self.calls.append(("swipe", x1, y1, x2, y2))
    def type_text(self, text):
        self.calls.append(("type", text))
    def home(self):
        self.calls.append(("home",))
class IPhoneBackend(unittest.TestCase):
    def test_parse_elements_and_text(self):
        xml = iphone.MOCK_XML
        els = iphone.parse_elements(xml, 390, 844)
        self.assertIn('Button "START" centre (500,504) size (513x59)', els)
        self.assertIn('StaticText "Score: 3 / 10" centre (244,85)', els)
        self.assertNotIn("hidden one", els)
        txt = iphone.visible_text(xml)
        self.assertIn("Pilot Game", txt)
        self.assertIn("Score: 3 / 10", txt)
        self.assertEqual(iphone.parse_elements("", 390, 844), "")
        self.assertEqual(iphone.parse_elements("<XCUIElementTypeButton/>", 390, 844), "")
    def test_iphone_prompt_block(self):
        sp = pilot.system_prompt(tools={"iphone": True})
        self.assertIn("iPhone tool", sp)
        self.assertIn('only "home"', sp)
        self.assertNotIn("iPhone tool", pilot.system_prompt())
        self.assertNotIn("browser_click", sp)   # browser actions are not advertised on the iPhone backend
    def test_iphone_loop(self):
        saved_capture, saved_llm = pilot.capture_screen, pilot.llm_act
        dev = FakeIphone()
        replies = iter([
            '{"thought":"tap START","action":"tap","x":500,"y":504}',
            '{"thought":"long press","action":"long_press","x":250,"y":500}',
            '{"thought":"swipe up","action":"swipe","x":500,"y":800,"x2":500,"y2":300}',
            '{"thought":"type","action":"type","text":"Alex"}',
            '{"thought":"home","action":"key","key":"home"}',
            '{"thought":"no back key","action":"key","key":"back"}',
            '{"thought":"done","action":"done","message":"iPhone game over, score 10"}',
        ])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (
            seen.append((system, user)) or pilot.LLMResult(content=next(replies)))
        try:
            mem = os.path.join(tempfile.mkdtemp(), "mem.txt")
            cfg = {"goal": "Play my iPhone game", "mode": "autopilot", "delay": 0, "max_side": 64, "memory_file": mem}
            p = pilot.Pilot(cfg, dry_run=False, out=lambda m, **k: None)
            p.iphone = dev
            p.tools["iphone"] = True
            turns = p.run()
        finally:
            pilot.capture_screen, pilot.llm_act = saved_capture, saved_llm
        self.assertEqual(turns, 6)   # the bogus "back" key is rejected and re-prompted
        self.assertIn("iPhone tool", seen[0][0])
        self.assertIn("CLICKABLE ELEMENTS ON SCREEN", seen[0][1])
        self.assertIn('Button "START" centre (500,504)', seen[0][1])
        self.assertIn("Score: 3 / 10", seen[0][1])
        self.assertEqual(dev.calls[0][0], "tap")
        self.assertAlmostEqual(dev.calls[0][1], 500 / 1000.0 * 389, places=1)
        self.assertAlmostEqual(dev.calls[0][2], 504 / 1000.0 * 843, places=1)
        self.assertEqual(dev.calls[1][0], "long")
        self.assertEqual(dev.calls[2][0], "swipe")
        self.assertEqual(dev.calls[3], ("type", "Alex"))
        self.assertIn(("home",), dev.calls)
        self.assertIn('unknown key "back"', seen[6][1])   # rejection surfaced to the model next turn
        self.assertIn("iPhone game over", pilot.load_memory(mem))
class DocsTool(unittest.TestCase):
    def test_docx_roundtrip_and_structure(self):
        import zipfile
        import xml.etree.ElementTree as ET
        d = tempfile.mkdtemp()
        p = docs_tool.write_document(os.path.join(d, "letter.docx"), "# Hello\n\nFirst paragraph.\n\n## Details\n- one\n- two\n\nLast line.", "My Letter")
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
            self.assertEqual(names, {"[Content_Types].xml", "_rels/.rels", "word/document.xml"})
            ET.fromstring(z.read("word/document.xml"))     # well-formed XML
            text = docs_tool.read_docx(p)
        self.assertIn("My Letter", text)
        self.assertIn("First paragraph.", text)
        self.assertIn("\u2022  one", text)
        self.assertIn("Last line.", text)
    def test_pdf_roundtrip_and_xref(self):
        d = tempfile.mkdtemp()
        p = docs_tool.write_document(os.path.join(d, "report.pdf"), "Line one.\n" + ("word " * 1600) + "\n- bullet A\n- bullet B", "Annual Report")
        data = open(p, "rb").read()
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        text = docs_tool.read_pdf(p)
        self.assertIn("Annual Report", text)
        self.assertIn("bullet B", text)
        pages = data.count(b"/Type /Page ") + data.count(b"/Type /Page\n")
        self.assertGreaterEqual(pages, 2)                      # long text wraps onto more pages
        # xref offsets must point at "N 0 obj"
        xref_pos = int(data.rsplit(b"startxref", 1)[1].split(b"%%EOF")[0].strip())
        self.assertTrue(data[xref_pos:xref_pos + 4] == b"xref")
        table = data[xref_pos:].split(b"\n")
        count = int(table[1].split()[1])
        for i in range(1, count):
            off = int(table[2 + i].split()[0])
            self.assertTrue(data[off:off + 40].startswith(f"{i} 0 obj".encode()), f"obj {i} at {off}")
        with self.assertRaises(ValueError):
            docs_tool.write_document(os.path.join(d, "x.txt"), "hi")
    def test_doc_write_tool_loop_and_sandbox(self):
        pil = pilot
        saved_llm = pil.llm_act
        d = tempfile.mkdtemp()
        replies = iter([
            '{"thought":"write the letter","action":"doc_write","path":"letter.pdf","title":"To Bob",'
            '"content":"# Hello Bob\\n\\nThanks for your message.\\n\\n- point one\\n- point two"}',
            '{"thought":"check it","action":"doc_read","path":"letter.pdf"}',
            '{"thought":"escape attempt","action":"doc_write","path":"../evil.pdf","content":"x"}',
            '{"thought":"done","action":"done","message":"letter written"}',
        ])
        seen = []
        pil.llm_act = lambda cfg, system, user, png, json_mode=True: (
            seen.append((system, user)) or pil.LLMResult(content=next(replies)))
        try:
            cfg = {"goal": "Draft a letter to Bob as a PDF", "mode": "autopilot", "delay": 0, "docs_dir": d,
                   "memory_file": os.path.join(d, "mem.txt")}
            p = pil.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
            p.page = FakePage()      # avoid screen capture; page text drives the loop
            turns = p.run()
        finally:
            pil.llm_act = saved_llm
        self.assertEqual(turns, 4)
        out_pdf = os.path.join(d, "letter.pdf")
        self.assertTrue(os.path.exists(out_pdf))
        self.assertIn("Hello Bob", docs_tool.read_pdf(out_pdf))
        self.assertIn("Documents tool", seen[0][0])
        self.assertIn("doc_write", seen[0][0])
        self.assertIn("wrote", seen[1][1])
        self.assertIn("Thanks for your message", seen[2][1])          # doc_read fed the text back
        self.assertIn("must stay inside", seen[3][1])                  # sandbox refusal surfaced
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(d), "evil.pdf")))
class EmailTool(unittest.TestCase):
    def _box(self, allow_send=False):
        self.smtp_seen = []
        def smtp_factory(host, port, timeout):
            s = mailbox_tool.FakeSMTP(host, port, timeout)
            self.smtp_seen.append(s)
            return s
        self.box = mailbox_tool.Mailbox("me@gmail.com", "pw", allow_send=allow_send,
                                        imap_factory=mailbox_tool.FakeIMAP, smtp_factory=smtp_factory)
        return self.box
    def test_pure_helpers(self):
        self.assertEqual(mailbox_tool.reply_subject("Hi"), "Re: Hi")
        self.assertEqual(mailbox_tool.reply_subject("Re: Hi"), "Re: Hi")
        self.assertEqual(mailbox_tool.reply_subject(""), "Re: (no subject)")
        self.assertEqual(mailbox_tool.provider_for("a@gmail.com")[0], "imap.gmail.com")
        self.assertEqual(mailbox_tool.provider_for("a@outlook.com")[2], "smtp-mail.outlook.com")
        self.assertEqual(mailbox_tool.provider_for("a@icloud.com")[0], "imap.mail.me.com")
        self.assertIsNone(mailbox_tool.provider_for("a@nowhere.test"))
        self.assertIn("Big sale", mailbox_tool.html_to_text("<b>Big sale</b> only today!<br><a href='#'>Open</a>"))
        self.assertEqual(mailbox_tool.strip_quoted("new text\n> quoted\nOn Mon x wrote:\nold"), "new text")
        with self.assertRaises(mailbox_tool.MailError):
            mailbox_tool.Mailbox("x@nowhere.test", "pw")
    def test_list_read_reply_draft(self):
        box = self._box(allow_send=False)
        listing = box.list_messages("ALL", 10)
        self.assertIn("uid 1", listing)
        self.assertIn("Invoice question", listing)
        self.assertIn("uid 2", listing)
        body = box.read_message(1)
        self.assertIn("send the invoice", body)
        self.assertNotIn("old quoted text", body)
        r = box.reply(1, "Sure - invoice attached.")
        self.assertIn("Drafts", r)
        folder, raw = box._box.appended[0]
        self.assertIn(b"Re: Invoice question", raw)
        self.assertIn(b"In-Reply-To: <msg1@example.com>", raw)
        self.assertIn(b"To: Alice <alice@example.com>", raw)
        self.assertEqual(len(self.smtp_seen), 0)                      # nothing sent
        self.assertIn("disabled", box.send("bob@example.com", "Hi", "text"))
    def test_reply_send_and_tidy(self):
        box = self._box(allow_send=True)
        r = box.reply(1, "Sending for real")
        self.assertIn("sent reply", r)
        sent = self.smtp_seen[0].sent[0]
        self.assertEqual(sent["Subject"], "Re: Invoice question")
        self.assertEqual(sent["In-Reply-To"], "<msg1@example.com>")
        self.assertIn("sent to bob@example.com", box.send("bob@example.com", "Hello", "Body"))
        self.assertEqual(box.mark_read(2), "marked uid 2 as read")
        self.assertIn("Trash", box.trash(2))
        self.assertIn("Archive", box.archive(1))
        self.assertTrue(any(op == "+FLAGS" and "\\Deleted" in flags for _, op, flags in box._box.stored))
        self.assertFalse(any("expunge" in str(s).lower() for s in box._box.stored))  # never permanent
    def test_email_actions_parse(self):
        a = pilot.parse_action('{"action":"email_list","query":"UNSEEN","limit":5}')
        self.assertEqual((a["type"], a["query"], a["limit"]), ("email_list", "UNSEEN", 5))
        a = pilot.parse_action('{"action":"check_email"}')
        self.assertEqual((a["type"], a["query"], a["limit"]), ("email_list", "UNSEEN", 10))
        a = pilot.parse_action('{"action":"email_read","uid":"12"}')
        self.assertEqual((a["type"], a["uid"]), ("email_read", "12"))
        a = pilot.parse_action('{"action":"email_reply","uid":12,"text":"Thanks!"}')
        self.assertEqual((a["type"], a["uid"], a["text"]), ("email_reply", "12", "Thanks!"))
        a = pilot.parse_action('{"action":"send_email","to":"bob@x.com","subject":"Hi","text":"Hello"}')
        self.assertEqual((a["type"], a["to"], a["subject"]), ("email_send", "bob@x.com", "Hi"))
        for bad in ['{"action":"email_read"}', '{"action":"email_reply","uid":"1"}',
                    '{"action":"email_reply","text":"x"}', '{"action":"email_send","to":"a@b.c"}']:
            with self.assertRaises(pilot.ActionError):
                pilot.parse_action(bad)
    def test_email_in_loop(self):
        box = self._box(allow_send=False)
        saved_llm = pilot.llm_act
        replies = iter([
            '{"thought":"look at the inbox","action":"email_list","query":"UNSEEN","limit":5}',
            '{"thought":"open the invoice mail","action":"email_read","uid":"1"}',
            '{"thought":"draft an answer","action":"email_reply","uid":"1","text":"Sure, sending it today."}',
            '{"thought":"done","action":"done","message":"answered the invoice email (draft)"}',
        ])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (
            seen.append((system, user)) or pilot.LLMResult(content=next(replies)))
        try:
            d = tempfile.mkdtemp()
            cfg = {"goal": "Reply to the invoice email for me", "mode": "autopilot", "delay": 0,
                   "memory_file": os.path.join(d, "mem.txt")}
            p = pilot.Pilot(cfg, dry_run=True, out=lambda m, **k: None)
            p.page = FakePage()
            p.mail = box
            p.tools["email"] = "me@gmail.com"
            turns = p.run()
        finally:
            pilot.llm_act = saved_llm
        self.assertEqual(turns, 4)
        self.assertIn("Email tool (logged in as me@gmail.com)", seen[0][0])
        self.assertIn("Email rules", seen[0][0])
        self.assertIn("Invoice question", seen[1][1])      # listing result fed to the model
        self.assertIn("send the invoice", seen[2][1])       # message body fed to the model
        self.assertIn("saved the reply to Drafts", seen[3][1])
        self.assertEqual(len(box._box.appended), 1)
    def test_email_tool_unconfigured(self):
        saved_llm = pilot.llm_act
        replies = iter(['{"action":"email_list"}', '{"action":"done","message":"x"}'])
        seen = []
        pilot.llm_act = lambda cfg, system, user, png, json_mode=True: (
            seen.append(user) or pilot.LLMResult(content=next(replies)))
        try:
            p = pilot.Pilot({"goal": "g", "mode": "autopilot", "delay": 0,
                             "memory_file": os.path.join(tempfile.mkdtemp(), "m.txt")},
                            dry_run=True, out=lambda m, **k: None)
            p.page = FakePage()
            p.run()
        finally:
            pilot.llm_act = saved_llm
        self.assertIn("email tool is not configured", seen[1])

if __name__ == "__main__":
    unittest.main(verbosity=2)
