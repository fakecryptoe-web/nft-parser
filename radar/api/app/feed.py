"""Read the 0351 Telegram listing feed using the legacy parser protocol."""
import asyncio
import json
import logging
import re
import httpx
import websockets
from redis.asyncio import Redis
from app.config import settings
from app.db import Session
from app.legacy_adapter import project_listing
from app.models import GiftListing

log = logging.getLogger(__name__)


async def site_key() -> str:
    if settings.o351_key:
        return settings.o351_key
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get("https://0351.app/live")
        response.raise_for_status()
    match = re.search(r"o351_site_[A-Za-z0-9]+", response.text)
    if not match:
        raise RuntimeError("0351 site key unavailable")
    return match.group(0)


async def feed_once():
    key = await site_key()
    async with websockets.connect("wss://0351.app/v1/ws", origin="https://0351.app", ping_interval=20, ping_timeout=20, max_size=2**22) as ws:
        await ws.send(json.dumps({"op": "auth", "key": key}))
        hello = json.loads(await asyncio.wait_for(ws.recv(), 30))
        if hello.get("type") != "hello":
            raise RuntimeError("0351 feed authentication failed")
        await ws.send(json.dumps({"op": "live", "kinds": ["listed"], "markets": ["telegram"]}))
        log.info("Telegram Gifts feed connected")
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), 600))
            item = project_listing(event)
            if not item:
                continue
            async with Session() as db:
                existing = await db.get(GiftListing, item["id"])
                if existing is None:
                    db.add(GiftListing(**item))
                else:
                    existing.collection, existing.title, existing.url, existing.price_ton = item["collection"], item["title"], item["url"], item["price_ton"]
                await db.commit()
            redis = Redis.from_url(settings.redis_url)
            try:
                await redis.set("radar:feed:last_event", item["id"], ex=86400)
            finally:
                await redis.aclose()


async def run_feed():
    backoff = 5
    while True:
        try:
            await feed_once()
        except Exception as exc:
            log.warning("Feed disconnected: %s", exc)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)
        else:
            backoff = 5

