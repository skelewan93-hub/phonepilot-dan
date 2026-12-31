package com.phonepilot.agent;

import java.util.HashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Turns the model's raw reply into an {@link Action}. Tolerates code fences, chatter around the
 * JSON object, numeric strings and the common action synonyms models like to emit.
 * Throws IllegalArgumentException with a user-safe message when the reply is unusable.
 */
public final class ActionParser {
    private ActionParser() {}

    private static final Map<String, String> SYNONYMS = new HashMap<>();
    static {
        SYNONYMS.put("click", "tap");
        SYNONYMS.put("touch", "tap");
        SYNONYMS.put("press", "tap");
        SYNONYMS.put("tap", "tap");
        SYNONYMS.put("dragging", "swipe");
        SYNONYMS.put("drag", "swipe");
        SYNONYMS.put("scroll", "swipe");
        SYNONYMS.put("swipe", "swipe");
        SYNONYMS.put("longpress", "long_press");
        SYNONYMS.put("long_press", "long_press");
        SYNONYMS.put("long-press", "long_press");
        SYNONYMS.put("hold", "long_press");
        SYNONYMS.put("input", "type");
        SYNONYMS.put("write", "type");
        SYNONYMS.put("type", "type");
        SYNONYMS.put("type_text", "type");
        SYNONYMS.put("text", "type");
        SYNONYMS.put("key", "key");
        SYNONYMS.put("keyevent", "key");
        SYNONYMS.put("press_key", "key");
        SYNONYMS.put("wait", "wait");
        SYNONYMS.put("sleep", "wait");
        SYNONYMS.put("none", "wait");
        SYNONYMS.put("noop", "wait");
        SYNONYMS.put("done", "done");
        SYNONYMS.put("finish", "done");
        SYNONYMS.put("complete", "done");
        SYNONYMS.put("stop", "done");
        SYNONYMS.put("answer", "done");
        SYNONYMS.put("result", "done");
        SYNONYMS.put("remember", "remember");
        SYNONYMS.put("memorize", "remember");
        SYNONYMS.put("note", "remember");
        SYNONYMS.put("save_note", "remember");
        SYNONYMS.put("learn", "remember");
        SYNONYMS.put("open_app", "open_app");
        SYNONYMS.put("launch_app", "open_app");
        SYNONYMS.put("start_app", "open_app");
        SYNONYMS.put("open_url", "open_url");
        SYNONYMS.put("browse", "open_url");
        SYNONYMS.put("goto", "open_url");
        SYNONYMS.put("navigate", "open_url");
    }

    public static Action parse(String content) {
        if (content == null) throw new IllegalArgumentException("empty reply");
        String s = content.trim();
        int first = s.indexOf('{');
        int last = s.lastIndexOf('}');
        if (first < 0 || last <= first) throw new IllegalArgumentException("no JSON object in reply");
        String json = s.substring(first, last + 1);
        Object parsed = MiniJson.parse(json);
        if (!(parsed instanceof Map)) throw new IllegalArgumentException("reply JSON is not an object");
        @SuppressWarnings("unchecked")
        Map<String, Object> m = (Map<String, Object>) parsed;

        Action a = new Action();
        String rawType = lower(str(m.get("action")));
        if (rawType.isEmpty()) rawType = lower(str(m.get("type")));
        if (rawType.isEmpty()) rawType = lower(str(m.get("do")));
        String type = SYNONYMS.get(rawType);
        if (type == null) throw new IllegalArgumentException("unknown action \"" + rawType + "\"");

        Object args = m.get("args");
        if (args instanceof Map) {
            @SuppressWarnings("unchecked")
            Map<String, Object> am = (Map<String, Object>) args;
            for (Map.Entry<String, Object> e : am.entrySet()) if (!m.containsKey(e.getKey())) m.put(e.getKey(), e.getValue());
        }

        a.thought = str(m.get("thought"));
        if (a.thought.isEmpty()) a.thought = str(m.get("reason"));
        if (a.thought.isEmpty()) a.thought = str(m.get("reasoning"));

        Object planRaw = m.get("plan");
        if (planRaw instanceof java.util.List) {
            for (Object step : (java.util.List<?>) planRaw) {
                String s2 = str(step).replace('\n', ' ').trim();
                if (!s2.isEmpty()) a.plan.add(s2.length() > 140 ? s2.substring(0, 140) : s2);
                if (a.plan.size() >= 8) break;
            }
        } else if (planRaw instanceof String && !((String) planRaw).trim().isEmpty()) {
            for (String step : ((String) planRaw).split("\n")) {
                String s2 = step.replaceFirst("^\\s*(?:\\d+\\s*[.)\\-:]\\s*|[-*]\\s*)", "").trim();
                if (!s2.isEmpty()) a.plan.add(s2.length() > 140 ? s2.substring(0, 140) : s2);
                if (a.plan.size() >= 8) break;
            }
        }

        switch (type) {
            case "tap":
            case "long_press":
                requirePoint(m, "x", "y");
                a.x = clamp(num(m.get("x")));
                a.y = clamp(num(m.get("y")));
                break;
            case "swipe": {
                // models sometimes give only a direction: expand it into a real swipe
                String dir = lower(str(m.get("direction")));
                if ((m.get("x2") == null || m.get("y2") == null) && !dir.isEmpty()) {
                    double[] d = directionSwipe(dir);
                    a.x = 500; a.y = 700; a.x2 = 500 + d[0]; a.y2 = 700 + d[1];
                } else {
                    requirePoint(m, "x", "y");
                    a.x = clamp(num(m.get("x")));
                    a.y = clamp(num(m.get("y")));
                    Object x2 = m.get("x2") != null ? m.get("x2") : m.get("to_x");
                    Object y2 = m.get("y2") != null ? m.get("y2") : m.get("to_y");
                    if (x2 == null || y2 == null) throw new IllegalArgumentException("swipe needs x2 and y2");
                    a.x2 = clamp(num(x2));
                    a.y2 = clamp(num(y2));
                }
                break;
            }
            case "type":
                a.text = str(m.get("text"));
                if (a.text.isEmpty()) a.text = str(m.get("message"));
                if (a.text.isEmpty()) throw new IllegalArgumentException("type needs text");
                break;
            case "key": {
                String k = lower(str(m.get("key")));
                if (k.isEmpty()) k = lower(str(m.get("name")));
                k = k.replace("keycode_", "").replace("global_action_", "");
                if ("back_button".equals(k) || "backbutton".equals(k)) k = "back";
                if ("recent".equals(k) || "recent_apps".equals(k) || "overview".equals(k)) k = "recents";
                if ("notification".equals(k) || "shade".equals(k)) k = "notifications";
                if ("return".equals(k) || "done".equals(k)) k = "enter";
                if (!Action.KEYS.contains(k)) throw new IllegalArgumentException("unknown key \"" + k + "\"");
                a.key = k;
                break;
            }
            case "wait": {
                Object ms = m.get("ms") != null ? m.get("ms") : m.get("duration");
                a.ms = ms == null ? 1500 : Math.max(100, Math.min(15000, Math.round(num(ms))));
                break;
            }
            case "open_app":
                a.text = str(m.get("text"));
                if (a.text.isEmpty()) a.text = str(m.get("app"));
                if (a.text.isEmpty()) a.text = str(m.get("package"));
                if (a.text.isEmpty()) a.text = str(m.get("name"));
                if (a.text.isEmpty()) throw new IllegalArgumentException("open_app needs an app name or package");
                break;
            case "open_url":
                a.text = str(m.get("url"));
                if (a.text.isEmpty()) a.text = str(m.get("text"));
                if (a.text.isEmpty()) throw new IllegalArgumentException("open_url needs a url");
                break;
            case "remember":
                a.text = str(m.get("text"));
                if (a.text.isEmpty()) a.text = str(m.get("note"));
                if (a.text.isEmpty()) a.text = str(m.get("message"));
                if (a.text.isEmpty()) throw new IllegalArgumentException("remember needs text");
                break;
            case "done":
                a.message = str(m.get("message"));
                if (a.message.isEmpty()) a.message = a.thought;
                break;
            default:
                throw new IllegalArgumentException("unknown action \"" + rawType + "\"");
        }
        a.type = type;
        return a;
    }

    private static void requirePoint(Map<String, Object> m, String xk, String yk) {
        if (m.get(xk) == null || m.get(yk) == null) throw new IllegalArgumentException("missing coordinates x/y");
    }

    private static double[] directionSwipe(String dir) {
        switch (dir) {
            case "up": return new double[]{0, -500};
            case "down": return new double[]{0, 500};
            case "left": return new double[]{-500, 0};
            case "right": return new double[]{500, 0};
            default: throw new IllegalArgumentException("unknown swipe direction \"" + dir + "\"");
        }
    }

    private static double clamp(double v) {
        if (Double.isNaN(v)) return 0;
        return Math.max(0, Math.min(1000, v));
    }

    private static double num(Object o) {
        if (o instanceof Number) return ((Number) o).doubleValue();
        if (o instanceof String) {
            String s = ((String) o).trim();
            if (s.endsWith("%")) s = s.substring(0, s.length() - 1).trim();
            try { return Double.parseDouble(s); } catch (NumberFormatException ignored) {}
        }
        throw new IllegalArgumentException("expected a number, got " + o);
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o).trim();
    }

    private static String lower(String s) {
        return s == null ? "" : s.toLowerCase(Locale.ROOT).trim();
    }
}
