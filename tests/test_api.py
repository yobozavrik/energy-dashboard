import pytest
from starlette.testclient import TestClient


@pytest.fixture()
def app_mod(tmp_db):
    from energy_dashboard import main

    return main


def local_client(app_mod):
    # No lifespan: background pollers (real devices / network) are never started
    return TestClient(app_mod.app, client=("127.0.0.1", 50000))


def test_health_public(app_mod):
    c = TestClient(app_mod.app)
    assert c.get("/api/health").json()["ok"] is True


def test_external_requires_auth(app_mod):
    c = TestClient(app_mod.app, client=("127.0.0.1", 50000), headers={"CF-Connecting-IP": "1.2.3.4"})
    r = c.get("/api/live")
    assert r.status_code == 401
    assert c.get("/api/settings").status_code == 401


def test_settings_masks_secrets_and_validates(app_mod):
    c = local_client(app_mod)
    r = c.post("/api/settings", json={"tg_bot_token": "1:SECRET", "outage_group": 4})
    body = r.json()
    assert body["tg_bot_token"] == "********" and body["tg_bot_token_set"] is True
    assert body["outage_group"] == 4
    # Masked value posted back must not overwrite the secret
    c.post("/api/settings", json={"tg_bot_token": "********"})
    from energy_dashboard.core import db

    assert db.get_all_settings()["tg_bot_token"] == "1:SECRET"
    bad = c.post("/api/settings", json={"poll_interval_sec": "abc"})
    assert bad.status_code == 400 and bad.json()["ok"] is False


def test_ev_guard_toggle(app_mod):
    c = local_client(app_mod)
    r = c.post("/api/ev/guard", json={"charger_id": "bmw", "enabled": False})
    assert r.status_code == 200 and r.json()["guard_wait_deye_100"] is False
    r = c.post("/api/ev/guard", json={"charger_id": "bmw", "enabled": True})
    assert r.json()["guard_wait_deye_100"] is True


def test_archive_period_bad_date(app_mod):
    c = local_client(app_mod)
    assert c.get("/api/archive/period?date_from=zzz").status_code == 400
    assert c.get("/api/archive/period?days=7").status_code == 200


def test_timer_validation(app_mod):
    c = local_client(app_mod)
    assert c.post("/api/ev/timers", json={"action": "on", "mode": "at", "time_hm": "ab:cd"}).json()["ok"] is False
    assert c.post("/api/ev/timers", json={"action": "on", "mode": "after", "minutes": "x"}).json()["ok"] is False
    r = c.post("/api/ev/timers", json={"action": "off", "mode": "after", "minutes": 30, "charger_id": "ford"}).json()
    assert r["ok"] is True
    tid = r["timer"]["id"]
    assert c.delete(f"/api/ev/timers/{tid}").json()["ok"] is True


def test_current_preset_guard(app_mod):
    c = local_client(app_mod)
    r = c.post("/api/ev/current", json={"amps": 32}).json()
    assert r["ok"] is False


def test_cross_origin_post_blocked(app_mod):
    c = local_client(app_mod)
    r = c.post("/api/system/backup", headers={"Origin": "https://evil.example.com"})
    assert r.status_code == 403
    r = c.post("/api/settings", json={"outage_group": 2}, headers={"Origin": "http://testserver"})
    assert r.status_code == 200


def test_rebinding_host_requires_auth(app_mod):
    c = TestClient(app_mod.app, base_url="http://evil.example.com", client=("127.0.0.1", 50000))
    assert c.get("/api/live").status_code == 401


def test_cross_origin_websocket_rejected(app_mod):
    from starlette.websockets import WebSocketDisconnect

    c = local_client(app_mod)
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/live", headers={"Origin": "https://evil.example.com"}) as ws:
            ws.receive_json()
