# PhonePilot / Dan
**Primary goal: an AI agent that controls your phone and plays the games installed on your iPhone (and Android),
on its own - plus all the features below.**
## Mission and feature map (what is in this repo)
| Goal from the owner | Where it lives | Status |
| --- | --- | --- |
| **Play the games installed on my iPhone** (open your game, take over, play until stopped) | `desktop/iphone.py` + `desktop/pilot.py --backend iphone` (WebDriverAgent client: screenshot, accessibility element map, tap / long-press / drag / type / home) + bundled runner in `desktop/wda/` + `desktop/wda_setup.py` (`--check/--ipa/--install/--start/--auto`) | code complete, mock-device tested + live DeepSeek run to 10/10 (`desktop/iphone_demo.html`); a real iPhone needs Apple-ID signing of the bundled runner once (`desktop/WDA_SETUP.md`) |
| Play games on the Android phone / laptop / web pages | Android APK (`app/`, `dist/PhonePilot.apk`), `desktop/pilot.py --backend screen|browser` (CDP Chrome), `desktop/browser.py` | live-verified (browser demo game with deepseek-v4-flash; desktop selftest) |
| Copilot / Autopilot control | Android `PilotController` (autopilot until Stop, copilot Do it/Skip cards), desktop `--mode copilot/autopilot`, console Copilot/Autopilot/Stop | tested (JVM + Python + live) |
| Talk to Dan / Dan talks to me / phone-call style | Android `Call Dan` (continuous SpeechRecognizer, barge-in, TTS, echo filter `CommandRouter.isSelfEcho`), console v4 `Call Dan` (Web Speech), Speak buttons | code complete, unit-tested echo logic; needs a real device to try |
| Chat with Dan (chatbox) | Android chat bubbles (`MainActivity.renderChat`), console `Chat with Dan` (state `chat` list) | tested |
| Dan configures / sets things up for me | `SetupAssistant` (auto-runs once after install; permissions, AI key, battery, files, cloud), voice "set yourself up", "Dan, connect my iPhone" (`TYPE_LINK`), one-button pairing + auto-link when the app is open | tested (JVM) |
| Clean & protect the device | `Cleaner` (junk / broken files / SHA-256 duplicate copies), `SecurityScan` (accessibility eavesdroppers, device admins, notification listeners, stalkerware-family names, risky permission combos, non-Play-Store apps), `VtClient` (VirusTotal hash check, optional key) | unit-tested (`SecurityRules`, `VtClient`); UI in app |
| Email triage & replies (Gmail / Outlook / private IMAP) | `desktop/mailbox.py` (list/read/reply/archive/trash; sending off by default -> Drafts) | tested against fake IMAP/SMTP |
| PDF & Word documents | `desktop/docs.py` (`doc_write` / `doc_read`, .docx + .pdf, sandboxed) | tested round-trip |
| Trading (stocks / forex / crypto, paper + prompts) | Android task TRADE + desktop `--allow-trading` (strict rules, order-preview check, never moves money, market expertise), `desktop/demo_trader.html` demo broker | prompt tests + demo page; user logs in themselves |
| Study / assignments in browser | desktop `--allow-study` (browser_fill/click/read, refuses proctored exams), `desktop/demo_quiz.html` | tested |
| Full-stack engineer on the laptop | desktop `file_write/read/list` in `desktop/workspace` + `shell` there + engineer prompt | tested (wrote + ran a script) |
| Own UI (PocketPilot KAFbuilder app) | `pocketpilot-src/` + `pocketpilot-finished.zip` (finished copy: sandbox-safe DB fallback, DeepSeek defaults, live Dan widget) | hosted at https://dan.kafbuilder.net/pocketpilot |
| Private cloud relay + iPhone console | `cloud/pilot-relay/` (Cloudflare Worker + Durable Objects; https://dan.kafbuilder.net console v4, pairing, /app.apk, /pocketpilot) | deployed + live-tested |
| Installer | `Install PhonePilot.bat` / `install.ps1`, Desktop shortcuts, `INSTALL.md` | run on this PC |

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
## Dan - the agent (2025-12 updates)
The agent's name is **Dan**. He is the same persona on the Android phone, the iPhone console and the laptop.
- **Talk / chat with Dan (phone app):** the TALK TO PHONEPILOT area has a text box + **Send**, a **Speak** button (one-shot voice)
  and **Call Dan** - a live call mode: continuous listening (restarts itself forever, no per-sentence tap), Dan answers out loud
  (TextToSpeech) and **you can talk over him** - he stops mid-sentence and listens again (barge-in, with an echo filter so his own
  voice never triggers him). Say "call Dan" / "let's talk" to open it by voice. The chat transcript (You:/Dan:) is shown in the app
  and in the console. (Call mode runs while the PhonePilot screen is open.)
- **Setup assistant:** after install Dan's setup dialog runs automatically (Accessibility -> display over other apps -> AI key -> battery
  -> optional all-files access), button "Open the setting" jumps to the exact screen. Re-run any time with **Set me up** or "Dan, set yourself up".
- **Tell Dan to connect:** "Dan, connect my iPhone" / "link my device" / "pair my iPad" / "connect me" -> Dan starts the cloud relay,
  opens a 10-minute pairing window, shows/copies/shares the link, and the console at https://dan.kafbuilder.net links **by itself**
  (one-button pairing, no code; the console also retries by itself and accepts a pasted link). "Link my iPhone - automatic" is the
  equivalent in-app button. **Linked check:** green "Linked" banner + "LINKED - live" header on the console; on the phone Dan says
  "Linked..." and the Remote control section shows "Linked HH:MM" plus "Cloud sync OK HH:MM:SS".
- **Engineer mode (laptop Dan):** full-stack engineer persona with `file_write` / `file_read` / `file_list` in `desktop\workspace`
  and `shell` running there (python / node / npm / git / dotnet ...), so he can write code, build, read errors and fix. Enable with
  `allow_shell: true` in `desktop\pilot.json` (already set on this PC).
- **Cleaner & security (phone):** Scan storage / Clean now (junk, broken files, duplicate copies by SHA-256, sandboxed to shared storage),
  Security scan (accessibility eavesdroppers, device admins, notification listeners, stalkerware-family names, risky permission combos,
  non-Play-Store installs), optional VirusTotal hash check with your free API key. Voice: "clean my phone", "scan my phone for spyware".
- **Games / jobs:** "play <game>" opens the installed game and plays it (autopilot, or "in copilot"), "stop" ends it; "trade for me"
  (stocks/forex/crypto rules, you log in yourself), "clean my phone", "scan my phone", browser assignments with --allow-study on the
  laptop, email tool (drafts by default), PDF/Word documents.
- **Install:** `Install PhonePilot.bat` (laptop: shortcuts, key, pymobiledevice3, diagnostics) and `dist\PhonePilot.apk` (phone).
  iPhone: console at https://dan.kafbuilder.net (auto-link), own iPhone games via bundled WebDriverAgent (`desktop\wda_setup.py`).
## Talk to it ┬╖ email ┬╖ documents ┬╖ trading ┬╖ study
**Voice & chat (Android app + iPhone console).** In PhonePilot tap **Speak** (or the bubble -> Talk) and say what you want;
the app understands and answers out loud (TextToSpeech), and shows the reply:
- "play Candy Crush" / "open Candy Crush and play it in copilot" -> opens the app and starts Autopilot/Copilot on it
- "open Gmail" -> opens the app ┬╖ "clean my phone" -> phone-care Autopilot ┬╖ "stop" -> everything off
- "reply to John's email telling him I'll be late" / "turn on battery saver" -> runs it as your goal
- "write my essay on ...", "help me with my homework", "what are you doing?" -> answered by the chat brain (deepseek-v4-flash)
  and spoken back. Command parsing is pure Java (`CommandRouter`, unit-tested). The iPhone remote console has the same
  Talk box with a microphone and speaks replies with `speechSynthesis`.
**Email tool (desktop, `desktop/mailbox.py`, stdlib IMAP/SMTP).** Any provider - Gmail (app password), Outlook/Hotmail,
Yahoo, iCloud, GMX, Zoho or a private IMAP/SMTP server (auto-detected per domain, or `--email-imap-host/--email-smtp-host`).
```powershell
python desktop\pilot.py --email-address you@gmail.com --email-password "<app password>" ^
  --goal "Clear my inbox: answer the emails that need a short reply, archive newsletters, trash obvious spam."
```
Actions: `email_list` (IMAP query), `email_read`, `email_reply` (keeps thread headers), `email_send`, `email_mark_read`,
`email_archive`, `email_trash`. **Sending is off by default** - replies are saved to Drafts; add `--allow-send-email` to send.
Trash only moves to Trash (never expunged). The prompts make it read the thread, answer in the thread's language, never
send money/promises/credentials, and leave anything that needs your decision for you.
**Documents tool (desktop, `desktop/docs.py`, stdlib).** `doc_write` makes real **Word `.docx`** or **PDF** files from
markdown-lite content (`# heading`, `## sub`, `- bullet`, paragraphs); `doc_read` extracts text back so the agent can
review or revise. Files are sandboxed to `--docs-dir` (default `desktop/documents`).
**Trading mode (Android task "Trade - my broker account" and desktop `--allow-trading`).** You log in to the broker
yourself (browser tab or app) - the agent never types passwords/2FA; if a login screen appears it stops and tells you.
The GOAL is the mandate (instrument, side, size, price); it reads the order preview and confirms only if it matches.
Hard rules in the prompt: never transfer/withdraw money, never add bank details, never enable margin/leverage/options/
futures unless the mandate says so, one order at a time, respect max amount, `remember` every order, finish with a
report. Market expertise included for **stocks/ETFs, forex (pips, lots 100k/10k/1k, spread, quote currency), crypto
(spot, 24/7, fees, never send coins, no leverage unless asked), indices/commodities/CFDs (leverage check)**.
`--mode copilot` makes you approve every order; `--mode autopilot` trades until F10. Try it on the local paper broker:
`--backend browser --allow-trading --url http://127.0.0.1:8787/demo_trader.html --goal "Buy 5 AAPL at market with a limit 180"`.
**Study & assignments mode (desktop `--allow-study`, browser backend).** For the quiz/assignment open in the browser tab:
reads the question, works step by step, fills inputs/textareas with `browser_fill`, picks choices and clicks
Next/Submit with `browser_click`, reads the score back with `browser_read`, writes essays in your voice, and refuses
timed/proctored exams. Local practice page: `--backend browser --allow-study --url http://127.0.0.1:8787/demo_quiz.html`.
On Android, study questions sent via Speak/chat are answered and spoken by the chat brain.
(Use this as a study helper; submitting graded work is your responsibility and subject to your school's rules.)
Demo pages served from `desktop/` with `python -m http.server 8787 --directory desktop`: `demo_game.html` (clicker),
`demo_quiz.html` (assignment), `demo_trader.html` (paper broker).## iPhone / iOS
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
**iPhone demo without a phone:** `desktop/iphone_sim.py` is a simulated iPhone that speaks the same
WebDriverAgent API (real PNG screenshots, real accessibility-tree XML, tap handling for a small portrait game).
`python desktop\iphone_sim.py --port 8101` then `python desktop\pilot.py --backend iphone --iphone-url http://127.0.0.1:8101 --mode autopilot --goal "Play Pilot Clicker on my iPhone"` runs the real agent
loop against it. The recorded run (`desktop/iphone_demo_run.txt`, 13 turns, final score 10/10 with deepseek-v4-flash)
is replayed visually in **`desktop/iphone_demo.html`** - open it in any browser (or on the phone) and press Play.
2. **iPhone remote console** (no PC needed for this part) - install the web console on the iPhone home screen to
   control the Android-phone agent: enable **Remote control** in the Android app, open
   `http://<phone-ip>:8765/?k=<token>` on the iPhone, Share -> **Add to Home Screen** (PNG icon, full-screen).## Build & test

Needs JDK 11+ and an Android SDK with `platforms/android-33` + `build-tools/33.0.2` (no Gradle; `build.ps1` drives aapt2 → javac → d8 → zipalign → apksigner).

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1       # -> dist\PhonePilot.apk (signed with local debug.keystore)
powershell -ExecutionPolicy Bypass -File tools\test.ps1   # 226 JVM checks for the pure-Java Android core
python desktop\test_pilot.py                              # 55 unit tests for the laptop agent (tools, iPhone, browser, email, docs, trading, study, memory, plans)
python desktop\pilot.py --selftest                        # live check: screen capture + input plumbing
python desktop\browser.py --selftest                      # live check: headless Chrome over CDP
python desktop\iphone.py --selftest                       # check the WebDriverAgent client against a mock WDA
python desktop\mailbox.py --selftest                    # email tool against an in-process fake IMAP/SMTP
python desktop\docs.py --selftest                       # writes and reads a test .docx and .pdf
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
