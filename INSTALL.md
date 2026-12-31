# Install PhonePilot
## On your Windows PC (one-time)
Double-click **`Install PhonePilot.bat`** (or run `powershell -ExecutionPolicy Bypass -File install.ps1`).
It checks Python, asks once for your DeepSeek key (saved to `desktop\pilot.json`, stays on this PC),
installs `pymobiledevice3` for the iPhone driver, creates the desktop shortcuts
(**PhonePilot**, **PhonePilot Link iPhone**, **PhonePilot APK folder**) and runs the diagnostics.
## On your Android phone
1. Copy `dist\PhonePilot.apk` to the phone and install it (allow "install unknown apps" for the file manager).
2. Open **PhonePilot** - Dan's **setup assistant starts automatically** after the first launch and walks you
   through: Accessibility service -> display over other apps -> AI key (paste your DeepSeek key) -> battery ->
   optional "All files access". Tap **Open the setting**, flip the switch, come back - it re-checks by itself.
   You can re-run it any time with the **"Set me up - assistant"** button or by saying "Dan, set yourself up".
3. Say or type **"play <name of a game>"** (or "Dan, play Candy Crush") -> Dan opens the installed game and
   plays it on autopilot until you say **"stop"**.
4. **"Link my iPhone - automatic"** gives one link (`https://pilot.kafbuilder.net/?k=...`) for the iPhone
   console (Add to Home Screen) - linked automatically, works anywhere.
5. **Your installed iPhone games**: plug the iPhone into the PC, trust the computer, turn on Developer Mode,
   run the **PhonePilot Link iPhone** shortcut once (WebDriverAgent is bundled in `desktop\wda`; Apple needs
   the one-time Apple-ID signing described in `desktop\WDA_SETUP.md`), then
   `python desktop\pilot.py --backend iphone --mode autopilot --goal "Play <game> on my iPhone"`.
## Everyday use
- Laptop: **PhonePilot** desktop shortcut -> shows diagnostics and examples; or
  `python desktop\pilot.py --mode autopilot --goal "Play this game"` / `--mode copilot` / `--backend browser --url ...`.
- Phone: say **"Dan, play <game>"**, **"clean my phone"**, **"scan my phone for spyware"**,
  **"write a PDF ..." (laptop)**, **"stop"**.
- Diagnostics any time: `python desktop\pilot.py --diagnose`
