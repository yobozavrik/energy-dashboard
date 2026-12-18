import gzip
import sqlite3

import pytest


def test_coercion_of_types(tmp_db):
    saved = tmp_db.save_settings(
        {"poll_interval_sec": "10", "tariff_day_uah": "4,5", "tg_notify_ev": "false", "unknown_key": 1}
    )
    assert saved["poll_interval_sec"] == 10
    assert saved["tariff_day_uah"] == 4.5
    assert saved["tg_notify_ev"] is False
    assert "unknown_key" not in saved


@pytest.mark.parametrize(
    "payload",
    [
        {"poll_interval_sec": "abc"},
        {"poll_interval_sec": 1},
        {"outage_group": 99},
        {"tariff_day_uah": None},
        {"tg_notify_ev": "maybe"},
    ],
)
def test_invalid_values_rejected(tmp_db, payload):
    with pytest.raises(ValueError):
        tmp_db.save_settings(payload)


def test_backup_strips_secrets(tmp_db, tmp_path):
    tmp_db.save_settings({"tuya_local_key": "SECRET_KEY", "tg_bot_token": "1:SECRET", "outage_group": 3})
    bk = tmp_db.create_backup_file(tmp_path / "bk", keep=2)
    raw = gzip.decompress(open(bk["path"], "rb").read())
    assert b"SECRET" not in raw
    restored = tmp_path / "restored.db"
    restored.write_bytes(raw)
    keys = {r[0] for r in sqlite3.connect(restored).execute("SELECT key FROM settings")}
    assert "outage_group" in keys and "tuya_local_key" not in keys
