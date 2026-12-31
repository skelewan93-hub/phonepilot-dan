package com.phonepilot.agent;

import android.content.Context;
import android.content.SharedPreferences;

import java.security.SecureRandom;

/** App settings stored in SharedPreferences. */
public final class Prefs {
    private static final String FILE = "phonepilot";
    private final SharedPreferences sp;

    public static final String DEF_BASE = "https://api.deepseek.com";
    public static final String DEF_MODEL = "deepseek-v4-flash";
    public static final String DEF_BLOCKED =
            "com.android.vending, com.google.android.apps.walletnfcrel, com.paypal.android.p2pmobile";
    public static final String SETTINGS_PKG = "com.android.settings";

    public static final String DEF_GOAL_GAME =
            "Play this game for me like a skilled player: keep progressing, clear levels, win rounds and claim rewards. "
          + "Do not spend money. Skip or close ads when possible. Keep playing until the game ends or you are truly stuck.";
    public static final String DEF_GOAL_PHONE =
            "Help me with my phone. Read the screen and do the task I described in the app; if nothing else is described, "
          + "check my notifications, battery and storage and tell me anything important.";
    public static final String DEF_GOAL_CARE =
            "Free up storage space on this phone carefully: use Settings > Storage and the phone's own cleanup "
          + "(Free up space / junk and temporary files / clear cached data of apps with large caches). "
          + "Only clear caches and junk - never delete photos, videos, documents, downloads, messages or app data, "
          + "never uninstall apps. Finish on the storage overview and report how much space was freed.";

    private static final int TASK_GAME = 0, TASK_PHONE = 1, TASK_CARE = 2;
    public static final String DEF_GOAL_TRADE =
            "Trade my broker account on my behalf. Follow exactly the instrument, side, size and price written in this goal; "
          + "if something is missing, do not trade and tell me. Use limit orders unless I say market. "
          + "Never transfer money, never use margin, options or leverage, never touch login or bank details. "
          + "Report every order you place.";

    public Prefs(Context ctx) {
        sp = ctx.getApplicationContext().getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    public static String defaultGoal(int task) {
        return task == TASK_CARE ? DEF_GOAL_CARE
                : task == TASK_PHONE ? DEF_GOAL_PHONE
                : task == PromptBuilder.TASK_TRADE ? DEF_GOAL_TRADE : DEF_GOAL_GAME;
    }

    public String baseUrl() { return sp.getString("base_url", DEF_BASE); }
    public void setBaseUrl(String v) { sp.edit().putString("base_url", v.trim()).apply(); }

    public String model() { return sp.getString("model", DEF_MODEL); }
    public void setModel(String v) { sp.edit().putString("model", v.trim()).apply(); }

    public String apiKey() { return sp.getString("api_key", ""); }
    public void setApiKey(String v) { sp.edit().putString("api_key", v.trim()).apply(); }

    public int task() { return sp.getInt("task", PromptBuilder.TASK_GAME); }
    public void setTask(int t) { sp.edit().putInt("task", t).apply(); }

    public String goal(int task) { return sp.getString("goal_" + task, defaultGoal(task)); }
    public void setGoal(int task, String v) { sp.edit().putString("goal_" + task, v).apply(); }

    public String extraGames() { return sp.getString("extra_games", ""); }
    public void setExtraGames(String v) { sp.edit().putString("extra_games", v.trim()).apply(); }

    /** Optional web-game link: opened in the browser and treated as part of the game task. */
    public String webUrl() { return sp.getString("web_url", ""); }
    public void setWebUrl(String v) { sp.edit().putString("web_url", v.trim()).apply(); }

    public String blocked() { return sp.getString("blocked", DEF_BLOCKED); }
    public void setBlocked(String v) { sp.edit().putString("blocked", v.trim()).apply(); }

    public boolean showDots() { return sp.getBoolean("show_dots", true); }
    public void setShowDots(boolean v) { sp.edit().putBoolean("show_dots", v).apply(); }

    /** Who the agent acts for: free-text profile and standing rules ("never spend money", "claim daily rewards"). */
    public String owner() { return sp.getString("owner", ""); }
    public void setOwner(String v) { sp.edit().putString("owner", v.trim()).apply(); }

    /** Long-term memory: one note per line, grown by the "remember" action and session results. */
    public String memory() { return sp.getString("memory", ""); }
    public void setMemory(String v) { sp.edit().putString("memory", v).apply(); }

    public void addMemory(String note) {
        if (note == null) return;
        String line = note.replace('\n', ' ').trim();
        if (line.isEmpty()) return;
        if (line.length() > 200) line = line.substring(0, 200);
        String cur = memory();
        String next = cur.isEmpty() ? "- " + line : cur + "\n- " + line;
        // keep the newest notes only
        String[] lines = next.split("\n");
        if (lines.length > 40) {
            StringBuilder sb = new StringBuilder();
            for (int i = lines.length - 40; i < lines.length; i++) {
                if (sb.length() > 0) sb.append('\n');
                sb.append(lines[i]);
            }
            next = sb.toString();
        }
        setMemory(next);
    }

    /** Newest notes, trimmed to fit the prompt. */
    public String memoryForPrompt(int maxChars) {
        String m = memory().trim();
        if (m.length() <= maxChars) return m;
        String tail = m.substring(m.length() - maxChars);
        int nl = tail.indexOf('\n');
        return nl >= 0 && nl + 1 < tail.length() ? tail.substring(nl + 1) : tail;
    }

    public void clearMemory() { setMemory(""); }

    /** 0 = play until the user stops the agent. A positive value pauses after that many steps. */
    public int maxSteps() { return sp.getInt("max_steps", 0); }
    public void setMaxSteps(int v) { sp.edit().putInt("max_steps", Math.max(0, Math.min(5000, v))).apply(); }

    /** Extra pause after every executed action so the UI can settle before the next screenshot. */
    public int delayMs() { return sp.getInt("delay_ms", 700); }
    public void setDelayMs(int v) { sp.edit().putInt("delay_ms", Math.max(100, Math.min(5000, v))).apply(); }

    /** False until the first-run setup assistant has been shown once (set up right after install). */
    public boolean onboarded() { return sp.getBoolean("onboarded", false); }
    public void setOnboarded(boolean v) { sp.edit().putBoolean("onboarded", v).apply(); }
    public int mode() { return sp.getInt("mode", 0); }
    public void setMode(int v) { sp.edit().putInt("mode", v).apply(); }

    public static final String DEFAULT_CLOUD_URL = "https://pilot.kafbuilder.net";
    public String cloudUrl() { return sp.getString("cloud_url", DEFAULT_CLOUD_URL); }
    public void setCloudUrl(String v) { sp.edit().putString("cloud_url", v.trim()).apply(); }
    public boolean cloudEnabled() { return sp.getBoolean("cloud_enabled", false); }
    public void setCloudEnabled(boolean v) { sp.edit().putBoolean("cloud_enabled", v).apply(); }
    /** Private link code for the hosted relay (12 chars, generated once on this phone). */
    /** Optional VirusTotal API key (virustotal.com, free) used by the app security check. */
    public String vtKey() { return sp.getString("vt_key", ""); }
    public void setVtKey(String v) { sp.edit().putString("vt_key", v.trim()).apply(); }
    public String cloudToken() {
        String t = sp.getString("cloud_token", "");
        if (t.isEmpty()) {
            SecureRandom r = new SecureRandom();
            String abc = "abcdefghijkmnpqrstuvwxyz23456789";
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < 12; i++) sb.append(abc.charAt(r.nextInt(abc.length())));
            t = sb.toString();
            sp.edit().putString("cloud_token", t).apply();
        }
        return t;
    }
    public boolean remoteEnabled() { return sp.getBoolean("remote_enabled", false); }
    public void setRemoteEnabled(boolean v) { sp.edit().putBoolean("remote_enabled", v).apply(); }

    public String remoteToken() {
        String t = sp.getString("remote_token", "");
        if (t.isEmpty()) {
            SecureRandom r = new SecureRandom();
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < 6; i++) sb.append((char) ('0' + r.nextInt(10)));
            t = sb.toString();
            sp.edit().putString("remote_token", t).apply();
        }
        return t;
    }

    public boolean isBlocked(String pkg) {
        if (pkg == null) return false;
        for (String b : blocked().split(",")) {
            if (b.trim().equalsIgnoreCase(pkg)) return true;
        }
        return false;
    }

    public boolean isExtraGame(String pkg) {
        if (pkg == null) return false;
        for (String b : extraGames().split(",")) {
            if (b.trim().equalsIgnoreCase(pkg)) return true;
        }
        return false;
    }

    /** For reasoning models like deepseek-v4-flash: "low" / "medium" / "high" (empty = do not send the field). */
    public String reasoningEffort() { return sp.getString("reasoning_effort", "low"); }
    public void setReasoningEffort(String v) { sp.edit().putString("reasoning_effort", v.trim()).apply(); }
    public AgentClient.Config config() {
        AgentClient.Config c = new AgentClient.Config();
        c.baseUrl = baseUrl();
        c.apiKey = apiKey();
        c.model = model();
        c.reasoningEffort = reasoningEffort();
        return c;
    }
}
