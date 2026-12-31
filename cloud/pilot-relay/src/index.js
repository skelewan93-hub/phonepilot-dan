// PhonePilot private relay - serves the iPhone console and relays commands between the browser
// and the PhonePilot phone agent. One Durable Object per link token: the token is the only key,
// nothing is public (the phone pushes its state with X-Pilot-Token; the console needs ?k=<token>).
import { CONSOLE_HTML, POCKETPILOT_HTML, ICON_B64, APK_B64 } from "./assets.js";

const TOKEN_RE = /^[A-Za-z0-9_-]{8,64}$/;
const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });

export class Relay {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.stateData = null;
    this.queue = [];
    this.loaded = false;
  }

  async load() {
    if (this.loaded) return;
    this.stateData = (await this.state.storage.get("state")) || null;
    this.queue = (await this.state.storage.get("queue")) || [];
    this.loaded = true;
  }

  async fetch(req) {
    await this.load();
    const path = new URL(req.url).pathname;
    if (path === "/sync" && req.method === "POST") {
      // phone agent pushes its state and picks up pending browser commands
      const body = await req.json().catch(() => null);
      if (!body || typeof body !== "object") return json({ error: "bad state" }, 400);
      this.stateData = Object.assign({}, body, { _phoneAt: Date.now() });
      await this.state.storage.put("state", this.stateData);
      const cmds = this.queue.splice(0, this.queue.length);
      if (cmds.length) await this.state.storage.put("queue", this.queue);
      return json({ commands: cmds });
    }
    if (path === "/state" && req.method === "GET") {
      if (!this.stateData) return json({ error: "no phone connected yet" }, 404);
      return json(Object.assign({}, this.stateData, { _phoneAgeMs: Date.now() - (this.stateData._phoneAt || 0) }));
    }
    if (path === "/push" && req.method === "POST") {
      // browser command -> queue for the phone
      const cmd = await req.json().catch(() => null);
      if (!cmd || !cmd.cmd) return json({ error: "bad command" }, 400);
      if (this.queue.length >= 30) this.queue.shift();
      this.queue.push(cmd);
      await this.state.storage.put("queue", this.queue);
      return json({ ok: true });
    }
    return json({ error: "not found" }, 404);
  }
}

// One-click pairing: the console asks for a pair id (no token needed), the phone (authenticated by its own
// link code) approves it while its pairing window is open, and only then does the console learn the token.
export class PairHub {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }
  async fetch(req) {
    const url = new URL(req.url);
    const p = url.pathname;
    const store = this.state.storage;
    const TTL = 180000;
    if (p === "/new" && req.method === "POST") {
      const pid = crypto.randomUUID().replace(/-/g, "").slice(0, 16);
      await store.put("pair:" + pid, { ts: Date.now(), status: "pending" });
      return json({ pid });
    }
    if (p === "/status") {
      const pid = url.searchParams.get("pid") || "";
      const rec = await store.get("pair:" + pid);
      if (!rec) return json({ status: "expired" });
      if (rec.status === "pending" && Date.now() - rec.ts > TTL) return json({ status: "expired" });
      if (rec.status === "linked") return json({ status: "linked", token: rec.token });
      return json({ status: rec.status });
    }
    if (p === "/pending") {
      const all = await store.list({ prefix: "pair:" });
      const pids = [];
      for (const [k, rec] of all) {
        if (rec && rec.status === "pending" && Date.now() - rec.ts <= TTL) pids.push(k.slice(5));
      }
      return json({ pids });
    }
    if (p === "/decide" && req.method === "POST") {
      const body = await req.json().catch(() => null);
      if (!body || !body.pid) return json({ ok: false, error: "bad request" }, 400);
      const key = "pair:" + body.pid;
      const rec = await store.get(key);
      if (!rec || Date.now() - rec.ts > TTL) return json({ ok: false, error: "expired" });
      if (body.allow) await store.put(key, { ts: Date.now(), status: "linked", token: String(body.token || "") });
      else await store.put(key, { ts: Date.now(), status: "denied" });
      return json({ ok: true });
    }
    return json({ error: "not found" }, 404);
  }
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (path === "/" || path === "/index.html") {
      return new Response(CONSOLE_HTML, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    if (path === "/icon.png" || path === "/apple-touch-icon.png") {
      const bytes = Uint8Array.from(atob(ICON_B64), (c) => c.charCodeAt(0));
      return new Response(bytes, { headers: { "content-type": "image/png", "cache-control": "max-age=86400" } });
    }
    if (path === "/app.apk" || path === "/update") {
      if (!APK_B64) return new Response("no apk built in", { status: 404 });
      const bytes = Uint8Array.from(atob(APK_B64), (c) => c.charCodeAt(0));
      return new Response(bytes, {
        headers: {
          "content-type": "application/vnd.android.package-archive",
          "content-disposition": 'attachment; filename="PhonePilot.apk"',
          "cache-control": "no-store",
        },
      });
    }
    if (path === "/version") {
      const apkBytes = APK_B64 ? Math.floor(atob(APK_B64).length) : 0;
      return json({ console: "3", apkBytes: apkBytes, updated: "2026-12-31", pages: { console: "/", apk: "/app.apk" } });
    }
    if (path === "/pocketpilot" || path === "/pocketpilot/") {
      return new Response(POCKETPILOT_HTML, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    if (path === "/health") return json({ ok: true, service: "phonepilot-relay" });
    if (!path.startsWith("/api/")) return new Response("Not found", { status: 404 });

    // one-click pairing endpoints: the console has no token yet
    if (path === "/api/pair/request" && request.method === "POST") {
      return env.PAIR.get(env.PAIR.idFromName("global")).fetch("https://pair/new", { method: "POST", body: "{}" });
    }
    if (path === "/api/pair/status" && request.method === "GET") {
      const pid = url.searchParams.get("pid") || "";
      if (!/^[a-f0-9]{8,32}$/.test(pid)) return json({ status: "expired" });
      return env.PAIR.get(env.PAIR.idFromName("global")).fetch("https://pair/status?pid=" + pid);
    }
    const token = url.searchParams.get("k") || request.headers.get("X-Pilot-Token") || "";
    if (!TOKEN_RE.test(token)) return json({ error: "link code required" }, 403);
    if (path === "/api/pair/pending" && request.method === "GET") {
      const r = await env.PAIR.get(env.PAIR.idFromName("global")).fetch("https://pair/pending");
      const data = await r.json();
      // only the phone that owns a token may ask; pids alone are useless without its approval
      return json({ pids: data.pids || [] });
    }
    if (path === "/api/pair/decide" && request.method === "POST") {
      const body = await request.json().catch(() => null);
      if (!body || !body.pid) return json({ ok: false }, 400);
      const decision = { pid: body.pid, allow: !!body.allow, token: token };
      return env.PAIR.get(env.PAIR.idFromName("global")).fetch("https://pair/decide", {
        method: "POST", body: JSON.stringify(decision), headers: { "content-type": "application/json" },
      });
    }

    const stub = env.RELAY.get(env.RELAY.idFromName(token));

    if (path === "/api/agent/sync" && request.method === "POST") {
      return stub.fetch("https://relay/sync", { method: "POST", body: request.body, headers: { "content-type": "application/json" } });
    }
    if (path === "/api/state" && request.method === "GET") {
      return stub.fetch("https://relay/state");
    }
    const map = { "/api/mode": "mode", "/api/goal": "goal", "/api/card": "card", "/api/talk": "talk" };
    if (map[path] && request.method === "POST") {
      const body = await request.text();
      return stub.fetch("https://relay/push", {
        method: "POST",
        body: JSON.stringify({ cmd: map[path], body }),
        headers: { "content-type": "application/json" },
      });
    }
    return json({ error: "not found" }, 404);
  },
};
