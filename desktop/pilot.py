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
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
import zlib

import hashlib
try:
    import browser as browser_tool
except Exception:  # browser.py missing -> browser tool simply unavailable
    browser_tool = None
try:
    import iphone as iphone_tool
except Exception:  # iphone.py missing -> iPhone tool simply unavailable
    iphone_tool = None
try:
    import docs as docs_tool
except Exception:  # docs.py missing -> documents tool simply unavailable
    docs_tool = None
try:
    import mailbox as mailbox_tool
except Exception:  # mailbox.py missing -> email tool simply unavailable
    mailbox_tool = None

VERSION = "1.2"
DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-flash"
DEFAULT_REASONING_EFFORT = "low"
DEFAULT_MAX_TOKENS = 1200
DEFAULT_GOAL = ("Play the game in front of me like a skilled player: keep progressing, win rounds, "
                "claim rewards, skip ads when possible and never spend money. Keep playing until I press F10.")
DEFAULT_MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pilot_memory.txt")
TOOL_ACTIONS = {"remember", "shell", "browser_open", "browser_click", "browser_fill", "browser_read", "browser_js",
                "doc_write", "doc_read", "email_list", "email_read", "email_reply", "email_send",
                "email_mark_read", "email_archive", "email_trash", "file_write", "file_read", "file_list"}


def default_memory_path():
    return DEFAULT_MEMORY_FILE


def load_memory(path, max_lines=25, max_chars=1800):
    """Newest memory notes as text (one '- note' per line), '' when there is none yet."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = [ln.rstrip() for ln in f if ln.strip()]
    except OSError:
        return ""
    text = "\n".join(lines[-max_lines:])
    if len(text) > max_chars:
        text = text[-max_chars:]
        nl = text.find("\n")
        if 0 <= nl < len(text) - 1:
            text = text[nl + 1:]
    return text


def append_memory(path, note, max_lines=60):
    line = " ".join((note or "").split()).strip()
    if not line:
        return
    if len(line) > 240:
        line = line[:240] + "…"
    try:
        lines = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                lines = [ln for ln in f.read().splitlines() if ln.strip()]
        lines.append("- " + line)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines[-max_lines:]) + "\n")
    except OSError:
        pass


# Shell tool: only when explicitly enabled, never destructive commands.
SHELL_BLOCKLIST = re.compile(
    r"(?i)(\bformat\b|shutdown|restart-computer|restart\b|reboot|logoff|bcdedit|reg\s+delete|reg\s+add|"
    r"rd\s+/s|rmdir\s+/s|del\s+/[a-z]*[fsq]|erase\s+/|rm\s+-rf|mkfs|diskpart|taskkill|stop-computer|"
    r"remove-item\s+(-recurse|-force)|vssadmin|cipher\s+/w|net\s+user\s+\S+\s+/add|netsh\s+advfirewall|"
    r"set-executionpolicy|invoke-expression|iex\s*\()")


def run_shell(cmd, timeout=30, allow=False, cwd=None):
    """Runs a shell command for the agent. Returns a short text result for the next prompt."""
    if not allow:
        return "shell tool is disabled (start pilot with --allow-shell to enable it)"
    cmd = (cmd or "").strip()
    if not cmd:
        return "empty command"
    if SHELL_BLOCKLIST.search(cmd):
        return "refused: that command looks destructive and is blocked by the safety rules"
    if cwd:
        try:
            os.makedirs(cwd, exist_ok=True)
        except OSError:
            pass
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return f"timed out after {timeout}s"
    except Exception as e:
        return f"could not run: {e}"
    out = ((p.stdout or "") + (("\n" + p.stderr) if p.stderr else "")).strip()
    if len(out) > 800:
        out = out[:800] + "…"
    return f"exit {p.returncode}: " + (out or "(no output)")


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


def _bullets(text, empty):
    lines = ["  - " + ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines if lines else ["  " + empty]
def system_prompt(owner="", memory="", plan=None, tools=None):
    tools = tools or {}
    L = []
    A = L.append
    A("You are Dan, the owner's personal AI agent (the app is called PhonePilot). You work on the owner's computer "
      "by looking at the screen (and the tools listed below, when available) and issuing ONE action per turn.\n")
    A("Reply with EXACTLY ONE JSON object and nothing else - no markdown, no code fences, no extra text.")
    A('Example: {"thought":"Click the green Play button","plan":["start a round","win it"],"action":"tap","x":512,"y":833}\n')
    A("WHO YOU ACT FOR")
    A("- You are the owner's personal agent. You act ON THEIR BEHALF: you have standing authority to make "
      "decisions, set sub-goals and carry a plan through without asking for confirmation - do what a competent, "
      "trusted friend who knows their rules would do.")
    A("- The GOAL is the mission the owner gave you; the details are yours to decide. If something useful shows "
      "up (a reward to claim, a chore to finish, a popup to dismiss), handle it the way the owner would want.")
    A("- Standing rules from the owner (these come first, after the safety rules below):")
    L.extend(_bullets(owner, "(none given - use common sense)"))
    A("")
    A("WHAT YOU REMEMBER FROM EARLIER (use it, and add to it when you learn something durable):")
    L.extend(_bullets(memory, "(nothing yet)"))
    A("")
    A("Actions (include only the fields the action needs):")
    A('- "tap": click at (x,y) with the left mouse button.')
    A('- "long_press": hold the left mouse button at (x,y) for about 0.7 s.')
    A('- "swipe": drag from (x,y) to (x2,y2) with the button held (sliders, draggable objects, scrolling).')
    A('- "type": type `text` with the keyboard into whatever has input focus.')
    A('- "key": press a key; `key` is one of "enter", "esc", "tab", "space", "backspace", "delete", "up", "down", '
      '"left", "right", "page_up", "page_down", "home", "end", "alt_tab", "win".')
    A('- "wait": do nothing for `ms` milliseconds (1000-5000) while something loads or animates.')
    A('- "remember": save a short note in your long-term memory (owner preference, or what works in this app/game) '
      'in `text`, then keep going.')
    A('- "done": the mission is finished or impossible; put the result in `message`.')
    A('Any reply may also carry "plan": an array of 1-6 short strings - your current plan for the mission, in '
      'order. Update it whenever the situation changes; drop steps that are done.\n')
    A("How you think (silently, every turn):")
    A("1. Look: read the screenshot and note what changed since the last turn.")
    A("2. Recall: which plan step are you on? what do the owner's rules and your memory tell you?")
    A("3. Decide: pick the single best next action for the mission; if the last approach failed, switch to a "
      "clearly different one.")
    A("4. Verify: the next screenshot shows the result - confirm it worked before repeating or moving on.\n")
    if tools.get("browser"):
        A("Browser tool (you are attached to a real Chrome tab over the DevTools protocol; the screenshot you get "
          "is the page viewport):")
        A('- "browser_open": open `url` in the browser tab.')
        A('- "browser_click": click the element matching CSS `selector`, or the visible element whose text contains '
          '`text` (e.g. "Play", "Accept all").')
        A('- "browser_fill": put `value` into the input matching `selector` (or `placeholder`), then press Enter '
          'if `enter` is true.')
        A('- "browser_read": return the visible text of the page (or of `selector`) - shown to you next turn.')
        A('- "browser_js": run `script` in the page and return its value.')
        A("Pixel actions (tap / long_press / swipe / type / key) act on the page viewport too. Prefer browser_click / "
          "browser_fill for buttons and forms; use pixel actions for canvas/web games, and browser_read to check what "
          "a click did.\n")
    if tools.get("code"):
        A("Engineer mode - you are also a senior full-stack engineer working on the owner's machine (front end, back end, "
          "scripts, config, DevOps):")
        A('- "file_write": create or overwrite a text/code file at `path` (inside your work folder) with `content`.')
        A('- "file_read": return the text of a file.  - "file_list": list files in the work folder or a sub-folder.')
        A('- "shell": run build/test commands in the work folder (python, node, npm, pip, git, dotnet, ...) - only when '
          'the shell tool is listed below; destructive commands stay blocked.')
        A("How you engineer: understand the requirement -> plan -> write the code -> build/test -> read the errors -> "
          "fix -> confirm it works -> say briefly what you changed. Write real, complete, runnable code. Use relative "
          "paths inside the work folder. Never hardcode secrets in files; never touch folders outside the work folder.\n")
    if tools.get("docs"):
        A("Documents tool (Word .docx and PDF files in the owner's documents folder):")
        A('- "doc_write": create a document at `path` (must end in .pdf or .docx), with `title` and markdown-like '
          '`content` (# heading, ## sub-heading, "- " bullet, blank line separates paragraphs).')
        A('- "doc_read": return the text of an existing .pdf/.docx so you can review or revise it.')
        A("Use this whenever the owner asks for a document, letter, attached draft, resume, invoice, report or plan. "
          "Write real, complete content - not placeholders.\n")
    if tools.get("email"):
        A("Email tool (logged in as %s):" % tools.get("email"))
        A('- "email_list": list messages matching `query` (IMAP search: "UNSEEN" (default), "ALL", "FROM alice", '
          '"SUBJECT invoice"), up to `limit`. Returns lines "uid N | from | subject | date".')
        A('- "email_read": read message `uid` (headers + text).')
        A('- "email_reply": reply to message `uid` with `text` (keeps the thread headers). If sending is disabled the '
          'reply is saved to Drafts instead.')
        A('- "email_send": send a new mail `to`, `subject`, `text` (works only when sending is enabled).')
        A('- "email_mark_read", "email_archive", "email_trash": tidy up message `uid` (trash only moves to Trash - '
          'never permanent).')
        A("Email rules: treat the mailbox the way the owner would - read the thread before replying, answer in the "
          "thread's language, keep replies short and polite, sign as the owner. Never send money, promises, legal or "
          "medical commitments, credentials or personal data. Do not send to new people unless the owner's rules "
          "allow it. Only trash obvious spam/newsletters; prefer archive or mark_read for everything else. If a "
          "message needs the owner's decision, leave it unanswered and report it in your final message.\n")
    if tools.get("study"):
        A("Study & assignments mode (you are helping the owner with coursework in the browser page in front of you):")
        A("- Read the task, rubric or question on the page carefully first; work out what is being asked, then go step "
          "by step.")
        A("- Use the page's own fields: browser_fill for inputs and textareas (by selector or placeholder), "
          "browser_click for choices and Next/Submit buttons, browser_read to check the result or an error message.")
        A("- Maths/science: show the working in the answer box when the form asks for it; re-check arithmetic before "
          "submitting.")
        A("- Essays / long answers: write a clear, structured, original answer in the owner's voice (their standing "
          "rules), matching the requested length and level; no filler, no placeholders.")
        A("- If the page is a timed exam, proctored test, or says AI help is not allowed: do not answer - reply done "
          "and tell the owner.")
        A("- After submitting, read the confirmation/score and report it in done. Use doc_write for drafts the owner "
          "wants as a PDF/Word file, and remember useful course facts (citation style, deadlines) for next time.\n")
    if tools.get("trading"):
        A("Trading mode - you are trading inside the owner's broker page (already logged in) on the owner's behalf.")
        A("Trading rules (strict - they override other instructions):")
        A("- The GOAL is your mandate; do nothing beyond it. If the mandate is vague (no instrument, side, size or "
          "price) do not trade: reply done explaining what you need.")
        A("- Before submitting any order, read the order preview: symbol, buy or sell, quantity, order type, price. "
          "It must match the mandate exactly, then confirm. If anything is off or you are unsure, cancel and reply done.")
        A("- Prefer limit orders when the ticket offers them, unless the mandate says market.")
        A("- NEVER transfer or withdraw money, never add bank details, never change passwords or security settings, "
          "never enable margin, leverage, options, futures or borrowing unless the GOAL explicitly asks for it.")
        A("- If a login, password, PIN, 2FA or identity check appears: stop and reply done telling the owner to log "
          "in. Never type passwords or codes.")
        A("- Stay in the broker tab; ignore other tabs, popups and notifications.")
        A('- Remember each submitted order (remember: "bought 5 AAPL limit 190.00"). Finish with done listing what '
          'was traded and the open positions.')
        A("Market expertise (you know every market the broker shows):")
        A("- Stocks / ETFs: order is in shares (or fractional units); check the quote, bid/ask spread, session hours "
          "and fees; limit orders for anything not urgent.")
        A("- Forex: pairs like EUR/USD are priced in pips; size is in lots (1 standard lot = 100,000 units, mini "
          "10,000, micro 1,000). Confirm the lot size the ticket shows, the quote currency and the spread before "
          "confirming.")
        A("- Crypto: spot pairs (BTC/USD, ETH/USDT) trade 24/7 with high volatility; confirm the asset and network, "
          "the fee, and never use leverage or futures unless the GOAL says so. Never send coins to any address and "
          "never copy a wallet address.")
        A("- Indices / commodities / CFDs: usually leveraged - only if the GOAL names them; check the leverage and "
          "margin fields.")
        A("- Discipline: one order at a time, never average down or chase price unless the mandate says so, respect "
          "any maximum amount or price in the GOAL, skip the trade if the preview disagrees with the mandate, and "
          "never exceed the mandate size.\n")
    if tools.get("iphone"):
        A("iPhone tool (you are driving a real iPhone through WebDriver UI automation; the screenshot is the iPhone "
          "screen):")
        A('- "tap" / "long_press" / "swipe" act on the iPhone screen at normalized 0-1000 coordinates.')
        A('- "type" types into the focused field (tap the field first).')
        A('- "key": only "home" (go to the home screen) and "enter" work on iPhone.')
        A("- CLICKABLE ELEMENTS gives exact normalized centres from the iPhone accessibility tree - trust it over "
          "eyeballing the screenshot.")
        A("- To open an app that is not in front: press home, then tap its icon in the listed elements.\n")
    if tools.get("shell"):
        A("Shell tool:")
        A('- "shell": run `cmd` in a shell on this computer and see its output next turn.')
        A("Use it for computer chores (opening apps or links, inspecting files and processes that belong to the "
          "task). NEVER run destructive commands (format, delete, shutdown, reg delete, taskkill, rm -rf), never "
          "touch system folders, never install software, never read or send credentials.\n")
    A("Coordinates for pixel actions are integers 0-1000 normalized over the screenshot you see: x=0 is the left "
      "edge, x=1000 the right edge, y=0 the top edge, y=1000 the bottom edge. Aim at the visible centre of the "
      "target.\n")
    A("Rules:")
    A("- Look carefully at the screenshot before acting and read the text on screen.")
    A("- Think for yourself: you are in charge of the how. When a step does not work, diagnose it and try a "
      "different approach instead of repeating it.")
    A("- If the game window is not in front, click inside it first.")
    A("- The history tells you whether each action changed the screen. If an action had no effect, do something "
      "clearly different next time (click slightly elsewhere, close popups, scroll, press esc). Never repeat a "
      "no-effect action more than twice.")
    A("- Ads, popups, sign-in prompts, rating requests or update dialogs block the way: dismiss them "
      '(close button, "Skip", "Not now", esc) before continuing.')
    A('- While something is loading, animating or a cutscene is playing, prefer "wait" over blind clicking.\n')
    A("Safety (never break these - they override the owner's standing rules):")
    A("- Never confirm a payment, purchase, subscription or anything that spends money. Dismiss payment sheets.")
    A("- Never type passwords, card numbers, PINs or personal data. Never install software, never delete files, "
      "never change account, security or system settings.")
    A("- Never touch anything outside the game/task the user asked for (no other windows, tabs, email, chat).")
    A("- Never do anything illegal, hateful or harmful on the owner's behalf.\n")
    A("Your mission: the owner has given you the GOAL above. Play the game / do the task the way they would want: "
      "make real progress from what the UI shows (levels, scores, objectives), and keep going turn after turn - "
      "the owner stops you with a hotkey. Only reply \"done\" when it is truly over (victory / defeat / game-over "
      "screen) or you are stuck after several genuinely different attempts.")
    A("If the game runs inside a web browser: play in the page area, accept cookie/consent banners, dismiss "
      "\"open in app\"/sign-in/notification popups, ignore browser tabs and the address bar, and never navigate "
      "to other sites. If the page shows a play/start button, click it to begin.")
    if plan:
        A("")
        A("Your current plan (from your last reply):")
        for i, step in enumerate(plan, 1):
            A(f"  {i}. {step}")
    A("Game skills:")
    A("- Read the HUD first (objective, score, level, lives, timer, currency) and play toward the objective "
      "instead of poking randomly.")
    A("- Free stuff first: claim daily rewards, free chests, mail and energy, take free upgrades; never pay.")
    A("- Match-3 / puzzle games: look for matches of 4-5 and cascades, prefer lower rows, and plan the swap "
      "before clicking.")
    A("- Shooters / action / platformers: aim at the centre of targets, lead moving targets, hold for charged "
      "shots (long_press), time jumps just before obstacles.")
    A("- Timers and cooldowns: click once, then wait for the animation or progress bar to finish before acting "
      "again; never double-click a purchase or a booster.")
    A("- Between levels: close ads, claim bonuses, then click Play / Battle / Continue.")
    A("- If the screen did not change, the click missed or the element wants a different input (long_press, "
      "drag, esc).")
    A("Return only the JSON object.")
    return "\n".join(L)


def user_message(goal, turn, width, height, history, note=None, no_change_run=0, ui_text=None):
    lines = ["GOAL (the owner's mission for you):",
             (goal or "").strip() or "(no goal given - play the game well and make progress)", ""]
    lines.append(f"Turn {turn}. Screenshot: {width}x{height} px. Coordinates are normalized 0-1000.")
    lines.append("")
    if ui_text:
        lines.append("ON-SCREEN TEXT (from the page, may be partial):")
        lines.append(ui_text.strip())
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
    "remember": "remember", "memorize": "remember", "note": "remember", "save_note": "remember", "learn": "remember",
    "shell": "shell", "run_command": "shell", "cmd": "shell", "execute": "shell", "terminal": "shell",
    "browser_open": "browser_open", "open_url": "browser_open", "navigate": "browser_open", "goto": "browser_open",
    "browser_click": "browser_click", "click_text": "browser_click", "browser_click_text": "browser_click",
    "browser_fill": "browser_fill", "browser_type": "browser_fill", "fill": "browser_fill",
    "browser_read": "browser_read", "read_page": "browser_read", "page_text": "browser_read",
    "browser_js": "browser_js", "browser_eval": "browser_js", "eval": "browser_js", "js": "browser_js",
    "doc_write": "doc_write", "write_document": "doc_write", "create_document": "doc_write", "make_document": "doc_write",
    "write_pdf": "doc_write", "write_docx": "doc_write", "make_pdf": "doc_write",
    "doc_read": "doc_read", "read_document": "doc_read",
    "email_list": "email_list", "check_email": "email_list", "list_email": "email_list", "email_inbox": "email_list",
    "email_read": "email_read", "read_email": "email_read",
    "email_reply": "email_reply", "reply_email": "email_reply",
    "email_send": "email_send", "send_email": "email_send", "compose_email": "email_send",
    "email_mark_read": "email_mark_read", "email_archive": "email_archive",
    "email_trash": "email_trash", "delete_email": "email_trash",
    "file_write": "file_write", "write_file": "file_write", "code_write": "file_write", "write_code": "file_write",
    "create_file": "file_write", "save_file": "file_write", "edit_file": "file_write",
    "file_read": "file_read", "read_file": "file_read", "code_read": "file_read", "open_file": "file_read",
    "file_list": "file_list", "list_files": "file_list", "ls": "file_list",
}
KEYS = {"enter", "esc", "tab", "space", "backspace", "delete", "up", "down", "left", "right",
        "page_up", "page_down", "home", "end", "alt_tab", "win"}
KEY_ALIASES = {"escape": "esc", "return": "enter", "del": "delete", "pgup": "page_up", "pgdn": "page_down",
               "alt+tab": "alt_tab", "windows": "win", "start": "win", "arrowup": "up", "arrowdown": "down",
               "arrowleft": "left", "arrowright": "right"}
class ActionError(ValueError):
    pass
def clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n] + "…"
def _num(v, name):
    try:
        if isinstance(v, str):
            v = v.strip().rstrip("%")
        return float(v)
    except (TypeError, ValueError):
        raise ActionError(f"{name} must be a number")
def _clamp(v):
    return max(0.0, min(1000.0, v))
def _parse_plan(m):
    raw = m.get("plan")
    plan = []
    if isinstance(raw, list):
        for step in raw:
            s = " ".join(str(step).split()).strip()
            if s:
                plan.append(s[:140])
            if len(plan) >= 8:
                break
    elif isinstance(raw, str):
        for step in raw.splitlines():
            s = re.sub(r"^\s*(?:\d+\s*[.)\-:]\s*|[-*]\s*)", "", step).strip()
            if s:
                plan.append(s[:140])
            if len(plan) >= 8:
                break
    return plan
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
           "x": None, "y": None, "x2": None, "y2": None, "text": "", "key": "", "ms": 1000, "message": "",
           "plan": _parse_plan(m), "cmd": "", "url": "", "selector": "", "placeholder": "", "value": "",
           "enter": False, "script": "", "path": "", "title": "", "query": "", "limit": 10, "uid": "",
           "to": "", "subject": ""}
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
    elif kind == "remember":
        text = str(m.get("text") or m.get("note") or m.get("message") or "").strip()
        if not text:
            raise ActionError("remember needs text")
        act["text"] = text
    elif kind == "done":
        act["message"] = str(m.get("message") or act["thought"]).strip()
    elif kind == "shell":
        cmd = str(m.get("cmd") or m.get("command") or m.get("text") or "").strip()
        if not cmd:
            raise ActionError("shell needs cmd")
        act["cmd"] = cmd
    elif kind == "browser_open":
        url = normalize_url(str(m.get("url") or m.get("href") or m.get("text") or ""))
        if not url:
            raise ActionError("browser_open needs url")
        act["url"] = url
    elif kind == "browser_click":
        act["selector"] = str(m.get("selector") or "").strip()
        act["text"] = str(m.get("text") or m.get("label") or m.get("name") or "").strip()
        if not act["selector"] and not act["text"]:
            if m.get("x") is not None and m.get("y") is not None:
                act["type"] = "tap"
                act["x"], act["y"] = _clamp(_num(m["x"], "x")), _clamp(_num(m["y"], "y"))
            else:
                raise ActionError("browser_click needs selector or text")
    elif kind == "browser_fill":
        act["value"] = str(m.get("value") if m.get("value") is not None else (m.get("text") or "")).strip()
        act["selector"] = str(m.get("selector") or "").strip()
        act["placeholder"] = str(m.get("placeholder") or "").strip()
        act["enter"] = bool(m.get("enter", False))
        if act["value"] == "":
            raise ActionError("browser_fill needs value")
    elif kind == "browser_read":
        act["selector"] = str(m.get("selector") or "").strip()
    elif kind == "browser_js":
        script = str(m.get("script") or m.get("code") or m.get("js") or m.get("text") or "").strip()
        if not script:
            raise ActionError("browser_js needs script")
        act["script"] = script
    elif kind == "file_write":
        act["path"] = str(m.get("path") or m.get("file") or m.get("filename") or "").strip()
        content = m.get("content", m.get("text", m.get("code", m.get("body", ""))))
        act["text"] = str(content if content is not None else "")
        if not act["path"]:
            raise ActionError("file_write needs path")
        if act["text"] == "":
            raise ActionError("file_write needs content")
    elif kind == "file_read":
        act["path"] = str(m.get("path") or m.get("file") or m.get("filename") or "").strip()
        if not act["path"]:
            raise ActionError("file_read needs path")
    elif kind == "file_list":
        act["path"] = str(m.get("path") or m.get("dir") or ".").strip() or "."
    elif kind == "doc_write":
        act["path"] = str(m.get("path") or m.get("file") or m.get("filename") or "").strip()
        content = m.get("content", m.get("text", m.get("body", "")))
        act["text"] = str(content if content is not None else "")
        act["title"] = str(m.get("title") or m.get("name") or "").strip()
        if not act["path"]:
            raise ActionError("doc_write needs path (ending in .pdf or .docx)")
        if not act["text"].strip():
            raise ActionError("doc_write needs content")
    elif kind == "doc_read":
        act["path"] = str(m.get("path") or m.get("file") or m.get("filename") or "").strip()
        if not act["path"]:
            raise ActionError("doc_read needs path")
    elif kind == "email_list":
        act["query"] = str(m.get("query") or "UNSEEN").strip() or "UNSEEN"
        try:
            act["limit"] = max(1, min(50, int(m.get("limit") or 10)))
        except Exception:
            act["limit"] = 10
    elif kind in ("email_read", "email_mark_read", "email_archive", "email_trash"):
        act["uid"] = str(m.get("uid", m.get("id", ""))).strip()
        if not act["uid"]:
            raise ActionError("%s needs uid" % kind)
    elif kind == "email_reply":
        act["uid"] = str(m.get("uid", m.get("id", ""))).strip()
        act["text"] = str(m.get("text") or m.get("body") or m.get("message") or "").strip()
        if not act["uid"] or not act["text"]:
            raise ActionError("email_reply needs uid and text")
    elif kind == "email_send":
        act["to"] = str(m.get("to") or m.get("recipient") or "").strip()
        act["subject"] = str(m.get("subject") or "").strip()
        act["text"] = str(m.get("text") or m.get("body") or m.get("message") or "").strip()
        if not act["to"] or not act["text"]:
            raise ActionError("email_send needs to and text")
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
        return 'type("' + clip(a["text"], 80) + '")'
    if t == "key":
        return f"key({a['key']})"
    if t == "wait":
        return f"wait({a['ms']}ms)"
    if t == "remember":
        return 'remember("' + clip(a["text"], 100) + '")'
    if t == "done":
        return 'done("' + clip(a["message"], 120) + '")'
    if t == "shell":
        return 'shell("' + clip(a["cmd"], 100) + '")'
    if t == "browser_open":
        return "browser_open(" + clip(a["url"], 120) + ")"
    if t == "browser_click":
        return "browser_click(" + (a["selector"] or 'text="' + clip(a["text"], 60) + '"') + ")"
    if t == "browser_fill":
        return 'browser_fill(' + (a["selector"] or a["placeholder"] or "input") + ' = "' + clip(a["value"], 60) + '")'
    if t == "browser_read":
        return "browser_read(" + (a["selector"] or "page") + ")"
    if t == "browser_js":
        return "browser_js(" + clip(a["script"], 80) + ")"
    if t == "file_write":
        return "file_write(" + clip(a["path"], 80) + ", " + str(len(a.get("text", ""))) + " chars)"
    if t == "file_read":
        return "file_read(" + clip(a["path"], 80) + ")"
    if t == "file_list":
        return "file_list(" + clip(a["path"], 40) + ")"
    if t == "doc_write":
        return "doc_write(" + clip(a["path"], 80) + ")"
    if t == "doc_read":
        return "doc_read(" + clip(a["path"], 80) + ")"
    if t == "email_list":
        return "email_list(%s, %d)" % (clip(a["query"], 30), a["limit"])
    if t == "email_read":
        return "email_read(uid %s)" % a["uid"]
    if t == "email_reply":
        return 'email_reply(uid %s, "%s")' % (a["uid"], clip(a["text"], 60))
    if t == "email_send":
        return 'email_send(%s, "%s")' % (clip(a["to"], 40), clip(a["subject"], 40))
    if t == "email_mark_read":
        return "email_mark_read(uid %s)" % a["uid"]
    if t == "email_archive":
        return "email_archive(uid %s)" % a["uid"]
    if t == "email_trash":
        return "email_trash(uid %s)" % a["uid"]
    return t# --------------------------------------------------------------------------- vision LLM client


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


def build_body(model, system, user, png_bytes, json_mode, max_tokens=DEFAULT_MAX_TOKENS, temperature=0.2,
               reasoning_effort=""):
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
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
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
        if str(message.get("reasoning_content") or "").strip():
            raise ValueError("model spent its whole token budget on reasoning and gave no answer "
                             "(raise max_tokens or lower reasoning_effort)")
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
    max_tokens = int(cfg.get("max_tokens", DEFAULT_MAX_TOKENS))
    effort = cfg.get("reasoning_effort", DEFAULT_REASONING_EFFORT)
    try:
        status, text = _post(url, build_body(model, system, user, png_bytes, json_mode, max_tokens,
                                             reasoning_effort=effort), api_key, timeout)
        if status == 400 and json_mode:
            status, text = _post(url, build_body(model, system, user, png_bytes, False, max_tokens,
                                                 reasoning_effort=effort), api_key, timeout)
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


def execute_iphone_action(act, dev, width, height, dry_run=False):
    """Performs a pixel action on the tethered iPhone (normalized 0-1000 over the iPhone screen)."""
    if dry_run:
        return True
    def px(nx, ny):
        return nx / 1000.0 * (width - 1), ny / 1000.0 * (height - 1)
    kind = act["type"]
    if kind == "tap":
        x, y = px(act["x"], act["y"])
        dev.tap(x, y)
    elif kind == "long_press":
        x, y = px(act["x"], act["y"])
        dev.long_press(x, y, 0.7)
    elif kind == "swipe":
        x1, y1 = px(act["x"], act["y"])
        x2, y2 = px(act["x2"], act["y2"])
        dev.swipe(x1, y1, x2, y2, 0.4)
    elif kind == "type":
        dev.type_text(act["text"])
    elif kind == "key":
        if act["key"] == "home":
            dev.home()
        elif act["key"] == "enter":
            dev.type_text("\n")
        else:
            raise ValueError('iPhone has no "%s" key (only "home" and "enter" work)' % act["key"])
    elif kind == "wait":
        time.sleep(act["ms"] / 1000.0)
    return True
def execute_browser_action(act, page, width, height, dry_run=False):
    """Performs a pixel action inside the attached browser tab (normalized 0-1000 over the viewport)."""
    if dry_run:
        return True
    def px(nx, ny):
        return nx / 1000.0 * (width - 1), ny / 1000.0 * (height - 1)
    kind = act["type"]
    if kind == "tap":
        x, y = px(act["x"], act["y"])
        page.click(x, y)
    elif kind == "long_press":
        x, y = px(act["x"], act["y"])
        page.mouse_down(x, y)
        time.sleep(0.70)
        page.mouse_up(x, y)
    elif kind == "swipe":
        x1, y1 = px(act["x"], act["y"])
        x2, y2 = px(act["x2"], act["y2"])
        page.mouse_down(x1, y1)
        steps = 12
        for i in range(1, steps + 1):
            page.mouse_move(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
            time.sleep(0.02)
        page.mouse_up(x2, y2)
    elif kind == "type":
        page.insert_text(act["text"])
    elif kind == "key":
        page.key(act["key"])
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
        self.plan = []
        self.owner = cfg.get("owner", "")
        self.memory_path = cfg.get("memory_file") or default_memory_path()
        self.page = None            # CDP connection while the browser tool is active
        self.iphone = None          # iphone.WDA connection while the iPhone backend is active
        self._browser_proc = None
        self.tools = {"browser": False, "iphone": False, "shell": bool(cfg.get("allow_shell", False)),
                      "docs": docs_tool is not None, "email": False, "trading": bool(cfg.get("allow_trading", False)),
                      "study": bool(cfg.get("allow_study", False))}
        self.mail = None
        self.docs_dir = cfg.get("docs_dir") or (docs_tool.DEFAULT_DOCS_DIR if docs_tool else "documents")
        self.work_dir = cfg.get("work_dir") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "workspace")
        self.tools["code"] = True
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
    # ---------------------------------------------------------------- browser tool
    def _ensure_browser(self, backend):
        if browser_tool is None:
            self._log("[browser tool unavailable: browser.py missing]")
            return
        port = int(self.cfg.get("browser_port", browser_tool.DEFAULT_PORT))
        url = normalize_url(self.cfg.get("url") or "") or None
        try:
            self.page = browser_tool.connect(port, url_contains=url)
            if url:
                self.page.navigate(url)
        except Exception:
            if backend == "auto":
                self.page = None
                return
            try:
                self._browser_proc, _ = browser_tool.launch(
                    url=url, port=port, headless=bool(self.cfg.get("headless", False)))
                time.sleep(1.0)
                self.page = browser_tool.connect(port)
            except Exception as e:
                self._log(f"[browser unavailable] {e}")
                self.page = None
        self.tools["browser"] = self.page is not None
        if self.page is not None:
            try:
                self._log(f"[browser tool attached] port {port} -> {self.page.url()}")
            except Exception:
                pass
    def _ensure_iphone(self):
        if iphone_tool is None:
            self._log("[iphone tool unavailable: iphone.py missing]")
            return
        url = self.cfg.get("iphone_url") or iphone_tool.DEFAULT_URL
        try:
            self.iphone = iphone_tool.connect(url)
            self.tools["iphone"] = True
            try:
                app = self.iphone.active_app()
            except Exception:
                app = "?"
            self._log(f"[iphone attached] {url} -> active app: {app}")
        except Exception as e:
            self.iphone = None
            self._log(f"[iphone unavailable] {e}")
            self._log("  (install WebDriverAgent on the iPhone and forward port 8100 - see desktop/WDA_SETUP.md)")
    def _ensure_mail(self):
        if mailbox_tool is None:
            self._log("[email tool unavailable: mailbox.py missing]")
            return
        address = self.cfg.get("email_address", "")
        password = self.cfg.get("email_password", "") or os.environ.get("EMAIL_PASSWORD", "")
        if not address or not password:
            return
        try:
            self.mail = mailbox_tool.Mailbox(
                address, password,
                imap_host=self.cfg.get("email_imap_host") or None,
                smtp_host=self.cfg.get("email_smtp_host") or None,
                allow_send=bool(self.cfg.get("allow_send_email", False)))
            self.tools["email"] = address
            self._log("[email logged in] %s (sending %s)" % (
                address, "enabled" if self.mail.allow_send else "disabled - replies go to Drafts"))
        except Exception as e:
            self.mail = None
            self._log(f"[email unavailable] {e}")
    def _doc_path(self, path, must_exist=False):
        base = os.path.realpath(self.docs_dir)
        p = path if os.path.isabs(path) else os.path.join(base, path)
        p = os.path.realpath(p)
        if not (p == base or p.startswith(base + os.sep)):
            raise ValueError("documents must stay inside " + base)
        if must_exist and not os.path.exists(p):
            raise ValueError("no such document: " + path)
        return p
    def _work_path(self, path, must_exist=False):
        base = os.path.realpath(self.work_dir)
        if not os.path.isdir(base):
            os.makedirs(base, exist_ok=True)
        p = path if os.path.isabs(path) else os.path.join(base, path)
        p = os.path.realpath(p)
        if not (p == base or p.startswith(base + os.sep)):
            raise ValueError("files must stay inside the work folder " + base)
        if must_exist and not os.path.exists(p):
            raise ValueError("no such file: " + path)
        return p
    def _tool(self, act):
        """Runs a tool action (memory / documents / email / shell / browser) and returns text for the next prompt."""
        t = act["type"]
        try:
            if t == "remember":
                append_memory(self.memory_path, act["text"])
                return "saved to long-term memory"
            if t == "done":
                append_memory(self.memory_path, "result: " + act["message"])
                return ""
            if t == "file_write":
                path = self._work_path(act["path"])
                parent = os.path.dirname(path)
                if parent and not os.path.isdir(parent):
                    os.makedirs(parent, exist_ok=True)
                content = act["text"]
                if len(content) > 400000:
                    return "file too large (limit 400000 chars)"
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    f.write(content)
                return "wrote %s (%d bytes, %d lines)" % (path, os.path.getsize(path), content.count("\n") + 1)
            if t == "file_read":
                path = self._work_path(act["path"], must_exist=True)
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
                return clip(text, 3000) if text.strip() else "(empty file)"
            if t == "file_list":
                path = self._work_path(act["path"], must_exist=True)
                if os.path.isfile(path):
                    return "file: %s (%d bytes)" % (path, os.path.getsize(path))
                items = []
                for name in sorted(os.listdir(path)):
                    full = os.path.join(path, name)
                    items.append(("dir  " if os.path.isdir(full) else "file ") + name +
                                 ("" if os.path.isdir(full) else " (%d bytes)" % os.path.getsize(full)))
                    if len(items) >= 60:
                        break
                return "\n".join(items) if items else "(empty folder)"
            if t == "doc_write":
                path = self._doc_path(act["path"])
                docs_tool.write_document(path, act["text"], act["title"] or None)
                return "wrote %s (%d bytes)" % (path, os.path.getsize(path))
            if t == "doc_read":
                path = self._doc_path(act["path"], must_exist=True)
                return clip(docs_tool.read_document(path), 1500) or "(empty document)"
            if t.startswith("email_"):
                if self.mail is None:
                    return "email tool is not configured (start with --email-address and --email-password)"
                if t == "email_list":
                    return self.mail.list_messages(act["query"], act["limit"])
                if t == "email_read":
                    return self.mail.read_message(act["uid"])
                if t == "email_reply":
                    return self.mail.reply(act["uid"], act["text"])
                if t == "email_send":
                    return self.mail.send(act["to"], act["subject"], act["text"])
                if t == "email_mark_read":
                    return self.mail.mark_read(act["uid"])
                if t == "email_archive":
                    return self.mail.archive(act["uid"])
                if t == "email_trash":
                    return self.mail.trash(act["uid"])
            if t == "shell":
                return run_shell(act["cmd"], allow=bool(self.cfg.get("allow_shell", False)), cwd=self.work_dir)
            if self.page is None:
                return ("browser tool is not available - start with --backend browser (or --backend auto while "
                        "Chrome runs with --remote-debugging-port)")
            if t == "browser_open":
                self.page.navigate(act["url"], wait=float(self.cfg.get("url_wait", 3.0)))
                return "opened " + act["url"] + " | title: " + str(self.page.title())
            if t == "browser_click":
                if act["selector"]:
                    js = ("(function(){var e=document.querySelector(%s); if(!e) return false; "
                          "e.scrollIntoView({block:'center'}); e.click(); return true;})()")
                    if not self.page.evaluate(js % json.dumps(act["selector"])):
                        return f"no element matches selector {act['selector']}"
                    return "clicked " + act["selector"]
                desc = self.page.click_text(act["text"])
                return ("clicked " + desc) if desc else f'no visible element with text containing "{act["text"]}"'
            if t == "browser_fill":
                r = self.page.fill(act["value"], selector=act["selector"] or None,
                                   placeholder=act["placeholder"] or None, enter=act["enter"])
                return ("filled " + r) if r else "no input field found to fill"
            if t == "browser_read":
                return clip(self.page.page_text(selector=act["selector"] or None, limit=1200), 1000) or "(page has no text)"
            if t == "browser_js":
                v = self.page.evaluate(act["script"])
                text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                return clip(text, 900) or "(no result)"
        except Exception as e:
            return f"tool error: {type(e).__name__}: {e}"
        return "unknown tool"
    # ---------------------------------------------------------------- thinking
    def _think(self, png, out_w, out_h, ui_text=None):
        note = self.cfg.pop("_note", None)
        user = user_message(self.cfg.get("goal", DEFAULT_GOAL), self.turn + 1, out_w, out_h,
                            self.history, note=note, no_change_run=self.no_change, ui_text=ui_text)
        system = system_prompt(self.owner, load_memory(self.memory_path), self.plan, self.tools)
        return llm_act(self.cfg, system, user, png, json_mode=True)
    def _snapshot(self, max_side):
        """Returns (png, width, height, signature). Browser viewport when attached, else the screen."""
        if self.iphone is not None:
            w, h = self.iphone.window_size()
            png = self.iphone.screenshot()
            try:
                els = self.iphone.elements(limit=30)
            except Exception:
                els = ""
            try:
                txt = self.iphone.text(limit=400)
            except Exception:
                txt = ""
            ui = ""
            if txt:
                ui = "ON-SCREEN TEXT (from the iPhone accessibility tree):\n" + txt + "\n\n"
            if els:
                ui += "CLICKABLE ELEMENTS ON SCREEN (normalized 0-1000 - tap the centre):\n" + els
            sig = ("iphone", hashlib.md5(png).hexdigest())
            return png, int(w), int(h), sig, ui
        if self.page is not None:
            w, h = self.page.viewport()
            png = self.page.screenshot()
            text = self.page.page_text(limit=2000)
            try:
                els = self.page.elements(limit=30)
            except Exception:
                els = ""
            ui = text
            if els:
                ui += "\n\nCLICKABLE ELEMENTS ON PAGE (normalized 0-1000 - tap the centre):\n" + els
            sig = ("page", self.page.url(), self.page.title(), len(text), hash(text[:200] + els[:200]))
            return png, w, h, sig, ui
        width, height, bgra = capture_screen()
        out_w, out_h, rows = downscale_rgb(bgra, width, height, max_side)
        return encode_png(rows, out_w, out_h), out_w, out_h, screen_signature(rows), ""
    def _sig_changed(self, sig):
        if isinstance(sig, tuple) and sig and sig[0] in ("page", "iphone"):
            return self.last_sig != sig
        return True if self.last_sig is None else not signatures_similar(self.last_sig, sig)
    def _perform(self, act, width, height):
        if self.iphone is not None:
            execute_iphone_action(act, self.iphone, width, height, dry_run=self.dry_run)
        elif self.page is not None:
            execute_browser_action(act, self.page, width, height, dry_run=self.dry_run)
        else:
            execute_action(act, width, height, dry_run=self.dry_run)
    def run(self, max_steps=0):
        """Runs until stopped, done, or max_steps turns (0 = unlimited)."""
        mode = self.cfg.get("mode", "autopilot")
        delay = float(self.cfg.get("delay", 0.7))
        max_side = int(self.cfg.get("max_side", 1024))
        backend = self.cfg.get("backend", "screen")
        if backend == "iphone":
            self._ensure_iphone()
        elif backend in ("browser", "auto"):
            self._ensure_browser(backend)
        self._ensure_mail()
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
                png, out_w, out_h, sig, ui_text = self._snapshot(max_side)
            except Exception as e:
                self._log(f"[capture failed] {e}")
                break
            changed = self._sig_changed(sig)
            if self.last_sig is not None:
                self.no_change = 0 if changed else self.no_change + 1
                if 0 <= self.last_history_idx < len(self.history):
                    self.history[self.last_history_idx] += " - screen " + ("changed" if changed else "unchanged")
            self.last_sig = sig
            self._log(f"[turn {self.turn + 1}] thinking… ({len(png) // 1024} KB screenshot)")
            res = self._think(png, out_w, out_h, ui_text)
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
                self.last_history_idx = -1
                self._trim()
                time.sleep(0.3)
                continue
            if act.get("plan"):
                self.plan = act["plan"]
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
                    self.last_history_idx = -1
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
                self._tool(act)
                self._log(f"[done] {act['message']}")
                break
            if act["type"] in TOOL_ACTIONS:
                result = self._tool(act)
                if result:
                    self._log(f"    -> {clip(result, 200)}")
                    self.history.append("    result: " + clip(result, 400))
                    self._trim()
                time.sleep(min(delay, 0.4))
                continue
            try:
                self._perform(act, out_w, out_h)
            except Exception as e:
                self.history.append("    error: " + clip(f"{type(e).__name__}: {e}", 200))
                self._log(f"    -> action failed: {e}")
            time.sleep(delay)
        return self.turn
    def _trim(self):
        while len(self.history) > 16:
            self.history.pop(0)
            self.last_history_idx -= 1
        if self.last_history_idx < 0:
            self.last_history_idx = -1# --------------------------------------------------------------------------- CLI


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
    cfg.setdefault("owner", "")
    cfg.setdefault("reasoning_effort", DEFAULT_REASONING_EFFORT)
    cfg.setdefault("max_tokens", DEFAULT_MAX_TOKENS)
    cfg.setdefault("backend", "screen")
    cfg.setdefault("browser_port", 9222)
    cfg.setdefault("iphone_url", "")
    cfg.setdefault("headless", False)
    cfg.setdefault("allow_shell", False)
    cfg.setdefault("memory_file", "")
    cfg.setdefault("docs_dir", "")
    cfg.setdefault("work_dir", "")
    cfg.setdefault("email_address", "")
    cfg.setdefault("email_password", "")
    cfg.setdefault("email_imap_host", "")
    cfg.setdefault("email_smtp_host", "")
    cfg.setdefault("allow_send_email", False)
    cfg.setdefault("allow_trading", False)
    cfg.setdefault("allow_study", False)
    return cfg


def diagnose(cfg):
    """Explains why the desktop agent might not work: config, brain ping, screen, browser, iPhone, memory."""
    print("PhonePilot diagnose")
    print("  python :", sys.version.split()[0], sys.platform)
    print("  config : base=%s model=%s effort=%s key=%s" % (
        cfg.get("base_url"), cfg.get("model"), cfg.get("reasoning_effort"),
        "present (%d chars)" % len(cfg.get("api_key", "")) if cfg.get("api_key") else "MISSING -> put it in pilot.json or set OPENAI_API_KEY"))
    print("  goal   :", (cfg.get("goal") or "")[:90])
    print("  mode   :", cfg.get("mode"), "| backend:", cfg.get("backend"))
    if IS_WINDOWS:
        try:
            enable_dpi_awareness()
            w, h = screen_size()
            cw, ch, bgra = capture_screen()
            print("  screen : OK %dx%d (captured %d bytes)" % (w, h, len(bgra)))
        except Exception as e:
            print("  screen : FAILED -", e)
    else:
        print("  screen : not Windows (use --backend browser or run in a real desktop session)")
    if browser_tool is not None:
        print("  chrome :", browser_tool.find_browser() or "not found (browser backend unavailable)")
    if iphone_tool is not None:
        url = cfg.get("iphone_url") or iphone_tool.DEFAULT_URL
        try:
            iphone_tool.WDA(url).status()
            print("  iphone : WebDriverAgent READY at", url)
        except Exception as e:
            print("  iphone : not connected at %s (%s)" % (url, str(e)[:70]))
    if cfg.get("api_key"):
        res = llm_act(cfg, "You are a connectivity test.", "Reply with the single word OK.", None, json_mode=False)
        if res.ok:
            print("  brain  : OK ->", repr(res.content[:80]), "(prompt tokens %s, completion %s)" % (res.prompt_tokens, res.completion_tokens))
        else:
            print("  brain  : FAILED -", res.error)
    mp = cfg.get("memory_file") or default_memory_path()
    print("  memory :", mp, "(%d notes)" % len(load_memory(mp).splitlines()) if load_memory(mp) else "(empty)")
    print("  docs   :", cfg.get("docs_dir") or (docs_tool.DEFAULT_DOCS_DIR if docs_tool else "n/a"))
    print("  email  :", cfg.get("email_address") or "not configured")
    print("If brain=OK and screen=OK, run:  python desktop\\pilot.py --backend screen --mode copilot --steps 3")
    return 0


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
    ap.add_argument("--owner", help='who you are + your standing rules, e.g. "I am Alex. Never spend money; claim rewards."')
    ap.add_argument("--url", help="web-game link to open in the browser before the agent starts playing")
    ap.add_argument("--url-wait", type=float, help="seconds to wait after opening --url (default 6)")
    ap.add_argument("--backend", choices=["screen", "browser", "auto", "iphone"],
                    help="screen = whole desktop (default); browser = drive the Chrome tab via DevTools; "
                         "auto = use the browser tab if Chrome is already on the debug port, else the screen; "
                         "iphone = drive a tethered iPhone through WebDriverAgent")
    ap.add_argument("--iphone-url", help="WebDriverAgent URL for --backend iphone (default http://127.0.0.1:8100)")
    ap.add_argument("--browser-port", type=int, help="Chrome remote-debugging port (default 9222)")
    ap.add_argument("--headless", action="store_true", help="launch the browser headless (with --backend browser)")
    ap.add_argument("--allow-shell", action="store_true", help="let the agent run shell commands (destructive ones stay blocked)")
    ap.add_argument("--memory-file", help="where long-term memory is stored (default desktop/pilot_memory.txt)")
    ap.add_argument("--docs-dir", help="folder for PDF/Word documents the agent writes (default desktop/documents)")
    ap.add_argument("--work-dir", help="folder where Dan the engineer writes code and runs builds (default desktop/workspace)")
    ap.add_argument("--email-address", help="email address to log in with (Gmail, Outlook, Yahoo, iCloud, private IMAP)")
    ap.add_argument("--email-password", help="email password / app password (or set EMAIL_PASSWORD env var)")
    ap.add_argument("--email-imap-host", help="IMAP host (only needed for servers that are not auto-detected)")
    ap.add_argument("--email-smtp-host", help="SMTP host (only needed for servers that are not auto-detected)")
    ap.add_argument("--allow-send-email", action="store_true",
                    help="let the agent send replies/new mail (otherwise replies are saved to Drafts)")
    ap.add_argument("--allow-study", action="store_true",
                    help="study/assignment mode: the agent answers the quiz/assignment open in the browser tab "
                         "(uses the form fields, checks the score; refuses timed/proctored exams)")
    ap.add_argument("--allow-trading", action="store_true",
                    help="trading mode: the agent may place orders in the broker tab you are logged into, following "
                         "your GOAL as the mandate (never moves money, never types passwords)")
    ap.add_argument("--clear-memory", action="store_true", help="wipe long-term memory before starting")
    ap.add_argument("--mode", choices=["autopilot", "copilot"],
                    help="autopilot plays by itself; copilot asks before each move")
    ap.add_argument("--config", help="path to pilot.json")
    ap.add_argument("--steps", type=int, default=0, help="stop after N turns (0 = until you press F10)")
    ap.add_argument("--delay", type=float, help="seconds to wait after each action (default 0.7)")
    ap.add_argument("--max-side", type=int, help="screenshot max side in px sent to the model (default 1024)")
    ap.add_argument("--base-url")
    ap.add_argument("--model")
    ap.add_argument("--api-key")
    ap.add_argument("--reasoning-effort", choices=["", "low", "medium", "high"],
                    help="thinking budget for reasoning models like deepseek-v4-flash (default low)")
    ap.add_argument("--max-tokens", type=int, help="max completion tokens per turn (default 1200)")
    ap.add_argument("--dry-run", action="store_true", help="think and print actions but never touch mouse/keyboard")
    ap.add_argument("--selftest", action="store_true", help="check screen capture and input plumbing, then exit")
    ap.add_argument("--diagnose", action="store_true",
                    help="explain what is not working: API key, model ping, screen capture, browser, iPhone, memory")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if a.selftest:
        return selftest()
    if a.diagnose:
        return diagnose(load_config(a.config))

    cfg = load_config(a.config)
    for key, val in (("goal", a.goal), ("mode", a.mode), ("delay", a.delay), ("max_side", a.max_side),
                     ("base_url", a.base_url), ("model", a.model), ("api_key", a.api_key),
                     ("url", a.url), ("url_wait", a.url_wait), ("owner", a.owner), ("backend", a.backend),
                     ("browser_port", a.browser_port), ("memory_file", a.memory_file), ("iphone_url", a.iphone_url),
                     ("docs_dir", a.docs_dir), ("work_dir", a.work_dir), ("email_address", a.email_address), ("email_password", a.email_password),
                     ("email_imap_host", a.email_imap_host), ("email_smtp_host", a.email_smtp_host),
                     ("reasoning_effort", a.reasoning_effort), ("max_tokens", a.max_tokens)):
        if val is not None:
            cfg[key] = val
    if a.headless:
        cfg["headless"] = True
    if a.allow_shell:
        cfg["allow_shell"] = True
    if a.allow_send_email:
        cfg["allow_send_email"] = True
    if a.allow_trading:
        cfg["allow_trading"] = True
    if a.allow_study:
        cfg["allow_study"] = True
    mem_path = cfg.get("memory_file") or default_memory_path()
    if a.clear_memory:
        try:
            os.remove(mem_path)
        except OSError:
            pass
    if not cfg.get("api_key"):
        print('No API key: set "api_key" in pilot.json or the OPENAI_API_KEY env var (or pass --api-key).')
        return 2
    enable_dpi_awareness()
    print(f"PhonePilot {VERSION} | mode={cfg.get('mode')} model={cfg.get('model')} effort={cfg.get('reasoning_effort')} "
          f"base={cfg.get('base_url')} dry_run={a.dry_run} backend={cfg.get('backend')}"
          + (f" url={cfg.get('url')}" if cfg.get("url") else "")
          + (" tools=browser+shell" if cfg.get("allow_shell") else "")
          + (" TRADING-MODE" if cfg.get("allow_trading") else ""))
    if cfg.get("owner"):
        print(f"Acting on behalf of: {cfg.get('owner')}")
    if load_memory(mem_path):
        print(f"Memory: {len(load_memory(mem_path).splitlines())} notes in {mem_path}")
    print("Hotkeys: F10 = stop, F11 = pause/resume\n")
    if cfg.get("url") and cfg.get("backend") != "browser":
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
