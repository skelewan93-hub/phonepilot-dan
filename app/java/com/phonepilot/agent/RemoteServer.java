package com.phonepilot.agent;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.Enumeration;
import java.util.Locale;

/**
 * Tiny LAN HTTP bridge so the iPhone / any browser can act as the PhonePilot remote control
 * (serves the installable web console at "/" and a small JSON API under /api/*).
 * Pure Java so it can be unit-tested on a desktop JVM.
 */
public final class RemoteServer {
    public interface Bridge {
        /** JSON describing the agent state; called on the HTTP thread (must be thread-safe). */
        String stateJson();
        /** cmd is "mode" | "goal" | "card"; body is the raw JSON request body. */
        void command(String cmd, String body);
    }

    private final int port;
    private final String token;
    private final String html;
    private final Bridge bridge;

    private ServerSocket server;
    private volatile boolean running;
    private Thread thread;
    private byte[] icon;

    public RemoteServer(int port, String token, String html, Bridge bridge) {
        this.port = port;
        this.token = token == null ? "" : token;
        this.html = html == null ? "" : html;
        this.bridge = bridge;
    }

    /** PNG used as the home-screen icon when the console is added to the iPhone home screen. */
    public void setIcon(byte[] png) { this.icon = png; }

    public boolean isRunning() { return running; }

    /** Binds and starts serving. Returns the actual port (useful with port 0 in tests). */
    public int start() throws IOException {
        server = new ServerSocket();
        server.setReuseAddress(true);
        server.bind(new InetSocketAddress("0.0.0.0", port));
        running = true;
        thread = new Thread(this::acceptLoop, "pilot-remote");
        thread.setDaemon(true);
        thread.start();
        return server.getLocalPort();
    }

    public void stop() {
        running = false;
        try { if (server != null) server.close(); } catch (IOException ignored) {}
        server = null;
    }

    private void acceptLoop() {
        while (running) {
            try {
                Socket s = server.accept();
                try { handle(s); } catch (Exception ignored) {} finally { try { s.close(); } catch (IOException ignored) {} }
            } catch (IOException e) {
                if (!running) return;
            }
        }
    }

    private void handle(Socket socket) throws IOException {
        socket.setSoTimeout(5000);
        InputStream in = socket.getInputStream();
        OutputStream out = socket.getOutputStream();
        String head = readHead(in);
        if (head == null) return;
        String[] lines = head.split("\r\n");
        String[] reqLine = lines[0].split(" ");
        if (reqLine.length < 2) { respond(out, 400, "application/json", "{\"error\":\"bad request\"}"); return; }
        String method = reqLine[0].toUpperCase(Locale.ROOT);
        String target = reqLine[1];
        int contentLength = 0;
        String headerToken = "";
        for (int i = 1; i < lines.length; i++) {
            int c = lines[i].indexOf(':');
            if (c <= 0) continue;
            String name = lines[i].substring(0, c).trim().toLowerCase(Locale.ROOT);
            String value = lines[i].substring(c + 1).trim();
            if (name.equals("content-length")) {
                try { contentLength = Integer.parseInt(value); } catch (NumberFormatException ignored) {}
            } else if (name.equals("x-pilot-token")) {
                headerToken = value;
            }
        }
        String body = "";
        if (contentLength > 0) {
            byte[] b = readN(in, Math.min(contentLength, 65536));
            body = new String(b, StandardCharsets.UTF_8);
        }

        String path = target;
        String query = "";
        int q = target.indexOf('?');
        if (q >= 0) { path = target.substring(0, q); query = target.substring(q + 1); }

        if (path.equals("/") || path.equals("/index.html")) {
            respond(out, 200, "text/html; charset=utf-8", html);
            return;
        }
        if (path.equals("/icon.png") || path.equals("/apple-touch-icon.png")) {
            if (icon != null && icon.length > 0) respondBytes(out, 200, "image/png", icon);
            else respond(out, 404, "application/json", "{\"error\":\"no icon\"}");
            return;
        }
        String key = param(query, "k");
        if (key.isEmpty()) key = headerToken;
        if (!token.equals(key)) {
            respond(out, 403, "application/json", "{\"error\":\"bad token\"}");
            return;
        }
        switch (path) {
            case "/api/state":
                if (!method.equals("GET")) { respond(out, 405, "application/json", "{\"error\":\"use GET\"}"); return; }
                respond(out, 200, "application/json", bridge.stateJson());
                return;
            case "/api/mode":
            case "/api/goal":
            case "/api/card":
            case "/api/talk":
                if (!method.equals("POST")) { respond(out, 405, "application/json", "{\"error\":\"use POST\"}"); return; }
                bridge.command(path.substring(5), body);
                respond(out, 200, "application/json", "{\"ok\":true}");
                return;
            default:
                respond(out, 404, "application/json", "{\"error\":\"not found\"}");
        }
    }

    // ---------------------------------------------------------------- plumbing

    private static void respond(OutputStream out, int code, String type, String body) throws IOException {
        byte[] b = body == null ? new byte[0] : body.getBytes(StandardCharsets.UTF_8);
        respondBytes(out, code, type, b);
    }

    private static void respondBytes(OutputStream out, int code, String type, byte[] b) throws IOException {
        String status = code == 200 ? "OK" : code == 400 ? "Bad Request" : code == 403 ? "Forbidden"
                : code == 404 ? "Not Found" : code == 405 ? "Method Not Allowed" : "Error";
        String head = "HTTP/1.1 " + code + " " + status + "\r\n"
                + "Content-Type: " + type + "\r\n"
                + "Content-Length: " + b.length + "\r\n"
                + "Cache-Control: no-store\r\n"
                + "Connection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.US_ASCII));
        out.write(b);
        out.flush();
    }

    /** Reads until CRLFCRLF (returns everything before it), or null on EOF / oversized request. */
    private static String readHead(InputStream in) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        int c1 = -1, c2 = -1, c3 = -1;
        while (bos.size() < 16384) {
            int c = in.read();
            if (c < 0) return null;
            bos.write(c);
            if (c1 == '\r' && c2 == '\n' && c3 == '\r' && c == '\n') {
                byte[] all = bos.toByteArray();
                return new String(all, 0, all.length - 4, StandardCharsets.ISO_8859_1);
            }
            c1 = c2; c2 = c3; c3 = c;
        }
        return null;
    }

    private static byte[] readN(InputStream in, int n) throws IOException {
        byte[] buf = new byte[n];
        int got = 0;
        while (got < n) {
            int r = in.read(buf, got, n - got);
            if (r < 0) break;
            got += r;
        }
        if (got == n) return buf;
        byte[] cut = new byte[got];
        System.arraycopy(buf, 0, cut, 0, got);
        return cut;
    }

    private static String param(String query, String name) {
        if (query == null || query.isEmpty()) return "";
        for (String kv : query.split("&")) {
            int e = kv.indexOf('=');
            String k = e < 0 ? kv : kv.substring(0, e);
            if (k.equals(name)) return e < 0 ? "" : kv.substring(e + 1);
        }
        return "";
    }

    /** Best-effort LAN IPv4 address of this device. */
    public static String lanIp() {
        try {
            Enumeration<NetworkInterface> ifs = NetworkInterface.getNetworkInterfaces();
            for (NetworkInterface ni : Collections.list(ifs)) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InetAddress a : Collections.list(ni.getInetAddresses())) {
                    if (a.isLoopbackAddress()) continue;
                    String h = a.getHostAddress();
                    if (h != null && h.indexOf(':') < 0 && a.isSiteLocalAddress()) return h;
                }
            }
        } catch (Exception ignored) {}
        return null;
    }
}
