import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import time
from typing import Any, Dict, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlsplit

from fastapi import Request, WebSocket

SESSION_COOKIE_NAME = "energy_tg_session"
SESSION_TTL_SEC = 86400 * 7  # 7 days
INIT_DATA_MAX_AGE_SEC = 86400  # 24 hours

# Ephemeral per-process fallback secret if bot token is not yet set
_FALLBACK_SECRET = secrets.token_bytes(32)


def parse_allowed_ids(raw: Any) -> Set[int]:
    if not raw:
        return set()
    out: Set[int] = set()
    for part in str(raw).replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


def _signing_key(bot_token: str) -> bytes:
    if bot_token:
        return hashlib.sha256(f"energy-dashboard-session:{bot_token}".encode("utf-8")).digest()
    return _FALLBACK_SECRET


def is_local_request(client_host: Optional[str], headers: Any) -> bool:
    """True only for direct loopback/LAN traffic that did NOT pass through an external proxy/tunnel."""
    proxy_headers = (
        "cf-connecting-ip",
        "cf-ray",
        "x-forwarded-for",
        "x-real-ip",
        "forwarded",
    )
    for h in proxy_headers:
        if headers.get(h):
            return False
    if not client_host:
        return False
    try:
        ip = ipaddress.ip_address(client_host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return client_host in ("localhost", "127.0.0.1", "::1")


_SAFE_HOST_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal")


def _host_only(value: str) -> str:
    """'Host' header or URL -> lowercase hostname without port/brackets."""
    v = (value or "").strip().lower()
    if not v:
        return ""
    if "://" in v:
        return (urlsplit(v).hostname or "").lower()
    if v.startswith("["):
        return v[1:].split("]", 1)[0]
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def _extra_allowed_hosts() -> Set[str]:
    return {h.strip().lower() for h in os.getenv("EXTRA_ALLOWED_HOSTS", "").split(",") if h.strip()}


def is_safe_local_host(host_header: str) -> bool:
    """Host names under which LAN trust may apply (blocks DNS-rebinding via attacker domains)."""
    host = _host_only(host_header)
    if not host:
        return False
    if host in ("localhost",) or host in _extra_allowed_hosts():
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return "." not in host or host.endswith(_SAFE_HOST_SUFFIXES)


def is_same_origin(headers: Any, webapp_url: str = "") -> bool:
    """Browser requests carry Origin; it must be our own host (or the configured Mini App URL host)."""
    origin = headers.get("origin")
    if not origin:
        return True  # non-browser clients (curl, scripts) and same-origin GET navigations
    if origin == "null":
        return False
    o_host = _host_only(origin)
    if o_host == _host_only(headers.get("host") or ""):
        return True
    if webapp_url and o_host == _host_only(webapp_url):
        return True  # tunnel/proxy may rewrite Host; the public Mini App origin stays allowed
    return o_host in _extra_allowed_hosts()


def is_trusted_local(client_host: Optional[str], headers: Any) -> bool:
    """LAN trust requires a direct local client, a non-rebinding Host, and a same-origin browser context."""
    return (
        is_local_request(client_host, headers)
        and is_safe_local_host(headers.get("host") or "")
        and is_same_origin(headers)
    )


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    allowed_ids: Set[int],
    max_age_sec: int = INIT_DATA_MAX_AGE_SEC,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Verify Telegram WebApp initData HMAC-SHA256 signature and user whitelist."""
    if not init_data or not init_data.strip():
        return False, None, "Відсутній Telegram initData"
    if not bot_token:
        return False, None, "TG_BOT_TOKEN не налаштовано на сервері"
    if not allowed_ids:
        # Fail closed: an empty whitelist must never grant access to every Telegram user
        return False, None, "Білий список TG_ALLOWED_USER_IDS порожній — доступ заборонено"

    pairs = parse_qsl(init_data, keep_blank_values=True)
    data = dict(pairs)
    received_hash = data.pop("hash", "")
    if not received_hash:
        return False, None, "В initData відсутній hash"

    # Official Telegram WebApp validation:
    # secret_key = HMAC-SHA256("WebAppData", bot_token)
    # calc_hash  = HMAC-SHA256(secret_key, data_check_string)
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        return False, None, "Невірний підпис Telegram initData"

    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError:
        return False, None, "Некоректний auth_date"

    if auth_date <= 0 or (int(time.time()) - auth_date) > max_age_sec:
        return False, None, "Сесія initData застаріла — перевідкрийте Mini App"

    user_raw = data.get("user")
    if not user_raw:
        return False, None, "В initData немає даних користувача"
    try:
        user = json.loads(user_raw)
    except Exception:
        return False, None, "Помилка розбору user JSON"

    uid = int(user.get("id") or 0)
    if not uid:
        return False, None, "Некоректний Telegram user_id"

    if uid not in allowed_ids:
        return False, None, f"Доступ заборонено для Telegram ID {uid}"

    return True, user, "ok"


def create_session_token(user: Dict[str, Any], bot_token: str) -> str:
    payload = {
        "uid": int(user.get("id") or 0),
        "name": str(user.get("first_name") or user.get("username") or "User"),
        "exp": int(time.time()) + SESSION_TTL_SEC,
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_signing_key(bot_token), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str, bot_token: str, allowed_ids: Set[int]) -> Optional[Dict[str, Any]]:
    if not token or "." not in token or not allowed_ids:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected = hmac.new(_signing_key(bot_token), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        pad = "=" * ((4 - len(b64) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        uid = int(payload.get("uid") or 0)
        if uid not in allowed_ids:
            return None
        return payload
    except Exception:
        return None


def check_request_auth(request: Request, settings: Dict[str, Any]) -> Tuple[bool, str]:
    """Return (authorized, reason) for an HTTP request."""
    client_host = request.client.host if request.client else None
    if is_trusted_local(client_host, request.headers):
        return True, "local"

    if not settings.get("tg_auth_required_external", True):
        return True, "external_open"

    bot_token = str(settings.get("tg_bot_token") or "").strip()
    allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))

    # 1. Session cookie
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok and verify_session_token(cookie_tok, bot_token, allowed_ids):
        return True, "cookie"

    # 2. Direct Telegram initData header
    init_data = request.headers.get("X-Telegram-Init-Data") or ""
    if init_data:
        ok, _user, _msg = verify_telegram_init_data(init_data, bot_token, allowed_ids)
        if ok:
            return True, "init_data"

    return False, "Потрібен вхід через Telegram Mini App"


def check_ws_auth(websocket: WebSocket, settings: Dict[str, Any]) -> Tuple[bool, str]:
    """Return (authorized, reason) for a WebSocket connection."""
    client_host = websocket.client.host if websocket.client else None
    if not is_same_origin(websocket.headers, str(settings.get("tg_webapp_url") or "")):
        return False, "Cross-origin WebSocket"
    if is_trusted_local(client_host, websocket.headers):
        return True, "local"

    if not settings.get("tg_auth_required_external", True):
        return True, "external_open"

    bot_token = str(settings.get("tg_bot_token") or "").strip()
    allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))

    cookie_tok = websocket.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok and verify_session_token(cookie_tok, bot_token, allowed_ids):
        return True, "cookie"

    init_data = websocket.query_params.get("initData") or ""
    if init_data:
        ok, _user, _msg = verify_telegram_init_data(init_data, bot_token, allowed_ids)
        if ok:
            return True, "init_data"

    return False, "Unauthorized WebSocket"
