package com.phonepilot.agent;

import android.app.admin.DevicePolicyManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.provider.Settings;

import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Heuristic security scan (no root): flags stalkerware-like names, apps from outside the Play Store,
 * risky permission combos, and - most importantly on Android - every app that holds Accessibility,
 * Device Admin or Notification Listener access (the channels spy apps abuse). VirusTotal lookups are
 * a separate explicit step (VtClient) because of the free API rate limit.
 */
public final class SecurityScan {
    private SecurityScan() {}

    public static final class Finding {
        public String pkg = "";
        public String label = "";
        public int level;                 // 0 low, 1 medium, 2 high
        public boolean systemApp;
        public boolean fromStore;
        public boolean accessibility, admin, listener;
        public long apkSize;
        public String apkPath = "";
        public String sha256 = "";
        public final List<String> reasons = new ArrayList<>();
        public String vt = "";            // VirusTotal verdict once checked
    }

    public static final class Report {
        public final List<Finding> findings = new ArrayList<>();
        public int totalApps;
        public int userApps;
        public int unknownSourceApps;
        public int accessibilityApps;
        public int adminApps;
        public int listenerApps;
        public int high, medium;
    }

    public static Report scan(Context ctx) {
        Report rep = new Report();
        PackageManager pm = ctx.getPackageManager();
        String self = ctx.getPackageName();

        Set<String> accPackages = accessibilityPackages(ctx);
        Set<String> adminPackages = adminPackages(ctx);
        Set<String> listenerPackages = listenerPackages(ctx);

        List<ApplicationInfo> apps;
        try { apps = pm.getInstalledApplications(0); } catch (Throwable t) { apps = new ArrayList<>(); }
        rep.totalApps = apps.size();

        for (ApplicationInfo ai : apps) {
            String pkg = ai.packageName;
            if (pkg == null || pkg.equals(self)) continue;
            boolean system = (ai.flags & ApplicationInfo.FLAG_SYSTEM) != 0;
            String label;
            try { label = String.valueOf(ai.loadLabel(pm)); } catch (Throwable t) { label = pkg; }
            boolean fromStore = false;
            try {
                String inst = pm.getInstallSourceInfo(pkg).getInstallingPackageName();
                fromStore = "com.android.vending".equals(inst);
            } catch (Throwable ignored) {}
            String[] perms = new String[0];
            try {
                PackageInfo pi = pm.getPackageInfo(pkg, PackageManager.GET_PERMISSIONS);
                if (pi.requestedPermissions != null) perms = pi.requestedPermissions;
            } catch (Throwable ignored) {}

            boolean acc = accPackages.contains(pkg);
            boolean adm = adminPackages.contains(pkg);
            boolean lis = listenerPackages.contains(pkg);
            if (!system) rep.userApps++;
            if (acc) rep.accessibilityApps++;
            if (adm) rep.adminApps++;
            if (lis) rep.listenerApps++;
            if (!system && !fromStore) rep.unknownSourceApps++;

            int level = SecurityRules.riskLevel(pkg, label, fromStore || system, perms);
            if (acc || adm) level = Math.max(level, 1);
            if (SecurityRules.isSpyFamilyName(pkg) || SecurityRules.isSpyFamilyName(label)) level = 2;

            boolean interesting = level >= 1 || acc || adm || lis || (!system && !fromStore);
            if (!interesting) continue;

            Finding f = new Finding();
            f.pkg = pkg;
            f.label = label;
            f.level = level;
            f.systemApp = system;
            f.fromStore = fromStore;
            f.accessibility = acc;
            f.admin = adm;
            f.listener = lis;
            f.apkPath = ai.sourceDir == null ? "" : ai.sourceDir;
            f.apkSize = ai.sourceDir == null ? 0 : new java.io.File(ai.sourceDir).length();
            if (SecurityRules.isSpyFamilyName(pkg) || SecurityRules.isSpyFamilyName(label))
                f.reasons.add("name matches a known spy-app family");
            else if (SecurityRules.isSuspiciousPackageName(pkg)) f.reasons.add("suspicious package name");
            if (acc) f.reasons.add("has Accessibility access (can read the screen and tap for you)");
            if (adm) f.reasons.add("is a Device Admin (can lock/wipe)");
            if (lis) f.reasons.add("reads your notifications");
            if (!system && !fromStore) f.reasons.add("not installed from the Play Store");
            if (riskCombo(perms)) f.reasons.add("asks for SMS + internet / mic / contacts together");
            if (f.reasons.isEmpty()) f.reasons.add("risk score " + SecurityRules.levelName(level));
            if (level >= 2) rep.high++; else if (level == 1) rep.medium++;
            rep.findings.add(f);
        }
        Collections.sort(rep.findings, new Comparator<Finding>() {
            @Override public int compare(Finding a, Finding b) { return b.level - a.level; }
        });
        return rep;
    }

    private static boolean riskCombo(String[] perms) {
        boolean sms = false, net = false, audio = false, contacts = false;
        for (String p : perms) {
            if (p == null) continue;
            if (p.endsWith("RECEIVE_SMS") || p.endsWith("READ_SMS") || p.endsWith("SEND_SMS")) sms = true;
            if (p.endsWith("INTERNET")) net = true;
            if (p.endsWith("RECORD_AUDIO")) audio = true;
            if (p.endsWith("READ_CONTACTS")) contacts = true;
        }
        return sms && net && (audio || contacts);
    }

    /** Packages whose AccessibilityService is enabled - the biggest spyware vector on Android. */
    public static Set<String> accessibilityPackages(Context ctx) {
        Set<String> out = new HashSet<>();
        try {
            String enabled = Settings.Secure.getString(ctx.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            if (enabled == null) return out;
            for (String comp : enabled.split(":")) {
                int slash = comp.indexOf('/');
                if (slash > 0) out.add(comp.substring(0, slash));
            }
        } catch (Throwable ignored) {}
        return out;
    }

    public static Set<String> adminPackages(Context ctx) {
        Set<String> out = new HashSet<>();
        try {
            DevicePolicyManager dpm = (DevicePolicyManager) ctx.getSystemService(Context.DEVICE_POLICY_SERVICE);
            if (dpm != null) for (ComponentName cn : dpm.getActiveAdmins()) if (cn != null) out.add(cn.getPackageName());
        } catch (Throwable ignored) {}
        return out;
    }

    public static Set<String> listenerPackages(Context ctx) {
        Set<String> out = new HashSet<>();
        try {
            String enabled = Settings.Secure.getString(ctx.getContentResolver(), "enabled_notification_listeners");
            if (enabled == null) return out;
            for (String comp : enabled.split(":")) {
                int slash = comp.indexOf('/');
                if (slash > 0) out.add(comp.substring(0, slash));
            }
        } catch (Throwable ignored) {}
        return out;
    }

    public static String summary(Report r) {
        StringBuilder sb = new StringBuilder();
        sb.append("Scanned ").append(r.totalApps).append(" apps (").append(r.userApps).append(" yours). ");
        sb.append(r.high).append(" high risk, ").append(r.medium).append(" to review, ");
        sb.append(r.unknownSourceApps).append(" not from the Play Store. ");
        sb.append("Accessibility access: ").append(r.accessibilityApps).append(" app(s); device admins: ")
          .append(r.adminApps).append("; notification listeners: ").append(r.listenerApps).append(".");
        return sb.toString();
    }

    public static String describe(Finding f) {
        StringBuilder sb = new StringBuilder();
        sb.append("[").append(SecurityRules.levelName(f.level)).append("] ").append(f.label).append(" (").append(f.pkg).append(")");
        for (String why : f.reasons) sb.append("\n   - ").append(why);
        if (!f.vt.isEmpty()) sb.append("\n   - VirusTotal: ").append(f.vt);
        return sb.toString();
    }

    public static String lower(String s) { return s == null ? "" : s.toLowerCase(Locale.ROOT); }
}
