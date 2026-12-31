package com.phonepilot.agent;

import android.content.Context;
import android.content.SharedPreferences;

import java.security.SecureRandom;

/** App settings stored in SharedPreferences. */
public final class Prefs {
    private static final String FILE = "phonepilot";
    private final SharedPreferences sp;

    public static final String DEF_BASE = "https://api.openai.com/v1";
    public static final String DEF_MODEL = "gpt-4o-mini";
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

    public Prefs(Context ctx) {
        sp = ctx.getApplicationContext().getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    public static String defaultGoal(int task) {
        return task == TASK_CARE ? DEF_GOAL_CARE : task == TASK_PHONE ? DEF_GOAL_PHONE : DEF_GOAL_GAME;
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

    /** 0 = play until the user stops the agent. A positive value pauses after that many steps. */
    public int maxSteps() { return sp.getInt("max_steps", 0); }
    public void setMaxSteps(int v) { sp.edit().putInt("max_steps", Math.max(0, Math.min(5000, v))).apply(); }

    /** Extra pause after every executed action so the UI can settle before the next screenshot. */
    public int delayMs() { return sp.getInt("delay_ms", 700); }
    public void setDelayMs(int v) { sp.edit().putInt("delay_ms", Math.max(100, Math.min(5000, v))).apply(); }

    public int mode() { return sp.getInt("mode", 0); }
    public void setMode(int v) { sp.edit().putInt("mode", v).apply(); }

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

    public AgentClient.Config config() {
        AgentClient.Config c = new AgentClient.Config();
        c.baseUrl = baseUrl();
        c.apiKey = apiKey();
        c.model = model();
        return c;
    }
}
