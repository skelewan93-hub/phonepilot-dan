package com.phonepilot.agent;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.speech.RecognitionListener;
import android.speech.SpeechRecognizer;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.speech.RecognizerIntent;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.EditText;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.util.List;

public class MainActivity extends Activity {
    private static final String[] PROVIDER_NAMES = {
            "DeepSeek (deepseek-v4-flash) - default",
            "OpenAI (gpt-4o-mini)",
            "Google Gemini (gemini-2.5-flash)",
            "OpenRouter (google/gemini-2.5-flash)",
            "Custom (any OpenAI-compatible vision model)"
    };
    private static final String[][] PRESETS = {
            {"https://api.deepseek.com", "deepseek-v4-flash"},
            {"https://api.openai.com/v1", "gpt-4o-mini"},
            {"https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"},
            {"https://openrouter.ai/api/v1", "google/gemini-2.5-flash"},
            {null, null}
    };
    private static final String[] TASK_NAMES = {
            "Play the game I open",
            "Phone assistant - my goal in any app",
            "Phone care - clean & free space",
            "Trade - my broker account (copilot / autopilot)"
    };

    private Prefs prefs;
    private static final int REQ_VOICE = 41;
    private EditText etTalk;
    private LinearLayout chatBox;
    private android.widget.ScrollView chatScroll;
    private String lastChatKey = "";
    private EditText etVtKey;
    private TextView tvCareReport;
    private static final int REQ_MIC = 42;
    private SpeechRecognizer sr;
    private boolean callActive = false;
    private Intent srIntent;
    private TextView tvCallStatus;
    private EditText etBase, etModel, etKey, etEffort, etGoal, etWebUrl, etOwner, etGames, etBlocked, etMaxSteps, etDelay;
    private CheckBox cbDots, cbRemote, cbCloud;
    private TextView tvPerms, tvStatus, tvHistory, tvStorage, tvRemote, tvMemory, tvCloud;
    private Button btnCopilot, btnAutopilot, btnOff;
    private Spinner spProvider, spTask;

    private final Handler h = new Handler(Looper.getMainLooper());
    private final Runnable refresh = new Runnable() {
        @Override public void run() {
            try { refreshUi(); } catch (Throwable t) { /* never let a UI glitch kill the refresh loop */ }
            h.postDelayed(this, 700);
        }
    };
    private boolean spinnerReady = false;
    private int initialProvider = 4;
    private boolean taskReady = false;
    private boolean remoteReady = false;
    private boolean cloudReady = false;
    private boolean setupActive = false;
    private int currentTask = 0;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        prefs = new Prefs(this);

        try {
            TextView ver = findViewById(R.id.tvVer);
            ver.setText("PhonePilot " + BuildInfo.VERSION + "\nbuilt " + BuildInfo.BUILT + "\ntap to update");
            ver.setOnClickListener(v -> {
                try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("https://dan.kafbuilder.net/app.apk"))); } catch (Exception ignored) {}
            });
        } catch (Throwable ignored) {}
        etBase = findViewById(R.id.etBase);
        etModel = findViewById(R.id.etModel);
        etKey = findViewById(R.id.etKey);
        etEffort = findViewById(R.id.etEffort);
        etGoal = findViewById(R.id.etGoal);
        etWebUrl = findViewById(R.id.etWebUrl);
        etOwner = findViewById(R.id.etOwner);
        tvMemory = findViewById(R.id.tvMemory);
        etTalk = findViewById(R.id.etTalk);
        chatBox = findViewById(R.id.chatBox);
        chatScroll = findViewById(R.id.chatScroll);
        etVtKey = findViewById(R.id.etVtKey);
        tvCareReport = findViewById(R.id.tvCareReport);
        findViewById(R.id.btnStorageScan).setOnClickListener(v -> scanStorage());
        findViewById(R.id.btnCleanNow).setOnClickListener(v -> cleanNow());
        findViewById(R.id.btnSecScan).setOnClickListener(v -> securityScan());
        findViewById(R.id.btnVtScan).setOnClickListener(v -> vtCheck());
        findViewById(R.id.btnTalk).setOnClickListener(v -> sendTalk(text(etTalk)));
        tvCallStatus = findViewById(R.id.tvCallStatus);
        findViewById(R.id.btnCall).setOnClickListener(v -> toggleCall());
        findViewById(R.id.btnQuickPlay).setOnClickListener(v -> sendTalk("play the game on screen"));
        findViewById(R.id.btnQuickClean).setOnClickListener(v -> sendTalk("clean my phone"));
        findViewById(R.id.btnQuickScan).setOnClickListener(v -> sendTalk("scan my phone for viruses"));
        findViewById(R.id.btnQuickLink).setOnClickListener(v -> sendTalk("connect my iPhone"));
        findViewById(R.id.btnQuickSetup).setOnClickListener(v -> sendTalk("set yourself up"));
        findViewById(R.id.btnQuickStop).setOnClickListener(v -> sendTalk("stop"));
        findViewById(R.id.btnVoice).setOnClickListener(v -> startVoice());
        etGames = findViewById(R.id.etGames);
        etBlocked = findViewById(R.id.etBlocked);
        etMaxSteps = findViewById(R.id.etMaxSteps);
        etDelay = findViewById(R.id.etDelay);
        cbDots = findViewById(R.id.cbDots);
        cbRemote = findViewById(R.id.cbRemote);
        cbCloud = findViewById(R.id.cbCloud);
        tvCloud = findViewById(R.id.tvCloud);
        tvCloud.setOnClickListener(v -> {
            String link = PilotController.get(this).cloudLink();
            if (link != null) {
                try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(link))); } catch (Exception ignored) {}
            } else {
                PilotController c = PilotController.get(this);
                c.startCloud();
                c.openPairingWindow();
                Toast.makeText(this, "Cloud relay starting - tap again to open the console", Toast.LENGTH_SHORT).show();
            }
        });
        tvPerms = findViewById(R.id.tvPerms);
        tvStatus = findViewById(R.id.tvStatus);
        tvHistory = findViewById(R.id.tvHistory);
        tvStorage = findViewById(R.id.tvStorage);
        tvRemote = findViewById(R.id.tvRemote);
        btnCopilot = findViewById(R.id.btnCopilot);
        btnAutopilot = findViewById(R.id.btnAutopilot);
        btnOff = findViewById(R.id.btnOff);
        spProvider = findViewById(R.id.spProvider);
        spTask = findViewById(R.id.spTask);

        ArrayAdapter<String> taskAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, TASK_NAMES);
        taskAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spTask.setAdapter(taskAdapter);

        ArrayAdapter<String> adapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, PROVIDER_NAMES);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spProvider.setAdapter(adapter);
        spProvider.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                if (!spinnerReady || position == initialProvider) return;
                String[] p = PRESETS[position];
                if (p[0] != null) {
                    etBase.setText(p[0]);
                    etModel.setText(p[1]);
                    initialProvider = position;
                }
            }
            @Override public void onNothingSelected(AdapterView<?> parent) {}
        });

        load();

        spTask.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                if (!taskReady || position == currentTask) return;
                prefs.setGoal(currentTask, text(etGoal));
                currentTask = position;
                prefs.setTask(currentTask);
                etGoal.setText(prefs.goal(currentTask));
                Toast.makeText(MainActivity.this, TASK_NAMES[currentTask], Toast.LENGTH_SHORT).show();
            }
            @Override public void onNothingSelected(AdapterView<?> parent) {}
        });

        findViewById(R.id.btnLinkIphone).setOnClickListener(v -> linkIphone());
        findViewById(R.id.btnSetup).setOnClickListener(v -> { setupActive = true; runSetup(); });
        cbCloud.setOnCheckedChangeListener((buttonView, isChecked) -> {
            if (!cloudReady) return;
            PilotController c = PilotController.get(this);
            if (isChecked) { c.startCloud(); c.openPairingWindow(); } else c.stopCloud();
            h.postDelayed(this::refreshUi, 300);
        });
        cbRemote.setOnCheckedChangeListener((buttonView, isChecked) -> {
            if (!remoteReady) return;
            if (isChecked) {
                if (!PilotController.get(this).startRemote()) {
                    Toast.makeText(this, "Remote failed: " + PilotController.get(this).remoteError(), Toast.LENGTH_LONG).show();
                }
            } else {
                PilotController.get(this).stopRemote();
            }
            refreshUi();
        });

        findViewById(R.id.btnAccessibility).setOnClickListener(v ->
                startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));

        findViewById(R.id.btnOverlay).setOnClickListener(v -> {
            if (!Settings.canDrawOverlays(this)) {
                startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName())));
            }
        });

        findViewById(R.id.btnSave).setOnClickListener(v -> {
            save();
            Toast.makeText(this, "Saved", Toast.LENGTH_SHORT).show();
        });

        if (!prefs.onboarded()) {
            // first launch after install: Dan walks through the setup automatically
            setupActive = true;
            h.postDelayed(this::runSetup, 700);
        }
        btnCopilot.setOnClickListener(v -> startMode(PilotController.COPILOT));
        btnAutopilot.setOnClickListener(v -> startMode(PilotController.AUTOPILOT));
        btnOff.setOnClickListener(v -> PilotController.get(this).setMode(PilotController.OFF));
        findViewById(R.id.btnClearMemory).setOnClickListener(v -> {
            prefs.clearMemory();
            refreshUi();
            Toast.makeText(this, "Memory cleared", Toast.LENGTH_SHORT).show();
        });
    }

    // ---------------------------------------------------------------- setup assistant ("Set me up")
    private void runSetup() {
        save();
        PilotController c = PilotController.get(this);
        SetupAssistant.Step step = SetupAssistant.firstMissing(this, prefs);
        String text = SetupAssistant.checklistText(this, prefs);
        if (step == null) {
            setupActive = false;
            prefs.setOnboarded(true);
            c.say("You are all set - everything is enabled. Just say play and the name of a game.");
            new android.app.AlertDialog.Builder(this)
                    .setTitle("Dan is ready")
                    .setMessage(text + "\n\nSay or type: \"play <game>\", \"clean my phone\", \"scan my phone\".")
                    .setPositiveButton("Close", null)
                    .show();
            return;
        }
        c.say(step.what);
        final SetupAssistant.Step target = step;
        android.app.AlertDialog.Builder b = new android.app.AlertDialog.Builder(this)
                .setTitle("Set me up - " + step.title)
                .setMessage(step.what + "\n\n" + step.how + "\n\n" + text)
                .setPositiveButton(step.action == SetupAssistant.ACT_API_KEY ? "Enter API key" : "Open the setting",
                        (d, w) -> {
                            if (target.action == SetupAssistant.ACT_API_KEY) askApiKey();
                            else SetupAssistant.openSetting(this, target);
                        })
                .setNeutralButton("Check again", (d, w) -> h.postDelayed(this::runSetup, 300))
                .setNegativeButton("Later", (d, w) -> {
                    setupActive = false;
                    prefs.setOnboarded(true);
                });
        b.show();
    }
    private void askApiKey() {
        final EditText input = new EditText(this);
        input.setHint("Paste your DeepSeek API key");
        input.setText(prefs.apiKey());
        new android.app.AlertDialog.Builder(this)
                .setTitle("AI model key")
                .setView(input)
                .setPositiveButton("Save", (d, w) -> {
                    String k = input.getText() == null ? "" : input.getText().toString().trim();
                    prefs.setApiKey(k);
                    etKey.setText(k);
                    h.postDelayed(this::runSetup, 300);
                })
                .setNegativeButton("Cancel", null)
                .show();
    }
    // ---------------------------------------------------------------- one-tap iPhone linking
    /** One button: starts the private cloud relay + the LAN server, copies the link and offers to share it. */
    private void linkIphone() {
        save();
        final PilotController c = PilotController.get(this);
        c.startCloud();
        c.openPairingWindow();
        boolean lan = c.startRemote();
        h.postDelayed(() -> {
            String cloud = c.cloudLink();
            String local = c.remoteUrl();
            String link = cloud != null ? cloud : (lan ? local : null);
            if (link == null) {
                Toast.makeText(this, "Could not start the relay: " + c.remoteError(), Toast.LENGTH_LONG).show();
                return;
            }
            try {
                android.content.ClipboardManager cm = (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
                if (cm != null) cm.setPrimaryClip(android.content.ClipData.newPlainText("PhonePilot link", link));
            } catch (Exception ignored) {}
            StringBuilder msg = new StringBuilder();
            msg.append("Open this link on your iPhone and tap Share > Add to Home Screen:\n\n").append(link);
            msg.append("\n\nIt is linked automatically - the code is inside the link. The link is copied to the clipboard.");
            msg.append("\n\nNo code to type: on the iPhone just open https://dan.kafbuilder.net - it connects by itself for the next 10 minutes (even from the Home Screen icon; it keeps retrying by itself).");
            if (lan && local != null && cloud != null) msg.append("\n\nSame Wi-Fi fallback:\n").append(local);
            msg.append("\n\nKeep PhonePilot open (or playing) on this phone while you use the console.");
            msg.append("\n\nLatest app to install on a phone: https://dan.kafbuilder.net/app.apk");
            final String shareLink = link;
            new android.app.AlertDialog.Builder(this)
                    .setTitle("Link your iPhone")
                    .setMessage(msg.toString())
                    .setPositiveButton("Share link", (d, w) -> {
                        try {
                            Intent s = new Intent(Intent.ACTION_SEND);
                            s.setType("text/plain");
                            s.putExtra(Intent.EXTRA_TEXT, shareLink);
                            startActivity(Intent.createChooser(s, "Send the PhonePilot link to your iPhone"));
                        } catch (Exception ignored) {}
                    })
                    .setNeutralButton("Copy", (d, w) -> Toast.makeText(this, "Link copied", Toast.LENGTH_SHORT).show())
                    .setNegativeButton("Close", null)
                    .show();
            refreshUi();
        }, 1200);
    }
    // ---------------------------------------------------------------- phone cleaner & security
    private void runBg(String first, java.util.concurrent.Callable<String> job) {
        tvCareReport.setText(first);
        new Thread(() -> {
            String out;
            try { out = job.call(); } catch (Throwable t) { out = "Failed: " + t; }
            final String o = out;
            runOnUiThread(() -> tvCareReport.setText(o));
        }).start();
    }
    private void scanStorage() {
        if (!Cleaner.hasAllFilesAccess(this)) {
            runBg("", () -> "Grant 'All files access' to let PhonePilot scan and clean your files, then tap Scan again.");
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:" + getPackageName())));
            } catch (Exception e) {
                Toast.makeText(this, "Grant 'All files access' in Android settings", Toast.LENGTH_LONG).show();
            }
            return;
        }
        runBg("Scanning filesΓÇª", () -> {
            Cleaner.Report r = Cleaner.scan(20000);
            StringBuilder sb = new StringBuilder(Cleaner.summary(r));
            int n = 0;
            for (Cleaner.Item it : Cleaner.allRemovable(r)) {
                if (n++ >= 8) { sb.append("\nΓÇª"); break; }
                sb.append("\n  [").append(it.kind).append("] ").append(it.file.getName()).append("  ").append(Fmt.bytes(it.size));
            }
            return sb.toString();
        });
    }
    private void cleanNow() {
        if (!Cleaner.hasAllFilesAccess(this)) { scanStorage(); return; }
        runBg("CleaningΓÇª", () -> {
            Cleaner.Report r = Cleaner.scan(20000);
            long freed = Cleaner.delete(Cleaner.allRemovable(r));
            return Cleaner.summary(r) + "\nRemoved " + r.removableCount() + " files, freed " + Fmt.bytes(freed) + ".";
        });
    }
    private void securityScan() {
        runBg("Scanning appsΓÇª", () -> {
            SecurityScan.Report r = SecurityScan.scan(this);
            StringBuilder sb = new StringBuilder(SecurityScan.summary(r));
            int n = 0;
            for (SecurityScan.Finding f : r.findings) {
                if (n++ >= 12) { sb.append("\nΓÇª ").append(r.findings.size() - 12).append(" more"); break; }
                sb.append("\n").append(SecurityScan.describe(f));
            }
            return sb.toString();
        });
    }
    private void vtCheck() {
        String key = text(etVtKey);
        if (key.isEmpty()) {
            Toast.makeText(this, "Enter a VirusTotal API key first (free at virustotal.com)", Toast.LENGTH_LONG).show();
            return;
        }
        prefs.setVtKey(key);
        runBg("Checking flagged apps with VirusTotal (free API: about 4 lookups per minute)ΓÇª", () -> {
            SecurityScan.Report r = SecurityScan.scan(this);
            StringBuilder sb = new StringBuilder();
            int checked = 0;
            for (SecurityScan.Finding f : r.findings) {
                if (f.apkPath.isEmpty()) continue;
                if (checked > 0) Thread.sleep(15000);
                String hash = Cleaner.sha256(new java.io.File(f.apkPath));
                if (hash == null) continue;
                VtClient.Verdict v = VtClient.lookup(key, hash, 20);
                f.vt = v.summary();
                checked++;
                sb.append("[").append(SecurityRules.levelName(f.level)).append("] ").append(f.label).append(": ").append(f.vt).append("\n");
                if (v.error != null && (v.error.contains("429") || v.error.toLowerCase().contains("quota"))) {
                    sb.append("(VirusTotal free rate limit reached - try again later)\n");
                    break;
                }
                if (checked >= 8) { sb.append("(stopped after 8 lookups)\n"); break; }
            }
            return checked == 0 ? "Nothing to check." : sb.toString();
        });
    }
    // ---------------------------------------------------------------- talk (voice + chat)
    private void sendTalk(String text) {
        if (text == null || text.trim().isEmpty()) return;
        etTalk.setText("");
        PilotController.get(this).talk(text.trim());
    }
    // ---------------------------------------------------------------- Dan chatbox (bubbles)
    private int dp(float v) { return Math.round(getResources().getDisplayMetrics().density * v); }
    private android.graphics.drawable.GradientDrawable bubble(int color) {
        android.graphics.drawable.GradientDrawable g = new android.graphics.drawable.GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(dp(14));
        return g;
    }
    private void renderChat(java.util.List<String> chat) {
        if (chatBox == null) return;
        chatBox.removeAllViews();
        if (chat.isEmpty()) {
            TextView h = new TextView(this);
            h.setText("Dan is here. Type a message, tap Speak, or press Call Dan for a live voice call.");
            h.setTextColor(0xFFA7F3D0);
            h.setTextSize(13);
            h.setPadding(dp(12), dp(9), dp(12), dp(9));
            h.setBackground(bubble(0xFF143226));
            chatBox.addView(h);
        } else {
            for (int i = 0; i < chat.size(); i++) {
                String line = chat.get(i);
                boolean me = line.startsWith("You:");
                String text = me ? line.substring(4).trim() : (line.startsWith("Dan:") ? line.substring(4).trim() : line);
                TextView tv = new TextView(this);
                tv.setText(text);
                tv.setTextColor(0xFFFFFFFF);
                tv.setTextSize(14);
                tv.setTextIsSelectable(true);
                tv.setPadding(dp(12), dp(9), dp(12), dp(9));
                tv.setBackground(bubble(me ? 0xFF1D4ED8 : 0xFF14532D));
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
                lp.gravity = me ? android.view.Gravity.END : android.view.Gravity.START;
                lp.setMargins(dp(4), dp(3), dp(4), dp(3));
                lp.leftMargin = me ? dp(40) : dp(4);
                lp.rightMargin = me ? dp(4) : dp(40);
                chatBox.addView(tv, lp);
            }
        }
        if (chatScroll != null) {
            chatScroll.post(() -> chatScroll.fullScroll(View.FOCUS_DOWN));
        }
    }
    // ---------------------------------------------------------------- call mode: live voice conversation with Dan
    private void toggleCall() {
        if (callActive) endCall(); else startCall();
    }
    private void startCall() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        if (callActive) return;
        callActive = true;
        ((Button) findViewById(R.id.btnCall)).setText("Hang up");
        tvCallStatus.setText("Connecting to DanΓÇª");
        PilotController.get(this).say("Dan is on the line. Go ahead, I am listening.");
        startRecognizer();
    }
    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_MIC) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) startCall();
            else Toast.makeText(this, "Microphone permission is needed to talk with Dan", Toast.LENGTH_LONG).show();
        }
    }
    private void startRecognizer() {
        try {
            if (sr == null) {
                sr = SpeechRecognizer.createSpeechRecognizer(this);
                sr.setRecognitionListener(new RecognitionListener() {
                    @Override public void onReadyForSpeech(Bundle params) { if (callActive) tvCallStatus.setText("ListeningΓÇª"); }
                    @Override public void onBeginningOfSpeech() { }
                    @Override public void onRmsChanged(float rmsdB) { }
                    @Override public void onBufferReceived(byte[] buffer) { }
                    @Override public void onEndOfSpeech() { }
                    @Override public void onError(int error) {
                        if (!callActive) return;
                        if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                            tvCallStatus.setText("Microphone permission missing");
                            endCall();
                            return;
                        }
                        // silence, no match, busyΓÇª: just listen again - no restriction, like keeping the phone at your ear
                        h.postDelayed(() -> { if (callActive) restartListening(); },
                                error == SpeechRecognizer.ERROR_RECOGNIZER_BUSY ? 700 : 250);
                    }
                    @Override public void onResults(Bundle results) {
                        if (!callActive) return;
                        java.util.ArrayList<String> list = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                        String text = (list != null && !list.isEmpty()) ? list.get(0) : "";
                        handleCallUtterance(text);
                        h.postDelayed(() -> { if (callActive) restartListening(); }, 350);
                    }
                    @Override public void onPartialResults(Bundle partialResults) {
                        if (!callActive) return;
                        java.util.ArrayList<String> list = partialResults.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                        if (list == null || list.isEmpty()) return;
                        String part = list.get(0);
                        if (part == null || part.trim().length() < 2) return;
                        PilotController c = PilotController.get(MainActivity.this);
                        if (c.isSpeaking() && !CommandRouter.isSelfEcho(part, c.getLastReply())) {
                            c.stopSpeaking();   // barge-in: the owner started talking, Dan stops talking
                        }
                    }
                    @Override public void onEvent(int eventType, Bundle params) { }
                });
            }
            if (srIntent == null) {
                srIntent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
                srIntent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
                srIntent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, java.util.Locale.getDefault().toLanguageTag());
                srIntent.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
                srIntent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            }
            sr.startListening(srIntent);
        } catch (Exception e) {
            tvCallStatus.setText("Speech recogniser unavailable: " + e.getMessage());
        }
    }
    private void restartListening() {
        if (!callActive || sr == null) return;
        try { sr.cancel(); } catch (Throwable ignored) {}
        try { sr.startListening(srIntent); } catch (Throwable ignored) {}
    }
    private void handleCallUtterance(String text) {
        String t = text == null ? "" : text.trim();
        if (t.isEmpty()) return;
        PilotController c = PilotController.get(this);
        if (CommandRouter.isSelfEcho(t, c.getLastReply())) return;   // ignore Dan's own voice
        etTalk.setText(t);
        c.talk(t);
    }
    private void endCall() {
        callActive = false;
        try { if (sr != null) { sr.destroy(); sr = null; } } catch (Throwable ignored) {}
        PilotController.get(this).stopSpeaking();
        Button b = findViewById(R.id.btnCall);
        if (b != null) b.setText("Call Dan");
        if (tvCallStatus != null) tvCallStatus.setText("");
        h.post(refresh);
    }
    private void startVoice() {
        try {
            Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, java.util.Locale.getDefault().toLanguageTag());
            i.putExtra(RecognizerIntent.EXTRA_PROMPT, "Speak to PhonePilot...");
            i.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
            startActivityForResult(i, REQ_VOICE);
        } catch (Exception e) {
            Toast.makeText(this, "No speech recogniser on this phone - type instead", Toast.LENGTH_LONG).show();
        }
    }
    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_VOICE && resultCode == RESULT_OK && data != null) {
            java.util.ArrayList<String> results = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
            if (results != null && !results.isEmpty()) {
                etTalk.setText(results.get(0));
                sendTalk(results.get(0));
            }
        }
    }
    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
    }
    private void load() {
        etBase.setText(prefs.baseUrl());
        etModel.setText(prefs.model());
        etKey.setText(prefs.apiKey());
        etEffort.setText(prefs.reasoningEffort());
        etWebUrl.setText(prefs.webUrl());
        etOwner.setText(prefs.owner());
        etVtKey.setText(prefs.vtKey());
        etGames.setText(prefs.extraGames());
        etBlocked.setText(prefs.blocked());
        etMaxSteps.setText(String.valueOf(prefs.maxSteps()));
        etDelay.setText(String.valueOf(prefs.delayMs()));
        cbDots.setChecked(prefs.showDots());

        currentTask = Math.max(0, Math.min(3, prefs.task()));
        spTask.setSelection(currentTask);
        taskReady = true;
        etGoal.setText(prefs.goal(currentTask));

        int sel = 4;
        for (int i = 0; i < PRESETS.length - 1; i++) {
            if (PRESETS[i][0].equalsIgnoreCase(prefs.baseUrl().trim())) sel = i;
        }
        initialProvider = sel;
        spProvider.setSelection(sel);
        spinnerReady = true;

        cbRemote.setChecked(prefs.remoteEnabled());
        remoteReady = true;
        cbCloud.setChecked(prefs.cloudEnabled());
        cloudReady = true;
    }

    private void save() {
        prefs.setBaseUrl(text(etBase));
        prefs.setModel(text(etModel));
        prefs.setApiKey(text(etKey));
        prefs.setReasoningEffort(text(etEffort));
        prefs.setGoal(currentTask, text(etGoal));
        prefs.setTask(currentTask);
        prefs.setWebUrl(text(etWebUrl));
        prefs.setOwner(text(etOwner));
        prefs.setVtKey(text(etVtKey));
        prefs.setExtraGames(text(etGames));
        prefs.setBlocked(text(etBlocked));
        prefs.setShowDots(cbDots.isChecked());
        prefs.setMaxSteps(parseInt(text(etMaxSteps), 0));
        prefs.setDelayMs(parseInt(text(etDelay), 700));
    }

    private void startMode(int mode) {
        save();
        if (PilotService.instance == null) {
            Toast.makeText(this, "Step 1: enable the Accessibility service first", Toast.LENGTH_LONG).show();
            return;
        }
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "Step 2: allow display over other apps first", Toast.LENGTH_LONG).show();
            return;
        }
        PilotController c = PilotController.get(this);
        c.setMode(mode);
        String webUrl = prefs.webUrl();
        if (currentTask == PromptBuilder.TASK_GAME && mode != PilotController.OFF && !webUrl.isEmpty()) {
            try {
                Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(Fmt.normalizeUrl(webUrl)));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
            } catch (Exception ignored) {}
        }
        if (currentTask == PromptBuilder.TASK_CARE && mode != PilotController.OFF) {
            try {
                startActivity(new Intent(Settings.ACTION_INTERNAL_STORAGE_SETTINGS));
            } catch (Exception ignored) {}
        }
        Toast.makeText(this, mode == PilotController.AUTOPILOT ? "Autopilot on - it plays until you press Stop" : "Copilot on - it suggests, you approve", Toast.LENGTH_SHORT).show();
        moveTaskToBack(true);
    }

    @Override
    protected void onResume() {
        super.onResume();
        PilotController c = PilotController.get(this);
        if (prefs.cloudEnabled()) c.openPairingWindow();   // while this screen is in front a console may link itself
        if (prefs.remoteEnabled() && c.remoteUrl() == null) c.startRemote();
        Intent intent = getIntent();
        if (intent != null && intent.getBooleanExtra("voice", false)) {
            intent.removeExtra("voice");
            h.postDelayed(this::startVoice, 250);
        }
        if (intent != null && intent.getBooleanExtra("call", false)) {
            intent.removeExtra("call");
            h.postDelayed(this::startCall, 400);
        }
        if (intent != null && intent.getBooleanExtra("link", false)) {
            intent.removeExtra("link");
            h.postDelayed(this::linkIphone, 350);
        }
        if (intent != null && intent.getBooleanExtra("setup", false)) {
            intent.removeExtra("setup");
            setupActive = true;
            h.postDelayed(this::runSetup, 350);
        } else if (setupActive) {
            h.postDelayed(this::runSetup, 450);
        }
        h.post(refresh);
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (callActive) endCall();     // live call runs while this screen is open
        h.removeCallbacks(refresh);
    }
    @Override
    protected void onDestroy() {
        if (callActive) endCall();
        super.onDestroy();
    }

    private void refreshUi() {
        boolean acc = PilotService.instance != null;
        boolean ov = Settings.canDrawOverlays(this);
        tvPerms.setText((acc ? "\u2713 Accessibility service: ON" : "\u2717 Accessibility service: OFF - tap 1")
                + "\n" + (ov ? "\u2713 Display over other apps: ON" : "\u2717 Display over other apps: OFF - tap 2"));

        PilotController c = PilotController.get(this);
        int mode = c.getMode();
        tvStatus.setText("Mode: " + modeName(mode) + (c.isPaused() && mode != PilotController.OFF ? " (paused)" : "")
                + "\nStatus: " + c.getStatus()
                + "\nSteps: " + c.getStepNo()
                + "   Last tokens: " + c.getLastPromptTokens() + " in / " + c.getLastCompletionTokens() + " out");

        long[] st = Storage.info();
        if (st[1] > 0) {
            int usedPct = (int) Math.round(100.0 * (st[1] - st[0]) / st[1]);
            tvStorage.setText("Free: " + Fmt.bytes(st[0]) + " of " + Fmt.bytes(st[1]) + "  (" + usedPct + "% used)");
        } else {
            tvStorage.setText("Storage info unavailable");
        }

        String cloud = c.cloudLink();
        if (cloud != null) {
            tvCloud.setText("Cloud console - tap to open it (or open this link on the iPhone):\n" + cloud
                    + (c.getLinkedNote().isEmpty() ? "\n(no console linked yet)" : "\n" + c.getLinkedNote())
                    + (c.getCloudSyncNote().isEmpty() ? "" : "\n" + c.getCloudSyncNote()));
        } else {
            tvCloud.setText("Cloud relay off");
        }
        String url = c.remoteUrl();
        if (url != null) {
            tvRemote.setText("Same Wi-Fi console (optional, no code needed - it pairs itself while link mode is open):\n" + url);
        } else if (!c.remoteError().isEmpty()) {
            tvRemote.setText("Remote error: " + c.remoteError());
        } else {
            tvRemote.setText("Remote off");
        }

        String mem = prefs.memory().trim();
        tvMemory.setText(mem.isEmpty() ? "(empty - the agent will learn as it works)" : mem);
        if (callActive && tvCallStatus != null) {
            tvCallStatus.setText(c.isSpeaking() ? "Dan is speakingΓÇª (just talk to interrupt him)"
                    : "ΓùÅ On the call - listeningΓÇª say anything to Dan");
        }
        java.util.List<String> chat = c.getChat();
        String chatKey = chat.size() + ":" + (chat.isEmpty() ? "" : chat.get(chat.size() - 1));
        if (!chatKey.equals(lastChatKey)) {
            lastChatKey = chatKey;
            renderChat(chat);
        }
        List<String> hist = c.getHistory();
        if (hist.isEmpty()) {
            tvHistory.setText("No actions yet.");
        } else {
            StringBuilder sb = new StringBuilder();
            for (String line : hist) sb.append(line).append('\n');
            tvHistory.setText(sb.toString().trim());
        }
        tint(btnCopilot, mode == PilotController.COPILOT);
        tint(btnAutopilot, mode == PilotController.AUTOPILOT);
        tint(btnOff, mode == PilotController.OFF);
    }

    private void tint(Button b, boolean on) {
        float density = getResources().getDisplayMetrics().density;
        GradientDrawable g = new GradientDrawable();
        g.setCornerRadius(8 * density);
        g.setColor(on ? (b == btnAutopilot ? 0xFF27AE60 : b == btnCopilot ? 0xFF2F80ED : 0xFF6B7280) : Color.TRANSPARENT);
        g.setStroke(Math.round(density), 0x55FFFFFF);
        b.setBackground(g);
    }

    private static String modeName(int m) {
        return m == PilotController.COPILOT ? "Copilot" : m == PilotController.AUTOPILOT ? "Autopilot" : "Off";
    }

    private static String text(EditText e) {
        return e.getText() == null ? "" : e.getText().toString().trim();
    }

    private static int parseInt(String s, int def) {
        try { return Integer.parseInt(s.trim()); } catch (Exception e) { return def; }
    }
}
