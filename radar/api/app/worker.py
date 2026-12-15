import asyncio
from datetime import datetime, timedelta, timezone
import httpx
from sqlalchemy import select
from app.config import settings
from app.db import Session
from app.models import Alert, GiftListing


async def tick():
    async with Session() as db, httpx.AsyncClient(timeout=12) as client:
        rows = (await db.scalars(select(Alert).where(Alert.enabled == True))).all()
        for alert in rows:
            if alert.last_sent_at and alert.last_sent_at > datetime.now(timezone.utc) - timedelta(hours=12):
                continue
            listing = await db.scalar(select(GiftListing).where(GiftListing.collection == alert.collection_id, GiftListing.price_ton.is_not(None), GiftListing.price_ton <= alert.below_eth).order_by(GiftListing.listed_at.desc()).limit(1))
            if listing is None:
                continue
            try:
                sent = await client.post(f"https://api.telegram.org/bot{settings.bot_token}/sendMessage", json={"chat_id": alert.user_id, "text": f"Radar: {listing.collection} listed for {listing.price_ton} TON. {listing.url}"})
                if sent.is_success and sent.json().get("ok"):
                    alert.last_sent_at = datetime.now(timezone.utc)
                    await db.commit()
            except (httpx.HTTPError, ValueError):
                continue
            await asyncio.sleep(0.1)


async def main():
    while True:
        await tick()
        await asyncio.sleep(300)


if __name__ == "__main__":
    from app.bot import run_bot
    from app.feed import run_feed
    async def run():
        await asyncio.gather(main(), run_bot(), run_feed())
    asyncio.run(run())

