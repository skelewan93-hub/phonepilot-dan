#!/usr/bin/env python3
"""PhonePilot for laptops - an AI copilot / autopilot that sees the screen and plays for you.

Standard library only (no pip installs). Windows is the fully implemented backend (ctypes GDI
screenshots + SendInput mouse/keyboard). The logic and LLM loop also run on macOS/Linux with
--dry-run; real input there needs a small platform backend.

    python pilot.py --goal "Play this game like a skilled player" --mode autopilot
    python pilot.py --url "https://poki.com/g/basketball-stars" --mode autopilot   # opens the link, then plays
    python pilot.py --goal "..." --mode copilot          # suggests each move, you press Enter to run it
    python pilot.py --selftest                          # checks capture + input plumbing

Hotkeys while running:  F10 = stop   F11 = pause / resume   (Ctrl+C also stops)

Config file (pilot.json next to this script, or --config path):
    {"base_url":"https://api.openai.com/v1","model":"gpt-4o-mini","api_key":"sk-...",
     "goal":"...","mode":"autopilot","delay":0.7,"max_steps":0,"max_side":1024}
The API key can also come from the OPENAI_API_KEY environment variable.
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import os
import sys
import time
import urllib.error
import urllib.request
import webbrowser
import zlib

VERSION = "1.0"
DEFAULT_BASE = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_GOAL = ("Play the game in front of me like a skilled player: keep progressing, win rounds, "
                "claim rewards, skip ads when possible and never spend money. Keep playing until I press F10.")


def normalize_url(url):
    u = (url or "").strip()
    if u and "://" not in u:
        u = "https://" + u
    return u


def open_url(url, wait=6.0, out=print):
    """Opens a web-game link in the default browser and gives the page time to load."""
    u = normalize_url(url)
    if not u:
        return
    out(f"Opening {u} …", flush=True)
    try:
        webbrowser.open(u)
    except Exception as e:
        out(f"[could not open the browser] {e}", flush=True)
        return
    if wait > 0:
        time.sleep(wait)

# --------------------------------------------------------------------------- prompts


def system_prompt():
    return (
        "You are PhonePilot, an AI agent that operates a computer by looking at a screenshot of the screen "
        "and issuing ONE action per turn.\n\n"
        "Reply with EXACTLY ONE JSON object and nothing else - no markdown, no code fences, no extra text.\n"
        "Example: {\"thought\":\"Click the green Play button\",\"action\":\"tap\",\"x\":512,\"y\":833}\n\n"
        "Actions (include only the fields the action needs):\n"
        "- \"tap\": click at (x,y) with the left mouse button.\n"
        "- \"long_press\": hold the left mouse button at (x,y) for about 0.7 s.\n"
        "- \"swipe\": drag from (x,y) to (x2,y2) with the button held (sliders, draggable objects, scrolling).\n"
        "- \"type\": type `text` with the keyboard into whatever has input focus.\n"
        "- \"key\": press a key; `key` is one of \"enter\", \"esc\", \"tab\", \"space\", \"backspace\", \"delete\", "
        "\"up\", \"down\", \"left\", \"right\", \"page_up\", \"page_down\", \"home\", \"end\", \"alt_tab\", \"win\".\n"
        "- \"wait\": do nothing for `ms` milliseconds (1000-5000) while something loads or animates.\n"
        "- \"done\": the task is finished or impossible; put the result in `message`.\n\n"
        "Coordinates are integers 0-1000 normalized over the screenshot you see: x=0 is the left edge, x=1000 the "
        "right edge, y=0 the top edge, y=1000 the bottom edge. Aim at the visible centre of the target.\n\n"
        "Rules:\n"
        "- Look carefully at the screenshot before acting and read the text on screen.\n"
        "- If the game window is not in front, click inside it first.\n"
        "- The history tells you whether each action changed the screen. If an action had no effect, do something "
        "clearly different next time (click slightly elsewhere, close popups, scroll, press esc). Never repeat a "
        "no-effect action more than twice.\n"
        "- Ads, popups, sign-in prompts, rating requests or update dialogs block the way: dismiss them "
        "(close button, \"Skip\", \"Not now\", esc) before continuing.\n"
        "- While something is loading, animating or a cutscene is playing, prefer \"wait\" over blind clicking.\n\n"
        "Safety (never break these):\n"
        "- Never confirm a payment, purchase, subscription or anything that spends money. Dismiss payment sheets.\n"
        "- Never type passwords, card numbers, PINs or personal data. Never install software, never delete files, "
        "never change account, security or system settings.\n"
        "- Never touch anything outside the game/task the user asked for (no other windows, tabs, email, chat).\n\n"
        "Your job: the user has a game (or app) open in front of them. Play it like a skilled human player: make "
        "real progress from what the game's own UI shows (levels, scores, objectives), and keep going turn after "
        "turn - the user stops you with a hotkey. Only reply \"done\" when the game is truly over (victory / defeat "
        "/ game-over screen) or you are stuck after several genuinely different attempts.\n"
        "If the game runs inside a web browser (a web-game link): play in the page area, accept cookie/consent "
        "banners, dismiss \"open in app\"/sign-in/notification popups, ignore browser tabs and the address bar, and "
        "never navigate to other sites. If the page shows a play/start button, click it to begin.\n"
        "Return only the JSON object."
    )


def user_message(goal, turn, width, height, history, note=None, no_change_run=0):
    lines = ["GOAL:", (goal or "").strip() or "(no goal given - play the game well and make progress)", ""]
    lines.append(f"Turn {turn}. Screenshot: {width}x{height} px. Coordinates are normalized 0-1000.")
    lines.append("")
    lines.append("HISTORY (oldest first):")
    if not history:
        lines.append("(nothing yet - this is your first move)")
    else:
        lines.extend(history)
    if no_change_run >= 2:
        lines.append("")
        lines.append(f"HINT: the screen has not changed for the last {no_change_run} actions. "
                     "Try a clearly different approach (different spot, close popup, scroll, or press esc).")
    if note:
        lines.append("")
        lines.append("NOTE: " + note)
    lines.append("")
    lines.append("What is your next action? Reply with the JSON object only.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- actions

ACTION_SYNONYMS = {
    "tap": "tap", "click": "tap", "touch": "tap", "press": "tap", "left_click": "tap", "double_click": "tap",
    "long_press": "long_press", "longpress": "long_press", "long-press": "long_press", "hold": "long_press",
    "swipe": "swipe", "drag": "swipe", "dragging": "swipe", "scroll": "swipe",
    "type": "type", "input": "type", "write": "type", "text": "type", "type_text": "type",
    "key": "key", "keyevent": "key", "press_key": "key",
    "wait": "wait", "sleep": "wait", "none": "wait", "noop": "wait",
    "done": "done", "finish": "done", "complete": "done", "stop": "done", "answer": "done",
}
KEYS = {"enter", "esc", "tab", "space", "backspace", "delete", "up", "down", "left", "right",
        "page_up", "page_down", "home", "end", "alt_tab", "win"}
KEY_ALIASES = {"escape": "esc", "return": "enter", "del": "delete", "pgup": "page_up", "pgdn": "page_down",
               "alt+tab": "alt_tab", "windows": "win", "start": "win", "arrowup": "up", "arrowdown": "down",
               "arrowleft": "left", "arrowright": "right"}


class ActionError(ValueError):
    pass


def _num(v, name):
    try:
        if isinstance(v, str):
            v = v.strip().rstrip("%")
        return float(v)
    except (TypeError, ValueError):
        raise ActionError(f"{name} must be a number")


def _clamp(v):
    return max(0.0, min(1000.0, v))


def parse_action(content):
    """Parse the model reply into an action dict. Raises ActionError on anything unusable."""
    if not content:
        raise ActionError("empty reply")
    s = content.strip()
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b <= a:
        raise ActionError("no JSON object in reply")
    try:
        m = json.loads(s[a:b + 1])
    except Exception as e:
        raise ActionError(f"reply is not valid JSON: {e}")
    if not isinstance(m, dict):
        raise ActionError("reply JSON is not an object")
    raw_type = str(m.get("action") or m.get("type") or m.get("do") or "").lower().strip()
    kind = ACTION_SYNONYMS.get(raw_type)
    if kind is None:
        raise ActionError(f'unknown action "{raw_type}"')
    args = m.get("args")
    if isinstance(args, dict):
        for k, v in args.items():
            m.setdefault(k, v)
    act = {"type": kind, "thought": str(m.get("thought") or m.get("reason") or "").strip(),
           "x": None, "y": None, "x2": None, "y2": None, "text": "", "key": "", "ms": 1000, "message": ""}

    if kind in ("tap", "long_press"):
        if m.get("x") is None or m.get("y") is None:
            raise ActionError("missing coordinates x/y")
        act["x"], act["y"] = _clamp(_num(m["x"], "x")), _clamp(_num(m["y"], "y"))
    elif kind == "swipe":
        direction = str(m.get("direction") or "").lower().strip()
        if (m.get("x2") is None or m.get("y2") is None) and direction:
            deltas = {"up": (0, -500), "down": (0, 500), "left": (-500, 0), "right": (500, 0)}
            if direction not in deltas:
                raise ActionError(f'unknown swipe direction "{direction}"')
            act["x"], act["y"] = 500.0, 700.0
            act["x2"] = _clamp(500.0 + deltas[direction][0])
            act["y2"] = _clamp(700.0 + deltas[direction][1])
        else:
            if m.get("x") is None or m.get("y") is None:
                raise ActionError("missing coordinates x/y")
            x2 = m.get("x2", m.get("to_x"))
            y2 = m.get("y2", m.get("to_y"))
            if x2 is None or y2 is None:
                raise ActionError("swipe needs x2 and y2")
            act["x"], act["y"] = _clamp(_num(m["x"], "x")), _clamp(_num(m["y"], "y"))
            act["x2"], act["y2"] = _clamp(_num(x2, "x2")), _clamp(_num(y2, "y2"))
    elif kind == "type":
        text = str(m.get("text") or m.get("message") or "").strip()
        if not text:
            raise ActionError("type needs text")
        act["text"] = text
    elif kind == "key":
        k = str(m.get("key") or m.get("name") or "").lower().strip().replace("vk_", "").replace("key_", "")
        k = KEY_ALIASES.get(k, k)
        if k not in KEYS:
            raise ActionError(f'unknown key "{k}"')
        act["key"] = k
    elif kind == "wait":
        ms = m.get("ms", m.get("duration"))
        act["ms"] = 1500 if ms is None else max(100, min(15000, int(_num(ms, "ms"))))
    elif kind == "done":
        act["message"] = str(m.get("message") or act["thought"]).strip()
    return act


def describe_action(a):
    t = a["type"]
    if t == "tap":
        return f"tap({round(a['x'])},{round(a['y'])})"
    if t == "long_press":
        return f"long_press({round(a['x'])},{round(a['y'])})"
    if t == "swipe":
        return f"swipe({round(a['x'])},{round(a['y'])} -> {round(a['x2'])},{round(a['y2'])})"
    if t == "type":
        txt = a["text"].replace("\n", " ")
        return 'type("' + (txt if len(txt) <= 80 else txt[:80] + "…") + '")'
    if t == "key":
        return f"key({a['key']})"
    if t == "wait":
        return f"wait({a['ms']}ms)"
    if t == "done":
        msg = a["message"].replace("\n", " ")
        return 'done("' + (msg if len(msg) <= 120 else msg[:120] + "…") + '")'
    return t


# --------------------------------------------------------------------------- vision LLM client


class LLMResult:
    def __init__(self, content=None, error=None, status=0, prompt_tokens=-1, completion_tokens=-1):
        self.content, self.error, self.status = content, error, status
        self.prompt_tokens, self.completion_tokens = prompt_tokens, completion_tokens

    @property
    def ok(self):
        return self.error is None and self.content is not None


def endpoint(base_url):
    b = (base_url or "").strip().rstrip("/")
    return b if b.endswith("/chat/completions") else b + "/chat/completions"


def build_body(model, system, user, png_bytes, json_mode, max_tokens=700, temperature=0.2):
    user_content = [{"type": "text", "text": user}]
    if png_bytes:
        b64 = base64.b64encode(png_bytes).decode("ascii")
        user_content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}})
    body = {
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user_content}],
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    return json.dumps(body).encode("utf-8")


def _parse_reply(text):
    o = json.loads(text)
    if not isinstance(o, dict):
        raise ValueError("response is not an object")
    choices = o.get("choices")
    if not isinstance(choices, list) or not choices:
        err = o.get("error")
        msg = err.get("message") if isinstance(err, dict) else None
        raise ValueError("API error: " + (msg or text[:200]))
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("empty reply from model")
    usage = o.get("usage") or {}
    return content.strip(), int(usage.get("prompt_tokens", -1)), int(usage.get("completion_tokens", -1))


def _post(url, body, api_key, timeout):
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    req.add_header("Accept", "application/json")
    if api_key:
        req.add_header("Authorization", "Bearer " + api_key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")
        except Exception:
            detail = ""
        return e.code, detail


def llm_act(cfg, system, user, png_bytes, json_mode=True):
    url = endpoint(cfg.get("base_url", DEFAULT_BASE))
    timeout = float(cfg.get("timeout", 90))
    model = cfg.get("model", DEFAULT_MODEL)
    api_key = cfg.get("api_key", "")
    try:
        status, text = _post(url, build_body(model, system, user, png_bytes, json_mode), api_key, timeout)
        if status == 400 and json_mode:
            status, text = _post(url, build_body(model, system, user, png_bytes, False), api_key, timeout)
        if status < 200 or status >= 300:
            return LLMResult(error=f"HTTP {status}: {text[:300]}", status=status)
        content, pt, ct = _parse_reply(text)
        return LLMResult(content=content, status=status, prompt_tokens=pt, completion_tokens=ct)
    except Exception as e:  # network errors, DNS, timeouts, bad JSON
        return LLMResult(error=f"{type(e).__name__}: {e}")


# --------------------------------------------------------------------------- image helpers (pure)


def downscale_rgb(bgra, width, height, max_side):
    """Nearest-neighbour scale of a top-down BGRA buffer to RGB rows; returns (w, h, [rgb rows])."""
    step = 1
    if max(width, height) > max_side:
        step = (max(width, height) + max_side - 1) // max_side
    out_w, out_h = (width + step - 1) // step, (height + step - 1) // step
    rows = []
    stride = width * 4
    for oy in range(out_h):
        y = min(height - 1, oy * step)
        src = bgra[y * stride:(y + 1) * stride]
        b = src[0::4 * step][:out_w]
        g = src[1::4 * step][:out_w]
        r = src[2::4 * step][:out_w]
        row = bytearray(out_w * 3)
        row[0::3], row[1::3], row[2::3] = r, g, b
        rows.append(bytes(row))
    return out_w, out_h, rows


def encode_png(rows, width, height, level=1):
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(tag, data):
        return (len(data).to_bytes(4, "big") + tag + data
                + (zlib.crc32(tag + data) & 0xFFFFFFFF).to_bytes(4, "big"))

    ihdr = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, level)) + chunk(b"IEND", b""))


def downscale_bgra_to_png(bgra, width, height, max_side=1024, level=1):
    """Returns (png_bytes, out_w, out_h)."""
    w, h, rows = downscale_rgb(bgra, width, height, max_side)
    return encode_png(rows, w, h, level), w, h


def screen_signature(rows, grid=12):
    """Coarse brightness grid of an RGB rows image -> tuple of ints, for change detection."""
    h = len(rows)
    w = len(rows[0]) // 3 if rows else 0
    if not h or not w:
        return ()
    sig = []
    for gy in range(grid):
        y = min(h - 1, gy * h // grid)
        row = rows[y]
        for gx in range(grid):
            x = min(w - 1, gx * w // grid + w // (grid * 2))
            i = x * 3
            r, g, b = row[i], row[i + 1], row[i + 2]
            sig.append((r * 3 + g * 6 + b) // 10)
    return tuple(sig)


def signatures_similar(a, b, threshold=1.5):
    if not a or not b or len(a) != len(b):
        return False
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) < threshold


# --------------------------------------------------------------------------- Windows backend (ctypes)

IS_WINDOWS = sys.platform.startswith("win")

if IS_WINDOWS:
    _user32 = ctypes.windll.user32
    _gdi32 = ctypes.windll.gdi32
    _ULONG_PTR = ctypes.c_size_t

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
                    ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
                    ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
                    ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
                    ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                    ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", _ULONG_PTR)]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                    ("time", ctypes.c_uint32), ("dwExtraInfo", _ULONG_PTR)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]

    _INPUT_MOUSE, _INPUT_KEYBOARD = 0, 1
    _KEYEVENTF_KEYUP, _KEYEVENTF_UNICODE = 0x0002, 0x0004
    _MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
    _VK = {"enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
           "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "page_up": 0x21, "page_down": 0x22,
           "home": 0x24, "end": 0x23, "win": 0x5B}
    _VK_MENU, _VK_TAB, _VK_F10, _VK_F11 = 0x12, 0x09, 0x79, 0x7A


def enable_dpi_awareness():
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            _user32.SetProcessDPIAware()
        except Exception:
            pass


def screen_size():
    """Returns (width, height) in physical pixels."""
    if IS_WINDOWS:
        return int(_user32.GetSystemMetrics(0)), int(_user32.GetSystemMetrics(1))
    raise RuntimeError("screen capture is implemented for Windows only")


def capture_screen():
    """Returns (width, height, top-down BGRA bytes) for the primary monitor."""
    if not IS_WINDOWS:
        raise RuntimeError("screen capture is implemented for Windows only")
    w, h = screen_size()
    hdc = _user32.GetDC(0)
    mem = _gdi32.CreateCompatibleDC(hdc)
    bmp = _gdi32.CreateCompatibleBitmap(hdc, w, h)
    _gdi32.SelectObject(mem, bmp)
    _gdi32.BitBlt(mem, 0, 0, w, h, hdc, 0, 0, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT
    bih = _BITMAPINFOHEADER()
    bih.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bih.biWidth, bih.biHeight = w, -h  # negative height = top-down rows
    bih.biPlanes, bih.biBitCount, bih.biCompression = 1, 32, 0
    buf = ctypes.create_string_buffer(w * h * 4)
    _gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bih), 0)
    _gdi32.DeleteObject(bmp)
    _gdi32.DeleteDC(mem)
    _user32.ReleaseDC(0, hdc)
    return w, h, buf.raw


def _send_mouse(flags):
    inp = _INPUT(type=_INPUT_MOUSE)
    inp.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0)
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _send_key(vk=0, scan=0, flags=0):
    inp = _INPUT(type=_INPUT_KEYBOARD)
    inp.u.ki = _KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def move_mouse(x, y):
    _user32.SetCursorPos(int(x), int(y))


def mouse_down():
    _send_mouse(_MOUSEEVENTF_LEFTDOWN)


def mouse_up():
    _send_mouse(_MOUSEEVENTF_LEFTUP)


def type_text(text):
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i:i + 2], "little")
        _send_key(scan=code, flags=_KEYEVENTF_UNICODE)
        _send_key(scan=code, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP)


def press_key(name):
    if name == "alt_tab":
        _send_key(vk=_VK_MENU)
        _send_key(vk=_VK_TAB)
        _send_key(vk=_VK_TAB, flags=_KEYEVENTF_KEYUP)
        _send_key(vk=_VK_MENU, flags=_KEYEVENTF_KEYUP)
        return
    vk = _VK[name]
    _send_key(vk=vk)
    _send_key(vk=vk, flags=_KEYEVENTF_KEYUP)


def hotkey_down(name):
    if not IS_WINDOWS:
        return False
    vk = {"f10": _VK_F10, "f11": _VK_F11}[name]
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def execute_action(act, width, height, dry_run=False):
    """Performs a parsed action; normalized 0-1000 coords map to the captured screen size."""
    if dry_run:
        return True

    def px(nx, ny):
        return nx / 1000.0 * (width - 1), ny / 1000.0 * (height - 1)

    kind = act["type"]
    if kind == "tap":
        x, y = px(act["x"], act["y"])
        move_mouse(x, y)
        time.sleep(0.03)
        mouse_down()
        time.sleep(0.04)
        mouse_up()
    elif kind == "long_press":
        x, y = px(act["x"], act["y"])
        move_mouse(x, y)
        time.sleep(0.05)
        mouse_down()
        time.sleep(0.70)
        mouse_up()
    elif kind == "swipe":
        x1, y1 = px(act["x"], act["y"])
        x2, y2 = px(act["x2"], act["y2"])
        move_mouse(x1, y1)
        time.sleep(0.05)
        mouse_down()
        steps = 14
        for i in range(1, steps + 1):
            move_mouse(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
            time.sleep(0.02)
        mouse_up()
    elif kind == "type":
        type_text(act["text"])
    elif kind == "key":
        press_key(act["key"])
    elif kind == "wait":
        time.sleep(act["ms"] / 1000.0)
    return True


# --------------------------------------------------------------------------- the agent loop


class Pilot:
    def __init__(self, cfg, dry_run=False, out=print, ask=input):
        self.cfg = cfg
        self.dry_run = dry_run
        self.out = out
        self.ask = ask
        self.history = []
        self.turn = 0
        self.no_change = 0
        self.last_sig = None
        self.last_history_idx = -1
        self.stopped = False
        self.paused = False
        self.errors = 0

    def _log(self, msg):
        self.out(msg, flush=True)

    def check_hotkeys(self):
        if IS_WINDOWS:
            if hotkey_down("f10"):
                self.stopped = True
            if hotkey_down("f11"):
                self.paused = not self.paused
                self._log("[paused]" if self.paused else "[resumed]")
                time.sleep(0.4)

    def _think(self, png, out_w, out_h):
        note = self.cfg.pop("_note", None)
        user = user_message(self.cfg.get("goal", DEFAULT_GOAL), self.turn + 1, out_w, out_h,
                            self.history, note=note, no_change_run=self.no_change)
        return llm_act(self.cfg, system_prompt(), user, png, json_mode=True)

    def run(self, max_steps=0):
        """Runs until stopped, done, or max_steps turns (0 = unlimited)."""
        mode = self.cfg.get("mode", "autopilot")
        delay = float(self.cfg.get("delay", 0.7))
        max_side = int(self.cfg.get("max_side", 1024))
        steps_done = 0
        while not self.stopped:
            self.check_hotkeys()
            if self.paused:
                time.sleep(0.2)
                continue
            if self.stopped:
                break
            if max_steps and steps_done >= max_steps:
                self._log(f"[step limit reached: {steps_done}]")
                break
            try:
                width, height, bgra = capture_screen()
            except Exception as e:
                self._log(f"[capture failed] {e}")
                break
            out_w, out_h, rows = downscale_rgb(bgra, width, height, max_side)
            png = encode_png(rows, out_w, out_h)
            sig = screen_signature(rows)
            changed = True if self.last_sig is None else not signatures_similar(self.last_sig, sig)
            if self.last_sig is not None:
                self.no_change = 0 if changed else self.no_change + 1
                if 0 <= self.last_history_idx < len(self.history):
                    self.history[self.last_history_idx] += " — screen " + ("changed" if changed else "unchanged")
            self.last_sig = sig

            self._log(f"[turn {self.turn + 1}] thinking… ({len(png) // 1024} KB screenshot)")
            res = self._think(png, out_w, out_h)
            if not res.ok:
                self.errors += 1
                self._log(f"[model error] {res.error}")
                if self.errors >= 3:
                    self._log("[stopped after 3 model errors]")
                    break
                time.sleep(1.5)
                continue
            self.errors = 0
            try:
                act = parse_action(res.content)
            except ActionError as e:
                self._log(f"[invalid reply] {e}")
                self.cfg["_note"] = f"Your previous reply was rejected ({e}). Reply with exactly one JSON object."
                self.history.append(f"(turn {self.turn + 1}: invalid reply rejected)")
                self._trim()
                time.sleep(0.3)
                continue

            desc = describe_action(act)
            if mode == "copilot":
                self._log(f"\nCOPILOT SUGGESTS: {act['thought'] or desc}")
                if desc != act["thought"]:
                    self._log(f"  -> {desc}")
                try:
                    ans = self.ask("Press Enter to do it, 's' to skip, 'q' to stop: ").strip().lower()
                except EOFError:
                    ans = "q"
                if ans == "q":
                    break
                if ans == "s":
                    self.history.append(f"turn {self.turn + 1}: user skipped suggestion {desc}")
                    self._trim()
                    self.cfg["_note"] = "The user rejected your last suggestion. Propose a different action."
                    continue

            self.turn += 1
            steps_done += 1
            self.history.append(f"turn {self.turn}: {desc}")
            self.last_history_idx = len(self.history) - 1
            self._trim()
            self._log(f"[turn {self.turn}] {act['thought']}  ->  {desc}")

            if act["type"] == "done":
                self._log(f"[done] {act['message']}")
                break
            if act["type"] == "wait":
                time.sleep(act["ms"] / 1000.0)
            else:
                execute_action(act, width, height, dry_run=self.dry_run)
                time.sleep(delay)
        return self.turn

    def _trim(self):
        while len(self.history) > 14:
            self.history.pop(0)
            self.last_history_idx -= 1
        if self.last_history_idx < 0:
            self.last_history_idx = -1


# --------------------------------------------------------------------------- CLI


def load_config(path=None):
    cfg = {}
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "pilot.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    cfg.setdefault("base_url", DEFAULT_BASE)
    cfg.setdefault("model", DEFAULT_MODEL)
    cfg.setdefault("api_key", os.environ.get("OPENAI_API_KEY", ""))
    cfg.setdefault("goal", DEFAULT_GOAL)
    cfg.setdefault("mode", "autopilot")
    cfg.setdefault("url", "")
    cfg.setdefault("url_wait", 6.0)
    return cfg


def selftest():
    """Checks screen capture + input plumbing without clicking anywhere."""
    ok = True
    print(f"PhonePilot desktop {VERSION} - Python {sys.version.split()[0]} - {sys.platform}")
    if not IS_WINDOWS:
        print("backend: Windows only (macOS/Linux can use --dry-run)")
        return 2
    enable_dpi_awareness()
    w, h = screen_size()
    print(f"screen: {w}x{h}")
    try:
        cw, ch, bgra = capture_screen()
        png, ow, oh = downscale_bgra_to_png(bgra, cw, ch, 1024)
        print(f"capture: {cw}x{ch} -> {ow}x{oh}, png {len(png) // 1024} KB")
        ok = ok and png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000 and len(bgra) == cw * ch * 4
    except Exception as e:
        print("capture FAILED:", e)
        ok = False
    print(f"INPUT struct size: {ctypes.sizeof(_INPUT)} (x64 expects 40, x86 expects 28)")
    print("SendInput present:", bool(_user32.SendInput), "| SetCursorPos present:", bool(_user32.SetCursorPos))
    print("SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="PhonePilot desktop - AI copilot/autopilot for your laptop screen")
    ap.add_argument("--goal", help="what the agent should do (default: play the game in front of you)")
    ap.add_argument("--url", help="web-game link to open in the browser before the agent starts playing")
    ap.add_argument("--url-wait", type=float, help="seconds to wait after opening --url (default 6)")
    ap.add_argument("--mode", choices=["autopilot", "copilot"],
                    help="autopilot plays by itself; copilot asks before each move")
    ap.add_argument("--config", help="path to pilot.json")
    ap.add_argument("--steps", type=int, default=0, help="stop after N turns (0 = until you press F10)")
    ap.add_argument("--delay", type=float, help="seconds to wait after each action (default 0.7)")
    ap.add_argument("--max-side", type=int, help="screenshot max side in px sent to the model (default 1024)")
    ap.add_argument("--base-url")
    ap.add_argument("--model")
    ap.add_argument("--api-key")
    ap.add_argument("--dry-run", action="store_true", help="think and print actions but never touch mouse/keyboard")
    ap.add_argument("--selftest", action="store_true", help="check screen capture and input plumbing, then exit")
    a = ap.parse_args(argv)

    if a.selftest:
        return selftest()

    cfg = load_config(a.config)
    for key, val in (("goal", a.goal), ("mode", a.mode), ("delay", a.delay), ("max_side", a.max_side),
                     ("base_url", a.base_url), ("model", a.model), ("api_key", a.api_key),
                     ("url", a.url), ("url_wait", a.url_wait)):
        if val is not None:
            cfg[key] = val
    if not cfg.get("api_key"):
        print('No API key: set "api_key" in pilot.json or the OPENAI_API_KEY env var (or pass --api-key).')
        return 2
    enable_dpi_awareness()
    print(f"PhonePilot {VERSION} | mode={cfg.get('mode')} model={cfg.get('model')} "
          f"base={cfg.get('base_url')} dry_run={a.dry_run}"
          + (f" url={cfg.get('url')}" if cfg.get("url") else ""))
    print("Hotkeys: F10 = stop, F11 = pause/resume\n")
    if cfg.get("url"):
        open_url(cfg["url"], float(cfg.get("url_wait", 6.0)))
    pilot = Pilot(cfg, dry_run=a.dry_run)
    try:
        turns = pilot.run(max_steps=a.steps)
        print(f"\nStopped after {turns} turns.")
    except KeyboardInterrupt:
        print("\nStopped (Ctrl+C).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
