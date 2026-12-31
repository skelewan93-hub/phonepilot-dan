package com.phonepilot.agent;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Minimal OpenAI-compatible /chat/completions client (vision input, JSON object output). */
public final class AgentClient {
    private AgentClient() {}

    public static final class Config {
        public String baseUrl = "";
        public String apiKey = "";
        public String model = "";
        /** Reasoning models (e.g. deepseek-v4-flash) think before answering; keep room for both. */
        public int maxTokens = 1200;
        /** "low" / "medium" / "high" for reasoning models; empty = omit the field. */
        public String reasoningEffort = "";
        public double temperature = 0.2;
        public int timeoutSec = 90;
    }

    public static final class Result {
        public String content;
        public String error;
        public int httpStatus;
        public int promptTokens = -1;
        public int completionTokens = -1;

        public boolean ok() { return error == null && content != null; }
    }

    /** Sends one turn. Falls back to a request without response_format when the provider rejects it. */
    public static Result act(Config cfg, String system, String user, byte[] jpeg, boolean jsonMode) {
        Result r = request(cfg, system, user, jpeg, jsonMode);
        if (jsonMode && r.httpStatus == 400) r = request(cfg, system, user, jpeg, false);
        return r;
    }

    static String endpoint(String baseUrl) {
        String b = baseUrl == null ? "" : baseUrl.trim();
        while (b.endsWith("/")) b = b.substring(0, b.length() - 1);
        if (b.endsWith("/chat/completions")) return b;
        return b + "/chat/completions";
    }

    static String buildBody(Config cfg, String system, String user, byte[] jpeg, boolean jsonMode) {
        Map<String, Object> root = new LinkedHashMap<>();
        root.put("model", cfg.model);
        root.put("temperature", cfg.temperature);
        root.put("max_tokens", cfg.maxTokens);
        if (cfg.reasoningEffort != null && !cfg.reasoningEffort.trim().isEmpty()) {
            root.put("reasoning_effort", cfg.reasoningEffort.trim());
        }
        if (jsonMode) {
            Map<String, Object> rf = new LinkedHashMap<>();
            rf.put("type", "json_object");
            root.put("response_format", rf);
        }
        List<Object> messages = new ArrayList<>();
        Map<String, Object> sys = new LinkedHashMap<>();
        sys.put("role", "system");
        sys.put("content", system);
        messages.add(sys);

        Map<String, Object> usr = new LinkedHashMap<>();
        usr.put("role", "user");
        List<Object> parts = new ArrayList<>();
        Map<String, Object> tp = new LinkedHashMap<>();
        tp.put("type", "text");
        tp.put("text", user);
        parts.add(tp);
        if (jpeg != null && jpeg.length > 0) {
            Map<String, Object> ip = new LinkedHashMap<>();
            ip.put("type", "image_url");
            Map<String, Object> url = new LinkedHashMap<>();
            url.put("url", "data:image/jpeg;base64," + Base64.getEncoder().encodeToString(jpeg));
            ip.put("image_url", url);
            parts.add(ip);
        }
        usr.put("content", parts);
        messages.add(usr);
        root.put("messages", messages);
        return MiniJson.stringify(root);
    }

    static Result request(Config cfg, String system, String user, byte[] jpeg, boolean jsonMode) {
        Result r = new Result();
        HttpURLConnection c = null;
        try {
            URL url = new URL(endpoint(cfg.baseUrl));
            c = (HttpURLConnection) url.openConnection();
            c.setRequestMethod("POST");
            c.setConnectTimeout(15000);
            c.setReadTimeout(Math.max(10, cfg.timeoutSec) * 1000);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            c.setRequestProperty("Accept", "application/json");
            if (cfg.apiKey != null && !cfg.apiKey.isEmpty()) {
                c.setRequestProperty("Authorization", "Bearer " + cfg.apiKey);
            }
            byte[] body = buildBody(cfg, system, user, jpeg, jsonMode).getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(body.length);
            try (OutputStream os = c.getOutputStream()) {
                os.write(body);
            }
            r.httpStatus = c.getResponseCode();
            String text;
            if (r.httpStatus >= 400) {
                InputStream es = c.getErrorStream();
                text = es != null ? readAll(es) : "";
                String reason = c.getResponseMessage();
                r.error = "HTTP " + r.httpStatus + (reason == null || reason.isEmpty() ? "" : " " + reason)
                        + (text.isEmpty() ? "" : ": " + clip(text, 300));
                return r;
            }
            text = readAll(c.getInputStream());
            parseResponse(text, r);
        } catch (Exception e) {
            String msg = e.getMessage();
            r.error = e.getClass().getSimpleName() + (msg == null ? "" : ": " + msg);
        } finally {
            if (c != null) c.disconnect();
        }
        return r;
    }

    static void parseResponse(String text, Result r) {
        Object o;
        try {
            o = MiniJson.parse(text);
        } catch (Exception e) {
            r.error = "Bad JSON from the server: " + clip(text, 200);
            return;
        }
        if (!(o instanceof Map)) { r.error = "Unexpected server response"; return; }
        Map<?, ?> m = (Map<?, ?>) o;
        Object err = m.get("error");
        Object choices = m.get("choices");
        if (!(choices instanceof List) || ((List<?>) choices).isEmpty()) {
            if (err instanceof Map) {
                Object msg = ((Map<?, ?>) err).get("message");
                r.error = "API error: " + (msg == null ? clip(text, 200) : clip(String.valueOf(msg), 300));
            } else {
                r.error = "No choices in response: " + clip(text, 200);
            }
            return;
        }
        Object first = ((List<?>) choices).get(0);
        if (!(first instanceof Map)) { r.error = "Unexpected choice format"; return; }
        Object message = ((Map<?, ?>) first).get("message");
        if (!(message instanceof Map)) { r.error = "No message in response"; return; }
        Object content = ((Map<?, ?>) message).get("content");
        if (content instanceof String) {
            r.content = (String) content;
        } else if (content instanceof List) {
            StringBuilder sb = new StringBuilder();
            for (Object part : (List<?>) content) {
                if (part instanceof Map) {
                    Object t = ((Map<?, ?>) part).get("text");
                    if (t != null) sb.append(t);
                } else if (part instanceof String) {
                    sb.append(part);
                }
            }
            r.content = sb.toString();
        }
        if (r.content == null || r.content.trim().isEmpty()) {
            Object rc = ((Map<?, ?>) message).get("reasoning_content");
            if (rc instanceof String && !((String) rc).trim().isEmpty()) {
                r.error = "Model spent its whole token budget on reasoning and gave no answer - raise max tokens or lower reasoning effort";
            } else {
                r.error = "Empty reply from the model";
            }
            return;
        }
        r.content = r.content.trim();
        Object usage = m.get("usage");
        if (usage instanceof Map) {
            Object pt = ((Map<?, ?>) usage).get("prompt_tokens");
            Object ct = ((Map<?, ?>) usage).get("completion_tokens");
            if (pt instanceof Number) r.promptTokens = ((Number) pt).intValue();
            if (ct instanceof Number) r.completionTokens = ((Number) ct).intValue();
        }
    }

    private static String readAll(InputStream is) throws IOException {
        if (is == null) return "";
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
        is.close();
        return new String(bos.toByteArray(), StandardCharsets.UTF_8);
    }

    private static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ').trim();
        return s.length() <= n ? s : s.substring(0, n) + "…";
    }
}
