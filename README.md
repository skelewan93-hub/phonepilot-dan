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

## Laptop (Windows; logic works everywhere)

`desktop/pilot.py` is the same agent for your laptop screen – **Python standard library only, no pip installs**:

```powershell
# check screen capture + input plumbing (never clicks anything)
python desktop\pilot.py --selftest

# autopilot: opens the web game link (optional) and plays until you press F10
python desktop\pilot.py --mode autopilot --url "https://poki.com/g/basketball-stars"

# copilot: prints each suggested move, press Enter to do it / s to skip / q to stop
python desktop\pilot.py --mode copilot --goal "Play this game like a skilled player"
```

- Set the model either with flags (`--base-url`, `--model`, `--api-key`) or copy `desktop/pilot.example.json` to `desktop/pilot.json` and fill it in (`OPENAI_API_KEY` env var works too).
- Loop: GDI screenshot → downscale to 1024 px → PNG → vision LLM (same JSON action contract) → real mouse/keyboard via `SendInput` (tap, long-press, drag, type, keys, Alt-Tab). Hotkeys: **F10 stop**, **F11 pause/resume**, Ctrl+C.
- Same guard rails as Android: payment/password/install rules, no-effect-screen detection, pause after 3 model errors or 3 rejected replies, `done` stops with a message.
- `--dry-run` thinks and prints actions without touching mouse/keyboard (also how it runs on macOS/Linux until an input backend is added).
- Limits: captures the primary monitor only; games that grab the mouse with raw/exclusive DirectInput may ignore synthetic input; on Windows the desktop must be unlocked.

## iPhone / iOS

Apple gives third-party apps no way to inject touches into other apps, read their screens, or draw over them, so an on-device "Autopilot" like the Android one **cannot exist on iOS** (no AccessibilityService equivalent, no coordinate tapping, ReplayKit only records). What is included instead is an **installable iPhone remote control** for the phone the agent runs on:

- In the Android app enable **Remote control from your iPhone / browser**; it prints `http://<phone-ip>:8765/?k=<6-digit-token>`.
- Open that URL on the iPhone (same Wi-Fi), then Share → **Add to Home Screen**. You now have a PhonePilot icon that shows live status, storage, history, and lets you switch Copilot/Autopilot/Stop, edit the goal/task and answer Do it/Skip from the iPhone.
- The server is off by default, only listens on the LAN, and every `/api/*` call requires the token.

The only way an iPhone itself can be driven automatically is from outside the app sandbox: a computer
tethered to the iPhone running Apple's XCTest/WebDriverAgent (Appium) — needs a Mac with Xcode (or a PC with
`pymobiledevice3`/`tidevice` and a signed WDA). That driver is not included here; the vision-LLM loop in
`desktop/pilot.py` is the same one it would use.

## Build & test

Needs JDK 11+ and an Android SDK with `platforms/android-33` + `build-tools/33.0.2` (no Gradle; `build.ps1` drives aapt2 → javac → d8 → zipalign → apksigner).

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1       # -> dist\PhonePilot.apk (signed with local debug.keystore)
powershell -ExecutionPolicy Bypass -File tools\test.ps1   # 124 JVM checks for the pure-Java Android core
python desktop\test_pilot.py                              # 29 unit tests for the laptop agent
python desktop\pilot.py --selftest                        # live check: screen capture + input plumbing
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
- iOS: see above — remote console only.
