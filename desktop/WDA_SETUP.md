# Playing your installed iPhone games with PhonePilot

**Why this is needed:** on iOS, an app cannot tap other apps, read their screens or draw over them
(no AccessibilityService equivalent, no touch injection). Apple does ship one supported automation
channel: **XCTest / WebDriverAgent** — a test runner that runs *on the iPhone* and can see the screen
and send real touches to *any* app, including your installed games. PhonePilot talks to it from your
computer (`--backend iphone`). The iPhone stays in your hand; only the "brain" runs on the PC.

Requirements: iPhone (iOS 16+ with **Developer Mode** on: Settings › Privacy & Security › Developer Mode),
a USB cable, your Apple ID (free is fine — the runner must be re-signed every 7 days), and one of the
two setups below.

## Option A — Mac with Xcode (easiest)

1. `git clone https://github.com/appium/WebDriverAgent` and open `WebDriverAgent.xcodeproj` in Xcode.
2. Select the `WebDriverAgentRunner` scheme, set your Apple ID team (Signing & Capabilities), pick your iPhone.
3. Run: `xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner -destination 'id=<UDID>' test`
   (Xcode also forwards device port 8100 to `localhost:8100` while this runs).
4. Check: open `http://127.0.0.1:8100/status` → JSON with `"ready": true`.

## Option B — Windows / Linux PC without Xcode

1. `pip install pymobiledevice3 tidevice` (or use Sideloadly for the signing/install step).
2. Get a **signed** WebDriverAgent runner IPA: take the WebDriverAgentRunner ipa from an Appium release
   and sign it with your Apple ID (Sideloadly / AltStore on Windows), then install it to the connected
   iPhone; trust the developer certificate in Settings › General › VPN & Device Management.
3. Forward the device's WDA port to the PC: `tidevice wdaproxy -B com.facebook.WebDriverAgentRunner.xctrunner`
   (on newer iOS you may need a tunnel first: `pymobiledevice3 remote tunneld` in another terminal).
4. Check: open `http://127.0.0.1:8100/status` → `"ready": true`. If your port differs use `--iphone-url`.

## Run PhonePilot against the iPhone

```powershell
# DeepSeek deepseek-v4-flash is the default model; put your key in the env var (or pilot.json)
$env:OPENAI_API_KEY = "sk-..."          # your DeepSeek key
python desktop\pilot.py --backend iphone --mode autopilot ^
  --goal "Play the game that is open on my iPhone. Claim free rewards, play the next level, never spend money." ^
  --owner "I am the owner. Never spend money; skip long ads."
```

The loop is the same as every other backend: iPhone screenshot + the app's accessibility tree
(`CLICKABLE ELEMENTS ... centre (x,y)`) → deepseek-v4-flash picks one action → PhonePilot sends the
touch (tap / long press / drag / type / home) → repeat, until you press **F10** or the model says `done`.
To start a game that is not in front: the model presses `home` and taps the game's icon label.

Good to know:
- `key` supports only `home` and `enter` on iPhone (iOS has no back/recents buttons).
- Games drawn purely with SpriteKit/Metal may expose few or no accessibility elements; the model then
  works from the screenshot alone (taps still work anywhere on screen).
- Typing needs a focused text field: the model taps the field first.
- Nothing is installed on the iPhone besides the Apple-signed test runner; no jailbreak needed.
