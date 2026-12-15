# FakeCryptoe Radar — Telegram Gifts SaaS

This is a new `radar/` application alongside the legacy Python parser. The legacy parser is not run by the SaaS. Its gift collection model and `t.me/nft/<slug>` links informed the listing schema. It uses a 0351.app WebSocket feed and Pyrogram user accounts; do not run that collector for a public subscription service until commercial data rights and Telegram API compliance have been verified.

## Services

- Next.js Mini App with Telegram authentication, gift listing explorer, collection analytics, filters, watchlist, alerts, profile, and admin overview.
- FastAPI with PostgreSQL storage, signed Telegram initData login, per-plan limits, and authorized listing ingestion.
- Worker for alert delivery and bot polling.
- Telegram Stars recurring Pro subscription (30 days). Successful payments are stored idempotently; invoice price is set by the server. No card payments inside Telegram.
- Nginx HTTPS front end; Docker Compose for Ubuntu 24.04.

## Configuration

Copy `.env.example` to `.env`. Fill every secret with a strong value. `.env` must never be committed. The example uses a free `sslip.io` hostname that encodes the server IP; verify that it resolves and that ports 80/443 are open. Telegram bot token, JWT secret, database password, and ingest key must be stored only in the environment.

The ingestion endpoint `POST /ingest/listing` requires `X-Ingest-Key` and accepts a unique listing ID, collection name, title, `https://t.me/nft/<slug>` URL, and optional price in TON. It is for a data source you are authorized to redistribute. The source must handle its own permissions and rate limits. If no feed is connected, the explorer accurately shows no data.

## Deployment

Install Docker Engine, Compose plugin, and Certbot on Ubuntu 24.04. Before starting Nginx, issue a Let's Encrypt certificate for the configured domain with `certbot certonly --standalone -d "$DOMAIN"`. Make `deploy/certs` a symlink to `/etc/letsencrypt` on the host. Configure Certbot renewal and an Nginx reload hook. Then run `docker compose up -d --build`, check `docker compose ps`, and check `https://$DOMAIN/api/health`. Configure the Mini App URL in BotFather. Verify `/start`, signed login, invoice purchase, renewal, and alert delivery with a real Telegram account before public release.

The current local environment cannot reach the VPS and has no Docker/npm, so this repository branch has not been deployed or end-to-end tested. Rotate the bot token and VPS password shared in chat before deployment.

