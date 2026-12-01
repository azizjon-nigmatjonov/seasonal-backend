# seasonal-backend

Five FastAPI services. Each has its own SQLite file in `data/` and its own migrations, and runs them at start.

| Service | Port | Owns |
|---|---|---|
| gateway | 8420 | `/api` for the website, GraphQL for the agent, sessions, limits |
| identity | 8421 | accounts, recovery codes, email |
| content | 8422 | alerts, articles, debates, complaints |
| market | 8423 | listings and their photos |
| community | 8424 | instructors, reviews, trips, notifications, Telegram bot |

`libs/common` has settings, database, auth between services, limits, photo handling and migrations.

`make dev` runs all, `make test`, `make lint`, `make migrate s=content m="add column"`. Settings: `.env.example`. Emails print to the log until `EMAIL_BACKEND` is `smtp` or `resend`.

**Telegram.** With `TELEGRAM_BOT_TOKEN` (from @BotFather) community sends notifications and takes Yes and No back. Without it they stay on the site. Two running servers must not share a token: they would take each other's messages.

## As a server on one computer

`make server-env SITE=https://your-site` once, then `make serve`. It uses ports 9420-9424 on 127.0.0.1; point a tunnel (Tailscale Funnel or Cloudflare Tunnel) at the gateway, 9420. The gateway answers only requests that carry `EDGE_TOKEN`, so put the same value on Vercel. `make backup` copies the databases and photos. `make install-services` starts everything at login and backs up daily (after `make server-env` in seasonal-agent too); logs are in `~/Library/Logs/Seasonal`.
