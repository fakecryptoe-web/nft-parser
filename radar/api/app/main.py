from datetime import datetime, timezone
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import decode_token, issue_token, verify_init_data
from app.config import settings
from app.db import Base, Session, engine
from app.market import collections
from app.models import Alert, GiftListing, User, Watch

app = FastAPI(title="FakeCryptoe Radar API", docs_url=None, redoc_url=None)


@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def session():
    async with Session() as db:
        yield db


async def current(authorization: str = Header(default=""), db: AsyncSession = Depends(session)) -> User:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Authentication required")
    user = await db.get(User, decode_token(authorization[7:], settings.jwt_secret))
    if not user:
        raise HTTPException(401, "User not found")
    return user


class Login(BaseModel):
    init_data: str


class WatchInput(BaseModel):
    collection_id: str = Field(min_length=3, max_length=128)
    name: str = Field(min_length=1, max_length=256)


class AlertInput(BaseModel):
    collection_id: str = Field(min_length=3, max_length=128)
    below_eth: float = Field(gt=0, le=100000)


class PlanInput(BaseModel):
    plan: str
    until: datetime | None = None


class ListingInput(BaseModel):
    id: str = Field(min_length=3, max_length=160)
    collection: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=256)
    url: str = Field(pattern=r"^https://t\.me/nft/[A-Za-z0-9_-]+$", max_length=512)
    price_ton: float | None = Field(default=None, ge=0)


def effective_plan(user: User) -> str:
    return "pro" if user.plan == "pro" and user.plan_until and user.plan_until > datetime.now(timezone.utc) else "free"


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/auth/telegram")
async def login(body: Login, db: AsyncSession = Depends(session)):
    identity = verify_init_data(body.init_data, settings.bot_token)
    user = await db.get(User, identity["id"])
    if not user:
        user = User(id=identity["id"])
        db.add(user)
    user.username = identity.get("username")
    user.first_name = identity.get("first_name")
    await db.commit()
    return {"token": issue_token(user.id, settings.jwt_secret)}


@app.get("/me")
async def me(user: User = Depends(current)):
    return {"id": user.id, "username": user.username, "first_name": user.first_name, "plan": effective_plan(user), "plan_until": user.plan_until, "admin": user.id in settings.admins}


@app.post("/subscription/invoice")
async def subscription_invoice(user: User = Depends(current)):
    import hashlib
    import hmac
    import httpx
    if settings.pro_stars_price <= 0:
        raise HTTPException(503, "Paid subscriptions are not enabled")
    signature = hmac.new(settings.jwt_secret.encode(), f"pro:{user.id}".encode(), hashlib.sha256).hexdigest()[:20]
    payload = f"pro:{user.id}:{signature}"
    async with httpx.AsyncClient(timeout=12) as client:
        try:
            response = await client.post(f"https://api.telegram.org/bot{settings.bot_token}/createInvoiceLink", json={"title": "Radar Pro", "description": "30 days of Radar Pro access", "payload": payload, "provider_token": "", "currency": "XTR", "prices": [{"label": "Radar Pro", "amount": settings.pro_stars_price}], "subscription_period": 2592000})
            response.raise_for_status()
            result = response.json()
        except httpx.HTTPError:
            raise HTTPException(502, "Telegram payment service unavailable")
    if not result.get("ok"):
        raise HTTPException(502, "Telegram rejected invoice")
    return {"url": result["result"], "price_stars": settings.pro_stars_price}


@app.get("/market/collections")
async def market(search: str = Query(default="", max_length=80), min_floor: float | None = Query(default=None, ge=0), max_floor: float | None = Query(default=None, ge=0), user: User = Depends(current), db: AsyncSession = Depends(session)):
    data = await collections(db, search)
    if min_floor is not None:
        data["collections"] = [v for v in data["collections"] if v["price_ton"] is not None and v["price_ton"] >= min_floor]
    if max_floor is not None:
        data["collections"] = [v for v in data["collections"] if v["price_ton"] is not None and v["price_ton"] <= max_floor]
    return data


@app.get("/market/collection/{collection_id}")
async def collection_analytics(collection_id: str, user: User = Depends(current), db: AsyncSession = Depends(session)):
    listing = await db.get(GiftListing, collection_id)
    if listing is None:
        raise HTTPException(404, "Listing not found")
    stats = (await db.execute(select(func.count(), func.min(GiftListing.price_ton), func.avg(GiftListing.price_ton)).where(GiftListing.collection == listing.collection))).one()
    return {"id": listing.id, "name": listing.collection, "title": listing.title, "url": listing.url, "price_ton": listing.price_ton, "listing_count": stats[0], "floor_ton": stats[1], "average_ton": stats[2], "source": "Authorized feed"}


@app.post("/ingest/listing")
async def ingest(body: ListingInput, x_ingest_key: str = Header(default=""), db: AsyncSession = Depends(session)):
    import hmac
    if not settings.ingest_key or not hmac.compare_digest(x_ingest_key, settings.ingest_key):
        raise HTTPException(401, "Invalid feed key")
    item = await db.get(GiftListing, body.id)
    if item is None:
        item = GiftListing(**body.model_dump())
        db.add(item)
    else:
        item.collection, item.title, item.url, item.price_ton = body.collection, body.title, body.url, body.price_ton
    await db.commit()
    return {"ok": True}


@app.get("/watchlist")
async def watchlist(user: User = Depends(current), db: AsyncSession = Depends(session)):
    rows = (await db.scalars(select(Watch).where(Watch.user_id == user.id).order_by(Watch.id.desc()))).all()
    return [{"id": r.id, "collection_id": r.collection_id, "name": r.name} for r in rows]


@app.post("/watchlist")
async def add_watch(body: WatchInput, user: User = Depends(current), db: AsyncSession = Depends(session)):
    count = await db.scalar(select(func.count()).select_from(Watch).where(Watch.user_id == user.id))
    limit = 100 if settings.pro_stars_price <= 0 or effective_plan(user) == "pro" else 5
    if count >= limit:
        raise HTTPException(403, f"Watchlist limit: {limit}")
    existing = await db.scalar(select(Watch).where(Watch.user_id == user.id, Watch.collection_id == body.collection_id))
    if existing:
        return {"id": existing.id}
    item = Watch(user_id=user.id, collection_id=body.collection_id, name=body.name)
    db.add(item)
    await db.commit()
    return {"id": item.id}


@app.delete("/watchlist/{item_id}")
async def remove_watch(item_id: int, user: User = Depends(current), db: AsyncSession = Depends(session)):
    await db.execute(delete(Watch).where(Watch.id == item_id, Watch.user_id == user.id))
    await db.commit()
    return {"ok": True}


@app.get("/alerts")
async def alerts(user: User = Depends(current), db: AsyncSession = Depends(session)):
    rows = (await db.scalars(select(Alert).where(Alert.user_id == user.id).order_by(Alert.id.desc()))).all()
    return [{"id": r.id, "collection_id": r.collection_id, "below_eth": r.below_eth, "enabled": r.enabled} for r in rows]


@app.post("/alerts")
async def add_alert(body: AlertInput, user: User = Depends(current), db: AsyncSession = Depends(session)):
    count = await db.scalar(select(func.count()).select_from(Alert).where(Alert.user_id == user.id))
    limit = 50 if settings.pro_stars_price <= 0 or effective_plan(user) == "pro" else 1
    if count >= limit:
        raise HTTPException(403, f"Alert limit: {limit}")
    item = Alert(user_id=user.id, **body.model_dump())
    db.add(item)
    await db.commit()
    return {"id": item.id}


@app.delete("/alerts/{item_id}")
async def remove_alert(item_id: int, user: User = Depends(current), db: AsyncSession = Depends(session)):
    await db.execute(delete(Alert).where(Alert.id == item_id, Alert.user_id == user.id))
    await db.commit()
    return {"ok": True}


@app.get("/admin/overview")
async def admin_overview(user: User = Depends(current), db: AsyncSession = Depends(session)):
    if user.id not in settings.admins:
        raise HTTPException(403, "Admin only")
    return {"users": await db.scalar(select(func.count()).select_from(User)), "watchlist_items": await db.scalar(select(func.count()).select_from(Watch)), "alerts": await db.scalar(select(func.count()).select_from(Alert))}


@app.put("/admin/users/{user_id}/plan")
async def set_plan(user_id: int, body: PlanInput, user: User = Depends(current), db: AsyncSession = Depends(session)):
    if user.id not in settings.admins:
        raise HTTPException(403, "Admin only")
    if body.plan not in ("free", "pro") or (body.plan == "pro" and (not body.until or body.until <= datetime.now(timezone.utc))):
        raise HTTPException(422, "Valid future expiry required for Pro")
    target = await db.get(User, user_id)
    if not target:
        raise HTTPException(404, "User not found")
    target.plan, target.plan_until = body.plan, body.until if body.plan == "pro" else None
    await db.commit()
    return {"ok": True}

