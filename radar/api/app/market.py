"""Telegram Gift listing projections from an authorized upstream feed."""
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import GiftListing


async def collections(db: AsyncSession, search: str = "", limit: int = 20):
    query = select(GiftListing).order_by(GiftListing.listed_at.desc()).limit(min(limit, 50))
    if search:
        query = query.where(GiftListing.collection.ilike(f"%{search}%"))
    rows = (await db.scalars(query)).all()
    return {"collections": [
        {"id": row.id, "name": row.collection, "title": row.title,
         "url": row.url, "price_ton": row.price_ton,
         "listed_at": row.listed_at.isoformat()}
        for row in rows
    ], "source": "Authorized feed", "configured": True,
    "as_of": datetime.now(timezone.utc).isoformat()}
