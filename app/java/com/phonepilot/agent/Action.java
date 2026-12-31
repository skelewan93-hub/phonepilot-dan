package com.phonepilot.agent;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** One normalized phone action produced by the model. Coordinates are 0..1000 over the screenshot. */
public final class Action {
    public static final Set<String> TYPES = new HashSet<>(Arrays.asList(
            "tap", "long_press", "swipe", "type", "key", "wait", "open_app", "open_url", "remember", "done"));
    public static final Set<String> KEYS = new HashSet<>(Arrays.asList(
            "back", "home", "recents", "enter", "notifications"));

    public String type = "";
    public double x = -1, y = -1, x2 = -1, y2 = -1;
    public String text = "";
    public String key = "";
    public long ms = 1000;
    public String message = "";
    public String thought = "";
    /** Optional plan the model carries from turn to turn ("[]" / empty = keep the previous one). */
    public final List<String> plan = new ArrayList<>();

    public boolean hasPoint() {
        return x >= 0 && y >= 0;
    }

    /** Human readable one-liner used in the prompt history and the copilot card. */
    public String describe() {
        switch (type) {
            case "tap": return "tap(" + Math.round(x) + "," + Math.round(y) + ")";
            case "long_press": return "long_press(" + Math.round(x) + "," + Math.round(y) + ")";
            case "swipe": return "swipe(" + Math.round(x) + "," + Math.round(y) + " -> " + Math.round(x2) + "," + Math.round(y2) + ")";
            case "type": return "type(\"" + clip(text, 80) + "\")";
            case "key": return "key(" + key + ")";
            case "wait": return "wait(" + ms + "ms)";
            case "remember": return "remember(\"" + clip(text, 120) + "\")";
            case "open_app": return "open_app(\"" + clip(text, 60) + "\")";
            case "open_url": return "open_url(\"" + clip(text, 120) + "\")";
            case "done": return "done(\"" + clip(message, 120) + "\")";
            default: return type;
        }
    }

    private static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ').trim();
        return s.length() <= n ? s : s.substring(0, n) + "…";
    }
}
