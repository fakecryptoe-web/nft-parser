from app.legacy_adapter import project_listing


def test_projects_public_listing_without_seller_profile():
    event = {"type": "live", "event": {"market": "telegram"}, "card": {"collection": "B-day Candle", "slug": "BdayCandle-123", "owner": {"username": "private"}, "listing": {"priceTon": 12.5}}}
    result = project_listing(event)
    assert result == {"id": "BdayCandle-123", "collection": "B-day Candle", "title": "B-day Candle", "url": "https://t.me/nft/BdayCandle-123", "price_ton": 12.5}
    assert "private" not in str(result)


def test_rejects_non_telegram_or_invalid_slug():
    assert project_listing({"type": "live", "event": {"market": "other"}, "card": {"collection": "Gift", "slug": "good"}}) is None
    assert project_listing({"type": "live", "event": {"market": "telegram"}, "card": {"collection": "Gift", "slug": "bad/path"}}) is None

