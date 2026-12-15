import asyncio
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
import httpx
from app.config import settings
from app.db import Session
from app.models import Payment, User


def valid_payload(payload: str, user_id: int) -> bool:
    signature = hmac.new(settings.jwt_secret.encode(), f"pro:{user_id}".encode(), hashlib.sha256).hexdigest()[:20]
    return hmac.compare_digest(payload, f"pro:{user_id}:{signature}")


async def handle_payment(message: dict):
    payment = message["successful_payment"]
    user_id = message["from"]["id"]
    if payment.get("currency") != "XTR" or payment.get("total_amount") != settings.pro_stars_price or not valid_payload(payment.get("invoice_payload", ""), user_id):
        return
    charge = payment.get("telegram_payment_charge_id")
    if not charge:
        return
    async with Session() as db:
        if await db.get(Payment, charge):
            return
        user = await db.get(User, user_id)
        if user is None:
            user = User(id=user_id)
            db.add(user)
        expiry = payment.get("subscription_expiration_date")
        until = datetime.fromtimestamp(expiry, timezone.utc) if expiry else datetime.now(timezone.utc) + timedelta(days=30)
        user.plan = "pro"
        user.plan_until = max(user.plan_until or datetime.now(timezone.utc), until)
        db.add(Payment(charge_id=charge, user_id=user_id, amount=settings.pro_stars_price))
        await db.commit()


async def run_bot():
    offset = 0
    async with httpx.AsyncClient(timeout=35) as client:
        while True:
            try:
                result = await client.get(f"https://api.telegram.org/bot{settings.bot_token}/getUpdates", params={"offset": offset, "timeout": 25, "allowed_updates": '["message","pre_checkout_query"]'})
                result.raise_for_status()
                for update in result.json().get("result", []):
                    offset = max(offset, update["update_id"] + 1)
                    checkout = update.get("pre_checkout_query")
                    if checkout:
                        ok = checkout.get("currency") == "XTR" and checkout.get("total_amount") == settings.pro_stars_price and valid_payload(checkout.get("invoice_payload", ""), checkout["from"]["id"])
                        await client.post(f"https://api.telegram.org/bot{settings.bot_token}/answerPreCheckoutQuery", json={"pre_checkout_query_id": checkout["id"], "ok": ok, **({} if ok else {"error_message": "Invalid Radar subscription"})})
                    message = update.get("message") or {}
                    if "successful_payment" in message:
                        await handle_payment(message)
                    if message.get("text", "").split()[0:1] == ["/start"]:
                        await client.post(f"https://api.telegram.org/bot{settings.bot_token}/sendMessage", json={"chat_id": message["chat"]["id"], "text": "FakeCryptoe Radar — Telegram Gift intelligence. Open the app to explore listings and set alerts.", "reply_markup": {"inline_keyboard": [[{"text": "Open Radar", "web_app": {"url": settings.next_public_app_url}}]]}})
            except (httpx.HTTPError, ValueError, KeyError):
                await asyncio.sleep(5)
