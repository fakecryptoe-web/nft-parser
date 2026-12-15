import hashlib
import hmac
import json
import time
from urllib.parse import urlencode
import pytest
from fastapi import HTTPException
from app.auth import verify_init_data


def signed(token="test-token"):
    data = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 123, "first_name": "Test"}, separators=(",", ":"))}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def test_valid_signature():
    assert verify_init_data(signed(), "test-token")["id"] == 123


def test_wrong_token():
    with pytest.raises(HTTPException):
        verify_init_data(signed(), "other-token")


def test_tampering():
    with pytest.raises(HTTPException):
        verify_init_data(signed().replace("123", "124"), "test-token")
