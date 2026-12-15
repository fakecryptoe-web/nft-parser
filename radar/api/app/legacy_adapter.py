"""Pure projection of the legacy parser's listing event shape.

This module does not connect to 0351.app or query Telegram user profiles.
Only call it from an authorized data feed integration.
"""
import re


def project_listing(message: dict) -> dict | None:
    if message.get("type") != "live":
        return None
    card = message.get("card") or {}
    event = message.get("event") or {}
    listing = card.get("listing") or {}
    if (event.get("market") or listing.get("market")) != "telegram":
        return None
    collection = str(card.get("collection") or "").strip()
    slug = str(card.get("slug") or "").strip()
    if not collection or not re.fullmatch(r"[A-Za-z0-9_-]+", slug):
        return None
    raw_price = listing.get("priceTon")
    try:
        price = float(raw_price) if raw_price is not None else None
    except (TypeError, ValueError):
        price = None
    if price is not None and price < 0:
        price = None
    return {"id": slug, "collection": collection[:160], "title": str(card.get("name") or collection)[:256], "url": f"https://t.me/nft/{slug}", "price_ton": price}

