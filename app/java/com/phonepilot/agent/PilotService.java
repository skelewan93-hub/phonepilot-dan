package com.phonepilot.agent;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityService.ScreenshotResult;
import android.accessibilityservice.AccessibilityService.TakeScreenshotCallback;
import android.accessibilityservice.GestureDescription;
import android.app.KeyguardManager;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.graphics.Bitmap;
import android.graphics.Path;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Bundle;
import android.os.PowerManager;
import android.view.Display;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import java.util.LinkedHashSet;

/**
 * Accessibility service: the agent's hands, eyes and ears.
 * - dispatchGesture() for taps / long presses / swipes (works over any app, including games)
 * - takeScreenshot() (API 30+) for the vision model
 * - reads the accessibility tree text for non-game apps and types into focused fields
 */
public class PilotService extends AccessibilityService {
    public static volatile PilotService instance;
    /** Package of the app opened by the last openApp() call (used to know the game the owner asked for). */
    public volatile String lastOpenedPackage;

    private volatile String lastPackage;

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        instance = this;
        PilotController.get(this).onServiceReady();
    }

    @Override
    public void onDestroy() {
        if (instance == this) instance = null;
        super.onDestroy();
    }

    @Override
    public void onInterrupt() {}

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null) return;
        if (event.getEventType() == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
            CharSequence p = event.getPackageName();
            if (p != null && p.length() > 0) lastPackage = p.toString();
        }
    }

    public String foregroundPackage() {
        try {
            AccessibilityNodeInfo root = getRootInActiveWindow();
            if (root != null && root.getPackageName() != null) {
                String p = root.getPackageName().toString();
                if (p.length() > 0) return p;
            }
        } catch (Throwable ignored) {}
        return lastPackage;
    }

    public boolean isGame(String pkg) {
        if (pkg == null) return false;
        try {
            ApplicationInfo ai = getPackageManager().getApplicationInfo(pkg, 0);
            if ((ai.flags & ApplicationInfo.FLAG_IS_GAME) != 0) return true;
            if (ai.category == ApplicationInfo.CATEGORY_GAME) return true;
        } catch (Throwable ignored) {}
        return false;
    }

    public boolean screenInteractive() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (pm == null || !pm.isInteractive()) return false;
        KeyguardManager km = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
        return km == null || !km.isKeyguardLocked();
    }

    public int[] screenSize() {
        try {
            WindowManager wm = getSystemService(WindowManager.class);
            if (wm != null) {
                Rect b = wm.getMaximumWindowMetrics().getBounds();
                if (b.width() > 0 && b.height() > 0) return new int[]{b.width(), b.height()};
            }
        } catch (Throwable ignored) {}
        return new int[]{getResources().getDisplayMetrics().widthPixels, getResources().getDisplayMetrics().heightPixels};
    }

    // ---------------------------------------------------------------- gestures

    public interface Done { void run(boolean ok); }

    public void tap(float x, float y, Done cb) {
        Path p = new Path();
        p.moveTo(x, y);
        dispatch(new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(p, 0, 45)).build(), cb);
    }

    public void longPress(float x, float y, Done cb) {
        Path p = new Path();
        p.moveTo(x, y);
        dispatch(new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(p, 0, 700)).build(), cb);
    }

    public void swipe(float x1, float y1, float x2, float y2, Done cb) {
        Path p = new Path();
        p.moveTo(x1, y1);
        p.lineTo(x2, y2);
        long dur = (long) Math.round(Math.max(140, Math.min(1200, Math.hypot(x2 - x1, y2 - y1) / 1.8)));
        dispatch(new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(p, 0, dur)).build(), cb);
    }

    private void dispatch(GestureDescription g, Done cb) {
        boolean sent;
        try {
            sent = dispatchGesture(g, new GestureResultCallback() {
                @Override public void onCompleted(GestureDescription d) { cb.run(true); }
                @Override public void onCancelled(GestureDescription d) { cb.run(false); }
            }, null);
        } catch (Throwable t) {
            sent = false;
        }
        if (!sent) cb.run(false);
    }

    // ---------------------------------------------------------------- keys, typing

    public boolean key(String key) {
        if (key == null) return false;
        switch (key) {
            case "back": return performGlobalAction(GLOBAL_ACTION_BACK);
            case "home": return performGlobalAction(GLOBAL_ACTION_HOME);
            case "recents": return performGlobalAction(GLOBAL_ACTION_RECENTS);
            case "notifications": return performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS);
            case "enter": return imeEnter();
            default: return false;
        }
    }

    private boolean imeEnter() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        AccessibilityNodeInfo f = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        return f != null && f.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.getId());
    }

    public boolean inputText(String text) {
        if (text == null) return false;
        AccessibilityNodeInfo root = getRootInActiveWindow();
        if (root == null) return false;
        AccessibilityNodeInfo f = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (f == null || !f.isEditable()) return false;
        Bundle b = new Bundle();
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        return f.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
    }

    // ---------------------------------------------------------------- screenshot

    public interface Capture { void done(Bitmap bmp, int code, String error); }

    public static final int CAPTURE_INTERVAL_SHORT = 3;
    public static final int CAPTURE_NO_ACCESS = 2;
    public static final int CAPTURE_INTERNAL = 1;

    public void capture(Capture cb) {
        try {
            takeScreenshot(Display.DEFAULT_DISPLAY, getMainExecutor(), new TakeScreenshotCallback() {
                @Override
                public void onSuccess(ScreenshotResult r) {
                    Bitmap out = null;
                    String err = null;
                    HardwareBuffer hb = r.getHardwareBuffer();
                    try {
                        Bitmap hw = Bitmap.wrapHardwareBuffer(hb, r.getColorSpace());
                        if (hw != null) {
                            out = hw.copy(Bitmap.Config.ARGB_8888, false);
                            hw.recycle();
                        }
                    } catch (Throwable t) {
                        err = t.toString();
                    } finally {
                        try { hb.close(); } catch (Throwable ignored) {}
                    }
                    cb.done(out, out != null ? 0 : -2, err != null ? err : (out != null ? null : "empty screenshot"));
                }

                @Override
                public void onFailure(int code) {
                    cb.done(null, code, captureError(code));
                }
            });
        } catch (Throwable t) {
            cb.done(null, -1, t.toString());
        }
    }

    private static String captureError(int code) {
        switch (code) {
            case ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT: return "interval_short";
            case ERROR_TAKE_SCREENSHOT_NO_ACCESSIBILITY_ACCESS: return "no_accessibility_access";
            case ERROR_TAKE_SCREENSHOT_INVALID_DISPLAY: return "invalid_display";
            case ERROR_TAKE_SCREENSHOT_INTERNAL_ERROR: return "internal_error";
            default: return "capture_error_" + code;
        }
    }

    // ---------------------------------------------------------------- app / url tools

    /** Opens an app by package name or by (partial) display name, e.g. "Candy Crush" or "com.king.candycrushsaga". */
    public boolean openApp(String query) {
        if (query == null) return false;
        String raw = query.trim();
        String q = raw.toLowerCase(java.util.Locale.ROOT);
        if (q.isEmpty()) return false;
        try {
            android.content.Intent launch = getPackageManager().getLaunchIntentForPackage(raw);
            if (launch != null) {
                launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
                lastOpenedPackage = raw;
                startActivity(launch);
                return true;
            }
            android.content.Intent main = new android.content.Intent(android.content.Intent.ACTION_MAIN);
            main.addCategory(android.content.Intent.CATEGORY_LAUNCHER);
            java.util.List<android.content.pm.ResolveInfo> apps =
                    getPackageManager().queryIntentActivities(main, 0);
            String bestPkg = null;
            for (android.content.pm.ResolveInfo ri : apps) {
                String label = String.valueOf(ri.loadLabel(getPackageManager())).toLowerCase(java.util.Locale.ROOT);
                String pkg = ri.activityInfo.packageName.toLowerCase(java.util.Locale.ROOT);
                if (pkg.equals(q) || label.equals(q)) { bestPkg = ri.activityInfo.packageName; break; }
                if (bestPkg == null && (label.contains(q) || pkg.contains(q))) bestPkg = ri.activityInfo.packageName;
            }
            if (bestPkg == null) return false;
            launch = getPackageManager().getLaunchIntentForPackage(bestPkg);
            if (launch == null) return false;
            launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            lastOpenedPackage = bestPkg;
            startActivity(launch);
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    public boolean openUrl(String url) {
        if (url == null) return false;
        try {
            String u = url.trim();
            if (u.isEmpty()) return false;
            if (!u.contains("://")) u = "https://" + u;
            android.content.Intent i = new android.content.Intent(android.content.Intent.ACTION_VIEW,
                    android.net.Uri.parse(u));
            i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
            return true;
        } catch (Throwable t) {
            return false;
        }
    }

    // ---------------------------------------------------------------- ui text

    public String uiText(int maxChars) {
        try {
            AccessibilityNodeInfo root = getRootInActiveWindow();
            if (root == null) return "";
            LinkedHashSet<String> seen = new LinkedHashSet<>();
            collect(root, seen, 0);
            StringBuilder sb = new StringBuilder();
            for (String s : seen) {
                if (sb.length() + s.length() + 3 > maxChars) break;
                if (sb.length() > 0) sb.append(" | ");
                sb.append(s);
            }
            return sb.toString();
        } catch (Throwable t) {
            return "";
        }
    }

    private void collect(AccessibilityNodeInfo n, LinkedHashSet<String> out, int depth) {
        if (n == null || depth > 22 || out.size() > 90) return;
        CharSequence t = n.getText();
        if (t == null || t.length() == 0) t = n.getContentDescription();
        if (t != null) {
            String s = t.toString().replace('\n', ' ').trim();
            if (s.length() > 140) s = s.substring(0, 140);
            if (s.length() > 0) out.add(s);
        }
        int count = n.getChildCount();
        for (int i = 0; i < count; i++) {
            try { collect(n.getChild(i), out, depth + 1); } catch (Throwable ignored) {}
        }
    }
}
