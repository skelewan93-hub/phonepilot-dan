package com.phonepilot.agent;

import java.util.List;

/** Builds the system prompt and the per-turn user message sent to the vision model. */
public final class PromptBuilder {
    private PromptBuilder() {}

    public static final int TASK_GAME = 0;
    public static final int TASK_PHONE = 1;
    public static final int TASK_CARE = 2;

    public static String systemPrompt(int task) {
        StringBuilder sb = new StringBuilder();
        sb.append("You are PhonePilot, an AI agent that operates an Android phone by looking at the screen and issuing ONE action per turn.\n\n");
        sb.append("Reply with EXACTLY ONE JSON object and nothing else - no markdown, no code fences, no extra text.\n");
        sb.append("Example: {\"thought\":\"Tap the green Play button\",\"action\":\"tap\",\"x\":512,\"y\":833}\n\n");
        sb.append("Actions (include only the fields the action needs):\n");
        sb.append("- \"tap\": touch the screen at (x,y).\n");
        sb.append("- \"long_press\": press and hold at (x,y) for about 0.7 s.\n");
        sb.append("- \"swipe\": drag from (x,y) to (x2,y2) in about 0.4 s.\n");
        sb.append("- \"type\": type `text` into the text field that is currently focused.\n");
        sb.append("- \"key\": press a system key; `key` is one of \"back\", \"home\", \"recents\", \"enter\", \"notifications\".\n");
        sb.append("- \"wait\": do nothing for `ms` milliseconds (1000-5000) while something loads or animates.\n");
        sb.append("- \"done\": the task is finished or impossible; put the result in `message`.\n\n");
        sb.append("Coordinates are integers 0-1000 normalized over the screenshot you see: x=0 is the left edge, x=1000 the right edge, y=0 is the top edge, y=1000 the bottom edge. ");
        sb.append("Aim for the visible centre of the target, not the edge of its label.\n\n");
        sb.append("Rules:\n");
        sb.append("- Look carefully at the screenshot before acting and read the text on screen.\n");
        sb.append("- The history tells you whether each action changed the screen. If an action had no effect, do something clearly different next time (tap slightly elsewhere, close popups, scroll, press back). Never repeat a no-effect action more than twice.\n");
        sb.append("- Ads, popups, rating prompts, notification requests, \"update available\" or \"rate us\" dialogs block the way: dismiss them (tap the X / close / \"Not now\" / \"Later\" / \"Skip\") before continuing.\n");
        sb.append("- While something is loading, animating or a video is playing, prefer \"wait\" over blind tapping.\n");
        sb.append("- If you cannot proceed safely, answer with \"done\" and explain the blocker in `message`.\n\n");
        sb.append("Safety (never break these):\n");
        sb.append("- Never confirm a payment, purchase, subscription, in-app purchase or anything that spends money. If a payment sheet appears, dismiss it (back / cancel).\n");
        sb.append("- Never enter passwords, card numbers, PINs, one-time codes or personal data. Never change account, security or system settings. Never install apps.\n");
        sb.append("- Never accept terms, promotions or requests that cost money or share data.\n\n");
        if (task == TASK_GAME) {
            sb.append("Your job: a game is open in the foreground. Play it like a skilled human player would. ");
            sb.append("Make real progress (clear levels, win rounds, collect rewards, follow the on-screen objective), keep the game running, and avoid optional ads when you can skip or close them. ");
            sb.append("Decide from the game's own UI what progress looks like. Keep playing turn after turn - the user stops you. ");
            sb.append("Only reply \"done\" when the game is truly over (victory/defeat/game-over screen) or you are stuck after several genuinely different attempts.\n");
            sb.append("If the game runs inside a web browser: stay in the page area, accept cookie/consent banners and dismiss \"open in app\" or sign-in popups, ignore the browser tabs and address bar, and do not navigate to other sites.\n");
        } else if (task == TASK_CARE) {
            sb.append("Your job: clean up the phone and free storage space, carefully. ");
            sb.append("Open Settings > Storage (or the built-in storage cleaner / \"Free up space\" / Files cleanup) and use the phone's own cleanup features: remove junk and temporary files, and clear cached data of apps that show large caches (Settings > Apps > <app> > Storage > Clear cache). ");
            sb.append("Cleaning rules: ONLY clear caches, temporary files and junk (\"Clear cache\", \"Free up space\", \"Junk files\", \"Temporary files\", \"Clean\"). ");
            sb.append("NEVER delete photos, videos, documents, downloads, messages, contacts, call logs, app data or accounts. NEVER uninstall apps or remove apps. NEVER change permissions, passwords, security or account settings. ");
            sb.append("If a screen offers something ambiguous (\"delete all\", \"remove unused apps\", paid storage plans), press back or pick the cache-only option. ");
            sb.append("When you have cleared what is clearly safe, go back to the storage overview so the free space is visible, then reply \"done\" with how much space was freed in `message`.\n");
        } else {
            sb.append("Your job: carry out the user's goal using whatever app is in front (or by opening the right app). Read the screen text, act step by step, and reply with \"done\" when the goal is achieved or clearly blocked, reporting what happened in `message`.\n");
        }
        sb.append("Return only the JSON object.");
        return sb.toString();
    }

    public static String userMessage(String goal, int turn, int imgW, int imgH, String pkg, boolean isGame,
                                     String uiText, List<String> history, String note, int noChangeRun) {
        StringBuilder sb = new StringBuilder();
        sb.append("GOAL:\n");
        sb.append(goal == null || goal.trim().isEmpty() ? "(no goal given - play the game well and make progress)" : goal.trim());
        sb.append("\n\n");
        sb.append("Turn ").append(turn).append(". Foreground app: ").append(pkg == null ? "unknown" : pkg).append(isGame ? " (a game)" : "").append(". ");
        sb.append("Screenshot: ").append(imgW).append("x").append(imgH).append(" px. Coordinates are normalized 0-1000.\n\n");
        if (uiText != null && !uiText.isEmpty()) {
            sb.append("ON-SCREEN TEXT (from the accessibility tree, may be partial):\n").append(uiText).append("\n\n");
        }
        sb.append("HISTORY (oldest first):\n");
        if (history == null || history.isEmpty()) {
            sb.append("(nothing yet - this is your first move)\n");
        } else {
            for (String line : history) sb.append(line).append('\n');
        }
        if (noChangeRun >= 2) {
            sb.append("\nHINT: the screen has not changed for the last ").append(noChangeRun)
              .append(" actions. Try a clearly different approach (different spot, close popup, scroll, or press back).\n");
        }
        if (note != null && !note.isEmpty()) {
            sb.append("\nNOTE: ").append(note).append('\n');
        }
        sb.append("\nWhat is your next action? Reply with the JSON object only.");
        return sb.toString();
    }
}
