package com.phonepilot.agent;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Map;

/**
 * VirusTotal v3 file-hash lookup (pure Java: java.net + MiniJson, no Android imports, JVM-testable).
 * Give it a SHA-256 and it returns how many of VirusTotal's ~70 engines flag it. Free API key from virustotal.com.
 */
public final class VtClient {
    private VtClient() {}

    public static final String DEFAULT_BASE = "https://www.virustotal.com/api/v3/files/";

    public static final class Verdict {
        public boolean found;          // hash known to VirusTotal
        public int malicious;
        public int suspicious;
        public int harmless;
        public int undetected;
        public String name = "";       // most popular detection name
        public String error;

        public boolean ok() { return error == null; }
        public boolean clean() { return ok() && found && malicious == 0 && suspicious == 0; }

        public String summary() {
            if (error != null) return "check failed: " + error;
            if (!found) return "unknown file (no report yet)";
            StringBuilder sb = new StringBuilder();
            sb.append(malicious > 0 ? "DETECTED" : suspicious > 0 ? "SUSPICIOUS" : "clean");
            sb.append(" ").append(malicious).append("/").append(malicious + suspicious + harmless + undetected).append(" engines");
            if (!name.isEmpty()) sb.append(" · ").append(name);
            return sb.toString();
        }
    }

    public static Verdict parseResponse(int status, String body) {
        Verdict v = new Verdict();
        if (status == 404) { v.found = false; return v; }
        if (status < 200 || status >= 300) {
            v.error = "HTTP " + status + ": " + clip(body, 160);
            return v;
        }
        try {
            Object o = MiniJson.parse(body);
            if (!(o instanceof Map)) { v.error = "unexpected response"; return v; }
            Object data = ((Map<?, ?>) o).get("data");
            if (!(data instanceof Map)) { v.error = "no data"; return v; }
            Object attrs = ((Map<?, ?>) data).get("attributes");
            if (!(attrs instanceof Map)) { v.error = "no attributes"; return v; }
            v.found = true;
            Object stats = ((Map<?, ?>) attrs).get("last_analysis_stats");
            if (stats instanceof Map) {
                Map<?, ?> st = (Map<?, ?>) stats;
                v.malicious = intOf(st.get("malicious"));
                v.suspicious = intOf(st.get("suspicious"));
                v.harmless = intOf(st.get("harmless"));
                v.undetected = intOf(st.get("undetected"));
            }
            Object results = ((Map<?, ?>) attrs).get("last_analysis_results");
            if (results instanceof Map) {
                for (Object r : ((Map<?, ?>) results).values()) {
                    if (!(r instanceof Map)) continue;
                    Map<?, ?> rm = (Map<?, ?>) r;
                    if ("malicious".equals(String.valueOf(rm.get("category")))) {
                        v.name = String.valueOf(rm.get("result"));
                        break;
                    }
                }
            }
        } catch (Exception e) {
            v.error = "bad JSON: " + clip(body, 120);
        }
        return v;
    }

    public static Verdict lookup(String apiKey, String sha256, int timeoutSec) {
        Verdict v = new Verdict();
        if (apiKey == null || apiKey.trim().isEmpty()) { v.error = "no VirusTotal API key"; return v; }
        if (sha256 == null || !sha256.matches("[0-9a-fA-F]{64}")) { v.error = "bad sha256"; return v; }
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(DEFAULT_BASE + sha256).openConnection();
            c.setRequestMethod("GET");
            c.setConnectTimeout(10000);
            c.setReadTimeout(Math.max(10, timeoutSec) * 1000);
            c.setRequestProperty("x-apikey", apiKey.trim());
            c.setRequestProperty("Accept", "application/json");
            int code = c.getResponseCode();
            InputStream is = code >= 400 ? c.getErrorStream() : c.getInputStream();
            String body = "";
            if (is != null) {
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
                is.close();
                body = new String(bos.toByteArray(), "UTF-8");
            }
            return parseResponse(code, body);
        } catch (Exception e) {
            v.error = e.getClass().getSimpleName() + ": " + e.getMessage();
            return v;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private static int intOf(Object o) {
        return o instanceof Number ? ((Number) o).intValue() : 0;
    }

    private static String clip(String s, int n) {
        if (s == null) return "";
        s = s.replace('\n', ' ').trim();
        return s.length() <= n ? s : s.substring(0, n) + "…";
    }
}
