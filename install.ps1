param([switch]$Silent)
# PhonePilot - one-time laptop setup.
# Creates the desktop shortcuts, checks Python, writes desktop\pilot.json (asks for your DeepSeek key the
# first time), installs pymobiledevice3 for the iPhone driver, and runs the diagnostics.
$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
Set-Location $root
function Say($m) { Write-Host $m }

Say "=============================================="
Say " PhonePilot setup - Dan (your phone & laptop agent)"
Say "=============================================="

# 1) Python
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Say "[!] Python is not on PATH. Install Python 3.11+ from python.org, then run this setup again."
} else {
    Say "[ok] Python: $($py.Source)"
}

# 2) Config file desktop\pilot.json (DeepSeek key)
$cfg = Join-Path $root "desktop\pilot.json"
if (-not (Test-Path $cfg)) {
    $key = ""
    if (-not $Silent) {
        $key = Read-Host "Paste your DeepSeek API key (leave empty to skip and add it later in the app)"
    }
    if ($key) {
        $tpl = Get-Content (Join-Path $root "desktop\pilot.example.json") -Raw | ConvertFrom-Json
        $tpl.api_key = $key.Trim()
        $tpl | ConvertTo-Json -Depth 5 | Set-Content -Path $cfg -Encoding UTF8
        Say "[ok] Saved your DeepSeek key to desktop\pilot.json (stays on this PC)."
    } else {
        Say "[..] No key yet - desktop\pilot.json will be created on first run of PhonePilot."
    }
} else {
    Say "[ok] desktop\pilot.json already exists."
}

# 3) pymobiledevice3 (only needed for the iPhone games backend)
if ($py) {
    & python -c "import pymobiledevice3" 2>$null
    if ($LASTEXITCODE -ne 0) {
        $uv = Get-Command uv -ErrorAction SilentlyContinue
        if ($uv) {
            & uv pip install --python (& python -c "import sys; print(sys.executable)") pymobiledevice3 2>$null | Out-Null
        } else {
            & python -m pip install --quiet pymobiledevice3 2>$null | Out-Null
        }
        & python -c "import pymobiledevice3"
        if ($LASTEXITCODE -eq 0) { Say "[ok] pymobiledevice3 installed (iPhone WebDriverAgent driver ready)." }
        else { Say "[..] Could not install pymobiledevice3 automatically - only needed for driving the iPhone." }
    } else {
        Say "[ok] pymobiledevice3 present."
    }
}

# 4) Desktop shortcuts
$ws = New-Object -ComObject WScript.Shell
$desk = [Environment]::GetFolderPath('Desktop')
function Shortcut($name, $target, $desc) {
    $lnk = $ws.CreateShortcut((Join-Path $desk $name))
    $lnk.TargetPath = $target
    $lnk.WorkingDirectory = Split-Path $target -Parent
    $lnk.Description = $desc
    $lnk.Save()
}
Shortcut "PhonePilot.lnk" (Join-Path $root "desktop\pilot.bat") "PhonePilot - Dan on your laptop (runs diagnostics / starts the agent)"
Shortcut "PhonePilot Link iPhone.lnk" (Join-Path $root "desktop\link_iphone.bat") "Link and start WebDriverAgent on a USB-connected iPhone"
Shortcut "PhonePilot APK folder.lnk" (Join-Path $root "dist") "The Android app to copy to your phone (PhonePilot.apk)"
Shortcut "PhonePilot Setup.lnk" (Join-Path $root "Install PhonePilot.bat") "Run the PhonePilot setup again (checks, key, shortcuts, diagnostics)"
Say "[ok] Desktop shortcuts created: PhonePilot, PhonePilot Link iPhone, PhonePilot APK folder"

# 5) Diagnostics
if ($py) {
    Say ""
    Say "--- diagnostics ---"
    & python (Join-Path $root "desktop\pilot.py") --diagnose
    Say "-------------------"
}

Say ""
Say "Next steps:"
Say "  1. Copy dist\PhonePilot.apk to your Android phone and install it."
Say "  2. Open PhonePilot on the phone: Dan's setup assistant runs by itself (Accessibility, display over other apps, AI key)."
Say "  3. Say or type:  play <name of a game>     - Dan opens it and plays it on autopilot."
Say "  4. iPhone console: in the app tap 'Link my iPhone - automatic' and open the link on your iPhone."
Say "  5. Your own iPhone games: plug the iPhone in (Trust + Developer Mode), run 'PhonePilot Link iPhone'."
Say ""
if (-not $Silent) { Read-Host "Press Enter to close" | Out-Null }

