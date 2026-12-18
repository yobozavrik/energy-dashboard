import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from energy_dashboard.core.tg_auth import (
    create_session_token,
    is_local_request,
    parse_allowed_ids,
    verify_session_token,
    verify_telegram_init_data,
)


def make_init_data(token: str, uid: int, auth_date: int | None = None) -> str:
    data = {
        "auth_date": str(auth_date or int(time.time())),
        "user": json.dumps({"id": uid, "first_name": "Test"}),
    }
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def test_valid_init_data_for_whitelisted_user(bot_token):
    ok, user, _ = verify_telegram_init_data(make_init_data(bot_token, 42), bot_token, {42})
    assert ok and user["id"] == 42


def test_empty_whitelist_denies_everyone(bot_token):
    ok, _, msg = verify_telegram_init_data(make_init_data(bot_token, 42), bot_token, set())
    assert not ok
    assert "порожній" in msg


def test_user_not_in_whitelist_denied(bot_token):
    ok, _, _ = verify_telegram_init_data(make_init_data(bot_token, 7), bot_token, {42})
    assert not ok


def test_tampered_signature_denied(bot_token):
    init = make_init_data(bot_token, 42).replace("Test", "Evil")
    ok, _, _ = verify_telegram_init_data(init, bot_token, {42})
    assert not ok


def test_expired_init_data_denied(bot_token):
    old = int(time.time()) - 3 * 86400
    ok, _, _ = verify_telegram_init_data(make_init_data(bot_token, 42, old), bot_token, {42})
    assert not ok


def test_session_token_roundtrip_and_whitelist(bot_token):
    tok = create_session_token({"id": 42, "first_name": "A"}, bot_token)
    assert verify_session_token(tok, bot_token, {42})
    assert verify_session_token(tok, bot_token, set()) is None
    assert verify_session_token(tok, bot_token, {1}) is None
    assert verify_session_token(tok + "x", bot_token, {42}) is None


def test_local_request_detection():
    assert is_local_request("127.0.0.1", {})
    assert is_local_request("192.168.1.10", {})
    assert not is_local_request("8.8.8.8", {})
    # Anything relayed by a tunnel/proxy is treated as external even from loopback
    assert not is_local_request("127.0.0.1", {"cf-connecting-ip": "1.2.3.4"})
    assert not is_local_request("127.0.0.1", {"x-forwarded-for": "1.2.3.4"})


def test_parse_allowed_ids():
    assert parse_allowed_ids("1, 2;3 x") == {1, 2, 3}
    assert parse_allowed_ids("") == set()


def test_dns_rebinding_host_not_trusted():
    from energy_dashboard.core.tg_auth import is_trusted_local

    assert is_trusted_local("192.168.1.5", {"host": "192.168.1.10:8090"})
    assert is_trusted_local("127.0.0.1", {"host": "localhost:8090"})
    assert is_trusted_local("192.168.1.5", {"host": "energy.local:8090"})
    assert not is_trusted_local("192.168.1.5", {"host": "evil.example.com:8090"})


def test_cross_origin_not_trusted():
    from energy_dashboard.core.tg_auth import is_trusted_local

    h = {"host": "192.168.1.10:8090", "origin": "https://evil.example.com"}
    assert not is_trusted_local("192.168.1.5", h)
    h_same = {"host": "192.168.1.10:8090", "origin": "http://192.168.1.10:8090"}
    assert is_trusted_local("192.168.1.5", h_same)


def test_webapp_origin_allowed_when_host_rewritten():
    from energy_dashboard.core.tg_auth import is_same_origin

    h = {"host": "127.0.0.1:8090", "origin": "https://energy.example.com"}
    assert not is_same_origin(h)
    assert is_same_origin(h, "https://energy.example.com")
