package com.phonepilot.agent;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Turns something the owner said or typed ("play candy crush on autopilot", "open gmail", "clean my phone",
 * "stop", "what are you doing?") into a command for the controller. Pure Java, unit-tested on the JVM.
 */
public final class CommandRouter {
    private CommandRouter() {}

    // Own copies of the mode / task numbers so this class stays free of Android imports (JVM-testable).
    public static final int MODE_OFF = 0, MODE_COPILOT = 1, MODE_AUTOPILOT = 2;
    public static final int TASK_GAME = 0, TASK_PHONE = 1, TASK_CARE = 2, TASK_TRADE = 3;
    public static final int TYPE_CHAT = 0;      // free talk - answer with the LLM
    public static final int TYPE_STOP = 1;
    public static final int TYPE_MODE = 2;      // switch copilot / autopilot (maybe on a different task)
    public static final int TYPE_OPEN_APP = 3;  // open an app / game, optionally play it
    public static final int TYPE_GOAL = 4;      // do this task on the phone
    public static final int TYPE_LINK = 5;      // "connect my iPhone" -> arm the pairing + show the link

    public static final class Command {
        public int type = TYPE_CHAT;
        public int mode = -1;          // MODE_OFF/COPILOT/AUTOPILOT, -1 = leave as is
        public int task = -1;          // PromptBuilder.TASK_*, -1 = leave as is
        public String app = "";        // app / game name for TYPE_OPEN_APP
        public String text = "";       // goal text or chat text
        public boolean play = false;   // start autopilot/copilot on the opened app

        @Override public String toString() {
            return "Command{type=" + type + ", mode=" + mode + ", task=" + task + ", app=" + app
                    + ", play=" + play + ", text=" + text + "}";
        }
    }

    private static final Pattern OPEN_RE = Pattern.compile(
            "^(?:(?:please|hey)\\s+)?(?:(?:dan|phonepilot)[,]?\\s+)?"
          + "(open|launch|start|play|go\\s+to|switch\\s+to|run)\\s+(.+)$");
    private static final Pattern MODE_RE = Pattern.compile(
            "^(?:please\\s+)?(?:turn\\s+on\\s+|switch\\s+to\\s+|use\\s+|go\\s+|enable\\s+)?"
          + "(auto\\s*pilot|auto\\s*play|copilot|co\\s*pilot|take\\s+over|take\\s+control)(?:\\s+mode)?[\\s.!]*$");
    private static final Pattern CLEAN_RE = Pattern.compile(
            "(?:^|\\b)(clean(\\s+up)?|free\\s+(up\\s+)?(space|storage)|clear\\s+(the\\s+)?cache|make\\s+space)\\b");
    private static final Pattern STOP_RE = Pattern.compile(
            "^(?:please\\s+)?(stop|halt|cancel|quit|pause|off|shut\\s+up|stand\\s+down|enough|disable)(?:\\s+.*)?$");
    private static final Pattern GOAL_START_RE = Pattern.compile(
            "^(?:(?:please|hey)\\s+)?(?:(?:dan|phonepilot)[,]?\\s+)?"
          + "(reply|respond|answer|send|write|email|mail|text|message|read|check|look|see|find|search|call|dial|"
          + "turn|set|enable|disable|remind|book|schedule|order|add|remove|delete|take|make|clean|free|clear|"
          + "screenshot|translate|summari[sz]e|tell\\s+me\\s+what).*$");

    private static final String[] APP_NOISE_PREFIX = {"the ", "my ", "app ", "game ", "application ", "a "};
    private static final String[] APP_NOISE_SUFFIX = {
            " on autopilot", " in autopilot", " with autopilot", " autopilot", " on copilot", " in copilot",
            " copilot", " for me", " please", " now", " on my phone", " and play it", " and play",
            " and play the game", " and play for me", " and let it play", " and start playing"};

    public static Command route(String raw) {
        Command c = new Command();
        String t = raw == null ? "" : raw.trim().replaceAll("\\s+", " ");
        String low = t.toLowerCase(Locale.ROOT);
        if (low.isEmpty()) {
            c.type = TYPE_CHAT;
            return c;
        }
        String bare = low.replaceAll("[!.?]+$", "").trim();

        // 1) stop everything
        if (STOP_RE.matcher(bare).matches()) {
            c.type = TYPE_STOP;
            c.text = t;
            return c;
        }

        // 2) clean the phone
        if (CLEAN_RE.matcher(low).find() && !low.startsWith("play")) {
            c.type = TYPE_GOAL;
            c.task = TASK_CARE;
            c.mode = low.contains("copilot") ? MODE_COPILOT : MODE_AUTOPILOT;
            c.text = "";   // the controller fills in the default care goal
            return c;
        }

        // 2b) connect / link a device: "Dan, connect my iPhone", "link my device", "pair me"
        boolean linkVerb = low.contains("link") || low.contains("connect") || low.contains("pair");
        boolean deviceWord = low.contains("iphone") || low.contains("ipad") || low.contains("device") || low.contains("console")
                || low.contains("tablet") || low.contains("laptop") || low.contains("computer") || low.contains("browser")
                || low.matches(".*(link|connect|pair)\\s+(me|it|up)\\b.*") || low.matches(".*(iphone|ipad)\\s+(to|with).*");
        if (linkVerb && deviceWord && !low.contains("wifi") && !low.contains("wi-fi") && !low.contains("bluetooth")
                && !low.contains("network") && !low.contains("printer")) {
            c.type = TYPE_LINK;
            c.text = t;
            return c;
        }
        // 3b) trading: "trade for me", "start trading", "trade bitcoin for me"
        if (low.matches(".*\\b(trade|trading|invest)\\b.*")) {
            c.type = TYPE_GOAL;
            c.task = TASK_TRADE;
            c.mode = low.contains("copilot") ? MODE_COPILOT : MODE_AUTOPILOT;
            c.text = t;
            return c;
        }
        // 3) open / play an app or game
        Matcher om = OPEN_RE.matcher(low);
        if (om.matches()) {
            String verb = om.group(1);
            String rest = om.group(2).trim();
            boolean explicitMode = rest.contains("autopilot") || rest.contains("copilot");
            boolean copilot = rest.contains("copilot");
            boolean wantsPlay = verb.startsWith("play") || rest.contains(" play") || rest.startsWith("play");
            if (rest.matches("(?:the |a )?(?:game on screen|this game|the game|game)")) {
                // "play the game on screen" / "play this game": no app to open - just arm autopilot for the game task
                c.type = TYPE_MODE;
                c.mode = MODE_AUTOPILOT;
                c.task = TASK_GAME;
                c.text = t;
                return c;
            }
            String app = rest;
            boolean stripped;
            do {
                stripped = false;
                String before = app;
                for (String noise : APP_NOISE_SUFFIX) {
                    int i = app.indexOf(noise);
                    if (i > 0) app = app.substring(0, i).trim();
                }
                for (String noise : APP_NOISE_PREFIX) {
                    if (app.startsWith(noise) && app.length() > noise.length()) app = app.substring(noise.length()).trim();
                }
                if (!app.equals(before)) stripped = true;
            } while (stripped);
            app = app.replaceAll("^(?:on|in|with)\\s+.*$", "").trim();
            // quick chip / voice "play the game on screen": no app to open - just arm autopilot for the game task
            if (app.equals("game") || app.equals("this game") || app.equals("game on screen") || app.equals("the game on screen")
                    || app.equals("a game")) {
                c.type = TYPE_MODE;
                c.mode = MODE_AUTOPILOT;
                c.task = TASK_GAME;
                c.text = t;
                return c;
            }
            // "go to settings" / "switch to chrome" -> the rest is the app name, fine. "play" alone is a mode.
            if (app.isEmpty()) {
                c.type = TYPE_MODE;
                c.mode = MODE_AUTOPILOT;
                return c;
            }
            c.type = TYPE_OPEN_APP;
            c.app = app;
            c.play = wantsPlay || explicitMode;
            if (c.play) {
                c.mode = copilot ? MODE_COPILOT : MODE_AUTOPILOT;
                c.task = TASK_GAME;
            }
            c.text = t;
            return c;
        }

        // 4) pure mode switch: "autopilot", "turn on copilot", "take over"
        Matcher mm = MODE_RE.matcher(bare);
        if (mm.matches()) {
            String m = mm.group(1).replace(" ", "");
            c.type = TYPE_MODE;
            c.mode = m.startsWith("co") && !m.equals("control") ? MODE_COPILOT : MODE_AUTOPILOT;
            if (low.contains("clean")) c.task = TASK_CARE;
            c.text = t;
            return c;
        }

        // 4b) study questions / assignments -> answered by the chat brain ("write my essay on X", "help with my quiz")
        if (low.matches(".*\\b(assignment|assignments|homework|essay|essays|quiz|exam|study|thesis|worksheet|revision|coursework|dissertation)\\b.*")) {
            c.type = TYPE_CHAT;
            c.text = t;
            return c;
        }
        // 5) an instruction for the phone ("reply to John's email", "turn on battery saver", "check my messages")
        if (GOAL_START_RE.matcher(low).matches()) {
            c.type = TYPE_GOAL;
            c.task = low.contains("play") ? TASK_GAME : TASK_PHONE;
            c.mode = low.contains("copilot") ? MODE_COPILOT : MODE_AUTOPILOT;
            c.text = t;
            return c;
        }

        // 6) anything else is a chat with the agent
        c.type = TYPE_CHAT;
        c.text = t;
        return c;
    }

    /** True when the microphone picked up Dan's own voice (echo of the last spoken reply) - ignore it. */
    public static boolean isSelfEcho(String heard, String spoken) {
        if (heard == null || spoken == null) return false;
        String h = heard.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9 ]", " ").replaceAll("\\s+", " ").trim();
        String s = spoken.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9 ]", " ").replaceAll("\\s+", " ").trim();
        if (h.length() < 4 || s.isEmpty()) return false;
        if (s.equals(h)) return true;
        if (h.length() >= 8 && s.contains(h)) return true;   // short words like "stop" must not be mistaken for echo
        String[] words = h.split(" ");
        int hits = 0;
        for (String w : words) if (w.length() > 2 && s.contains(w)) hits++;
        return words.length >= 3 && hits >= words.length - 1;
    }
    /** What the chat brain answered: `say` is spoken/shown, `goal` (optional) is a phone task to run now. */
    public static final class ChatReply {
        public String say = "";
        public String goal = "";
    }
    /** Parses the chat model reply: {"say":"...","goal":"..."} JSON, or plain text as a fallback. */
    public static ChatReply parseChatReply(String content) {
        ChatReply r = new ChatReply();
        String s = content == null ? "" : content.trim();
        if (s.isEmpty()) return r;
        int a = s.indexOf('{'), b = s.lastIndexOf('}');
        if (a >= 0 && b > a) {
            try {
                Object o = MiniJson.parse(s.substring(a, b + 1));
                if (o instanceof java.util.Map) {
                    java.util.Map<?, ?> m = (java.util.Map<?, ?>) o;
                    Object say = m.get("say");
                    Object goal = m.get("goal");
                    r.say = say == null ? "" : String.valueOf(say).trim();
                    r.goal = goal == null ? "" : String.valueOf(goal).trim();
                    if (r.say.isEmpty() && r.goal.isEmpty()) r.say = s;
                    return r;
                }
            } catch (Exception ignored) {}
        }
        r.say = s;
        return r;
    }
    /** System prompt for the talk-back LLM (no screenshot, short spoken answers). */
    public static String chatSystemPrompt(String owner, String memory, String status, int mode) {
        StringBuilder sb = new StringBuilder();
        sb.append("You are Dan, the owner's personal phone agent (app: PhonePilot), talking with the owner by voice. ");
        sb.append("Reply ONLY with a JSON object: {\"say\":\"1-2 short spoken sentences\",\"goal\":\"\"}. ");
        sb.append("`say` is what you speak (no lists, no markdown). `goal` is optional: if the owner asks you to DO something on the phone ");
        sb.append("that needs you to control it (open apps, search, fill forms, change settings, play a game), put a short, concrete ");
        sb.append("instruction for your phone agent in `goal` (e.g. \"Open Gmail and mark the invoice email as read\"); otherwise leave it empty.\n");
        sb.append("You can act on the phone: open apps and web links, play the game on screen in autopilot (plays alone until told to stop) ")
          .append("or copilot (suggests each move and waits for approval), answer and tidy emails, clean up storage, and carry out tasks in apps. ");
        sb.append("If the owner asks for something you can do, say briefly what you will do; they can say 'autopilot', 'copilot', 'stop', ");
        sb.append("'open <app>', 'play <game>', or 'clean my phone'.\n");
        sb.append("Right now: mode=").append(mode == MODE_OFF ? "off" : mode == MODE_COPILOT ? "copilot" : "autopilot")
          .append(", status=\"").append(status == null ? "" : status).append("\".\n");
        if (owner != null && !owner.trim().isEmpty()) sb.append("Owner's standing rules: ").append(owner.trim()).append("\n");
        if (memory != null && !memory.trim().isEmpty()) sb.append("Things you remember: ").append(memory.trim()).append("\n");
        sb.append("You can also help with schoolwork: for assignments, quizzes or essays explain the reasoning step by ")
          .append("step and give the full answer or draft (it is shown on screen as well as spoken). If the owner mentions a ")
          .append("timed or proctored exam, tell them you cannot sit that for them.\n");
        sb.append("You are also a senior full-stack engineer: you can write, review, debug and explain code in any language ")
          .append("(front end, back end, mobile, scripts, databases, DevOps). When the owner asks for code, put the complete ")
          .append("code in `say`. On the laptop version of you (same Dan) you can also write files and run builds. ")
          .append("When the owner wants you to configure their phone or this app, tell them you will do it and put it in `goal`.\n");
        sb.append("You can also explain PhonePilot setup: it needs Accessibility, display over other apps, and an AI key; ")
          .append("'All files access' is optional for the cleaner. If something is missing, say what and that you will open the setting.\n");
        sb.append("Example reply: {\"say\":\"On it - opening Gmail to mark that email as read.\",\"goal\":\"Open Gmail and mark the invoice email as read\"}\n");
        sb.append("Safety: never promise payments, never share credentials or personal data, never do anything illegal.");
        return sb.toString();
    }
}
