# PhonePilot

An AI agent that lives on your Android phone: it **sees the screen** (accessibility screenshot + UI text), **thinks with a vision LLM** and **acts** with real touches/swipes/typing. It plays whichever game you open, in **Copilot** (suggests, you approve) or **Autopilot** (plays by itself until you press Stop), and it can also act as a phone assistant and a careful phone cleaner.

Installable APK: `dist/PhonePilot.apk` (rebuild with `build.ps1`).

## What it does

| Mode | Behaviour |
| --- | --- |
| **Autopilot** | Loop: screenshot → LLM → gesture → repeat. Keeps playing **until you press Stop** (step limit is 0 = unlimited by default). |
| **Copilot** | Same loop, but every suggested action is shown as a card ("thought + → tap(x,y)" with a dot on the target). You press **Do it** or **Skip**. |
| **Stop / Off** | Kills the loop instantly. The bubble / notification panel always has it. |

Three tasks (spinner in the app):

1. **Play the game I open** – arms itself and waits; the moment a game comes to the foreground it starts playing; if you leave the game it pauses (no API calls) and resumes when you come back. Put a **web-game link** in the "Optional web-game link" field and the app opens that link in your browser and plays the page (browser games count as the game while a link is set).
2. **Phone assistant** – your goal text in any app (e.g. "open Settings, turn on battery saver", "reply to the last WhatsApp from Mom").
3. **Phone care – clean & free space** – opens Settings › Storage and drives the phone's own cleaner: junk/temporary files and **Clear cache** only. The prompt forbids deleting photos/videos/documents/messages/app data, uninstalling apps or buying anything. The app shows live internal storage (free / total / % used).

## Install (Android 11+, sideload)

1. Copy `dist/PhonePilot.apk` to the phone and open it (allow "install unknown apps" for the file manager).
2. Open **PhonePilot**:
   - **1. Enable Accessibility service** → PhonePilot → ON.
   - **2. Allow display over other apps** → ON.
3. Pick the AI model: any **OpenAI-compatible vision** endpoint (presets: OpenAI `gpt-4o-mini`, Google Gemini `gemini-2.5-flash` via its OpenAI-compatible URL, OpenRouter; or "Custom" for any other base URL + model). Paste your API key (stored only on the phone).
4. Pick the task, adjust the goal text, press **Save settings**.
5. Press **Autopilot** (or **Copilot**) and open your game.

A floating **AI** bubble appears (drag it anywhere). Tap it to open the control panel: Copilot / Autopilot / Stop / Goal & settings.

## Safety rails

- Blocked packages (default: Play Store, Google Wallet, PayPal): the agent never acts there, and never acts inside PhonePilot itself.
- System prompt hard rules: never confirm payments/purchases, never type passwords/PINs/card numbers, never install/uninstall or change security settings; dismiss popup ads instead of watching them.
- Stuck / error guards: repeated failed gestures, repeated model errors, invalid replies or screenshot failures pause the agent and show a **Resume / Stop** card instead of looping forever.
- Screen off or locked → waits. Foreground app left the allowed scope → waits (no LLM calls).
- Settings are blocked by default too, except during the Phone care task where Settings is the thing being driven.

## Laptop (Windows for real input; the loop runs anywhere)
`desktop/pilot.py` is the same agent for your laptop screen - **Python standard library only, no pip installs**.
The default brain is **DeepSeek `deepseek-v4-flash`** (`https://api.deepseek.com`, `reasoning_effort=low`,
`max_tokens=1200`) - just set `OPENAI_API_KEY` to your DeepSeek key (or `"api_key"` in `desktop/pilot.json`).
```powershell
$env:OPENAI_API_KEY = "sk-..."                                  # your DeepSeek key
python desktop\pilot.py --selftest                              # check capture + input plumbing (safe)
# 1) whole desktop (screen + SendInput mouse/keyboard), plays until you press F10
python desktop\pilot.py --mode autopilot --owner "I am Alex. Never spend money; claim free rewards; skip ads."
# 2) browser backend: drives the Chrome tab over the DevTools protocol (launches Chrome on port 9222)
python desktop\pilot.py --backend browser --url "https://poki.com/g/your-game" --mode autopilot
# 3) iPhone backend: drives your tethered iPhone through WebDriverAgent (see desktop\WDA_SETUP.md)
python desktop\pilot.py --backend iphone --mode autopilot --goal "Play the game that is open on my iPhone."
# copilot: prints each suggested move, Enter = do it, s = skip, q = stop
python desktop\pilot.py --mode copilot --goal "Play this game like a skilled player"
```
- **Acts on your behalf**: `--owner` is who you are + your standing rules; `"remember"` notes go to `desktop/pilot_memory.txt`
  and are fed back into later sessions; the model keeps and updates a `"plan"` array. Safety rules override your standing rules.
- **Tools** the model can call (each documented in its prompt):
  - screen pixel actions (`tap`, `long_press`, `swipe`, `type`, `key`) via SendInput;
  - **browser tool** (`browser_open/click/fill/read/js` + DOM element map with exact normalized centres, CDP over stdlib websocket);
  - **shell tool** (`shell`, only with `--allow-shell`; destructive commands are blocklisted);
  - **iPhone tool** (`desktop/iphone.py`: WDA screenshot, accessibility-tree element map, tap/long-press/drag/type/home);
  - **memory** (`remember`, plus every `done` result is stored).
- **Brain**: observe -> recall (owner rules, memory, plan) -> decide -> verify loop; a "screen changed / unchanged" signal
  per action so it notices missed clicks; game skills block (read the HUD, free rewards first, match-3/shooter/platformer
  tactics, cooldown timing); pause after 3 model errors or 3 rejected replies.
- `--dry-run` thinks and prints actions without touching input; `--backend auto` uses a browser tab if Chrome is already
  on the debug port and falls back to the screen; `--headless` runs Chrome headless.
- Demo for a no-risk test: `python -m http.server 8787 --directory desktop` then
  `--backend browser --headless --url http://127.0.0.1:8787/demo_game.html` (a 10-target clicker; live-verified with DeepSeek flash).
- Limits: screen backend captures the primary monitor only; exclusive DirectInput games may ignore synthetic input;
  Windows desktop must be unlocked.
## iPhone / iOS
Apple does not let an app tap other apps, read their screens or draw over them (no AccessibilityService equivalent,
no touch injection, overlays not allowed over other apps). So there are two different things:
1. **Driving your installed iPhone games (what you asked for)** - works through Apple's own automation channel,
   **WebDriverAgent** (an XCTest runner installed once on the iPhone with your Apple ID), while the PhonePilot brain
   runs on your PC:
   ```powershell
   python desktop\pilot.py --backend iphone --mode autopilot --goal "Play the game that is open on my iPhone."
   ```
   PhonePilot reads the iPhone screenshot + the app's accessibility tree (`CLICKABLE ELEMENTS ... centre (x,y)`),
   deepseek-v4-flash decides, and PhonePilot taps/long-presses/drags/types/home on the iPhone. Step-by-step setup
   (Mac + Xcode, or Windows with `tidevice`/`pymobiledevice3` + a signed runner): **`desktop/WDA_SETUP.md`**.
2. **iPhone remote console** (no PC needed for this part) - install the web console on the iPhone home screen to
   control the Android-phone agent: enable **Remote control** in the Android app, open
   `http://<phone-ip>:8765/?k=<token>` on the iPhone, Share -> **Add to Home Screen** (PNG icon, full-screen).## Build & test

Needs JDK 11+ and an Android SDK with `platforms/android-33` + `build-tools/33.0.2` (no Gradle; `build.ps1` drives aapt2 → javac → d8 → zipalign → apksigner).

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1       # -> dist\PhonePilot.apk (signed with local debug.keystore)
powershell -ExecutionPolicy Bypass -File tools\test.ps1   # 165 JVM checks for the pure-Java Android core
python desktop\test_pilot.py                              # 44 unit tests for the laptop agent (tools, iPhone, browser, memory, plans)
python desktop\pilot.py --selftest                        # live check: screen capture + input plumbing
python desktop\browser.py --selftest                      # live check: headless Chrome over CDP
python desktop\iphone.py --selftest                       # check the WebDriverAgent client against a mock WDA
```

Code layout (`app/java/com/phonepilot/agent`):

- `PilotService` – AccessibilityService: `takeScreenshot`, `dispatchGesture` (tap/long-press/swipe), global keys, text input, UI-tree text, foreground app + game detection.
- `PilotController` – the loop/state machine (main thread) + copilot card logic + remote bridge. Only the HTTP call runs on a worker thread.
- `OverlayManager` – floating bubble, panel, suggestion/pause card, tap indicator.
- `AgentClient` – OpenAI-compatible `/chat/completions` client (image data-URL, JSON mode with automatic retry without `response_format`).
- `PromptBuilder`, `ActionParser`, `Action`, `MiniJson`, `Fmt`, `RemoteServer` – pure Java, unit-tested on the desktop JVM.
- `MainActivity`, `Prefs`, `Storage` – settings UI, SharedPreferences, StatFs.
- `app/assets/remote.html` – the installable web remote console served by `RemoteServer` (`app/assets/icon.png` is the iPhone home-screen icon).
- `desktop/pilot.py` + `desktop/test_pilot.py` + `desktop/pilot.example.json` – the laptop agent (stdlib only).

## Known limits

- Android 11 (API 30) or newer is required for `AccessibilityService.takeScreenshot`.
- Apps that set `FLAG_SECURE` cannot be screenshotted; the agent pauses with an explanation.
- Games that ignore accessibility gesture injection (rare; anti-cheat apps) will show "gesture rejected" and pause after 4 failures.
- The LLM must be a vision model that returns JSON; ~1 call + 1 image per step, so cost scales with play time (turn the step limit on in Guardrails if you want a cap).
- iOS: on-device autopilot is impossible (Apple); use `--backend iphone` via WebDriverAgent (desktop/WDA_SETUP.md) or the installable remote console.
