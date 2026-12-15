# FakeCryptoe Radar — Telegram Gifts Mini App

Radar lives in `radar/` beside the existing Python parser. It uses the same 0351.app listing WebSocket protocol (`auth` then `live` for Telegram listings). The account/profile inspection logic from the old parser is not run in this SaaS. Only collection, slug, listing title and price are stored; seller profiles are not ingested.

## Services

- Next.js Mini App: Telegram authentication, gift explorer, collection analytics, filters, watchlist, alerts, profile, and admin overview.
- FastAPI/PostgreSQL: signed Telegram initData login, listings, watchlists, alerts, and admin controls.
- Worker: 0351 feed, alert delivery, and bot polling. Redis records feed liveness.
- Telegram Stars recurring subscription code is included but **disabled** while the service is free (`PRO_STARS_PRICE=0`). All users currently have 100 watchlist slots and 50 alerts. Before enabling payment, set a positive price and test invoices, renewals, refunds, and support handling end to end.
- Docker Compose and Nginx HTTPS front end for Ubuntu 24.04.

## Configuration

Copy `.env.example` to `.env`. Fill every secret with a strong value. `.env` must never be committed. The example uses a free `sslip.io` hostname that encodes the server IP; verify DNS and ports 80/443. Store bot token, JWT secret, database password, and ingest key only in environment variables. `O351_KEY` can be supplied as an environment variable or obtained from the public 0351 live page at runtime, matching the original parser.

The ingestion endpoint `POST /ingest/listing` also accepts an authorized external source using `X-Ingest-Key`. The 0351 feed connector is enabled in the worker based on the owner's statement that commercial use is permitted. Confirm the scope of that permission and provider quotas before public release.

## Deployment

Install Docker Engine, Compose plugin, and Certbot on Ubuntu 24.04. Before starting Nginx, issue a Let's Encrypt certificate for the configured domain with `certbot certonly --standalone -d "$DOMAIN"`. Make `deploy/certs` a symlink to `/etc/letsencrypt` on the host. Configure Certbot renewal and an Nginx reload hook. Then run `docker compose up -d --build`, check `docker compose ps`, and check `https://$DOMAIN/api/health`. Configure the Mini App URL in BotFather. Verify `/start`, signed login, feed ingestion, and alert delivery with a real Telegram account before public release.

The current local environment cannot reach the VPS and has no Docker/npm, so this repository branch has not been deployed or end-to-end tested. Rotate the bot token and VPS password shared in chat before deployment.

