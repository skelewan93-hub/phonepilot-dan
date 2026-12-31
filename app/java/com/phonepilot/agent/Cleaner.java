package com.phonepilot.agent;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Environment;

import java.io.File;
import java.io.FileInputStream;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Native phone cleaner (shared storage only, needs "All files access" on Android 11+):
 * finds junk / temporary files, empty files, broken files (bad magic bytes) and duplicate files (SHA-256).
 * Deleting always keeps the first copy of a duplicate group; nothing in /Android/data or /Android/obb is touched.
 */
public final class Cleaner {
    private Cleaner() {}

    public static final class Item {
        public File file;
        public String kind;   // junk | broken | duplicate
        public long size;
        Item(File f, String kind, long size) { this.file = f; this.kind = kind; this.size = size; }
    }

    public static final class Report {
        public final List<Item> junk = new ArrayList<>();
        public final List<Item> broken = new ArrayList<>();
        public final List<Item> duplicates = new ArrayList<>();
        public int filesScanned;
        public long junkBytes, brokenBytes, duplicateBytes;
        public long reclaimable() { return junkBytes + brokenBytes + duplicateBytes; }
        public int removableCount() { return junk.size() + broken.size() + duplicates.size(); }
    }

    public static boolean hasAllFilesAccess(Context ctx) {
        if (Build.VERSION.SDK_INT >= 30) return Environment.isExternalStorageManager();
        return ctx.checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED;
    }

    private static final String[] SKIP_DIRS = {"android/data", "android/obb", ".thumbnails", "android/media"};

    public static Report scan(int maxFiles) {
        Report r = new Report();
        File root = Environment.getExternalStorageDirectory();
        if (root == null || !root.exists()) return r;
        String rootPath = root.getAbsolutePath() + File.separator;
        List<File> files = new ArrayList<>();
        walk(root, files, maxFiles, 0);
        Map<Long, List<File>> bySize = new HashMap<>();
        for (File f : files) {
            r.filesScanned++;
            String rel = f.getAbsolutePath().substring(rootPath.length()).toLowerCase(java.util.Locale.ROOT);
            boolean skipped = false;
            for (String s : SKIP_DIRS) if (rel.startsWith(s)) { skipped = true; break; }
            if (skipped) continue;
            long len = f.length();
            byte[] head = readHead(f, 16);
            String kind = SecurityRules.classify(f.getName(), len, head);
            if ("junk".equals(kind)) { r.junk.add(new Item(f, kind, len)); r.junkBytes += len; continue; }
            if ("broken".equals(kind)) { r.broken.add(new Item(f, kind, len)); r.brokenBytes += len; }
            if (len > 0) {
                List<File> group = bySize.get(len);
                if (group == null) { group = new ArrayList<>(); bySize.put(len, group); }
                group.add(f);
            }
        }
        // duplicates: only files sharing a size need hashing; keep the first file of each hash group
        for (Map.Entry<Long, List<File>> e : bySize.entrySet()) {
            List<File> group = e.getValue();
            if (group.size() < 2) continue;
            Set<String> seen = new HashSet<>();
            for (File f : group) {
                String h = sha256(f);
                if (h == null) continue;
                if (seen.add(h)) continue;
                r.duplicates.add(new Item(f, "duplicate", f.length()));
                r.duplicateBytes += f.length();
            }
        }
        return r;
    }

    private static void walk(File dir, List<File> out, int maxFiles, int depth) {
        if (out.size() >= maxFiles || depth > 8) return;
        File[] children = dir.listFiles();
        if (children == null) return;
        for (File c : children) {
            if (out.size() >= maxFiles) return;
            if (c.isDirectory()) {
                if (c.getName().startsWith(".")) continue;
                walk(c, out, maxFiles, depth + 1);
            } else if (c.isFile()) {
                out.add(c);
            }
        }
    }

    private static byte[] readHead(File f, int n) {
        try (FileInputStream in = new FileInputStream(f)) {
            byte[] b = new byte[n];
            int got = in.read(b);
            if (got <= 0) return new byte[0];
            if (got == n) return b;
            byte[] cut = new byte[got];
            System.arraycopy(b, 0, cut, 0, got);
            return cut;
        } catch (Exception e) {
            return null;
        }
    }

    public static String sha256(File f) {
        try (FileInputStream in = new FileInputStream(f)) {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
            byte[] d = md.digest();
            StringBuilder sb = new StringBuilder();
            for (byte x : d) sb.append(String.format("%02x", x));
            return sb.toString();
        } catch (Exception e) {
            return null;
        }
    }

    /** Deletes every item, returns bytes actually freed. */
    public static long delete(List<Item> items) {
        long freed = 0;
        for (Item it : items) {
            long len = it.file.length();
            if (it.file.delete()) freed += len;
        }
        return freed;
    }

    /** All removable items (junk + broken + duplicate extras). */
    public static List<Item> allRemovable(Report r) {
        List<Item> all = new ArrayList<>();
        all.addAll(r.junk);
        all.addAll(r.broken);
        all.addAll(r.duplicates);
        return all;
    }

    public static String summary(Report r) {
        return "Scanned " + r.filesScanned + " files: " + r.junk.size() + " junk (" + Fmt.bytes(r.junkBytes) + "), "
                + r.broken.size() + " broken (" + Fmt.bytes(r.brokenBytes) + "), "
                + r.duplicates.size() + " duplicate copies (" + Fmt.bytes(r.duplicateBytes) + ") - "
                + Fmt.bytes(r.reclaimable()) + " reclaimable.";
    }
}
