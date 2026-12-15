import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl
import jwt
from fastapi import HTTPException


def verify_init_data(raw: str, token: str, max_age: int = 3600) -> dict:
    pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    data = dict(pairs)
    if len(pairs) != len(data) or "hash" not in data or "auth_date" not in data or "user" not in data:
        raise HTTPException(401, "Invalid Telegram data")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()) if k != "hash")
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, data["hash"]):
        raise HTTPException(401, "Invalid Telegram signature")
    try:
        age = time.time() - int(data["auth_date"])
        user = json.loads(data["user"])
        if age < -60 or age > max_age or not isinstance(user.get("id"), int) or user["id"] <= 0:
            raise ValueError()
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        raise HTTPException(401, "Expired or invalid Telegram data")
    return user


def issue_token(user_id: int, secret: str) -> str:
    return jwt.encode({"sub": str(user_id), "exp": int(time.time()) + 86400}, secret, algorithm="HS256")


def decode_token(token: str, secret: str) -> int:
    try:
        return int(jwt.decode(token, secret, algorithms=["HS256"])["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise HTTPException(401, "Invalid session")
