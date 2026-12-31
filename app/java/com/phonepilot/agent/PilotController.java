package com.phonepilot.agent;

import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Handler;
import android.os.Looper;
import android.speech.tts.TextToSpeech;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

/**
 * The agent loop. Lives on the main thread; only the HTTP call runs on a worker thread.
 *
 *   step(): foreground check -> screenshot -> prompt -> model -> action
 *   AUTOPILOT: execute immediately. COPILOT: show the action as a card, execute only on "Do it".
 *
 * Tasks: play the game the user opened / general phone assistant / phone care (clean & free space).
 * In autopilot the loop keeps going until the user stops it (Off) or the model reports "done".
 */
public final class PilotController implements OverlayManager.Callbacks {
    public static final int OFF = 0, COPILOT = 1, AUTOPILOT = 2;
    private static final int REMOTE_PORT = 8765;

    private static final int HISTORY_MAX = 14;
    private static final int SHOT_MAX_SIDE = 720;
    private static final int SHOT_QUALITY = 62;
    private static final int GRID = 12;

    private static PilotController inst;

    private final Context app;
    private final Prefs prefs;
    private final Handler h = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final OverlayManager overlay;
    private final List<String> history = new ArrayList<>();
    private final List<String> plan = new ArrayList<>();
    private final Runnable tickRunnable = this::step;

    private int mode = OFF;
    private boolean paused = true;
    private String status = "Idle";
    private String activePkg = null;
    private int stepNo = 0;
    private int noChangeRun = 0, errorRun = 0, parseFailRun = 0;
    private int[] lastCells = null;
    private int lastHistoryIdx = -1;
    private Action pending = null;
    private String note = null;
    private int lastPromptTokens = 0, lastCompletionTokens = 0;
    private String webPkgUrl = null;
    private String webPkg = null;
    /** App the owner asked to play by voice/chat ("play <game>") - always allowed in the game task. */
    private String playTargetPkg = null;
    private String lastReply = "";
    private int replySeq = 0;
    private final java.util.List<String> chat = new java.util.ArrayList<>();
    private TextToSpeech tts;
    private boolean ttsReady = false;
    private volatile boolean speaking = false;

    private RemoteServer remoteServer;
    private int remotePort = 0;
    private String remoteError = "";
    private boolean cloudRunning = false;
    private long pairAutoUntil = 0;   // one-click pairing is accepted until this time (3 min after the link button)
    private String linkedNote = "";   // "Linked <time>" after a console was paired
    private String cloudSyncNote = "";
    private final Runnable cloudRunnable = this::cloudTick;

    private PilotController(Context ctx) {
        this.app = ctx;
        this.prefs = new Prefs(ctx);
        this.overlay = new OverlayManager(ctx);
        this.overlay.setCallbacks(this);
        try {
            tts = new TextToSpeech(app, status -> {
                ttsReady = status == TextToSpeech.SUCCESS;
                if (ttsReady) {
                    try { tts.setLanguage(java.util.Locale.US); } catch (Throwable ignored) {}
                    try {
                        tts.setOnUtteranceProgressListener(new android.speech.tts.UtteranceProgressListener() {
                            @Override public void onStart(String id) { speaking = true; }
                            @Override public void onDone(String id) { speaking = false; }
                            @Override public void onError(String id) { speaking = false; }
                        });
                    } catch (Throwable ignored) {}
                }
            });
        } catch (Throwable ignored) {}
        int saved = prefs.mode();
        if (saved == COPILOT || saved == AUTOPILOT) {
            h.postDelayed(() -> { if (mode == OFF) setMode(saved); }, 900);
        }
        if (prefs.cloudEnabled()) {
            pairAutoUntil = System.currentTimeMillis() + 120000L;   // opening the app = a 2-minute acceptance window
            h.postDelayed(this::startCloud, 1400);
        }
    }

    public static synchronized PilotController get(Context ctx) {
        if (inst == null) inst = new PilotController(ctx.getApplicationContext());
        return inst;
    }

    // ---------------------------------------------------------------- public API

    public int getMode() { return mode; }
    public boolean isPaused() { return paused; }
    public String getStatus() { return status; }
    public int getStepNo() { return stepNo; }
    public int getLastPromptTokens() { return lastPromptTokens; }
    public int getLastCompletionTokens() { return lastCompletionTokens; }
    public List<String> getHistory() { return new ArrayList<>(history); }
    public String getLastReply() { return lastReply; }
    public int getReplySeq() { return replySeq; }
    public java.util.List<String> getChat() { return new java.util.ArrayList<>(chat); }
    private void addChat(String line) {
        if (line == null) return;
        chat.add(line);
        while (chat.size() > 40) chat.remove(0);
    }
    // ---------------------------------------------------------------- talk (voice / chat)
    private String runNativeClean() {
        if (!Cleaner.hasAllFilesAccess(app)) {
            return "I need the 'All files access' permission first: open PhonePilot, tap 'Allow all files access', then ask again.";
        }
        Cleaner.Report r = Cleaner.scan(20000);
        long freed = Cleaner.delete(Cleaner.allRemovable(r));
        return Cleaner.summary(r) + " Freed " + Fmt.bytes(freed) + ".";
    }
    private String runSecuritySummary() {
        SecurityScan.Report r = SecurityScan.scan(app);
        StringBuilder sb = new StringBuilder(SecurityScan.summary(r));
        int n = 0;
        for (SecurityScan.Finding f : r.findings) {
            if (f.level >= 2 || f.accessibility) {
                sb.append(" ").append(f.label).append(": ").append(f.reasons.get(0)).append(".");
                if (++n >= 3) break;
            }
        }
        return sb.toString();
    }
    private void reply(String text) {
        if (text == null || text.trim().isEmpty()) return;
        lastReply = text.trim();
        replySeq++;
        addChat("Dan: " + lastReply);
        overlay.setStatus(lastReply);
        speak(lastReply);
    }
    /** Speak + show a message (used by the setup assistant too). */
    public void say(String text) { reply(text); }
    private void speak(String text) {
        if (!ttsReady || tts == null) return;
        try { tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "pilot-" + replySeq); } catch (Throwable ignored) {}
    }
    /** True while Dan is talking out loud (call mode uses this to show "Speaking..." and to allow barge-in). */
    public boolean isSpeaking() { return speaking; }
    /** Stops Dan talking immediately (the owner interrupted him in call mode). */
    public void stopSpeaking() {
        try { if (tts != null) tts.stop(); } catch (Throwable ignored) {}
        speaking = false;
    }
    /** Handles something the owner said or typed: "play Candy Crush", "open Gmail", "clean my phone", "stop", or small talk. */
    public void talk(String text) {
        if (text == null || text.trim().isEmpty()) return;
        addChat("You: " + text.trim());
        final CommandRouter.Command c = CommandRouter.route(text);
        final PilotService svc = PilotService.instance;
        switch (c.type) {
            case CommandRouter.TYPE_STOP:
                playTargetPkg = null;
                setMode(OFF);
                reply("Stopped.");
                return;
            case CommandRouter.TYPE_OPEN_APP: {
                if (svc == null) {
                    reply("Enable the Accessibility service in PhonePilot first, then ask me again.");
                    return;
                }
                if (c.play) {
                    prefs.setTask(PromptBuilder.TASK_GAME);
                    setMode(c.mode >= 0 ? c.mode : AUTOPILOT);
                    if (mode == OFF) {
                        reply("I need the 'display over other apps' permission first - open PhonePilot and grant it.");
                        return;
                    }
                } else if (c.task >= 0) {
                    prefs.setTask(c.task);
                }
                boolean opened = svc.openApp(c.app);
                if (opened && c.play) playTargetPkg = svc.lastOpenedPackage;
                if (!opened) {
                    reply("I couldn't find an app called " + c.app + " on this phone.");
                } else if (c.play) {
                    reply((c.mode == COPILOT ? "Copilot is on. " : "Autopilot is on. ") + "Opening " + c.app + " and taking over.");
                } else {
                    reply("Opening " + c.app + ".");
                }
                return;
            }
            case CommandRouter.TYPE_LINK: {
                startCloud();
                startRemote();
                openPairingWindow();
                reply("Connecting: I opened link mode for the next 10 minutes. On your iPhone open dan dot kaf builder dot net - it connects to me by itself, no code. I am showing the link here too.");
                Intent li = new Intent(app, MainActivity.class);
                li.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
                li.putExtra("link", true);
                app.startActivity(li);
                return;
            }
            case CommandRouter.TYPE_MODE:
                if (c.task >= 0) prefs.setTask(c.task);
                setMode(c.mode >= 0 ? c.mode : AUTOPILOT);
                if (mode == OFF) {
                    reply("I need the 'display over other apps' and Accessibility permissions first - open PhonePilot.");
                    return;
                }
                reply(c.mode == COPILOT ? "Copilot is on. I will suggest each move and wait for your go ahead."
                        : "Autopilot is on. I will play until you tell me to stop.");
                return;
            case CommandRouter.TYPE_GOAL: {
                if (c.task == PromptBuilder.TASK_CARE && (c.text == null || c.text.isEmpty())) {
                    reply("Scanning and cleaning your filesΓÇª");
                    io.execute(() -> {
                        String s = runNativeClean();
                        h.post(() -> reply(s));
                    });
                    return;
                }
                int task = c.task >= 0 ? c.task : PromptBuilder.TASK_PHONE;
                prefs.setTask(task);
                prefs.setGoal(task, c.text.isEmpty() ? Prefs.defaultGoal(task) : c.text);
                setMode(c.mode >= 0 ? c.mode : AUTOPILOT);
                reply("On it: " + c.text);
                return;
            }
            default: {
                String low = c.text.toLowerCase(java.util.Locale.ROOT);
                if (low.contains("call dan") || low.contains("phone call") || low.contains("let's talk") || low.contains("lets talk")
                        || low.contains("talk to me") || low.contains("voice call")) {
                    reply("Calling: opening the live call so we can talk.");
                    Intent ci = new Intent(app, MainActivity.class);
                    ci.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
                    ci.putExtra("call", true);
                    app.startActivity(ci);
                    return;
                }
                if (low.contains("set up") || low.contains("setup") || low.contains("set yourself") || low.contains("permission")
                        || low.contains("what do you need") || low.contains("fix yourself") || low.contains("configure yourself")
                        || low.contains("not working") || low.contains("help me start")) {
                    reply(SetupAssistant.voiceSummary(app, prefs));
                    overlay.hideCard();
                    Intent i = new Intent(app, MainActivity.class);
                    i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
                    i.putExtra("setup", true);
                    app.startActivity(i);
                    return;
                }
                if (low.contains("virus") || low.contains("malware") || low.contains("spyware") || low.contains("spy app")
                        || low.contains("security scan") || low.contains("scan my phone") || low.contains("hacked")
                        || low.contains("antivirus")) {
                    reply("Scanning your appsΓÇª");
                    io.execute(() -> {
                        String s = runSecuritySummary();
                        h.post(() -> reply(s));
                    });
                    return;
                }
                if (prefs.apiKey() == null || prefs.apiKey().trim().isEmpty()) {
                    reply("I have no AI key yet. Tap 'Set me up' (or paste your DeepSeek key in the AI MODEL card) and then talk to me again.");
                    return;
                }
                final String sys = CommandRouter.chatSystemPrompt(prefs.owner(), prefs.memoryForPrompt(1200), status, mode);
                final String us = "The owner says: \"" + c.text + "\"";
                final AgentClient.Config cfg = prefs.config();
                io.execute(() -> {
                    AgentClient.Result r = AgentClient.act(cfg, sys, us, null, false);
                    h.post(() -> {
                        if (!r.ok()) {
                            reply("I couldn't reach my brain just now (" + clip(r.error, 80) + ").");
                            return;
                        }
                        CommandRouter.ChatReply cr = CommandRouter.parseChatReply(r.content);
                        reply(cr.say.isEmpty() ? "Okay." : cr.say);
                        if (!cr.goal.isEmpty()) {
                            prefs.setTask(PromptBuilder.TASK_PHONE);
                            prefs.setGoal(PromptBuilder.TASK_PHONE, cr.goal);
                            setMode(mode == COPILOT ? COPILOT : AUTOPILOT);
                        }
                    });
                });
            }
        }
    }

    public void onServiceReady() {
        if (mode != OFF && !paused) schedule(400);
    }

    public void setMode(int m) {
        h.removeCallbacks(tickRunnable);
        overlay.hideCard();
        pending = null;
        if (m != OFF && !android.provider.Settings.canDrawOverlays(app)) {
            mode = OFF;
            prefs.setMode(OFF);
            status = "Allow \"display over other apps\" first";
            return;
        }
        mode = m;
        prefs.setMode(m);
        if (m == OFF) {
            paused = true;
            overlay.hide();
            setStatus("Off");
            return;
        }
        resetSession();
        paused = false;
        overlay.show();
        overlay.setMode(m);
        overlay.setBubbleColor(m == AUTOPILOT ? OverlayManager.COLOR_AUTOPILOT : OverlayManager.COLOR_COPILOT);
        setStatus(m == AUTOPILOT ? "Autopilot armed" : "Copilot armed");
        schedule(120);
    }

    /** Package that would open the configured web-game link (e.g. Chrome); null when no link is set. */
    private boolean isWebGameBrowser(String pkg) {
        String url = prefs.webUrl();
        if (url == null || url.isEmpty()) return false;
        if (!url.equals(webPkgUrl)) {
            webPkgUrl = url;
            webPkg = null;
            try {
                Intent i = new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(Fmt.normalizeUrl(url)));
                android.content.pm.ResolveInfo ri = app.getPackageManager()
                        .resolveActivity(i, android.content.pm.PackageManager.MATCH_DEFAULT_ONLY);
                if (ri != null && ri.activityInfo != null) webPkg = ri.activityInfo.packageName;
            } catch (Throwable ignored) {}
        }
        return webPkg != null && webPkg.equals(pkg);
    }

    private void resetSession() {
        history.clear();
        plan.clear();
        stepNo = 0;
        noChangeRun = 0;
        errorRun = 0;
        parseFailRun = 0;
        lastCells = null;
        lastHistoryIdx = -1;
        pending = null;
        note = null;
        activePkg = null;
    }

    // ---------------------------------------------------------------- the loop

    private void schedule(int ms) {
        h.removeCallbacks(tickRunnable);
        if (mode == OFF || paused) return;
        h.postDelayed(tickRunnable, Math.max(0, ms));
    }

    private void setStatus(String s) {
        status = s;
        overlay.setStatus(s);
    }

    private void step() {
        if (mode == OFF || paused) return;
        final int task = prefs.task();
        PilotService svc = PilotService.instance;
        if (svc == null) {
            setStatus("Accessibility service is not enabled");
            overlay.setBubbleColor(OverlayManager.COLOR_PAUSED);
            schedule(2000);
            return;
        }
        if (!svc.screenInteractive()) {
            setStatus("Waiting - screen is off or locked");
            overlay.setBubbleColor(OverlayManager.COLOR_IDLE);
            schedule(2000);
            return;
        }
        int limit = prefs.maxSteps();
        if (limit > 0 && stepNo >= limit) {
            pauseWith("Step limit reached (" + stepNo + " steps). Resume to continue.");
            return;
        }
        String pkg = svc.foregroundPackage();
        if (pkg == null) {
            setStatus(task == PromptBuilder.TASK_GAME ? "Waiting for a game to open…" : "Waiting for an app…");
            schedule(1500);
            return;
        }
        if (pkg.equals(app.getPackageName())) {
            setStatus("PhonePilot is in front - switch back to the app or press Home");
            overlay.setBubbleColor(OverlayManager.COLOR_IDLE);
            schedule(1200);
            return;
        }
        boolean blocked = prefs.isBlocked(pkg)
                && !(task == PromptBuilder.TASK_CARE && Prefs.SETTINGS_PKG.equals(pkg));
        boolean isGame = svc.isGame(pkg) || prefs.isExtraGame(pkg)
                || (task == PromptBuilder.TASK_GAME && isWebGameBrowser(pkg))
                || (task == PromptBuilder.TASK_GAME && pkg.equals(playTargetPkg));
        boolean allowed = !blocked && (task != PromptBuilder.TASK_GAME || isGame);
        if (!allowed) {
            if (activePkg != null) resetSession();
            setStatus(blocked ? "Blocked app in front - waiting"
                    : task == PromptBuilder.TASK_GAME ? "Waiting for a game to open…" : "Waiting for an app…");
            overlay.setBubbleColor(OverlayManager.COLOR_IDLE);
            schedule(1500);
            return;
        }
        if (!pkg.equals(activePkg)) {
            resetSession();
            activePkg = pkg;
        }
        setStatus("Looking at the screen…");
        overlay.setBubbleColor(OverlayManager.COLOR_WORK);
        final PilotService fsvc = svc;
        final boolean fIsGame = isGame;
        fsvc.capture((bmp, code, err) -> onCapture(fsvc, task, pkg, fIsGame, bmp, code, err));
    }

    private void onCapture(PilotService svc, int task, String pkg, boolean isGame, Bitmap bmp, int code, String err) {
        if (mode == OFF || paused) return;
        if (code == PilotService.CAPTURE_INTERVAL_SHORT || "interval_short".equals(err)) {
            schedule(350);
            return;
        }
        if (bmp == null) {
            errorRun++;
            if (errorRun >= 3) {
                pauseWith("Can't capture the screen (" + err + "). This app may block screenshots.");
                return;
            }
            setStatus("Screen capture failed (" + err + ") - retrying");
            schedule(700);
            return;
        }
        errorRun = 0;
        int shotW = bmp.getWidth(), shotH = bmp.getHeight();

        int[] cells = screenCells(bmp);
        if (lastCells != null) {
            boolean changed = !screensSimilar(lastCells, cells);
            if (changed) noChangeRun = 0; else noChangeRun++;
            if (lastHistoryIdx >= 0 && lastHistoryIdx < history.size()) {
                history.set(lastHistoryIdx, history.get(lastHistoryIdx) + (changed ? " — screen changed" : " — screen unchanged"));
            }
        }
        lastCells = cells;

        byte[] jpeg = encodeJpeg(bmp, SHOT_MAX_SIDE, SHOT_QUALITY);
        bmp.recycle();
        String ui = svc.uiText(650);

        String sys = PromptBuilder.systemPrompt(task, prefs.owner(), prefs.memoryForPrompt(1800), plan);
        String us = PromptBuilder.userMessage(prefs.goal(task), stepNo + 1, shotW, shotH, pkg, isGame, ui, history, note, noChangeRun);
        note = null;

        setStatus("Thinking…");
        final AgentClient.Config cfg = prefs.config();
        io.execute(() -> {
            AgentClient.Result r = AgentClient.act(cfg, sys, us, jpeg, true);
            h.post(() -> onModel(r));
        });
    }

    private void onModel(AgentClient.Result r) {
        if (mode == OFF || paused) return;
        if (!r.ok()) {
            errorRun++;
            setStatus("Model error: " + clip(r.error, 150));
            overlay.setBubbleColor(OverlayManager.COLOR_PAUSED);
            if (errorRun >= 3) {
                pauseWith("Model keeps failing: " + clip(r.error, 180));
                return;
            }
            schedule(1500);
            return;
        }
        errorRun = 0;
        lastPromptTokens = r.promptTokens;
        lastCompletionTokens = r.completionTokens;

        Action a;
        try {
            a = ActionParser.parse(r.content);
        } catch (Exception e) {
            parseFailRun++;
            note = "Your previous reply was rejected (" + e.getMessage() + "). Reply with exactly one JSON object using only the documented actions.";
            history.add("(step " + (stepNo + 1) + ": invalid reply rejected)");
            trimHistory();
            if (parseFailRun >= 3) {
                pauseWith("The model keeps replying in an invalid format: " + clip(e.getMessage(), 120) + ". Use a vision model that follows JSON instructions.");
                return;
            }
            schedule(200);
            return;
        }
        parseFailRun = 0;
        pending = a;
        if (!a.plan.isEmpty()) {
            plan.clear();
            plan.addAll(a.plan);
        }

        if (mode == COPILOT) {
            overlay.setBubbleColor(OverlayManager.COLOR_COPILOT);
            setStatus("Suggestion ready");
            showActionDot(a);
            StringBuilder body = new StringBuilder();
            if (!a.thought.isEmpty()) body.append(a.thought);
            if (!a.type.equals("done") && !a.type.equals("wait")) {
                if (body.length() > 0) body.append('\n');
                body.append("→ ").append(a.describe());
            }
            overlay.showCard("COPILOT · step " + (stepNo + 1), body.toString(), "Do it", "Skip");
        } else {
            execute(a);
        }
    }

    private void showActionDot(Action a) {
        if (!prefs.showDots() || !a.hasPoint()) return;
        PilotService svc = PilotService.instance;
        if (svc == null) return;
        int[] sz = svc.screenSize();
        overlay.tapDot((float) (a.x / 1000.0 * sz[0]), (float) (a.y / 1000.0 * sz[1]));
    }

    private void execute(Action a) {
        PilotService svc = PilotService.instance;
        if (svc == null) {
            setStatus("Accessibility service lost");
            schedule(1500);
            return;
        }
        int[] sz = svc.screenSize();
        int W = sz[0], H = sz[1];
        stepNo++;
        history.add("step " + stepNo + ": " + a.describe());
        lastHistoryIdx = history.size() - 1;
        trimHistory();
        setStatus("Doing: " + a.describe());
        overlay.setBubbleColor(mode == AUTOPILOT ? OverlayManager.COLOR_AUTOPILOT : OverlayManager.COLOR_COPILOT);
        float x = (float) (a.x / 1000.0 * W), y = (float) (a.y / 1000.0 * H);
        float x2 = (float) (a.x2 / 1000.0 * W), y2 = (float) (a.y2 / 1000.0 * H);

        switch (a.type) {
            case "tap":
                if (prefs.showDots()) overlay.tapDot(x, y);
                svc.tap(x, y, ok -> onActionDone(ok, "tap"));
                break;
            case "long_press":
                if (prefs.showDots()) overlay.tapDot(x, y);
                svc.longPress(x, y, ok -> onActionDone(ok, "long_press"));
                break;
            case "swipe":
                if (prefs.showDots()) overlay.tapDot(x, y);
                svc.swipe(x, y, x2, y2, ok -> onActionDone(ok, "swipe"));
                break;
            case "type":
                onActionDone(svc.inputText(a.text), "type");
                break;
            case "key":
                onActionDone(svc.key(a.key), "key");
                break;
            case "wait":
                schedule((int) a.ms);
                break;
            case "open_app":
                onActionDone(svc.openApp(a.text), "open_app");
                break;
            case "open_url":
                onActionDone(svc.openUrl(a.text), "open_url");
                break;
            case "remember":
                prefs.addMemory(a.text);
                setStatus("Remembered: " + clip(a.text, 80));
                schedule(prefs.delayMs());
                break;
            case "done": {
                String msg = a.message == null || a.message.isEmpty() ? "Task finished" : a.message;
                prefs.addMemory((activePkg == null ? "" : "[" + activePkg + "] ") + msg);
                pauseWith("Done: " + msg);
                break;
            }
            default:
                onActionDone(false, a.type);
        }
    }

    private void onActionDone(boolean ok, String what) {
        if (mode == OFF || paused) return;
        if (ok) {
            errorRun = 0;
            schedule((what.equals("type") || what.equals("key") ? 350 : 150) + prefs.delayMs());
        } else {
            errorRun++;
            if (lastHistoryIdx >= 0 && lastHistoryIdx < history.size()) {
                history.set(lastHistoryIdx, history.get(lastHistoryIdx) + " — FAILED");
            }
            if (errorRun >= 4) {
                pauseWith("Action \"" + what + "\" keeps failing (gesture rejected).");
                return;
            }
            schedule(600);
        }
    }

    private void pauseWith(String msg) {
        paused = true;
        h.removeCallbacks(tickRunnable);
        pending = null;
        setStatus(msg);
        overlay.setBubbleColor(msg.startsWith("Done:") ? OverlayManager.COLOR_AUTOPILOT : OverlayManager.COLOR_PAUSED);
        overlay.showCard(msg.startsWith("Done:") ? "DONE" : "PAUSED", msg, "Resume", "Stop");
    }

    private void resume() {
        if (mode == OFF) return;
        paused = false;
        errorRun = 0;
        parseFailRun = 0;
        noChangeRun = 0;
        pending = null;
        note = null;
        overlay.setBubbleColor(mode == AUTOPILOT ? OverlayManager.COLOR_AUTOPILOT : OverlayManager.COLOR_COPILOT);
        setStatus("Resumed");
        schedule(300);
    }

    private void trimHistory() {
        while (history.size() > HISTORY_MAX) {
            history.remove(0);
            lastHistoryIdx--;
        }
        if (lastHistoryIdx < 0) lastHistoryIdx = -1;
    }

    // ---------------------------------------------------------------- overlay callbacks

    @Override
    public void onPickMode(int m) {
        setMode(m);
    }

    @Override
    public void onTalk() {
        Intent i = new Intent(app, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        i.putExtra("voice", true);
        app.startActivity(i);
    }
    @Override
    public void onOpenApp() {
        Intent i = new Intent(app, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        app.startActivity(i);
    }

    @Override
    public void onCardPrimary() {
        if (mode == OFF) return;
        if (!paused && pending == null) return;
        overlay.hideCard();
        if (paused) {
            resume();
            return;
        }
        Action a = pending;
        pending = null;
        execute(a);
    }

    @Override
    public void onCardSecondary() {
        if (mode == OFF) return;
        if (!paused && pending == null) return;
        overlay.hideCard();
        if (paused) {
            setMode(OFF);
            return;
        }
        history.add("step " + (stepNo + 1) + ": user skipped suggestion " + pending.describe());
        trimHistory();
        note = "The user rejected your last suggestion. Propose a different action.";
        pending = null;
        schedule(120);
    }

    // ---------------------------------------------------------------- remote control (LAN browser / iPhone PWA)

    public String remoteUrl() {
        if (remoteServer == null || !remoteServer.isRunning()) return null;
        String ip = RemoteServer.lanIp();
        if (ip == null) ip = "127.0.0.1";
        return "http://" + ip + ":" + remotePort + "/?k=" + prefs.remoteToken();
    }

    public String remoteError() { return remoteError; }

    public boolean startRemote() {
        if (remoteServer != null && remoteServer.isRunning()) return true;
        try {
            remoteError = "";
            remoteServer = new RemoteServer(REMOTE_PORT, prefs.remoteToken(), readAsset("remote.html"), bridge);
            remoteServer.setIcon(readAssetBytes("icon.png"));
            remotePort = remoteServer.start();
            prefs.setRemoteEnabled(true);
            return true;
        } catch (Exception e) {
            remoteError = e.getClass().getSimpleName() + ": " + e.getMessage();
            remoteServer = null;
            return false;
        }
    }

    public void stopRemote() {
        if (remoteServer != null) {
            remoteServer.stop();
            remoteServer = null;
        }
        prefs.setRemoteEnabled(false);
    }

    // ---------------------------------------------------------------- cloud relay (https://dan.kafbuilder.net, private link code)
    public boolean isCloudRunning() { return cloudRunning; }
    public String getLinkedNote() { return linkedNote; }
    public String getCloudSyncNote() { return cloudSyncNote; }
    public String cloudLink() {
        if (!cloudRunning) return null;
        return prefs.cloudUrl() + "/?k=" + prefs.cloudToken();
    }
    /** Opens a 3-minute window in which a console pressing "Link this device" is accepted without any code. */
    public void openPairingWindow() {
        pairAutoUntil = System.currentTimeMillis() + 600000L;
    }
    public void startCloud() {
        prefs.setCloudEnabled(true);
        cloudRunning = true;
        h.removeCallbacks(cloudRunnable);
        h.post(cloudRunnable);
    }
    public void stopCloud() {
        cloudRunning = false;
        prefs.setCloudEnabled(false);
        h.removeCallbacks(cloudRunnable);
    }
    private void cloudTick() {
        if (!cloudRunning) return;
        final String base = prefs.cloudUrl();
        final String token = prefs.cloudToken();
        final String state = buildStateJson();
        io.execute(() -> {
            String reply = null;
            String failNote = "";
            java.net.HttpURLConnection c = null;
            try {
                c = (java.net.HttpURLConnection) new java.net.URL(base + "/api/agent/sync").openConnection();
                c.setRequestMethod("POST");
                c.setConnectTimeout(8000);
                c.setReadTimeout(15000);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                c.setRequestProperty("X-Pilot-Token", token);
                c.setRequestProperty("User-Agent", "PhonePilotAgent/1.0");
                byte[] body = state.getBytes(java.nio.charset.StandardCharsets.UTF_8);
                c.setFixedLengthStreamingMode(body.length);
                try (java.io.OutputStream os = c.getOutputStream()) { os.write(body); }
                int code = c.getResponseCode();
                java.io.InputStream is = code >= 400 ? c.getErrorStream() : c.getInputStream();
                java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
                if (is != null) {
                    byte[] buf = new byte[4096];
                    int n;
                    while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                    is.close();
                }
                if (code >= 200 && code < 300) reply = new String(bos.toByteArray(), java.nio.charset.StandardCharsets.UTF_8);
                else failNote = "HTTP " + code;
            } catch (Throwable t) {
                failNote = t.getClass().getSimpleName();
            } finally {
                if (c != null) c.disconnect();
            }
            final String r = reply;
            final String fn = failNote;
            h.post(() -> {
                String hhmm = new java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.US).format(new java.util.Date());
                if (r != null) {
                    cloudSyncNote = "Cloud sync \u2713 " + hhmm;
                    runCloudCommands(r);
                } else {
                    cloudSyncNote = "Cloud sync \u2717 " + hhmm + " (" + clip(fn.isEmpty() ? "no answer" : fn, 40) + ") - retrying";
                }
                if (cloudRunning) {
                    checkPairRequests();
                    h.removeCallbacks(cloudRunnable);
                    h.postDelayed(cloudRunnable, 1500);
                }
            });
        });
    }
    /** While the pairing window is open, accept any console that pressed "Link this device". */
    private void checkPairRequests() {
        if (!cloudRunning || System.currentTimeMillis() > pairAutoUntil) return;
        final String base = prefs.cloudUrl();
        final String token = prefs.cloudToken();
        io.execute(() -> {
            try {
                java.net.HttpURLConnection c = (java.net.HttpURLConnection) new java.net.URL(base + "/api/pair/pending").openConnection();
                c.setRequestMethod("GET");
                c.setConnectTimeout(8000);
                c.setReadTimeout(12000);
                c.setRequestProperty("X-Pilot-Token", token);
                c.setRequestProperty("User-Agent", "PhonePilotAgent/1.0");
                int code = c.getResponseCode();
                String body = "";
                if (code == 200) {
                    java.io.InputStream is = c.getInputStream();
                    java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
                    byte[] buf = new byte[2048];
                    int n;
                    while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                    is.close();
                    body = new String(bos.toByteArray(), java.nio.charset.StandardCharsets.UTF_8);
                }
                c.disconnect();
                if (code != 200) return;
                Object o = MiniJson.parse(body);
                if (!(o instanceof Map)) return;
                Object pids = ((Map<?, ?>) o).get("pids");
                if (!(pids instanceof java.util.List)) return;
                for (Object pid : (java.util.List<?>) pids) {
                    String decision = "{\"pid\":\"" + String.valueOf(pid) + "\",\"allow\":true}";
                    java.net.HttpURLConnection d = (java.net.HttpURLConnection) new java.net.URL(base + "/api/pair/decide").openConnection();
                    d.setRequestMethod("POST");
                    d.setDoOutput(true);
                    d.setConnectTimeout(8000);
                    d.setReadTimeout(12000);
                    d.setRequestProperty("Content-Type", "application/json");
                    d.setRequestProperty("X-Pilot-Token", token);
                    d.setRequestProperty("User-Agent", "PhonePilotAgent/1.0");
                    byte[] bb = decision.getBytes(java.nio.charset.StandardCharsets.UTF_8);
                    d.setFixedLengthStreamingMode(bb.length);
                    try (java.io.OutputStream os = d.getOutputStream()) { os.write(bb); }
                    int dc = d.getResponseCode();
                    d.disconnect();
                    if (dc == 200) {
                        pairAutoUntil = 0;   // one console per window
                        h.post(() -> {
                            linkedNote = "Linked \u2713 " + new java.text.SimpleDateFormat("HH:mm", java.util.Locale.US).format(new java.util.Date());
                            reply("Linked: the new device is connected and can control me now.");
                        });
                    }
                }
            } catch (Throwable ignored) {}
        });
    }
    private void runCloudCommands(String json) {
        try {
            Object o = MiniJson.parse(json);
            if (!(o instanceof Map)) return;
            Object cmds = ((Map<?, ?>) o).get("commands");
            if (!(cmds instanceof java.util.List)) return;
            for (Object c : (java.util.List<?>) cmds) {
                if (!(c instanceof Map)) continue;
                Map<?, ?> mm = (Map<?, ?>) c;
                Object cmd = mm.get("cmd");
                Object body = mm.get("body");
                if (cmd != null) handleRemoteCommand(String.valueOf(cmd), body == null ? "{}" : String.valueOf(body));
            }
        } catch (Throwable ignored) {}
    }
    private String readAsset(String name) {
        byte[] b = readAssetBytes(name);
        return b == null ? "<html><body><h1>PhonePilot remote</h1><p>UI asset missing.</p></body></html>"
                : new String(b, StandardCharsets.UTF_8);
    }

    private byte[] readAssetBytes(String name) {
        try (InputStream is = app.getAssets().open(name)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toByteArray();
        } catch (Exception e) {
            return null;
        }
    }

    private final RemoteServer.Bridge bridge = new RemoteServer.Bridge() {
        @Override
        public String stateJson() {
            return onMainSync(PilotController.this::buildStateJson);
        }

        @Override
        public void command(String cmd, String body) {
            h.post(() -> handleRemoteCommand(cmd, body));
        }
    };

    private String onMainSync(Supplier<String> supplier) {
        if (Looper.myLooper() == Looper.getMainLooper()) return supplier.get();
        final String[] out = new String[1];
        CountDownLatch latch = new CountDownLatch(1);
        h.post(() -> {
            try { out[0] = supplier.get(); } finally { latch.countDown(); }
        });
        try { latch.await(2, TimeUnit.SECONDS); } catch (InterruptedException ignored) {}
        return out[0] == null ? "{}" : out[0];
    }

    private String buildStateJson() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("mode", mode);
        m.put("paused", paused);
        m.put("status", status);
        m.put("step", stepNo);
        int task = prefs.task();
        m.put("task", task);
        m.put("goal", prefs.goal(task));
        String awaiting = null;
        if (paused && mode != OFF) awaiting = "paused";
        else if (pending != null && mode == COPILOT) awaiting = "suggestion";
        m.put("awaiting", awaiting);
        m.put("thought", pending == null ? "" : pending.thought);
        m.put("action", pending == null ? "" : pending.describe());
        m.put("history", new ArrayList<>(history));
        m.put("promptTokens", lastPromptTokens);
        m.put("completionTokens", lastCompletionTokens);
        long[] st = Storage.info();
        m.put("freeBytes", st[0]);
        m.put("totalBytes", st[1]);
        m.put("freeText", Fmt.bytes(st[0]));
        m.put("totalText", Fmt.bytes(st[1]));
        m.put("remote", remoteUrl());
        m.put("reply", lastReply);
        m.put("replySeq", replySeq);
        m.put("chat", new java.util.ArrayList<>(chat));
        return MiniJson.stringify(m);
    }

    private void handleRemoteCommand(String cmd, String body) {
        try {
            if ("mode".equals(cmd)) {
                Map<?, ?> m = (Map<?, ?>) MiniJson.parse(body);
                Object v = m.get("mode");
                if (v instanceof Number) {
                    int mm = ((Number) v).intValue();
                    if (mm >= OFF && mm <= AUTOPILOT) setMode(mm);
                }
            } else if ("goal".equals(cmd)) {
                Map<?, ?> m = (Map<?, ?>) MiniJson.parse(body);
                int task = prefs.task();
                Object t = m.get("task");
                if (t instanceof Number) task = ((Number) t).intValue();
                if (task < 0 || task > PromptBuilder.TASK_TRADE) task = PromptBuilder.TASK_GAME;
                Object g = m.get("goal");
                prefs.setTask(task);
                if (g != null) prefs.setGoal(task, String.valueOf(g));
                if (mode != OFF) setMode(mode);
            } else if ("talk".equals(cmd)) {
                Map<?, ?> m = (Map<?, ?>) MiniJson.parse(body);
                Object text = m.get("text");
                if (text != null) talk(String.valueOf(text));
            } else if ("card".equals(cmd)) {
                Map<?, ?> m = (Map<?, ?>) MiniJson.parse(body);
                String choice = String.valueOf(m.get("choice"));
                if ("primary".equals(choice)) onCardPrimary();
                else if ("secondary".equals(choice)) onCardSecondary();
            }
        } catch (Exception ignored) {}
    }

    // ---------------------------------------------------------------- image helpers

    private static byte[] encodeJpeg(Bitmap bmp, int maxSide, int quality) {
        int w = bmp.getWidth(), h = bmp.getHeight();
        float scale = Math.min(1f, maxSide / (float) Math.max(w, h));
        Bitmap src = bmp;
        if (scale < 1f) {
            src = Bitmap.createScaledBitmap(bmp, Math.max(1, Math.round(w * scale)), Math.max(1, Math.round(h * scale)), true);
        }
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        src.compress(Bitmap.CompressFormat.JPEG, quality, bos);
        if (src != bmp) src.recycle();
        return bos.toByteArray();
    }

    private static int[] screenCells(Bitmap bmp) {
        Bitmap s = Bitmap.createScaledBitmap(bmp, GRID, GRID, true);
        int[] out = new int[GRID * GRID];
        for (int y = 0; y < GRID; y++) {
            for (int x = 0; x < GRID; x++) {
                int c = s.getPixel(x, y);
                int r = (c >> 16) & 0xff, g = (c >> 8) & 0xff, b = c & 0xff;
                out[y * GRID + x] = (r * 3 + g * 6 + b) / 10;
            }
        }
        if (s != bmp) s.recycle();
        return out;
    }

    private static boolean screensSimilar(int[] a, int[] b) {
        if (a == null || b == null || a.length != b.length) return false;
        int diff = 0;
        for (int i = 0; i < a.length; i++) diff += Math.abs(a[i] - b[i]);
        return diff / (double) a.length < 1.5;
    }

    private static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ').trim();
        return s.length() <= n ? s : s.substring(0, n) + "…";
    }
}
