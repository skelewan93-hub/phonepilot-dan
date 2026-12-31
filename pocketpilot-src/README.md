# PocketPilot AI â€” Game, Trading & Study Copilot

Built with KAFbuilder â€” the all-in-one AI app builder.

Open `index.html` in a browser or host it on any static host (Netlify, Vercel, GitHub Pages).

## Backend
The app's data lives in KAFbuilder's hosted database:

- REST: `https://kafbuilder.net/api/run/55f50943-b295-48fe-9007-d2b13d166c13/db/<collection>` (GET list, POST create)
- `https://kafbuilder.net/api/run/55f50943-b295-48fe-9007-d2b13d166c13/db/<collection>/<id>` (GET, PUT, DELETE)
- AI: POST `https://kafbuilder.net/api/run/55f50943-b295-48fe-9007-d2b13d166c13/ai` with `{ "prompt": "..." }`
## Dan fixes (added 2026-12-31)
- window.db falls back to localStorage when the page runs outside KAFbuilder's own origin or inside a sandboxed iframe (the shared /p/... page uses sandbox without allow-same-origin, so the /api/run/*/db calls were blocked and every feature did nothing).
- AI: 'Use DeepSeek Flush' is ON by default, model deepseek-v4-flash, base https://api.deepseek.com/chat/completions. Paste your DeepSeek API key in Settings -> AI Model Engine -> Save AI Settings (chat, plans, autopilot decisions, study, trading chat start working). DeepSeek allows browser CORS.
- Built-in KAFbuilder AI fallback shows a friendly note instead of failing when unavailable.
- Live Dan widget (green button bottom-right): live chat/quick actions to the real PhonePilot phone agent via https://dan.kafbuilder.net (?k= link code; double-click the widget header to paste it).
- Everything else (design, tabs, paper trading with live crypto/forex prices, pong, game library, study, phone care) unchanged.
