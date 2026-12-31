#!/usr/bin/env python3
"""One-stop WebDriverAgent installer / launcher for the iPhone backend.

Comes with the Appium WebDriverAgent runner already unpacked in desktop/wda/:
    desktop/wda/WebDriverAgentRunner-Runner.app     (bundle id com.facebook.WebDriverAgentRunner.xctrunner)

    python wda_setup.py --check      # what is connected / is WDA already answering?
    python wda_setup.py --ipa        # build desktop/wda/WebDriverAgentRunner-Runner.ipa (for signing)
    python wda_setup.py --install    # install the (signed) IPA with pymobiledevice3
    python wda_setup.py --start      # launch the WDA runner on the iPhone + forward port 8100
    python wda_setup.py --auto       # check -> install if needed -> start -> wait until ready
    python wda_setup.py --selftest   # offline test of packaging + status probing

The bundled runner is unsigned: Apple requires it to be signed with *your* Apple ID once
(Sideloadly on Windows: drag the .ipa, enter your Apple ID, Install). After that --install/--start work.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WDA_DIR = os.path.join(HERE, "wda")
APP_BUNDLE = os.path.join(WDA_DIR, "WebDriverAgentRunner-Runner.app")
IPA_PATH = os.path.join(WDA_DIR, "WebDriverAgentRunner-Runner.ipa")
BUNDLE_ID = "com.facebook.WebDriverAgentRunner.xctrunner"
WDA_URL = "http://127.0.0.1:8100"
PYM = [sys.executable, "-m", "pymobiledevice3"]


def _run(args, timeout=120):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except FileNotFoundError:
        return 127, "", "pymobiledevice3 is not installed (pip install pymobiledevice3)"
    except subprocess.TimeoutExpired:
        return -1, "", "timed out"


def have_pymobiledevice3():
    code, out, err = _run(PYM + ["--help"], timeout=60)
    return code == 0


def list_devices():
    """Returns [(udid, name, ios, connection)] from usbmuxd."""
    code, out, err = _run(PYM + ["usbmux", "list"], timeout=60)
    devices = []
    if code == 0:
        try:
            for d in json.loads(out):
                devices.append((d.get("Identifier") or d.get("SerialNumber") or "?",
                                d.get("DeviceName") or "iPhone",
                                d.get("ProductVersion") or "?",
                                "USB" if d.get("ConnectionType") == "USB" else str(d.get("ConnectionType"))))
        except Exception:
            pass
    return devices


def wda_status(url=WDA_URL, timeout=3.0):
    """Returns the /status JSON dict when WDA answers, else None."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/status", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data
    except Exception:
        return None


def build_ipa():
    """Zips the bundled .app into an .ipa (Payload/WebDriverAgentRunner-Runner.app/...)."""
    if not os.path.isdir(APP_BUNDLE):
        raise SystemExit("bundled runner missing: " + APP_BUNDLE)
    if os.path.exists(IPA_PATH):
        os.remove(IPA_PATH)
    with zipfile.ZipFile(IPA_PATH, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(APP_BUNDLE):
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, WDA_DIR)
                z.write(full, os.path.join("Payload", rel).replace("\\", "/"))
    return IPA_PATH


def cmd_check():
    print("phone pilot WDA check")
    if not have_pymobiledevice3():
        print("  ! pymobiledevice3 not installed -> python -m pip install pymobiledevice3 (or: uv pip install pymobiledevice3)")
        return 1
    devices = list_devices()
    if not devices:
        print("  iPhone: NOT connected - plug it in with a USB data cable, unlock it and tap Trust This Computer")
    for udid, name, ios, conn in devices:
        print(f"  iPhone: {name} (iOS {ios}, {conn})  udid {udid}")
    st = wda_status()
    if st is not None:
        print("  WebDriverAgent: READY at " + WDA_URL)
    else:
        print("  WebDriverAgent: not answering on " + WDA_URL)
    rb = os.path.join(WDA_DIR, "WebDriverAgentRunner-Runner.app")
    print("  bundled runner:", "present" if os.path.isdir(rb) else "MISSING", "->", rb)
    print("  runner ipa   :", "present" if os.path.exists(IPA_PATH) else "not built yet (run --ipa)")
    return 0 if devices and st is not None else (2 if devices else 1)


def print_signing_help():
    print("""
Sign the runner once with your Apple ID (free account is fine, valid 7 days):
  1. python wda_setup.py --ipa          -> creates desktop\\wda\\WebDriverAgentRunner-Runner.ipa
  2. Install Sideloadly (sideloadly.io) and open it.
  3. Drag WebDriverAgentRunner-Runner.ipa into Sideloadly, enter your Apple ID, press Start.
  4. On the iPhone: Settings > General > VPN & Device Management -> trust your developer certificate.
  5. On the iPhone: Settings > Privacy & Security -> Developer Mode -> ON (the phone reboots).
  6. Back here: python wda_setup.py --auto
On a Mac you can skip Sideloadly and use Xcode: open appium/WebDriverAgent, set your team, run xcodebuild.""")


def cmd_ipa():
    path = build_ipa()
    print("built", path, "(%d KB)" % (os.path.getsize(path) // 1024))
    print("Next: sign + install it with Sideloadly, then run: python wda_setup.py --auto")
    return 0


def cmd_install(ipa=None):
    ipa = ipa or IPA_PATH
    if not os.path.exists(ipa):
        build_ipa()
    code, out, err = _run(PYM + ["apps", "install", ipa], timeout=300)
    text = (out + "\n" + err).strip()
    print(text[-1200:] if text else f"exit {code}")
    if code != 0 and any(k in text.lower() for k in ("provision", "sign", "entitle", "application-identifier", "invalid")):
        print("! Apple refused the runner signature -> sign the IPA with your Apple ID first:")
        print_signing_help()
        return 3
    return code


def _spawn(args):
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cmd_start(wait=90):
    devices = list_devices()
    udid = devices[0][0] if devices else None
    print("starting WebDriverAgent runner", BUNDLE_ID, "on", udid or "(default device)")
    runner = _spawn(PYM + ["developer", "dvt", "xcuitest", BUNDLE_ID])
    fwd_cmd = PYM + ["usbmux", "forward", "8100", "8100", "-d"]
    if udid:
        fwd_cmd += ["--udid", udid]
    fwd = _spawn(fwd_cmd)
    deadline = time.time() + wait
    while time.time() < deadline:
        st = wda_status()
        if st is not None:
            print("WebDriverAgent is READY at", WDA_URL)
            print("now run:  python pilot.py --backend iphone --mode autopilot --goal \"Play the game on my iPhone\"")
            print("(keep this shell's runner/forwarder processes alive: runner pid %d, forward pid %d)" % (runner.pid, fwd.pid))
            return 0
        time.sleep(1.5)
    print("WebDriverAgent did not answer in %ds." % wait)
    print(" - is the runner installed and signed? (python wda_setup.py --install)")
    print(" - is Developer Mode ON and the phone unlocked?")
    print(" - iOS < 17 needs the developer image: python -m pymobiledevice3 mounter auto-mount")
    return 4


def cmd_auto():
    print("== PhonePilot iPhone setup (bundled WebDriverAgent) ==")
    if wda_status() is not None:
        print("WebDriverAgent already READY at", WDA_URL)
        return 0
    devices = list_devices()
    if not devices:
        print("No iPhone on USB. Plug it in, unlock, tap 'Trust This Computer', then run this again.")
        return 1
    print("iPhone:", devices[0][1], "iOS", devices[0][2])
    code = cmd_install()
    if code != 0:
        print_signing_help()
        return code
    return cmd_start()


def selftest():
    ok = True
    ipa = build_ipa()
    with zipfile.ZipFile(ipa) as z:
        names = z.namelist()
    ok = ok and "Payload/WebDriverAgentRunner-Runner.app/Info.plist" in names and len(names) > 5
    print("ipa:", os.path.getsize(ipa) // 1024, "KB,", len(names), "entries, payload ok:", ok)
    print("wda_status on a closed port ->", wda_status("http://127.0.0.1:9", timeout=1))
    ok = ok and wda_status("http://127.0.0.1:9", timeout=1) is None
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            data = json.dumps({"value": {"ready": True, "message": "selftest"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    st = wda_status("http://127.0.0.1:%d" % srv.server_address[1])
    srv.shutdown()
    ok = ok and st is not None and st["value"]["ready"] is True
    print("wda_status on a stub server ->", st)
    print("WDA-SETUP SELFTEST", "OK" if ok else "FAILED")
    return 0 if ok else 1


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if "--ipa" in argv:
        return cmd_ipa()
    if "--install" in argv:
        return cmd_install()
    if "--start" in argv:
        return cmd_start()
    if "--check" in argv:
        return cmd_check()
    return cmd_auto()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
