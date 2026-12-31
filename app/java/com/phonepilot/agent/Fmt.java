package com.phonepilot.agent;

import java.util.Locale;

/** Small formatting helpers (pure Java, unit-tested on the JVM). */
public final class Fmt {
    private Fmt() {}

    public static String bytes(long b) {
        if (b < 0) b = 0;
        if (b < 1024) return b + " B";
        double v = b;
        String[] units = {"KB", "MB", "GB", "TB"};
        int i = -1;
        while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
        return String.format(Locale.US, v >= 100 ? "%.0f %s" : "%.1f %s", v, units[i]);
    }

    /** Adds https:// to scheme-less links ("poki.com/x" -> "https://poki.com/x"). */
    public static String normalizeUrl(String url) {
        if (url == null) return "";
        String u = url.trim();
        if (u.isEmpty()) return "";
        if (!u.contains("://")) u = "https://" + u;
        return u;
    }
}
