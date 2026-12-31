package com.phonepilot.agent;

import java.util.Locale;

/**
 * Pure heuristics used by the phone cleaner and the security scan (no Android imports, unit-tested on the JVM):
 * junk / broken-file classification, suspicious package names (stalkerware families) and risky permission combos.
 */
public final class SecurityRules {
    private SecurityRules() {}

    // Known stalkerware / spy-app family keywords (package name or label containing them is flagged).
    private static final String[] SPY_WORDS = {
            "mspy", "flexispy", "cocospy", "hoverwatch", "kidsguard", "umobix", "eyezy", "phonespector",
            "copy9", "minspy", "spyic", "neatspy", "spystealth", "thetruthspy", "fonemonitor", "xnspy", "spyzie",
            "spyware", "stalkerware", "keylog", "spyapp", "spytracker", "mobiletrack", "phonetracker",
            "hiddencam", "secretrecorder", "callrecorderhidden"
    };
    // Loose words that are suspicious only in the package name (not in labels: "spy" appears in games).
    private static final String[] LOOSE_SPY_WORDS = {"spy", "stalker", "stealth", "tracker", "hidden"};

    private static final String[] JUNK_EXT = {
            ".tmp", ".temp", ".log", ".bak", ".old", ".part", ".crdownload", ".download", ".dmp", ".chk",
            ".thumbnails", ".thumbs.db", ".ds_store", ".nomedia.bak", ".lock"
    };

    public static boolean isSpyFamilyName(String pkgOrLabel) {
        if (pkgOrLabel == null) return false;
        String s = pkgOrLabel.toLowerCase(Locale.ROOT);
        for (String w : SPY_WORDS) if (s.contains(w)) return true;
        return false;
    }

    public static boolean isSuspiciousPackageName(String pkg) {
        if (pkg == null) return false;
        String s = pkg.toLowerCase(Locale.ROOT);
        if (isSpyFamilyName(s)) return true;
        for (String w : LOOSE_SPY_WORDS) if (s.contains(w)) return true;
        return false;
    }

    /** 0 = low, 1 = medium, 2 = high. Heuristic only - a hint for the owner, never an accusation. */
    public static int riskLevel(String pkg, String label, boolean fromStore, String[] dangerousPerms) {
        if (isSpyFamilyName(pkg) || isSpyFamilyName(label)) return 2;   // known stalkerware family -> high
        int score = 0;
        if (isSuspiciousPackageName(pkg)) score += 1;
        if (!fromStore) score += 1;
        int combo = 0;
        boolean sms = false, audio = false, contacts = false, net = false, admin = false, accessibility = false;
        if (dangerousPerms != null) {
            for (String p : dangerousPerms) {
                if (p == null) continue;
                if (p.endsWith("RECEIVE_SMS") || p.endsWith("READ_SMS") || p.endsWith("SEND_SMS")) { sms = true; combo++; }
                else if (p.endsWith("RECORD_AUDIO")) { audio = true; combo++; }
                else if (p.endsWith("READ_CONTACTS")) { contacts = true; combo++; }
                else if (p.endsWith("INTERNET")) net = true;
                else if (p.endsWith("BIND_DEVICE_ADMIN")) admin = true;
                else if (p.endsWith("BIND_ACCESSIBILITY_SERVICE")) accessibility = true;
            }
        }
        if (sms && net) score += 2;
        if (sms && audio && net) score += 1;
        if (sms && audio && contacts && net) score += 1;
        if (admin) score += 1;
        if (accessibility) score += 1;
        if (score >= 5) return 2;
        if (score >= 2) return 1;
        return 0;
    }

    public static String levelName(int level) {
        return level == 2 ? "HIGH" : level == 1 ? "MEDIUM" : "low";
    }

    public static boolean isJunkName(String fileName) {
        if (fileName == null) return false;
        String s = fileName.toLowerCase(Locale.ROOT);
        for (String ext : JUNK_EXT) if (s.endsWith(ext)) return true;
        return s.startsWith("~$") || s.startsWith(".~lock") || s.endsWith("~") || s.equals("thumbs.db");
    }

    /** "junk", "broken" or "" for a regular file based on its name/size and first bytes. */
    public static String classify(String fileName, long size, byte[] head) {
        if (fileName == null) return "";
        String s = fileName.toLowerCase(Locale.ROOT);
        if (size <= 0) return "junk";                      // empty file
        if (isJunkName(s)) return "junk";
        if (s.endsWith(".jpg") || s.endsWith(".jpeg")) return isJpeg(head) ? "" : "broken";
        if (s.endsWith(".png")) return isPng(head) ? "" : "broken";
        if (s.endsWith(".gif")) return startsWith(head, "GIF8") ? "" : "broken";
        if (s.endsWith(".pdf")) return startsWith(head, "%PDF") ? "" : "broken";
        if (s.endsWith(".zip") || s.endsWith(".apk") || s.endsWith(".docx") || s.endsWith(".xlsx")) {
            return startsWith(head, "PK\u0003\u0004") || startsWith(head, "PK\u0005\u0006") ? "" : "broken";
        }
        if (s.endsWith(".mp4") || s.endsWith(".m4a") || s.endsWith(".mov")) {
            // ISO-BMFF: bytes 4..8 are "ftyp"
            if (head == null || head.length < 8) return "broken";
            String tag = new String(head, 4, 4, java.nio.charset.StandardCharsets.ISO_8859_1);
            return "ftyp".equals(tag) ? "" : "broken";
        }
        return "";
    }

    private static boolean isJpeg(byte[] h) {
        return h != null && h.length >= 3 && (h[0] & 0xff) == 0xFF && (h[1] & 0xff) == 0xD8;
    }

    private static boolean isPng(byte[] h) {
        return h != null && h.length >= 8 && (h[0] & 0xff) == 0x89 && h[1] == 'P' && h[2] == 'N' && h[3] == 'G';
    }

    private static boolean startsWith(byte[] h, String magic) {
        if (h == null || h.length < magic.length()) return false;
        for (int i = 0; i < magic.length(); i++) if (h[i] != (byte) magic.charAt(i)) return false;
        return true;
    }
}
