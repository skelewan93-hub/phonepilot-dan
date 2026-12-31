package com.phonepilot.agent;

import android.content.Context;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Floating bubble + control panel + copilot suggestion card + tap indicator (all overlay windows). */
public final class OverlayManager {
    public interface Callbacks {
        void onPickMode(int mode);
        void onOpenApp();
        void onTalk();
        void onCardPrimary();
        void onCardSecondary();
    }

    public static final int COLOR_IDLE = 0xFF6B7280;
    public static final int COLOR_COPILOT = 0xFF2F80ED;
    public static final int COLOR_AUTOPILOT = 0xFF27AE60;
    public static final int COLOR_WORK = 0xFFF2994A;
    public static final int COLOR_PAUSED = 0xFFEB5757;

    private final Context ctx;
    private final WindowManager wm;
    private final float d;
    private final Handler h = new Handler(Looper.getMainLooper());
    private Callbacks cb;

    private TextView bubble;
    private WindowManager.LayoutParams bubbleLp;
    private LinearLayout panel;
    private WindowManager.LayoutParams panelLp;
    private TextView panelStatus;
    private final TextView[] modeBtns = new TextView[3];
    private LinearLayout card;
    private TextView cardTitle, cardBody, cardPrimary, cardSecondary;
    private View dot;

    private boolean bubbleAdded, panelAdded, cardAdded;
    private int mode = PilotController.OFF;

    public OverlayManager(Context ctx) {
        this.ctx = ctx;
        this.wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
        this.d = ctx.getResources().getDisplayMetrics().density;
    }

    public void setCallbacks(Callbacks c) { this.cb = c; }

    private int dp(float v) { return Math.round(v * d); }

    private WindowManager.LayoutParams baseLp(int w, int hgt, int flags) {
        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(w, hgt,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, flags, PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.START;
        lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
        return lp;
    }

    // ---------------------------------------------------------------- show / hide

    public void show() {
        if (bubbleAdded) return;
        bubble = new TextView(ctx);
        bubble.setText("AI");
        bubble.setTextColor(Color.WHITE);
        bubble.setTextSize(13);
        bubble.setTypeface(Typeface.DEFAULT_BOLD);
        bubble.setGravity(Gravity.CENTER);
        bubble.setBackground(circle(COLOR_COPILOT));
        bubble.setElevation(dp(6));
        bubbleLp = baseLp(dp(54), dp(54), WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN);
        bubbleLp.x = dp(8);
        bubbleLp.y = dp(280);
        bubble.setOnTouchListener(new DragTouch());
        try { wm.addView(bubble, bubbleLp); bubbleAdded = true; } catch (Throwable ignored) {}
        buildPanel();
        setMode(mode);
    }

    public void hide() {
        hideCard();
        removeDot();
        if (panelAdded) {
            try { wm.removeView(panel); } catch (Throwable ignored) {}
            panelAdded = false;
        }
        if (bubbleAdded) {
            try { wm.removeView(bubble); } catch (Throwable ignored) {}
            bubbleAdded = false;
        }
        bubble = null;
        panel = null;
        panelStatus = null;
    }

    public boolean isShown() { return bubbleAdded; }

    public void setBubbleColor(int color) {
        if (bubble != null) bubble.setBackground(circle(color));
    }

    public void setStatus(String s) {
        if (panelStatus != null) panelStatus.setText(s == null ? "" : s);
    }

    public void setMode(int m) {
        mode = m;
        String[] names = {"Copilot", "Autopilot", "Off"};
        int[] colors = {COLOR_COPILOT, COLOR_AUTOPILOT, COLOR_IDLE};
        int[] modes = {PilotController.COPILOT, PilotController.AUTOPILOT, PilotController.OFF};
        for (int i = 0; i < modeBtns.length; i++) {
            TextView b = modeBtns[i];
            if (b == null) continue;
            boolean on = modes[i] == m;
            b.setBackground(roundRect(on ? colors[i] : 0x22FFFFFF, dp(8), on ? 0x00000000 : 0x33FFFFFF, dp(1)));
            b.setText(names[i]);
        }
    }

    // ---------------------------------------------------------------- bubble drag / tap

    private final class DragTouch implements View.OnTouchListener {
        float downX, downY;
        int startX, startY;
        boolean moved;

        @Override
        public boolean onTouch(View v, MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downX = e.getRawX();
                    downY = e.getRawY();
                    startX = bubbleLp.x;
                    startY = bubbleLp.y;
                    moved = false;
                    return true;
                case MotionEvent.ACTION_MOVE: {
                    int dx = Math.round(e.getRawX() - downX);
                    int dy = Math.round(e.getRawY() - downY);
                    if (Math.abs(dx) > dp(8) || Math.abs(dy) > dp(8)) moved = true;
                    if (moved) {
                        int screenW = ctx.getResources().getDisplayMetrics().widthPixels;
                        bubbleLp.x = Math.max(0, Math.min(screenW - dp(54), startX + dx));
                        bubbleLp.y = Math.max(0, startY + dy);
                        if (bubbleAdded) {
                            try { wm.updateViewLayout(bubble, bubbleLp); } catch (Throwable ignored) {}
                        }
                        if (panelAdded) positionPanel();
                    }
                    return true;
                }
                case MotionEvent.ACTION_UP:
                    if (!moved) togglePanel();
                    return true;
                default:
                    return false;
            }
        }
    }

    // ---------------------------------------------------------------- control panel

    private void buildPanel() {
        panel = new LinearLayout(ctx);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(dp(12), dp(10), dp(12), dp(10));
        panel.setBackground(roundRect(0xF2181C24, dp(14), 0x33FFFFFF, dp(1)));
        panel.setElevation(dp(8));

        panelStatus = new TextView(ctx);
        panelStatus.setTextColor(0xFFE5E7EB);
        panelStatus.setTextSize(12);
        panelStatus.setMaxLines(4);
        panelStatus.setPadding(dp(2), 0, dp(2), dp(8));
        panel.addView(panelStatus);

        LinearLayout row1 = new LinearLayout(ctx);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        String[] names = {"Copilot", "Autopilot", "Off"};
        int[] modes = {PilotController.COPILOT, PilotController.AUTOPILOT, PilotController.OFF};
        for (int i = 0; i < 3; i++) {
            final int m = modes[i];
            TextView b = new TextView(ctx);
            b.setText(names[i]);
            b.setTextSize(12);
            b.setTextColor(Color.WHITE);
            b.setGravity(Gravity.CENTER);
            b.setPadding(dp(6), dp(9), dp(6), dp(9));
            b.setOnClickListener(v -> { if (cb != null) cb.onPickMode(m); });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(dp(3), 0, dp(3), 0);
            row1.addView(b, lp);
            modeBtns[i] = b;
        }
        panel.addView(row1);

        LinearLayout row2 = new LinearLayout(ctx);
        row2.setOrientation(LinearLayout.HORIZONTAL);
        TextView talk = panelButton("Talk", () -> { if (cb != null) cb.onTalk(); });
        TextView open = panelButton("Settings", () -> { if (cb != null) cb.onOpenApp(); });
        TextView hide = panelButton("Hide", () -> setPanelOpen(false));
        LinearLayout.LayoutParams lp1 = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        lp1.setMargins(dp(3), dp(6), dp(3), 0);
        row2.addView(talk, lp1);
        LinearLayout.LayoutParams lp2 = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        lp2.setMargins(dp(3), dp(6), dp(3), 0);
        row2.addView(open, lp2);
        LinearLayout.LayoutParams lp3 = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        lp3.setMargins(dp(3), dp(6), dp(3), 0);
        row2.addView(hide, lp3);
        panel.addView(row2);

        panelLp = baseLp(dp(236), WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN);
        setMode(mode);
    }

    private TextView panelButton(String text, Runnable r) {
        TextView b = new TextView(ctx);
        b.setText(text);
        b.setTextSize(12);
        b.setTextColor(0xFFD1D5DB);
        b.setGravity(Gravity.CENTER);
        b.setPadding(dp(6), dp(8), dp(6), dp(8));
        b.setBackground(roundRect(0x14FFFFFF, dp(8), 0x22FFFFFF, dp(1)));
        b.setOnClickListener(v -> r.run());
        return b;
    }

    private void togglePanel() { setPanelOpen(!panelAdded); }

    private void setPanelOpen(boolean open) {
        if (panel == null || open == panelAdded) return;
        if (open) {
            computePanelPos();
            try { wm.addView(panel, panelLp); panelAdded = true; } catch (Throwable ignored) {}
        } else {
            try { wm.removeView(panel); } catch (Throwable ignored) {}
            panelAdded = false;
        }
    }

    private void computePanelPos() {
        if (panelLp == null || bubbleLp == null) return;
        int screenW = ctx.getResources().getDisplayMetrics().widthPixels;
        panelLp.x = Math.max(dp(6), Math.min(bubbleLp.x, screenW - dp(236) - dp(6)));
        panelLp.y = bubbleLp.y + dp(54) + dp(6);
    }

    private void positionPanel() {
        computePanelPos();
        if (panelAdded) {
            try { wm.updateViewLayout(panel, panelLp); } catch (Throwable ignored) {}
        }
    }

    // ---------------------------------------------------------------- suggestion / status card

    public void showCard(String title, String body, String primary, String secondary) {
        hideCard();
        card = new LinearLayout(ctx);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(14), dp(10), dp(14), dp(10));
        card.setBackground(roundRect(0xF2181C24, dp(16), 0x33FFFFFF, dp(1)));
        card.setElevation(dp(10));

        cardTitle = new TextView(ctx);
        cardTitle.setText(title);
        cardTitle.setTextColor(0xFF7DD3FC);
        cardTitle.setTextSize(11);
        cardTitle.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(cardTitle);

        cardBody = new TextView(ctx);
        cardBody.setText(body);
        cardBody.setTextColor(Color.WHITE);
        cardBody.setTextSize(14);
        cardBody.setMaxLines(10);
        cardBody.setPadding(0, dp(4), 0, dp(8));
        card.addView(cardBody);

        LinearLayout row = new LinearLayout(ctx);
        row.setOrientation(LinearLayout.HORIZONTAL);
        if (primary != null) {
            cardPrimary = cardButton(primary, 0xFF2F80ED, Color.WHITE, () -> { if (cb != null) cb.onCardPrimary(); });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(0, 0, dp(6), 0);
            row.addView(cardPrimary, lp);
        }
        if (secondary != null) {
            cardSecondary = cardButton(secondary, 0x22FFFFFF, 0xFFE5E7EB, () -> { if (cb != null) cb.onCardSecondary(); });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(dp(6), 0, 0, 0);
            row.addView(cardSecondary, lp);
        }
        card.addView(row);

        WindowManager.LayoutParams lp = baseLp(0, WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN);
        lp.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
        lp.width = ctx.getResources().getDisplayMetrics().widthPixels - dp(20);
        lp.y = dp(86);
        try { wm.addView(card, lp); cardAdded = true; } catch (Throwable ignored) {}
    }

    public void hideCard() {
        if (cardAdded && card != null) {
            try { wm.removeView(card); } catch (Throwable ignored) {}
        }
        cardAdded = false;
        card = null;
        cardTitle = null;
        cardBody = null;
        cardPrimary = null;
        cardSecondary = null;
    }

    private TextView cardButton(String text, int fill, int textColor, Runnable r) {
        TextView b = new TextView(ctx);
        b.setText(text);
        b.setTextSize(13);
        b.setTextColor(textColor);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setGravity(Gravity.CENTER);
        b.setPadding(dp(10), dp(10), dp(10), dp(10));
        b.setBackground(roundRect(fill, dp(10), 0x33FFFFFF, dp(1)));
        b.setOnClickListener(v -> r.run());
        return b;
    }

    // ---------------------------------------------------------------- tap indicator

    public void tapDot(float x, float y) {
        removeDot();
        View v = new View(ctx);
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.OVAL);
        g.setColor(0x3327AE60);
        g.setStroke(dp(2), 0xFF27AE60);
        v.setBackground(g);
        WindowManager.LayoutParams lp = baseLp(dp(30), dp(30),
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN);
        lp.x = Math.round(x) - dp(15);
        lp.y = Math.round(y) - dp(15);
        try { wm.addView(v, lp); dot = v; } catch (Throwable ignored) {}
        h.postDelayed(this::removeDot, 550);
    }

    private void removeDot() {
        if (dot != null) {
            try { wm.removeView(dot); } catch (Throwable ignored) {}
            dot = null;
        }
    }

    // ---------------------------------------------------------------- drawables

    private GradientDrawable circle(int color) {
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.OVAL);
        g.setColor(color);
        return g;
    }

    private GradientDrawable roundRect(int fill, int radiusPx, int strokeColor, int strokeW) {
        GradientDrawable g = new GradientDrawable();
        g.setShape(GradientDrawable.RECTANGLE);
        g.setColor(fill);
        g.setCornerRadius(radiusPx);
        if (strokeW > 0) g.setStroke(strokeW, strokeColor);
        return g;
    }
}
