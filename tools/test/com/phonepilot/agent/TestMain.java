package com.phonepilot.agent;

import com.sun.net.httpserver.HttpServer;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

/** Plain-JVM tests for the Android-independent core (run with tools/test.ps1). */
public final class TestMain {
    private static int passed = 0;

    public static void main(String[] args) throws Exception {
        testMiniJson();
        testActionParser();
        testPrompt();
        testFmt();
        testRouter();
        testSecurity();
        testRemote();
        testClient();
        System.out.println("ALL TESTS PASSED (" + passed + " checks)");
    }

    private static void check(boolean cond, String what) {
        if (!cond) throw new AssertionError("FAILED: " + what);
        passed++;
    }

    private static void checkEq(Object a, Object b, String what) {
        if (a == null ? b != null : !a.equals(b)) throw new AssertionError("FAILED: " + what + " (got " + a + ", want " + b + ")");
        passed++;
    }

    private static void checkThrows(Runnable r, String what) {
        try { r.run(); } catch (Exception e) { passed++; return; }
        throw new AssertionError("FAILED (expected exception): " + what);
    }

    private static void expectInvalid(String reply, String what) {
        checkThrows(() -> ActionParser.parse(reply), what);
    }

    // ------------------------------------------------------------------ MiniJson

    @SuppressWarnings("unchecked")
    private static void testMiniJson() {
        Map<String, Object> m = (Map<String, Object>) MiniJson.parse("{\"a\":1,\"b\":[true,false,null,\"x\\ny\\u0041\"],\"c\":{\"d\":-2.5e1}}");
        checkEq(((Number) m.get("a")).intValue(), 1, "int");
        List<Object> b = (List<Object>) m.get("b");
        checkEq(b.get(0), Boolean.TRUE, "true");
        checkEq(b.get(1), Boolean.FALSE, "false");
        checkEq(b.get(2), null, "null");
        checkEq(b.get(3), "x\nyA", "escapes");
        checkEq(((Number) ((Map<String, Object>) m.get("c")).get("d")).doubleValue(), -25.0, "number exp");
        checkThrows(() -> MiniJson.parse("{\"a\":}"), "bad json throws");
        checkThrows(() -> MiniJson.parse("{} trailing"), "trailing throws");

        String s = MiniJson.stringify(m);
        Map<String, Object> m2 = (Map<String, Object>) MiniJson.parse(s);
        checkEq(m2.get("b").toString(), m.get("b").toString(), "round trip");
        checkEq(MiniJson.stringify("a\"b\\c\n"), "\"a\\\"b\\\\c\\n\"", "stringify string");
        checkEq(MiniJson.stringify(null), "null", "stringify null");
        checkEq(MiniJson.stringify(Arrays.asList(1, 2)), "[1,2]", "stringify list");
    }

    // ------------------------------------------------------------------ ActionParser

    private static void testActionParser() {
        Action a = ActionParser.parse("{\"thought\":\"tap play\",\"action\":\"tap\",\"x\":512,\"y\":833}");
        checkEq(a.type, "tap", "tap type");
        checkEq(a.x, 512.0, "tap x");
        checkEq(a.y, 833.0, "tap y");
        checkEq(a.thought, "tap play", "thought");

        // code fences + chatter around the JSON
        a = ActionParser.parse("Sure! Here you go:\n```json\n{\"action\":\"click\",\"x\":\"50%\",\"y\":1000}\n```\nDone.");
        checkEq(a.type, "tap", "synonym click -> tap");
        checkEq(a.x, 50.0, "percent string coord");
        checkEq(a.y, 1000.0, "coord");

        // clamping
        a = ActionParser.parse("{\"action\":\"tap\",\"x\":1500,\"y\":-20}");
        checkEq(a.x, 1000.0, "clamp high");
        checkEq(a.y, 0.0, "clamp low");

        a = ActionParser.parse("{\"action\":\"swipe\",\"x\":500,\"y\":800,\"x2\":500,\"y2\":200}");
        checkEq(a.type, "swipe", "swipe");
        checkEq(a.y2, 200.0, "swipe y2");
        checkEq(a.describe(), "swipe(500,800 -> 500,200)", "describe swipe");

        a = ActionParser.parse("{\"action\":\"swipe\",\"direction\":\"up\"}");
        checkEq(a.type, "swipe", "direction swipe");
        check(a.y2 < a.y, "direction up decreases y");

        a = ActionParser.parse("{\"action\":\"hold\",\"x\":10,\"y\":20}");
        checkEq(a.type, "long_press", "hold -> long_press");

        a = ActionParser.parse("{\"action\":\"type\",\"text\":\"hello world\"}");
        checkEq(a.text, "hello world", "type text");

        a = ActionParser.parse("{\"action\":\"key\",\"key\":\"KEYCODE_BACK\"}");
        checkEq(a.key, "back", "key normalize");
        a = ActionParser.parse("{\"action\":\"key\",\"key\":\"recent_apps\"}");
        checkEq(a.key, "recents", "key recents");
        a = ActionParser.parse("{\"action\":\"key\",\"key\":\"notifications\"}");
        checkEq(a.key, "notifications", "key notifications");

        a = ActionParser.parse("{\"action\":\"wait\"}");
        checkEq(a.ms, 1500L, "wait default");
        a = ActionParser.parse("{\"action\":\"wait\",\"ms\":99999}");
        checkEq(a.ms, 15000L, "wait clamped");

        a = ActionParser.parse("{\"action\":\"done\",\"message\":\"level 3 cleared\"}");
        checkEq(a.type, "done", "done");
        checkEq(a.message, "level 3 cleared", "done message");

        // nested "args" style
        a = ActionParser.parse("{\"action\":\"tap\",\"args\":{\"x\":1,\"y\":2}}");
        checkEq(a.y, 2.0, "args nested");

        // remember action + plan field (act on owner's behalf)
        a = ActionParser.parse("{\"action\":\"remember\",\"text\":\"daily reward is bottom right\"}");
        checkEq(a.type, "remember", "remember type");
        checkEq(a.text, "daily reward is bottom right", "remember text");
        a = ActionParser.parse("{\"action\":\"note\",\"note\":\"prefers skipping ads\"}");
        checkEq(a.type, "remember", "note synonym");
        checkEq(a.text, "prefers skipping ads", "note text");
        expectInvalid("{\"action\":\"remember\"}", "remember without text");

        a = ActionParser.parse("{\"plan\":[\"claim daily reward\",\"play level 3\"],\"action\":\"tap\",\"x\":1,\"y\":2}");
        checkEq(a.plan.size(), 2, "plan size");
        checkEq(a.plan.get(0), "claim daily reward", "plan first");
        a = ActionParser.parse("{\"plan\":\"1. open shop\\n2- buy nothing\",\"action\":\"wait\"}");
        checkEq(a.plan.size(), 2, "plan from numbered string");
        checkEq(a.plan.get(1), "buy nothing", "plan numbering stripped");
        a = ActionParser.parse("{\"action\":\"wait\"}");
        checkEq(a.plan.size(), 0, "missing plan is empty");

        // device tools: open app / open url
        a = ActionParser.parse("{\"action\":\"open_app\",\"text\":\"Candy Crush\"}");
        checkEq(a.type, "open_app", "open_app type");
        checkEq(a.text, "Candy Crush", "open_app text");
        a = ActionParser.parse("{\"action\":\"launch_app\",\"app\":\"com.android.chrome\"}");
        checkEq(a.type, "open_app", "launch_app synonym");
        a = ActionParser.parse("{\"action\":\"open_url\",\"url\":\"poki.com/g/x\"}");
        checkEq(a.type, "open_url", "open_url type");
        checkEq(a.text, "poki.com/g/x", "open_url text");
        expectInvalid("{\"action\":\"open_app\"}", "open_app without app");
        expectInvalid("{\"action\":\"open_url\"}", "open_url without url");
        expectInvalid("no json here", "no json");
        expectInvalid("{\"action\":\"fly\",\"x\":1,\"y\":2}", "unknown action");
        expectInvalid("{\"action\":\"tap\"}", "tap without coords");
        expectInvalid("{\"action\":\"swipe\",\"x\":1,\"y\":2}", "swipe without x2/y2");
        expectInvalid("{\"action\":\"type\"}", "type without text");
        expectInvalid("{\"action\":\"key\",\"key\":\"nope\"}", "bad key");
    }

    // ------------------------------------------------------------------ PromptBuilder

    private static void testPrompt() {
        String game = PromptBuilder.systemPrompt(PromptBuilder.TASK_GAME);
        String phone = PromptBuilder.systemPrompt(PromptBuilder.TASK_PHONE);
        String care = PromptBuilder.systemPrompt(PromptBuilder.TASK_CARE);

        check(game.contains("ONE JSON object"), "system asks for JSON");
        check(game.contains("Never confirm a payment"), "system has payment guard");
        check(game.contains("a game is open in the foreground"), "game prompt mentions game");
        check(game.contains("the owner stops you"), "game prompt plays until stopped");
        check(game.contains("runs inside a web browser"), "game prompt covers browser games");
        check(game.contains("ignore the browser tabs"), "game prompt ignores browser chrome");
        check(!phone.contains("a game is open in the foreground"), "phone prompt differs");
        check(phone.contains("carry out the GOAL"), "phone prompt has goal task");
        check(phone.contains("decide sensible sub-goals"), "phone prompt allows initiative");
        check(care.contains("clean and free of wasted space"), "care prompt mentions storage");
        check(care.contains("clear cached data of apps"), "care prompt explains cleanup");
        check(care.contains("NEVER delete photos"), "care prompt protects photos");
        check(care.contains("Clear cache"), "care prompt mentions clear cache");
        check(care.contains("Never confirm a payment"), "care prompt keeps payment guard");

        List<String> hist = new ArrayList<>();
        hist.add("step 1: tap(500,500) — screen changed");
        String us = PromptBuilder.userMessage("Win level 3", 2, 720, 1600, "com.foo.game", true, "Play | Settings", hist, "be careful", 2);
        check(us.contains("Win level 3"), "goal in user msg");
        check(us.contains("Turn 2"), "turn in user msg");
        check(us.contains("com.foo.game (a game)"), "app in user msg");
        check(us.contains("720x1600"), "dimensions in user msg");
        check(us.contains("Play | Settings"), "ui text in user msg");
        check(us.contains("step 1: tap(500,500) — screen changed"), "history in user msg");
        check(us.contains("HINT"), "no-change hint");
        check(us.contains("NOTE: be careful"), "note in user msg");

        // acting on the owner's behalf: profile, standing rules, memory, plan
        String withCtx = PromptBuilder.systemPrompt(PromptBuilder.TASK_GAME,
                "I am Alex. Never spend my money; always claim free daily rewards.",
                "- in game Foo the daily reward button is bottom right",
                Arrays.asList("claim daily reward", "play level 3"));
        check(withCtx.contains("WHO YOU ACT FOR"), "owner section present");
        check(withCtx.contains("act ON THEIR BEHALF"), "standing authority stated");
        check(withCtx.contains("I am Alex. Never spend my money"), "owner rules injected");
        check(withCtx.contains("daily reward button is bottom right"), "memory injected");
        check(withCtx.contains("1. claim daily reward"), "plan step injected");
        check(withCtx.contains("\"remember\""), "remember action documented");
        check(withCtx.contains("override the owner's standing rules"), "safety overrides owner rules");
        String plain = PromptBuilder.systemPrompt(PromptBuilder.TASK_GAME);
        check(plain.contains("(none given"), "empty owner placeholder");
        check(plain.contains("(nothing yet"), "empty memory placeholder");
        check(!plain.contains("1. claim daily reward"), "no plan when empty");
        check(plain.contains("Take initiative"), "game prompt asks for initiative");
        String trade = PromptBuilder.systemPrompt(PromptBuilder.TASK_TRADE);
        check(trade.contains("Trading rules"), "trade prompt has rules");
        check(trade.contains("NEVER transfer or withdraw money"), "trade prompt forbids money movement");
        check(trade.contains("login, password, PIN, 2FA"), "trade prompt stops at login screens");
        check(trade.contains("order preview"), "trade prompt verifies order preview");
        check(trade.contains("margin, leverage, options"), "trade prompt forbids margin unless asked");
        check(trade.contains("Market expertise"), "trade prompt has market expertise");
        check(trade.contains("Forex"), "trade prompt covers forex");
        check(trade.contains("Crypto"), "trade prompt covers crypto");
        check(trade.contains("1 standard lot = 100,000 units"), "trade prompt explains lots");
        check(trade.contains("Never send coins"), "trade prompt forbids coin transfers");
        check(!game.contains("Trading rules"), "game prompt has no trading block");
        check(game.contains("Game skills"), "game skills present in game prompt");
        check(game.contains("How you think"), "thinking loop present");
        check(game.contains("\"open_app\""), "open_app documented");
        check(game.contains("\"open_url\""), "open_url documented");
        check(game.contains("Match-3"), "game skills cover puzzle games");


        String empty = PromptBuilder.userMessage("", 1, 100, 100, null, false, "", new ArrayList<>(), null, 0);
        check(empty.contains("first move"), "empty history placeholder");
        check(!empty.contains("HINT"), "no hint when screen changes");
        check(empty.contains("(no goal given"), "empty goal placeholder");
    }

    // ------------------------------------------------------------------ SecurityRules + VtClient (cleaner / antivirus)
    private static void testSecurity() {
        // stalkerware family names
        check(SecurityRules.isSpyFamilyName("com.mSpy.tracker"), "mspy flagged");
        check(SecurityRules.isSpyFamilyName("KidsGuard Pro"), "kidsguard flagged");
        check(SecurityRules.isSpyFamilyName("com.flexispy.android"), "flexispy flagged");
        check(!SecurityRules.isSpyFamilyName("com.king.candycrushsaga"), "normal game not flagged");
        check(!SecurityRules.isSpyFamilyName("Spyro Reignited"), "spyro game not flagged by family words");
        check(SecurityRules.isSuspiciousPackageName("com.example.stealth.cam"), "stealth package flagged");
        // risk levels
        String[] smsNet = {"android.permission.RECEIVE_SMS", "android.permission.INTERNET"};
        checkEq(SecurityRules.riskLevel("com.normal.app", "Notes", true, new String[]{"android.permission.INTERNET"}), 0, "normal app low");
        check(SecurityRules.riskLevel("com.unknown.src", "Thing", false, smsNet) >= 1, "unknown source + sms/net medium");
        checkEq(SecurityRules.riskLevel("com.mspy.clone", "Sync", true, new String[]{"android.permission.INTERNET"}), 2, "spy family high");
        String[] all = {"android.permission.RECEIVE_SMS", "android.permission.RECORD_AUDIO",
                "android.permission.READ_CONTACTS", "android.permission.INTERNET"};
        check(SecurityRules.riskLevel("com.weird.thing", "X", false, all) >= 1, "full combo raised");
        checkEq(SecurityRules.levelName(2), "HIGH", "level names");
        checkEq(SecurityRules.levelName(0), "low", "low name");
        // junk / broken / healthy files
        check(SecurityRules.isJunkName("install.tmp"), "tmp junk");
        check(SecurityRules.isJunkName("something.log"), "log junk");
        check(SecurityRules.isJunkName("report.part"), "partial download junk");
        check(SecurityRules.isJunkName("~$mydoc.docx"), "office lock junk");
        check(SecurityRules.isJunkName("download.crdownload"), "chrome partial junk");
        check(!SecurityRules.isJunkName("holiday.jpg"), "photo is not junk");
        checkEq(SecurityRules.classify("empty.txt", 0, new byte[0]), "junk", "zero-byte is junk");
        byte[] jpg = {(byte) 0xFF, (byte) 0xD8, (byte) 0xFF, (byte) 0xE0, 0, 0, 0, 0};
        checkEq(SecurityRules.classify("photo.jpg", 100, jpg), "", "real jpeg ok");
        byte[] png = {(byte) 0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A};
        checkEq(SecurityRules.classify("pic.png", 100, png), "", "real png ok");
        checkEq(SecurityRules.classify("broken.jpg", 100, new byte[]{1, 2, 3, 4}), "broken", "bad jpeg magic is broken");
        checkEq(SecurityRules.classify("broken.png", 100, jpg), "broken", "png with jpeg bytes is broken");
        checkEq(SecurityRules.classify("doc.pdf", 100, "%PDF-1.7".getBytes()), "", "pdf ok");
        checkEq(SecurityRules.classify("doc.pdf", 100, "hello".getBytes()), "broken", "bad pdf broken");
        checkEq(SecurityRules.classify("app.apk", 100, new byte[]{'P', 'K', 3, 4, 0, 0}), "", "apk zip ok");
        checkEq(SecurityRules.classify("app.apk", 100, new byte[]{0, 0, 0, 0}), "broken", "truncated apk broken");
        byte[] mp4 = {0, 0, 0, 24, 'f', 't', 'y', 'p'};
        checkEq(SecurityRules.classify("clip.mp4", 100, mp4), "", "mp4 ok");
        checkEq(SecurityRules.classify("clip.mp4", 100, new byte[]{1, 2, 3, 4, 5, 6, 7, 8}), "broken", "bad mp4 broken");
        checkEq(SecurityRules.classify("notes.txt", 100, new byte[]{'h', 'i'}), "", "txt never junk");
        // VirusTotal verdict parsing
        String clean = "{\"data\":{\"attributes\":{\"last_analysis_stats\":{\"malicious\":0,\"suspicious\":0,\"harmless\":60,\"undetected\":10},\"last_analysis_results\":{}}}}";
        VtClient.Verdict v = VtClient.parseResponse(200, clean);
        check(v.found && v.ok() && v.clean(), "clean vt verdict");
        check(v.summary().startsWith("clean 0/70"), "clean summary: " + v.summary());
        String bad = "{\"data\":{\"attributes\":{\"last_analysis_stats\":{\"malicious\":12,\"suspicious\":1,\"harmless\":50,\"undetected\":7},\"last_analysis_results\":{\"A\":{\"category\":\"malicious\",\"result\":\"Trojan.AndroidSpy\"},\"B\":{\"category\":\"harmless\"}}}}}";
        v = VtClient.parseResponse(200, bad);
        check(v.found && v.malicious == 12 && !v.clean(), "malicious counts");
        checkEq(v.name, "Trojan.AndroidSpy", "detection name");
        check(v.summary().startsWith("DETECTED 12/70"), "detected summary: " + v.summary());
        v = VtClient.parseResponse(404, "{\"error\":{\"code\":\"NotFoundError\"}}");
        check(v.ok() && !v.found, "404 -> unknown file, not an error");
        check(v.summary().contains("unknown"), "unknown summary");
        v = VtClient.parseResponse(429, "{\"error\":{\"code\":\"QuotaExceededError\"}}");
        check(!v.ok() && v.error.contains("429"), "rate limit is an error");
        v = VtClient.parseResponse(200, "not json");
        check(!v.ok(), "garbage response is an error");
        v = VtClient.lookup("", "a".repeat(64), 5);
        check(!v.ok() && v.error.contains("no VirusTotal API key"), "missing key reported");
        v = VtClient.lookup("key", "not-a-hash", 5);
        check(!v.ok() && v.error.contains("bad sha256"), "bad hash rejected");
    }
    // ------------------------------------------------------------------ CommandRouter (voice / chat commands)
    private static void testRouter() {
        CommandRouter.Command c = CommandRouter.route("play Candy Crush");
        checkEq(c.type, CommandRouter.TYPE_OPEN_APP, "play game -> open app");
        checkEq(c.app, "candy crush", "game name extracted");
        check(c.play, "play implies autopilot");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "play mode autopilot");
        checkEq(c.task, PromptBuilder.TASK_GAME, "play task game");
        c = CommandRouter.route("Play Subway Surfers on autopilot please");
        checkEq(c.app, "subway surfers", "noise words stripped");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "explicit autopilot");
        c = CommandRouter.route("open candy crush and play it in copilot");
        checkEq(c.type, CommandRouter.TYPE_OPEN_APP, "open and play");
        checkEq(c.app, "candy crush", "app before 'and play it'");
        check(c.play, "and play it => play");
        checkEq(c.mode, CommandRouter.MODE_COPILOT, "copilot mode");
        // the agent is called Dan: the name works as a wake word
        c = CommandRouter.route("Hey Dan, play candy crush");
        checkEq(c.type, CommandRouter.TYPE_OPEN_APP, "dan wake word play");
        checkEq(c.app, "candy crush", "dan wake word strips the name");
        check(c.play, "dan play implies autopilot");
        c = CommandRouter.route("Dan open gmail");
        checkEq(c.type, CommandRouter.TYPE_OPEN_APP, "dan wake word open");
        checkEq(c.app, "gmail", "dan open app name");
        c = CommandRouter.route("Dan, reply to John's email");
        checkEq(c.type, CommandRouter.TYPE_GOAL, "dan wake word goal");
        check(CommandRouter.chatSystemPrompt("", "", "", 0).startsWith("You are Dan"), "chat brain is Dan");
        checkEq(CommandRouter.parseChatReply("{\"say\":\"Hi\",\"goal\":\"\"}").say, "Hi", "chat reply still parsed");
        c = CommandRouter.route("Open Gmail");
        checkEq(c.type, CommandRouter.TYPE_OPEN_APP, "open gmail");
        checkEq(c.app, "gmail", "gmail app");
        check(!c.play, "just open, no autopilot");
        c = CommandRouter.route("launch spotify");
        checkEq(c.app, "spotify", "launch verb");
        c = CommandRouter.route("stop");
        checkEq(c.type, CommandRouter.TYPE_STOP, "stop");
        c = CommandRouter.route("Stop playing!");
        checkEq(c.type, CommandRouter.TYPE_STOP, "stop playing");
        c = CommandRouter.route("shut up");
        checkEq(c.type, CommandRouter.TYPE_STOP, "shut up");
        c = CommandRouter.route("autopilot");
        checkEq(c.type, CommandRouter.TYPE_MODE, "mode switch");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "autopilot switch");
        c = CommandRouter.route("turn on copilot");
        checkEq(c.mode, CommandRouter.MODE_COPILOT, "copilot switch");
        c = CommandRouter.route("take over");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "take over => autopilot");
        c = CommandRouter.route("turn on autopilot");
        checkEq(c.type, CommandRouter.TYPE_MODE, "turn on autopilot is a mode switch, not a goal");
        c = CommandRouter.route("clean my phone");
        checkEq(c.type, CommandRouter.TYPE_GOAL, "clean => goal");
        checkEq(c.task, PromptBuilder.TASK_CARE, "clean task care");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "clean autopilot");
        c = CommandRouter.route("free up space");
        checkEq(c.task, PromptBuilder.TASK_CARE, "free up space => care");
        c = CommandRouter.route("reply to John's email telling him I'll be late");
        checkEq(c.type, CommandRouter.TYPE_GOAL, "reply is a phone goal");
        checkEq(c.task, PromptBuilder.TASK_PHONE, "reply task phone");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "reply autopilot");
        c = CommandRouter.route("turn on battery saver");
        checkEq(c.type, CommandRouter.TYPE_GOAL, "turn on battery saver is a goal");
        c = CommandRouter.route("check my messages");
        checkEq(c.type, CommandRouter.TYPE_GOAL, "check messages goal");
        // trading commands
        c = CommandRouter.route("trade for me");
        checkEq(c.type, CommandRouter.TYPE_GOAL, "trade is a goal");
        checkEq(c.task, CommandRouter.TASK_TRADE, "trade task");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "trade autopilot");
        c = CommandRouter.route("start trading in copilot please");
        checkEq(c.task, CommandRouter.TASK_TRADE, "trading task");
        checkEq(c.mode, CommandRouter.MODE_COPILOT, "trading copilot");
        c = CommandRouter.route("invest 500 in apple");
        checkEq(c.task, CommandRouter.TASK_TRADE, "invest -> trade task");
        // call mode echo filter: Dan's own voice must not trigger him
        check(CommandRouter.isSelfEcho("Dan is on the line go ahead I am listening", "Dan is on the line. Go ahead, I am listening."), "exact echo detected");
        check(CommandRouter.isSelfEcho("autopilot is on", "Autopilot is on. I will play until you tell me to stop."), "echo substring detected");
        check(!CommandRouter.isSelfEcho("play candy crush", "Dan is on the line. Go ahead, I am listening."), "real command is not echo");
        check(!CommandRouter.isSelfEcho("stop", "Autopilot is on. I will play until you tell me to stop."), "short command not echo");
        check(!CommandRouter.isSelfEcho("what time is it", "Opening Gmail."), "unrelated not echo");
        // quick chip "play the game on screen" -> mode switch to autopilot for the game task (nothing to open)
        c = CommandRouter.route("play the game on screen");
        checkEq(c.type, CommandRouter.TYPE_MODE, "play game on screen -> mode");
        checkEq(c.mode, CommandRouter.MODE_AUTOPILOT, "game on screen autopilot");
        checkEq(c.task, CommandRouter.TASK_GAME, "game on screen task");
        c = CommandRouter.route("play this game");
        checkEq(c.type, CommandRouter.TYPE_MODE, "play this game -> mode");
        // Dan can be told to connect / link a device
        c = CommandRouter.route("Dan, connect my iPhone");
        checkEq(c.type, CommandRouter.TYPE_LINK, "connect my iphone -> link");
        c = CommandRouter.route("link my device");
        checkEq(c.type, CommandRouter.TYPE_LINK, "link my device -> link");
        c = CommandRouter.route("pair my ipad please");
        checkEq(c.type, CommandRouter.TYPE_LINK, "pair my ipad -> link");
        c = CommandRouter.route("connect me");
        checkEq(c.type, CommandRouter.TYPE_LINK, "connect me -> link");
        c = CommandRouter.route("connect to wifi");
        check(c.type != CommandRouter.TYPE_LINK, "wifi is not device linking");
        c = CommandRouter.route("link the bluetooth speaker");
        check(c.type != CommandRouter.TYPE_LINK, "bluetooth is not device linking");
        c = CommandRouter.route("play candy crush");
        checkEq(c.type, CommandRouter.TYPE_OPEN_APP, "play still works after link rule");
        // study help goes to the chat brain (answered + spoken), not to phone automation
        c = CommandRouter.route("write my essay on the industrial revolution");
        checkEq(c.type, CommandRouter.TYPE_CHAT, "essay -> study chat");
        c = CommandRouter.route("help me with my homework");
        checkEq(c.type, CommandRouter.TYPE_CHAT, "homework -> study chat");
        c = CommandRouter.route("explain question 3 on my worksheet");
        checkEq(c.type, CommandRouter.TYPE_CHAT, "worksheet -> study chat");
        String chatSys = CommandRouter.chatSystemPrompt("", "", "Idle", CommandRouter.MODE_OFF);
        check(chatSys.contains("schoolwork"), "chat prompt covers schoolwork");
        check(chatSys.contains("proctored exam"), "chat prompt refuses proctored exams");
        check(chatSys.contains("\"say\""), "chat prompt asks for JSON say/goal");
        check(chatSys.contains("\"goal\""), "chat prompt has goal field");
        check(chatSys.contains("Accessibility"), "chat prompt explains setup needs");
        check(chatSys.contains("full-stack engineer"), "Dan is a full-stack engineer");
        check(chatSys.contains("complete "), "code goes into say");
        // chat reply parsing: JSON envelope or plain text fallback
        CommandRouter.ChatReply cr = CommandRouter.parseChatReply("{\"say\":\"On it.\",\"goal\":\"Open Gmail and mark the invoice read\"}");
        checkEq(cr.say, "On it.", "chat reply say");
        checkEq(cr.goal, "Open Gmail and mark the invoice read", "chat reply goal");
        cr = CommandRouter.parseChatReply("Sure, here you go: {\"say\":\"Hello!\",\"goal\":\"\"} done");
        checkEq(cr.say, "Hello!", "chat reply with chatter around json");
        checkEq(cr.goal, "", "empty goal means chat only");
        cr = CommandRouter.parseChatReply("Just a plain spoken answer.");
        checkEq(cr.say, "Just a plain spoken answer.", "plain text fallback");
        checkEq(cr.goal, "", "plain text has no goal");
        cr = CommandRouter.parseChatReply("{\"say\":\"\",\"goal\":\"Open Settings\"}");
        checkEq(cr.goal, "Open Settings", "goal without say still parsed");
        cr = CommandRouter.parseChatReply("");
        checkEq(cr.say, "", "empty reply");
        c = CommandRouter.route("what are you doing right now?");
        checkEq(c.type, CommandRouter.TYPE_CHAT, "question is chat");
        c = CommandRouter.route("hello, how are you?");
        checkEq(c.type, CommandRouter.TYPE_CHAT, "greeting is chat");
        c = CommandRouter.route("");
        checkEq(c.type, CommandRouter.TYPE_CHAT, "empty is chat");
        String sys = CommandRouter.chatSystemPrompt("I am Alex. Never spend money.", "- remembers things",
                "Autopilot armed", CommandRouter.MODE_AUTOPILOT);
        check(sys.contains("I am Alex. Never spend money."), "chat prompt has owner rules");
        check(sys.contains("Autopilot armed"), "chat prompt has status");
        check(sys.contains("spoken sentences"), "chat prompt asks for short spoken answers");
        check(sys.contains("never promise payments"), "chat prompt has safety");
    }
    // ------------------------------------------------------------------ Fmt

    private static void testFmt() {
        checkEq(Fmt.bytes(0), "0 B", "0 bytes");
        checkEq(Fmt.bytes(512), "512 B", "bytes");
        checkEq(Fmt.bytes(1024), "1.0 KB", "1 KB");
        checkEq(Fmt.bytes(1536), "1.5 KB", "1.5 KB");
        checkEq(Fmt.bytes(1024L * 1024 * 1024 * 3 / 2), "1.5 GB", "1.5 GB");
        checkEq(Fmt.bytes(1024L * 1024 * 1024 * 100), "100 GB", "100 GB no decimals");
        checkEq(Fmt.bytes(-5), "0 B", "negative clamps");
        checkEq(Fmt.normalizeUrl("poki.com/game"), "https://poki.com/game", "url adds scheme");
        checkEq(Fmt.normalizeUrl("  http://x.test/a  "), "http://x.test/a", "url keeps scheme");
        checkEq(Fmt.normalizeUrl(""), "", "url empty");
        checkEq(Fmt.normalizeUrl(null), "", "url null");
    }

    // ------------------------------------------------------------------ RemoteServer

    private static String[] http(String method, String url, String body, String tokenHeader) throws Exception {
        java.net.HttpURLConnection c = (java.net.HttpURLConnection) new java.net.URL(url).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(3000);
        c.setReadTimeout(3000);
        if (tokenHeader != null) c.setRequestProperty("X-Pilot-Token", tokenHeader);
        if (body != null) {
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            byte[] b = body.getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(b.length);
            try (OutputStream os = c.getOutputStream()) { os.write(b); }
        }
        int code = c.getResponseCode();
        java.io.InputStream is = code >= 400 ? c.getErrorStream() : c.getInputStream();
        String text = is == null ? "" : new String(readAll(is), StandardCharsets.UTF_8);
        c.disconnect();
        return new String[]{String.valueOf(code), text};
    }

    private static void testRemote() throws Exception {
        final List<String> cmds = new ArrayList<>();
        RemoteServer srv = new RemoteServer(0, "tok123", "<html><body>console</body></html>", new RemoteServer.Bridge() {
            @Override public String stateJson() { return "{\"mode\":1,\"status\":\"Thinking…\"}"; }
            @Override public void command(String cmd, String body) { cmds.add(cmd + "|" + body); }
        });
        int port = srv.start();
        try {
            String base = "http://127.0.0.1:" + port;

            String[] r = http("GET", base + "/", null, null);
            checkEq(r[0], "200", "index status");
            check(r[1].contains("console"), "index serves html");

            r = http("GET", base + "/icon.png", null, null);
            checkEq(r[0], "404", "icon 404 before it is set");
            srv.setIcon(new byte[]{(byte) 0x89, 'P', 'N', 'G', 13, 10, 26, 10});
            r = http("GET", base + "/icon.png", null, null);
            checkEq(r[0], "200", "icon served without token");
            r = http("GET", base + "/apple-touch-icon.png", null, null);
            checkEq(r[0], "200", "apple-touch-icon alias served");

            r = http("GET", base + "/api/state", null, null);
            checkEq(r[0], "403", "state without token forbidden");

            r = http("GET", base + "/api/state?k=wrong", null, null);
            checkEq(r[0], "403", "state with wrong token forbidden");

            r = http("GET", base + "/api/state?k=tok123", null, null);
            checkEq(r[0], "200", "state with token ok");
            check(r[1].contains("Thinking"), "state body passed through");

            r = http("GET", base + "/api/state", null, "tok123");
            checkEq(r[0], "200", "state with header token ok");

            r = http("POST", base + "/api/mode?k=tok123", "{\"mode\":2}", null);
            checkEq(r[0], "200", "mode post ok");
            check(r[1].contains("ok"), "mode response ok");
            checkEq(cmds.get(cmds.size() - 1), "mode|{\"mode\":2}", "mode command forwarded");

            r = http("POST", base + "/api/goal", "{\"task\":2,\"goal\":\"clean\"}", "tok123");
            checkEq(r[0], "200", "goal post ok");
            checkEq(cmds.get(cmds.size() - 1), "goal|{\"task\":2,\"goal\":\"clean\"}", "goal command forwarded");

            r = http("POST", base + "/api/card?k=tok123", "{\"choice\":\"primary\"}", null);
            checkEq(r[0], "200", "card post ok");
            checkEq(cmds.get(cmds.size() - 1), "card|{\"choice\":\"primary\"}", "card command forwarded");

            r = http("GET", base + "/api/mode?k=tok123", null, null);
            checkEq(r[0], "405", "GET on mode rejected");

            r = http("GET", base + "/nope?k=tok123", null, null);
            checkEq(r[0], "404", "unknown path 404");
        } finally {
            srv.stop();
        }
    }

    // ------------------------------------------------------------------ AgentClient (against a local fake server)

    private static void testClient() throws Exception {
        final AtomicReference<String> lastBody = new AtomicReference<>();
        final AtomicReference<String> lastAuth = new AtomicReference<>();
        final AtomicReference<String> lastPath = new AtomicReference<>();
        final int[] mode = {0}; // 0 ok json, 1 reject response_format, 2 error 500, 3 content as list, 4 api error object

        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", ex -> {
            byte[] req = readAll(ex.getRequestBody());
            lastBody.set(new String(req, StandardCharsets.UTF_8));
            lastAuth.set(ex.getRequestHeaders().getFirst("Authorization"));
            lastPath.set(ex.getRequestURI().getPath());
            String resp;
            int code = 200;
            switch (mode[0]) {
                case 1:
                    if (lastBody.get().contains("response_format")) {
                        code = 400;
                        resp = "{\"error\":{\"message\":\"response_format is not supported\"}}";
                    } else {
                        resp = "{\"choices\":[{\"message\":{\"content\":\"{\\\"action\\\":\\\"tap\\\",\\\"x\\\":10,\\\"y\\\":20}\"}}]}";
                    }
                    break;
                case 2:
                    code = 500;
                    resp = "{\"error\":{\"message\":\"server exploded\"}}";
                    break;
                case 3:
                    resp = "{\"choices\":[{\"message\":{\"content\":[{\"type\":\"text\",\"text\":\"{\\\"action\\\":\\\"wait\\\",\\\"ms\\\":500}\"}]}}],\"usage\":{\"prompt_tokens\":120,\"completion_tokens\":15}}";
                    break;
                case 4:
                    code = 401;
                    resp = "{\"error\":{\"message\":\"invalid api key\"}}";
                    break;
                case 5:
                    resp = "{\"choices\":[{\"message\":{\"role\":\"assistant\",\"content\":\"\",\"reasoning_content\":\"thinking about the board...\"}}]}";
                    break;
                default:
                    resp = "{\"choices\":[{\"message\":{\"content\":\"{\\\"thought\\\":\\\"go\\\",\\\"action\\\":\\\"tap\\\",\\\"x\\\":300,\\\"y\\\":400}\"}}],\"usage\":{\"prompt_tokens\":200,\"completion_tokens\":20}}";
            }
            byte[] out = resp.getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().set("Content-Type", "application/json");
            ex.sendResponseHeaders(code, out.length);
            try (OutputStream os = ex.getResponseBody()) { os.write(out); }
        });
        server.start();
        try {
            String base = "http://127.0.0.1:" + server.getAddress().getPort() + "/v1/";
            AgentClient.Config cfg = new AgentClient.Config();
            cfg.baseUrl = base;
            cfg.apiKey = "sk-test";
            cfg.model = "vision-x";
            byte[] jpeg = new byte[]{(byte) 0xFF, (byte) 0xD8, 1, 2, 3, (byte) 0xFF, (byte) 0xD9};

            // 0: happy path
            mode[0] = 0;
            AgentClient.Result r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(r.ok(), "happy path ok: " + r.error);
            checkEq(r.httpStatus, 200, "http 200");
            checkEq(lastPath.get(), "/v1/chat/completions", "endpoint path");
            checkEq(lastAuth.get(), "Bearer sk-test", "auth header");
            checkEq(r.promptTokens, 200, "prompt tokens");
            checkEq(r.completionTokens, 20, "completion tokens");
            Action a = ActionParser.parse(r.content);
            checkEq(a.type, "tap", "parsed action from reply");
            checkEq(a.x, 300.0, "parsed x");

            // request body shape
            @SuppressWarnings("unchecked")
            Map<String, Object> body = (Map<String, Object>) MiniJson.parse(lastBody.get());
            checkEq(body.get("model"), "vision-x", "model in body");
            check(body.get("response_format") != null, "json mode requested");
            List<?> msgs = (List<?>) body.get("messages");
            checkEq(msgs.size(), 2, "two messages");
            @SuppressWarnings("unchecked")
            Map<String, Object> usr = (Map<String, Object>) msgs.get(1);
            List<?> parts = (List<?>) usr.get("content");
            checkEq(parts.size(), 2, "text + image parts");
            @SuppressWarnings("unchecked")
            Map<String, Object> imgPart = (Map<String, Object>) parts.get(1);
            checkEq(imgPart.get("type"), "image_url", "image part type");
            String url = (String) ((Map<?, ?>) imgPart.get("image_url")).get("url");
            check(url.startsWith("data:image/jpeg;base64,"), "image data url");
            check(url.length() > 30, "image base64 present");
            checkEq(((Number) body.get("max_tokens")).intValue(), 1200, "token budget leaves room for reasoning");
            check(body.get("reasoning_effort") == null, "no reasoning_effort when unset");
            // reasoning model (deepseek-v4-flash): reasoning_effort is forwarded; reasoning-only reply is an error
            cfg.reasoningEffort = "low";
            mode[0] = 0;
            r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(r.ok(), "reasoning model happy path: " + r.error);
            body = (Map<String, Object>) MiniJson.parse(lastBody.get());
            checkEq(body.get("reasoning_effort"), "low", "reasoning_effort sent");
            mode[0] = 5;
            r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(!r.ok(), "reasoning-only reply rejected");
            check(r.error.contains("reasoning"), "reasoning error explains itself: " + r.error);
            cfg.reasoningEffort = "";
            mode[0] = 0;

            // 1: provider rejects response_format -> automatic retry without it
            mode[0] = 1;
            r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(r.ok(), "fallback without json mode: " + r.error);
            check(!lastBody.get().contains("response_format"), "retry dropped response_format");
            checkEq(ActionParser.parse(r.content).x, 10.0, "fallback action parsed");

            // 2: server error is reported, not thrown
            mode[0] = 2;
            r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(!r.ok(), "500 is an error");
            check(r.error.contains("HTTP 500"), "error mentions status: " + r.error);
            check(r.error.contains("server exploded"), "error includes body: " + r.error);

            // 3: content as list of parts + usage
            mode[0] = 3;
            r = AgentClient.act(cfg, "SYS", "USER", null, false);
            check(r.ok(), "list content ok");
            Action w = ActionParser.parse(r.content);
            checkEq(w.type, "wait", "wait parsed");
            checkEq(w.ms, 500L, "wait ms parsed");

            // 4: API error object
            mode[0] = 4;
            r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(!r.ok(), "401 not ok");
            check(r.error.contains("HTTP 401"), "api error surfaced: " + r.error);

            // unreachable host -> error result, no exception
            cfg.baseUrl = "http://127.0.0.1:1/v1";
            cfg.timeoutSec = 10;
            r = AgentClient.act(cfg, "SYS", "USER", jpeg, true);
            check(!r.ok(), "connection refused is an error result");

            // endpoint normalisation
            checkEq(AgentClient.endpoint("https://x.test/v1/"), "https://x.test/v1/chat/completions", "endpoint trailing slash");
            checkEq(AgentClient.endpoint("https://x.test/v1/chat/completions"), "https://x.test/v1/chat/completions", "endpoint already full");
        } finally {
            server.stop(0);
        }
    }

    private static byte[] readAll(InputStream is) throws java.io.IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
        return bos.toByteArray();
    }
}
