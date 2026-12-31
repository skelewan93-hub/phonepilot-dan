package com.phonepilot.agent;

import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;

import java.util.ArrayList;
import java.util.List;

/**
 * The in-app setup helper: works out what is still missing for PhonePilot to be fully armed,
 * explains it in one short sentence, and opens the exact settings screen (or field) to fix it.
 */
public final class SetupAssistant {
    private SetupAssistant() {}

    public static final int ACT_NONE = 0;
    public static final int ACT_ACCESSIBILITY = 1;
    public static final int ACT_OVERLAY = 2;
    public static final int ACT_API_KEY = 3;
    public static final int ACT_BATTERY = 4;
    public static final int ACT_FILES = 5;

    public static final class Step {
        public String title = "";
        public String what = "";      // one line spoken to the owner
        public String how = "";       // what the owner must tap
        public boolean ok = true;
        public boolean critical = false;
        public int action = ACT_NONE;
    }

    /** Full checklist; critical steps must be OK for autopilot to work. */
    public static List<Step> checklist(Context ctx, Prefs prefs) {
        List<Step> out = new ArrayList<>();

        Step acc = new Step();
        acc.title = "Accessibility service";
        acc.critical = true;
        acc.action = ACT_ACCESSIBILITY;
        acc.ok = PilotService.instance != null;
        acc.what = acc.ok ? "Accessibility is on." : "Accessibility is off - I need it to see the screen and tap for you.";
        acc.how = "PhonePilot > Accessibility: find PhonePilot and switch it on.";
        out.add(acc);

        Step ov = new Step();
        ov.title = "Display over other apps";
        ov.critical = true;
        ov.action = ACT_OVERLAY;
        ov.ok = Settings.canDrawOverlays(ctx);
        ov.what = ov.ok ? "Overlay permission is on." : "I need 'display over other apps' to show the AI bubble and the Do it / Skip card.";
        ov.how = "PhonePilot > Display over other apps: allow it.";
        out.add(ov);

        Step key = new Step();
        key.title = "AI model key";
        key.critical = true;
        key.action = ACT_API_KEY;
        key.ok = prefs.apiKey() != null && !prefs.apiKey().trim().isEmpty();
        key.what = key.ok ? "The AI model key is saved." : "I have no AI key yet - paste your DeepSeek key so I can think.";
        key.how = "Paste your API key (DeepSeek key; the default model is deepseek-v4-flash).";
        out.add(key);

        Step bat = new Step();
        bat.title = "Battery optimisation";
        bat.critical = false;
        bat.action = ACT_BATTERY;
        bat.ok = true;
        if (Build.VERSION.SDK_INT >= 23) {
            try {
                PowerManager pm = (PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
                bat.ok = pm != null && pm.isIgnoringBatteryOptimizations(ctx.getPackageName());
            } catch (Throwable ignored) {}
        }
        bat.what = bat.ok ? "Battery optimisation is already off for PhonePilot." : "Let me ignore battery optimisation so Android doesn't stop me mid-game.";
        bat.how = "Allow PhonePilot to run without battery restrictions.";
        out.add(bat);

        Step files = new Step();
        files.title = "All files access";
        files.critical = false;
        files.action = ACT_FILES;
        files.ok = Cleaner.hasAllFilesAccess(ctx);
        files.what = files.ok ? "All files access is on." : "'All files access' is optional, but it lets me clean junk, broken and duplicate files.";
        files.how = "PhonePilot > All files access: allow it.";
        out.add(files);

        Step cloud = new Step();
        cloud.title = "iPhone / cloud console";
        cloud.critical = false;
        cloud.action = ACT_NONE;
        cloud.ok = prefs.cloudEnabled();
        cloud.what = cloud.ok ? "The cloud console is on." : "The iPhone console is off - tap 'Link my iPhone - automatic' when you want it.";
        cloud.how = "Tap 'Link my iPhone - automatic'.";
        out.add(cloud);

        return out;
    }

    public static Step firstMissing(Context ctx, Prefs prefs) {
        for (Step s : checklist(ctx, prefs)) if (!s.ok && s.critical) return s;
        for (Step s : checklist(ctx, prefs)) if (!s.ok) return s;
        return null;
    }

    public static int missingCritical(Context ctx, Prefs prefs) {
        int n = 0;
        for (Step s : checklist(ctx, prefs)) if (!s.ok && s.critical) n++;
        return n;
    }

    /** One paragraph the phone can read out loud. */
    public static String voiceSummary(Context ctx, Prefs prefs) {
        List<Step> list = checklist(ctx, prefs);
        Step first = firstMissing(ctx, prefs);
        if (first == null) return "You are all set - everything is enabled. Just say 'play' and the name of a game.";
        StringBuilder sb = new StringBuilder();
        int missing = 0;
        for (Step s : list) if (!s.ok) missing++;
        sb.append("You need ").append(missing).append(missing == 1 ? " thing: " : " things: ");
        sb.append(first.what);
        if (first.action == ACT_NONE) sb.append(" ").append(first.how);
        else sb.append(" I am opening the right screen for you.");
        return sb.toString();
    }

    /** Opens the exact screen / system dialog for a step. Caller handles ACT_API_KEY with its own dialog. */
    public static boolean openSetting(Context ctx, Step s) {
        try {
            Intent i = null;
            switch (s.action) {
                case ACT_ACCESSIBILITY:
                    i = new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
                    break;
                case ACT_OVERLAY:
                    i = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + ctx.getPackageName()));
                    break;
                case ACT_FILES:
                    i = new Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + ctx.getPackageName()));
                    break;
                case ACT_BATTERY:
                    i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + ctx.getPackageName()));
                    break;
                default:
                    return false;
            }
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            ctx.startActivity(i);
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    public static String checklistText(Context ctx, Prefs prefs) {
        StringBuilder sb = new StringBuilder();
        for (Step s : checklist(ctx, prefs)) {
            sb.append(s.ok ? "\u2713 " : "\u2717 ").append(s.title).append(s.ok ? "" : "\n     ").append(s.ok ? "" : s.how).append('\n');
        }
        return sb.toString().trim();
    }
}
