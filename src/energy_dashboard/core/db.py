import gzip
import json
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from .config import DB_PATH, DEFAULT_SETTINGS


class _ClosingConnection(sqlite3.Connection):
    """`with get_conn() as conn:` commits/rolls back AND closes the connection."""

    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS deye_samples (
                ts INTEGER PRIMARY KEY,
                grid_v REAL,
                grid_w INTEGER,
                load_w INTEGER,
                pv1_w INTEGER,
                pv2_w INTEGER,
                pv_total_w INTEGER,
                bat_soc INTEGER,
                bat_v REAL,
                bat_w INTEGER,
                bat_temp REAL,
                inv_temp REAL,
                grid_online INTEGER,
                daily_pv_kwh REAL,
                daily_load_kwh REAL,
                daily_grid_buy_kwh REAL
            );
            CREATE INDEX IF NOT EXISTS idx_deye_samples_ts ON deye_samples(ts);

            CREATE TABLE IF NOT EXISTS ev_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at INTEGER NOT NULL,
                ended_at INTEGER,
                status TEXT NOT NULL,
                kwh_total REAL DEFAULT 0.0,
                peak_kw REAL DEFAULT 0.0,
                avg_kw REAL DEFAULT 0.0,
                cost_uah REAL DEFAULT 0.0,
                source TEXT DEFAULT 'presence',
                notes TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS ev_samples (
                ts INTEGER NOT NULL,
                session_id INTEGER,
                online INTEGER NOT NULL,
                power_w REAL DEFAULT 0.0,
                current_a REAL DEFAULT 0.0,
                voltage_v REAL DEFAULT 0.0,
                session_kwh REAL DEFAULT 0.0,
                temp_c REAL
            );
            CREATE INDEX IF NOT EXISTS idx_ev_samples_ts ON ev_samples(ts);

            CREATE TABLE IF NOT EXISTS alerts_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                level TEXT NOT NULL,
                code TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                resolved_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_alerts_log_ts ON alerts_log(ts);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS weather_samples (
                ts INTEGER PRIMARY KEY,
                temp_c REAL,
                feels_c REAL,
                humidity INTEGER,
                cloud_cover INTEGER,
                wind_ms REAL,
                pressure_hpa REAL,
                solar_wm2 REAL,
                desc TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_weather_samples_ts ON weather_samples(ts);

            CREATE TABLE IF NOT EXISTS grid_outages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at INTEGER NOT NULL,
                ended_at INTEGER,
                duration_sec INTEGER DEFAULT 0,
                start_soc INTEGER,
                min_soc INTEGER,
                end_soc INTEGER,
                avg_load_w REAL DEFAULT 0.0,
                status TEXT NOT NULL DEFAULT 'active'
            );

            CREATE TABLE IF NOT EXISTS outage_schedules (
                date TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                updated_label TEXT DEFAULT '',
                slots_json TEXT NOT NULL,
                fetched_at INTEGER NOT NULL,
                PRIMARY KEY (date, group_id)
            );

            CREATE TABLE IF NOT EXISTS outage_schedule_changes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                date TEXT NOT NULL,
                group_id INTEGER NOT NULL,
                change_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                old_off_hours REAL DEFAULT 0.0,
                new_off_hours REAL DEFAULT 0.0,
                changed_indices_json TEXT DEFAULT '[]',
                old_slots_json TEXT DEFAULT '[]',
                new_slots_json TEXT DEFAULT '[]',
                updated_label TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_outage_changes_grp_ts ON outage_schedule_changes(group_id, ts DESC);

            CREATE TABLE IF NOT EXISTS ev_timers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                mode TEXT NOT NULL,
                trigger_at INTEGER NOT NULL,
                label TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT DEFAULT '',
                created_at INTEGER NOT NULL,
                executed_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_ev_timers_status_ts ON ev_timers(status, trigger_at);
            """
        )
        # Safe additive migrations for multi-charger support (charger slots "ford"/"bmw")
        for tbl in ("ev_sessions", "ev_samples", "ev_timers"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            if "charger_id" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN charger_id TEXT NOT NULL DEFAULT 'ford'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ev_sessions_charger ON ev_sessions(charger_id, id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ev_timers_charger ON ev_timers(charger_id, status, trigger_at)")


def get_all_settings() -> Dict[str, Any]:
    merged = dict(DEFAULT_SETTINGS)
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            k = row["key"]
            if k in merged:
                try:
                    merged[k] = json.loads(row["value"])
                except Exception:
                    merged[k] = row["value"]
    return merged


SECRET_SETTING_KEYS = ("tuya_local_key", "ev2_tuya_local_key", "tg_bot_token", "tuya_device_id", "ev2_tuya_device_id")

_TRUE_STR = {"1", "true", "yes", "on"}
_FALSE_STR = {"0", "false", "no", "off", ""}


def _coerce_setting(key: str, value: Any) -> Any:
    """Coerce a user-supplied value to the type of its default; raise ValueError on garbage."""
    default = DEFAULT_SETTINGS[key]
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        sval = str(value).strip().lower()
        if sval in _TRUE_STR:
            return True
        if sval in _FALSE_STR:
            return False
        raise ValueError(f"{key}: очікується true/false")
    if isinstance(default, int):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            raise ValueError(f"{key}: очікується ціле число") from None
    if isinstance(default, float):
        try:
            return float(str(value).strip().replace(",", "."))
        except (TypeError, ValueError):
            raise ValueError(f"{key}: очікується число") from None
    return "" if value is None else str(value).strip()


def validate_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    """Return only known keys with coerced types. Raises ValueError with a readable message."""
    clean: Dict[str, Any] = {}
    for k, v in (updates or {}).items():
        if k in DEFAULT_SETTINGS:
            clean[k] = _coerce_setting(k, v)
    if "poll_interval_sec" in clean and not 3 <= clean["poll_interval_sec"] <= 3600:
        raise ValueError("poll_interval_sec: допустимо 3..3600 с")
    if "outage_group" in clean and not 1 <= clean["outage_group"] <= 12:
        raise ValueError("outage_group: допустимо 1..12")
    if "battery_reserve_soc" in clean and not 0 <= clean["battery_reserve_soc"] <= 90:
        raise ValueError("battery_reserve_soc: допустимо 0..90 %")
    if "outage_reminder_min" in clean and not 0 <= clean["outage_reminder_min"] <= 360:
        raise ValueError("outage_reminder_min: допустимо 0..360 хв")
    if "station_cost_uah" in clean and clean["station_cost_uah"] < 0:
        raise ValueError("station_cost_uah: не може бути від'ємною")
    if "db_raw_retention_days" in clean and not 0 <= clean["db_raw_retention_days"] <= 3650:
        raise ValueError("db_raw_retention_days: допустимо 0..3650")
    return clean


def save_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    updates = validate_settings(updates)
    with get_conn() as conn:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, json.dumps(v)),
                )
    return get_all_settings()


def insert_deye_sample(sample: Dict[str, Any]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO deye_samples (
                ts, grid_v, grid_w, load_w, pv1_w, pv2_w, pv_total_w,
                bat_soc, bat_v, bat_w, bat_temp, inv_temp, grid_online,
                daily_pv_kwh, daily_load_kwh, daily_grid_buy_kwh
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(sample["ts"]),
                sample.get("grid_v"),
                sample.get("grid_w"),
                sample.get("load_w"),
                sample.get("pv1_w"),
                sample.get("pv2_w"),
                sample.get("pv_total_w"),
                sample.get("bat_soc"),
                sample.get("bat_v"),
                sample.get("bat_w"),
                sample.get("bat_temp"),
                sample.get("inv_temp"),
                1 if sample.get("grid_online") else 0,
                sample.get("daily_pv_kwh"),
                sample.get("daily_load_kwh"),
                sample.get("daily_grid_buy_kwh"),
            ),
        )


def get_history(hours: int = 6) -> List[Dict[str, Any]]:
    since = int(time.time()) - hours * 3600
    # Bucket size keeps chart payloads crisp (~240-360 points max)
    bucket = 60 if hours <= 6 else (300 if hours <= 24 else 1800)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT
                (ts / {bucket}) * {bucket} AS bts,
                ROUND(AVG(grid_v), 1) AS grid_v,
                ROUND(AVG(grid_w), 0) AS grid_w,
                ROUND(AVG(load_w), 0) AS load_w,
                ROUND(AVG(pv1_w), 0) AS pv1_w,
                ROUND(AVG(pv2_w), 0) AS pv2_w,
                ROUND(AVG(pv_total_w), 0) AS pv_total_w,
                ROUND(AVG(bat_soc), 1) AS bat_soc,
                ROUND(AVG(bat_w), 0) AS bat_w,
                MIN(grid_online) AS grid_online
            FROM deye_samples
            WHERE ts >= ?
            GROUP BY bts
            ORDER BY bts ASC
            """,
            (since,),
        ).fetchall()

        ev_rows = conn.execute(
            f"""
            SELECT (ts / {bucket}) * {bucket} AS bts, ROUND(AVG(power_w), 0) AS ev_w
            FROM ev_samples
            WHERE ts >= ?
            GROUP BY bts
            """,
            (since,),
        ).fetchall()
    ev_map = {r["bts"]: r["ev_w"] for r in ev_rows}
    out = []
    for r in rows:
        d = dict(r)
        d["ts"] = d.pop("bts")
        d["ev_w"] = ev_map.get(d["ts"], 0)
        out.append(d)
    return out


def insert_weather_sample(w: Dict[str, Any]) -> None:
    if not w.get("ok") or not w.get("ts"):
        return
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO weather_samples (
                ts, temp_c, feels_c, humidity, cloud_cover, wind_ms, pressure_hpa, solar_wm2, desc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(w["ts"]),
                w.get("temp_c"),
                w.get("feels_c"),
                w.get("humidity"),
                w.get("cloud_cover"),
                w.get("wind_ms"),
                w.get("pressure_hpa"),
                w.get("solar_wm2"),
                w.get("desc"),
            ),
        )


def get_storage_stats() -> Dict[str, Any]:
    with get_conn() as conn:
        deye_cnt = conn.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM deye_samples").fetchone()
        ev_sess_cnt = conn.execute("SELECT COUNT(*) FROM ev_sessions").fetchone()[0]
        ev_samp_cnt = conn.execute("SELECT COUNT(*) FROM ev_samples").fetchone()[0]
        w_cnt = conn.execute("SELECT COUNT(*) FROM weather_samples").fetchone()[0]
    size_kb = round(DB_PATH.stat().st_size / 1024.0, 1) if DB_PATH.exists() else 0.0
    return {
        "db_path": str(DB_PATH),
        "db_size_kb": size_kb,
        "deye_samples": deye_cnt[0],
        "first_ts": deye_cnt[1],
        "last_ts": deye_cnt[2],
        "ev_sessions": ev_sess_cnt,
        "ev_samples": ev_samp_cnt,
        "weather_samples": w_cnt,
    }


def get_daily_stats(days: int = 14) -> List[Dict[str, Any]]:
    since = int((datetime.now() - timedelta(days=days)).timestamp())
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT
                date(ts, 'unixepoch', 'localtime') AS day,
                MAX(COALESCE(daily_pv_kwh, 0)) AS pv_kwh,
                MAX(COALESCE(daily_load_kwh, 0)) AS load_kwh,
                MAX(COALESCE(daily_grid_buy_kwh, 0)) AS grid_buy_kwh,
                MAX(COALESCE(pv_total_w, 0)) AS peak_pv_w,
                MAX(COALESCE(load_w, 0)) AS peak_load_w,
                COUNT(*) AS samples
            FROM deye_samples
            WHERE ts >= ?
            GROUP BY day
            ORDER BY day DESC
            """,
            (since,),
        ).fetchall()
        ev_rows = conn.execute(
            """
            SELECT
                date(started_at, 'unixepoch', 'localtime') AS day,
                ROUND(SUM(COALESCE(kwh_total, 0)), 2) AS ev_kwh,
                ROUND(SUM(COALESCE(cost_uah, 0)), 2) AS ev_cost_uah,
                COUNT(*) AS ev_sessions
            FROM ev_sessions
            WHERE started_at >= ?
            GROUP BY day
            """,
            (since,),
        ).fetchall()
        w_rows = conn.execute(
            """
            SELECT
                date(ts, 'unixepoch', 'localtime') AS day,
                ROUND(MIN(temp_c), 1) AS temp_min,
                ROUND(MAX(temp_c), 1) AS temp_max,
                ROUND(AVG(cloud_cover), 0) AS cloud_avg,
                ROUND(MAX(solar_wm2), 0) AS solar_max_wm2
            FROM weather_samples
            WHERE ts >= ?
            GROUP BY day
            """,
            (since,),
        ).fetchall()
    ev_map = {r["day"]: dict(r) for r in ev_rows}
    w_map = {r["day"]: dict(r) for r in w_rows}
    result = []
    for r in rows:
        d = dict(r)
        ev = ev_map.get(d["day"], {})
        w = w_map.get(d["day"], {})
        d["ev_kwh"] = ev.get("ev_kwh", 0.0)
        d["ev_cost_uah"] = ev.get("ev_cost_uah", 0.0)
        d["ev_sessions"] = ev.get("ev_sessions", 0)
        d["temp_min"] = w.get("temp_min")
        d["temp_max"] = w.get("temp_max")
        d["cloud_avg"] = w.get("cloud_avg")
        d["solar_max_wm2"] = w.get("solar_max_wm2")
        result.append(d)
    return result


def get_open_ev_session(charger_id: str = "ford") -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM ev_sessions WHERE ended_at IS NULL AND charger_id = ? ORDER BY id DESC LIMIT 1",
            (charger_id,),
        ).fetchone()
        return dict(row) if row else None


def start_ev_session(ts: int, source: str, charger_id: str = "ford") -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO ev_sessions(started_at, status, source, charger_id) VALUES(?, 'active', ?, ?)",
            (ts, source, charger_id),
        )
        return int(cur.lastrowid)


def update_ev_session(
    session_id: int,
    kwh_total: float,
    peak_kw: float,
    avg_kw: float,
    cost_uah: float,
    status: str = "active",
    ended_at: Optional[int] = None,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE ev_sessions
            SET kwh_total = ?, peak_kw = ?, avg_kw = ?, cost_uah = ?,
                status = ?, ended_at = COALESCE(?, ended_at)
            WHERE id = ?
            """,
            (
                round(kwh_total, 3),
                round(peak_kw, 3),
                round(avg_kw, 3),
                round(cost_uah, 2),
                status,
                ended_at,
                session_id,
            ),
        )


def insert_ev_sample(
    ts: int,
    session_id: Optional[int],
    online: bool,
    power_w: float = 0.0,
    current_a: float = 0.0,
    voltage_v: float = 0.0,
    session_kwh: float = 0.0,
    temp_c: Optional[float] = None,
    charger_id: str = "ford",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO ev_samples(ts, session_id, online, power_w, current_a, voltage_v, session_kwh, temp_c, charger_id)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ts, session_id, 1 if online else 0, power_w, current_a, voltage_v, session_kwh, temp_c, charger_id),
        )


def list_ev_sessions(limit: int = 50, charger_id: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if charger_id:
            rows = conn.execute(
                "SELECT * FROM ev_sessions WHERE charger_id = ? ORDER BY id DESC LIMIT ?", (charger_id, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ev_sessions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]


def log_alert(ts: int, level: str, code: str, title: str, message: str) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO alerts_log(ts, level, code, title, message) VALUES(?, ?, ?, ?, ?)",
            (ts, level, code, title, message),
        )
        return int(cur.lastrowid)


def alert_code_exists(code: str, since_ts: int = 0) -> bool:
    with get_conn() as conn:
        row = conn.execute("SELECT 1 FROM alerts_log WHERE code = ? AND ts >= ? LIMIT 1", (code, since_ts)).fetchone()
    return row is not None


def resolve_alert_by_code(code: str, resolved_at: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE alerts_log SET resolved_at = ? WHERE code = ? AND resolved_at IS NULL",
            (resolved_at, code),
        )


def list_alerts(limit: int = 50) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM alerts_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def save_outage_schedule(date_str: str, group_id: int, updated_label: str, slots: List[str]) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO outage_schedules(date, group_id, updated_label, slots_json, fetched_at)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(date, group_id) DO UPDATE SET
                updated_label=excluded.updated_label,
                slots_json=excluded.slots_json,
                fetched_at=excluded.fetched_at
            """,
            (date_str, group_id, updated_label, json.dumps(slots), int(time.time())),
        )


def get_outage_schedule(date_str: str, group_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT date, group_id, updated_label, slots_json, fetched_at FROM outage_schedules WHERE date=? AND group_id=?",
            (date_str, int(group_id)),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["slots"] = json.loads(d.pop("slots_json"))
    except Exception:
        d["slots"] = []
    return d


def record_outage_schedule_change(
    ts: int,
    date_str: str,
    group_id: int,
    change_type: str,
    summary: str,
    old_off_hours: float,
    new_off_hours: float,
    changed_indices: List[int],
    old_slots: List[str],
    new_slots: List[str],
    updated_label: str = "",
) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO outage_schedule_changes(
                ts, date, group_id, change_type, summary,
                old_off_hours, new_off_hours, changed_indices_json,
                old_slots_json, new_slots_json, updated_label
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(ts),
                date_str,
                int(group_id),
                change_type,
                summary,
                float(old_off_hours),
                float(new_off_hours),
                json.dumps(changed_indices),
                json.dumps(old_slots),
                json.dumps(new_slots),
                updated_label,
            ),
        )
        return int(cur.lastrowid)


def list_outage_schedule_changes(
    group_id: int,
    date_str: Optional[str] = None,
    limit: int = 15,
) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        if date_str:
            rows = conn.execute(
                """
                SELECT * FROM outage_schedule_changes
                WHERE group_id = ? AND date = ?
                ORDER BY ts DESC, id DESC LIMIT ?
                """,
                (int(group_id), date_str, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM outage_schedule_changes
                WHERE group_id = ?
                ORDER BY ts DESC, id DESC LIMIT ?
                """,
                (int(group_id), int(limit)),
            ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["changed_indices"] = json.loads(d.pop("changed_indices_json") or "[]")
        except Exception:
            d["changed_indices"] = []
        try:
            d["old_slots"] = json.loads(d.pop("old_slots_json") or "[]")
        except Exception:
            d["old_slots"] = []
        try:
            d["new_slots"] = json.loads(d.pop("new_slots_json") or "[]")
        except Exception:
            d["new_slots"] = []
        out.append(d)
    return out


def get_open_outage() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM grid_outages WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def start_outage(ts: int, start_soc: int) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO grid_outages(started_at, start_soc, min_soc, status) VALUES(?, ?, ?, 'active')",
            (ts, start_soc, start_soc),
        )
        return int(cur.lastrowid)


def update_outage(outage_id: int, min_soc: int, avg_load_w: float, duration_sec: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE grid_outages SET min_soc=?, avg_load_w=?, duration_sec=? WHERE id=?",
            (min_soc, round(avg_load_w, 1), duration_sec, outage_id),
        )


def finish_outage(outage_id: int, ended_at: int, end_soc: int, min_soc: int, avg_load_w: float) -> None:
    with get_conn() as conn:
        row = conn.execute("SELECT started_at FROM grid_outages WHERE id=?", (outage_id,)).fetchone()
        dur = max(0, ended_at - int(row["started_at"])) if row else 0
        conn.execute(
            """
            UPDATE grid_outages
            SET ended_at=?, duration_sec=?, end_soc=?, min_soc=?, avg_load_w=?, status='finished'
            WHERE id=?
            """,
            (ended_at, dur, end_soc, min_soc, round(avg_load_w, 1), outage_id),
        )


def list_outages(limit: int = 50) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM grid_outages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_today_outage_totals() -> Dict[str, Any]:
    now = datetime.now()
    start_of_day = int(datetime(now.year, now.month, now.day).timestamp())
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT started_at, ended_at, duration_sec
            FROM grid_outages
            WHERE started_at >= ? OR ended_at IS NULL OR ended_at > ?
            """,
            (start_of_day, start_of_day),
        ).fetchall()
    total_sec = 0
    cnt = 0
    now_ts = int(time.time())
    for r in rows:
        s = max(start_of_day, int(r["started_at"]))
        e = int(r["ended_at"]) if r["ended_at"] else now_ts
        if e > s:
            cnt += 1
            total_sec += (e - s)
    return {"count": cnt, "minutes": round(total_sec / 60.0, 1)}


def get_today_actual_slots() -> List[str]:
    """Build 48 half-hour actual grid status slots ('on', 'off', 'nodata') from deye_samples.

    Past slots reflect majority state (AVG >= 0.5 -> 'on'), while the current half-hour
    slot reflects the latest live sample so power restoration shows immediately.
    """
    now = datetime.now()
    start_of_day = int(datetime(now.year, now.month, now.day).timestamp())
    cur_slot = min(47, max(0, (now.hour * 60 + now.minute) // 30))
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT ((ts - ?) / 1800) AS slot, AVG(grid_online) AS avg_on
            FROM deye_samples
            WHERE ts >= ? AND ts < ?
            GROUP BY slot
            """,
            (start_of_day, start_of_day, start_of_day + 86400),
        ).fetchall()
        latest = conn.execute(
            """
            SELECT ts, grid_online
            FROM deye_samples
            WHERE ts >= ? AND ts < ?
            ORDER BY ts DESC LIMIT 1
            """,
            (start_of_day, start_of_day + 86400),
        ).fetchone()
    slot_map = {
        int(r["slot"]): ("on" if float(r["avg_on"]) >= 0.5 else "off")
        for r in rows
        if 0 <= int(r["slot"]) < 48
    }
    if latest is not None:
        latest_slot = int((int(latest["ts"]) - start_of_day) // 1800)
        if latest_slot == cur_slot:
            slot_map[cur_slot] = "on" if int(latest["grid_online"]) == 1 else "off"
    return [slot_map.get(i, "nodata") for i in range(48)]


def get_grid_tariff_summary(
    days: int = 30,
    tariff_day: float = 4.32,
    tariff_night: float = 2.16,
) -> Dict[str, Any]:
    """Calculate city grid import (kWh) and cost (UAH) split by Day (07:00-23:00) and Night (23:00-07:00)."""
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    month_prefix = now.strftime("%Y-%m")
    start_dt = datetime(now.year, now.month, now.day) - timedelta(days=max(1, days - 1))
    since_ts = int(start_dt.timestamp())

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT ts, COALESCE(grid_w, 0) AS grid_w, COALESCE(daily_grid_buy_kwh, 0) AS buy_kwh
            FROM deye_samples
            WHERE ts >= ?
            ORDER BY ts ASC
            """,
            (since_ts,),
        ).fetchall()

    # Accumulate raw integrated day/night kWh and last valid daily_grid_buy_kwh per calendar day
    per_day: Dict[str, Dict[str, float]] = {}
    prev_ts: Optional[int] = None
    prev_day: Optional[str] = None

    for r in rows:
        ts = int(r["ts"])
        dt_obj = datetime.fromtimestamp(ts)
        day_key = dt_obj.strftime("%Y-%m-%d")
        grid_w = float(r["grid_w"] or 0.0)
        buy_kwh = float(r["buy_kwh"] or 0.0)

        bucket = per_day.setdefault(day_key, {"raw_day": 0.0, "raw_night": 0.0, "meter_last": 0.0})
        # Ignore stale pre-reset Deye register values during the first 10 minutes after midnight
        if not (dt_obj.hour == 0 and dt_obj.minute < 10 and buy_kwh > 5.0):
            bucket["meter_last"] = buy_kwh

        if prev_ts is not None and prev_day == day_key:
            dt_sec = ts - prev_ts
            if 0 < dt_sec <= 600 and grid_w > 0:
                inc_kwh = (grid_w * dt_sec) / 3_600_000.0
                if 7 <= dt_obj.hour < 23:
                    bucket["raw_day"] += inc_kwh
                else:
                    bucket["raw_night"] += inc_kwh
        prev_ts = ts
        prev_day = day_key

    # Ensure today is always present
    per_day.setdefault(today_str, {"raw_day": 0.0, "raw_night": 0.0, "meter_last": 0.0})

    daily_list: List[Dict[str, Any]] = []
    for day_key in sorted(per_day.keys(), reverse=True):
        b = per_day[day_key]
        raw_sum = b["raw_day"] + b["raw_night"]
        meter = b["meter_last"]
        if meter > 0 and raw_sum > 0:
            # Align total kWh with Deye inverter daily_grid_buy_kwh while preserving Day/Night ratio
            scale = meter / raw_sum
            d_kwh = b["raw_day"] * scale
            n_kwh = b["raw_night"] * scale
        elif raw_sum > 0:
            d_kwh = b["raw_day"]
            n_kwh = b["raw_night"]
        elif meter > 0:
            d_kwh = meter
            n_kwh = 0.0
        else:
            d_kwh = 0.0
            n_kwh = 0.0

        tot_kwh = d_kwh + n_kwh
        d_cost = d_kwh * tariff_day
        n_cost = n_kwh * tariff_night
        tot_cost = d_cost + n_cost
        daily_list.append(
            {
                "day": day_key,
                "day_kwh": round(d_kwh, 2),
                "night_kwh": round(n_kwh, 2),
                "total_kwh": round(tot_kwh, 2),
                "day_cost_uah": round(d_cost, 2),
                "night_cost_uah": round(n_cost, 2),
                "total_cost_uah": round(tot_cost, 2),
                "night_share_pct": round((n_kwh / tot_kwh) * 100.0, 1) if tot_kwh > 0 else 0.0,
            }
        )

    today_row = next((x for x in daily_list if x["day"] == today_str), {
        "day": today_str, "day_kwh": 0.0, "night_kwh": 0.0, "total_kwh": 0.0,
        "day_cost_uah": 0.0, "night_cost_uah": 0.0, "total_cost_uah": 0.0, "night_share_pct": 0.0,
    })

    m_rows = [x for x in daily_list if x["day"].startswith(month_prefix)]
    m_day_kwh = sum(x["day_kwh"] for x in m_rows)
    m_night_kwh = sum(x["night_kwh"] for x in m_rows)
    m_tot_kwh = m_day_kwh + m_night_kwh
    m_day_cost = sum(x["day_cost_uah"] for x in m_rows)
    m_night_cost = sum(x["night_cost_uah"] for x in m_rows)
    m_tot_cost = m_day_cost + m_night_cost
    saved_uah = max(0.0, (m_tot_kwh * tariff_day) - m_tot_cost)

    return {
        "tariff_day_uah": round(tariff_day, 2),
        "tariff_night_uah": round(tariff_night, 2),
        "today": today_row,
        "month": {
            "month": month_prefix,
            "day_kwh": round(m_day_kwh, 2),
            "night_kwh": round(m_night_kwh, 2),
            "total_kwh": round(m_tot_kwh, 2),
            "day_cost_uah": round(m_day_cost, 2),
            "night_cost_uah": round(m_night_cost, 2),
            "total_cost_uah": round(m_tot_cost, 2),
            "night_share_pct": round((m_night_kwh / m_tot_kwh) * 100.0, 1) if m_tot_kwh > 0 else 0.0,
            "saved_vs_flat_uah": round(saved_uah, 2),
        },
        "days": daily_list,
    }


def get_grid_quality_summary(
    days: int = 30,
    group_id: int = 2,
    v_low: float = 195.0,
    v_high: float = 248.0,
) -> Dict[str, Any]:
    """Grid voltage quality stats + apples-to-apples Plan vs Fact outage hours."""
    days = max(1, min(int(days), 90))
    now_ts = int(time.time())
    today = datetime.now()
    start_dt = datetime(today.year, today.month, today.day) - timedelta(days=days - 1)
    start_ts = int(start_dt.timestamp())
    start_day = start_dt.strftime("%Y-%m-%d")

    with get_conn() as conn:
        v_row = conn.execute(
            """
            SELECT ROUND(MIN(grid_v), 1) AS min_v,
                   ROUND(MAX(grid_v), 1) AS max_v,
                   ROUND(AVG(grid_v), 1) AS avg_v,
                   SUM(CASE WHEN grid_v < ? THEN 1 ELSE 0 END) AS low_cnt,
                   SUM(CASE WHEN grid_v > ? THEN 1 ELSE 0 END) AS high_cnt,
                   COUNT(*) AS total_cnt
            FROM deye_samples
            WHERE ts >= ? AND grid_online = 1 AND grid_v >= 150.0
            """,
            (float(v_low), float(v_high), start_ts),
        ).fetchone()

        out_rows = conn.execute(
            """
            SELECT started_at, ended_at
            FROM grid_outages
            WHERE started_at < ? AND (ended_at IS NULL OR ended_at > ?)
            """,
            (now_ts, start_ts),
        ).fetchall()

        sched_rows = conn.execute(
            """
            SELECT date, slots_json
            FROM outage_schedules
            WHERE group_id = ? AND date >= ? AND date <= ?
            ORDER BY date ASC
            """,
            (int(group_id), start_day, today.strftime("%Y-%m-%d")),
        ).fetchall()

    total_actual_sec = 0
    longest_sec = 0
    for r in out_rows:
        s = max(start_ts, int(r["started_at"]))
        e = min(now_ts, int(r["ended_at"]) if r["ended_at"] else now_ts)
        if e > s:
            dur = e - s
            total_actual_sec += dur
            if dur > longest_sec:
                longest_sec = dur

    matched_days = 0
    matched_planned_hours = 0.0
    matched_actual_sec = 0
    for sr in sched_rows:
        try:
            slots = json.loads(sr["slots_json"])
        except Exception:
            continue
        if not isinstance(slots, list) or len(slots) != 48:
            continue
        matched_days += 1
        matched_planned_hours += sum(1 for x in slots if x == "off") * 0.5
        d_obj = datetime.strptime(sr["date"], "%Y-%m-%d")
        ds = int(d_obj.timestamp())
        de = min(now_ts, ds + 86400)
        for r in out_rows:
            os_ts = int(r["started_at"])
            oe_ts = int(r["ended_at"]) if r["ended_at"] else now_ts
            ov_s = max(ds, os_ts)
            ov_e = min(de, oe_ts)
            if ov_e > ov_s:
                matched_actual_sec += (ov_e - ov_s)

    return {
        "days": days,
        "group_id": int(group_id),
        "v_low_threshold": float(v_low),
        "v_high_threshold": float(v_high),
        "min_v": v_row["min_v"] if v_row and v_row["min_v"] is not None else None,
        "max_v": v_row["max_v"] if v_row and v_row["max_v"] is not None else None,
        "avg_v": v_row["avg_v"] if v_row and v_row["avg_v"] is not None else None,
        "low_v_samples": int(v_row["low_cnt"] or 0) if v_row else 0,
        "high_v_samples": int(v_row["high_cnt"] or 0) if v_row else 0,
        "actual_outage_count": len(out_rows),
        "actual_total_hours": round(total_actual_sec / 3600.0, 1),
        "longest_outage_min": round(longest_sec / 60.0, 0),
        "matched_days": matched_days,
        "matched_planned_hours": round(matched_planned_hours, 1),
        "matched_actual_hours": round(matched_actual_sec / 3600.0, 1),
    }


def _compute_day_grid_split(
    rows: List[Any],
    tariff_day: float,
    tariff_night: float,
) -> Dict[str, Dict[str, float]]:
    """Compute per-day grid Day/Night kWh, PV, Load from ordered deye_samples rows."""
    per_day: Dict[str, Dict[str, float]] = {}
    prev_ts: Optional[int] = None
    prev_day: Optional[str] = None
    for r in rows:
        ts = int(r["ts"])
        dt_obj = datetime.fromtimestamp(ts)
        day_key = dt_obj.strftime("%Y-%m-%d")
        grid_w = float(r["grid_w"] or 0.0)
        buy_kwh = float(r["buy_kwh"] or 0.0)
        pv_kwh = float(r["pv_kwh"] or 0.0)
        load_kwh = float(r["load_kwh"] or 0.0)
        pv_w = float(r["pv_w"] or 0.0)
        load_w = float(r["load_w"] or 0.0)

        b = per_day.setdefault(
            day_key,
            {
                "raw_day": 0.0, "raw_night": 0.0, "meter_last": 0.0,
                "pv_last": 0.0, "load_last": 0.0, "peak_pv_w": 0.0, "peak_load_w": 0.0,
            },
        )
        if not (dt_obj.hour == 0 and dt_obj.minute < 10 and buy_kwh > 5.0):
            b["meter_last"] = buy_kwh
        if not (dt_obj.hour == 0 and dt_obj.minute < 10 and pv_kwh > 1.0):
            b["pv_last"] = max(b["pv_last"], pv_kwh)
        if not (dt_obj.hour == 0 and dt_obj.minute < 10 and load_kwh > 5.0):
            b["load_last"] = load_kwh
        if pv_w > b["peak_pv_w"]:
            b["peak_pv_w"] = pv_w
        if load_w > b["peak_load_w"]:
            b["peak_load_w"] = load_w

        if prev_ts is not None and prev_day == day_key:
            dt_sec = ts - prev_ts
            if 0 < dt_sec <= 600 and grid_w > 0:
                inc_kwh = (grid_w * dt_sec) / 3_600_000.0
                if 7 <= dt_obj.hour < 23:
                    b["raw_day"] += inc_kwh
                else:
                    b["raw_night"] += inc_kwh
        prev_ts = ts
        prev_day = day_key
    return per_day


def get_archive_period(
    date_from: str,
    date_to: str,
    tariff_day: float = 4.32,
    tariff_night: float = 2.16,
    ev_kwh_per_100km: float = 18.0,
    ice_l_per_100km: float = 9.0,
    ice_price_uah: float = 56.0,
) -> Dict[str, Any]:
    """Unified archive summary + clickable day cards for any [date_from..date_to] range."""
    d_from = datetime.strptime(date_from, "%Y-%m-%d")
    d_to = datetime.strptime(date_to, "%Y-%m-%d")
    if d_to < d_from:
        d_from, d_to = d_to, d_from
        date_from, date_to = date_to, date_from

    start_ts = int(datetime(d_from.year, d_from.month, d_from.day).timestamp())
    end_ts = int((datetime(d_to.year, d_to.month, d_to.day) + timedelta(days=1)).timestamp())

    with get_conn() as conn:
        deye_rows = conn.execute(
            """
            SELECT ts,
                   COALESCE(grid_w, 0) AS grid_w,
                   COALESCE(daily_grid_buy_kwh, 0) AS buy_kwh,
                   COALESCE(daily_pv_kwh, 0) AS pv_kwh,
                   COALESCE(daily_load_kwh, 0) AS load_kwh,
                   COALESCE(pv_total_w, 0) AS pv_w,
                   COALESCE(load_w, 0) AS load_w
            FROM deye_samples
            WHERE ts >= ? AND ts < ?
            ORDER BY ts ASC
            """,
            (start_ts, end_ts),
        ).fetchall()
        ev_rows = conn.execute(
            """
            SELECT date(started_at, 'unixepoch', 'localtime') AS day,
                   COALESCE(charger_id, 'ford') AS charger_id,
                   ROUND(SUM(COALESCE(kwh_total, 0)), 2) AS ev_kwh,
                   ROUND(SUM(COALESCE(cost_uah, 0)), 2) AS ev_cost_uah,
                   COUNT(*) AS ev_sessions
            FROM ev_sessions
            WHERE started_at >= ? AND started_at < ?
            GROUP BY day, COALESCE(charger_id, 'ford')
            """,
            (start_ts, end_ts),
        ).fetchall()
        out_rows = conn.execute(
            """
            SELECT started_at, ended_at
            FROM grid_outages
            WHERE started_at < ? AND (ended_at IS NULL OR ended_at > ?)
            """,
            (end_ts, start_ts),
        ).fetchall()
        w_rows = conn.execute(
            """
            SELECT date(ts, 'unixepoch', 'localtime') AS day,
                   ROUND(MIN(temp_c), 1) AS temp_min,
                   ROUND(MAX(temp_c), 1) AS temp_max,
                   ROUND(AVG(cloud_cover), 0) AS cloud_avg,
                   ROUND(MAX(solar_wm2), 0) AS solar_max_wm2
            FROM weather_samples
            WHERE ts >= ? AND ts < ?
            GROUP BY day
            """,
            (start_ts, end_ts),
        ).fetchall()

    per_day = _compute_day_grid_split(deye_rows, tariff_day, tariff_night)
    ev_map: Dict[str, Dict[str, Any]] = {}
    for r in ev_rows:
        dk = r["day"]
        cid = "bmw" if r["charger_id"] == "bmw" else "ford"
        bucket = ev_map.setdefault(dk, {
            "ford_kwh": 0.0, "ford_cost_uah": 0.0, "ford_sessions": 0,
            "bmw_kwh": 0.0, "bmw_cost_uah": 0.0, "bmw_sessions": 0,
        })
        bucket[f"{cid}_kwh"] += float(r["ev_kwh"] or 0.0)
        bucket[f"{cid}_cost_uah"] += float(r["ev_cost_uah"] or 0.0)
        bucket[f"{cid}_sessions"] += int(r["ev_sessions"] or 0)
    w_map = {r["day"]: dict(r) for r in w_rows}

    # Attribute outage overlap per calendar day
    now_ts = int(time.time())
    out_per_day: Dict[str, Dict[str, float]] = {}
    cur_dt = d_from
    while cur_dt <= d_to:
        dk = cur_dt.strftime("%Y-%m-%d")
        ds = int(datetime(cur_dt.year, cur_dt.month, cur_dt.day).timestamp())
        de = ds + 86400
        cnt = 0
        sec = 0
        for o in out_rows:
            os_ts = int(o["started_at"])
            oe_ts = int(o["ended_at"]) if o["ended_at"] else now_ts
            ov_s = max(ds, os_ts)
            ov_e = min(de, oe_ts)
            if ov_e > ov_s:
                cnt += 1
                sec += (ov_e - ov_s)
        if cnt > 0:
            out_per_day[dk] = {"count": cnt, "min": round(sec / 60.0, 1)}
        cur_dt += timedelta(days=1)

    all_day_keys = sorted(
        set(per_day.keys()) | set(ev_map.keys()) | set(out_per_day.keys()) | set(w_map.keys()),
        reverse=True,
    )

    days_out: List[Dict[str, Any]] = []
    tot_day_kwh = tot_night_kwh = tot_pv = tot_load = tot_ford_kwh = tot_ford_uah = 0.0
    tot_bmw_kwh = tot_bmw_uah = 0.0
    tot_ford_sess = tot_bmw_sess = tot_out_cnt = 0
    tot_out_min = 0.0

    for dk in all_day_keys:
        b = per_day.get(dk, {"raw_day": 0.0, "raw_night": 0.0, "meter_last": 0.0, "pv_last": 0.0, "load_last": 0.0, "peak_pv_w": 0.0, "peak_load_w": 0.0})
        raw_sum = b["raw_day"] + b["raw_night"]
        meter = b["meter_last"]
        if meter > 0 and raw_sum > 0:
            scale = meter / raw_sum
            d_kwh = b["raw_day"] * scale
            n_kwh = b["raw_night"] * scale
        elif raw_sum > 0:
            d_kwh, n_kwh = b["raw_day"], b["raw_night"]
        elif meter > 0:
            d_kwh, n_kwh = meter, 0.0
        else:
            d_kwh, n_kwh = 0.0, 0.0

        g_tot = d_kwh + n_kwh
        d_cost = d_kwh * tariff_day
        n_cost = n_kwh * tariff_night
        g_cost = d_cost + n_cost
        ev = ev_map.get(dk, {})
        w = w_map.get(dk, {})
        od = out_per_day.get(dk, {})

        tot_day_kwh += d_kwh
        tot_night_kwh += n_kwh
        tot_pv += b["pv_last"]
        tot_load += b["load_last"]
        f_kwh = float(ev.get("ford_kwh") or 0.0)
        f_uah = float(ev.get("ford_cost_uah") or 0.0)
        f_sess = int(ev.get("ford_sessions") or 0)
        b_kwh = float(ev.get("bmw_kwh") or 0.0)
        b_uah = float(ev.get("bmw_cost_uah") or 0.0)
        b_sess = int(ev.get("bmw_sessions") or 0)
        tot_ford_kwh += f_kwh
        tot_ford_uah += f_uah
        tot_ford_sess += f_sess
        tot_bmw_kwh += b_kwh
        tot_bmw_uah += b_uah
        tot_bmw_sess += b_sess
        tot_out_cnt += int(od.get("count") or 0)
        tot_out_min += float(od.get("min") or 0.0)

        days_out.append(
            {
                "day": dk,
                "day_kwh": round(d_kwh, 2),
                "night_kwh": round(n_kwh, 2),
                "total_grid_kwh": round(g_tot, 2),
                "day_cost_uah": round(d_cost, 2),
                "night_cost_uah": round(n_cost, 2),
                "total_cost_uah": round(g_cost, 2),
                "night_share_pct": round((n_kwh / g_tot) * 100.0, 1) if g_tot > 0 else 0.0,
                "saved_vs_flat_uah": round(max(0.0, (g_tot * tariff_day) - g_cost), 2),
                "pv_kwh": round(b["pv_last"], 2),
                "load_kwh": round(b["load_last"], 2),
                "peak_pv_w": int(b["peak_pv_w"]),
                "peak_load_w": int(b["peak_load_w"]),
                "ford_kwh": round(f_kwh, 2),
                "ford_cost_uah": round(f_uah, 2),
                "ford_sessions": f_sess,
                "bmw_kwh": round(b_kwh, 2),
                "bmw_cost_uah": round(b_uah, 2),
                "bmw_sessions": b_sess,
                "outages_count": int(od.get("count") or 0),
                "outages_min": round(float(od.get("min") or 0.0), 1),
                "temp_min": w.get("temp_min"),
                "temp_max": w.get("temp_max"),
                "cloud_avg": w.get("cloud_avg"),
                "solar_max_wm2": w.get("solar_max_wm2"),
            }
        )

    tot_g_kwh = tot_day_kwh + tot_night_kwh
    tot_d_cost = tot_day_kwh * tariff_day
    tot_n_cost = tot_night_kwh * tariff_night
    tot_g_cost = tot_d_cost + tot_n_cost
    ev_kwh_100 = max(1.0, float(ev_kwh_per_100km))
    ice_rate = float(ice_l_per_100km) * float(ice_price_uah)
    ford_ice_uah = (tot_ford_kwh / ev_kwh_100) * ice_rate
    bmw_ice_uah = (tot_bmw_kwh / ev_kwh_100) * ice_rate

    return {
        "date_from": date_from,
        "date_to": date_to,
        "tariff_day_uah": round(tariff_day, 2),
        "tariff_night_uah": round(tariff_night, 2),
        "summary": {
            "days_count": len(days_out),
            "day_kwh": round(tot_day_kwh, 2),
            "night_kwh": round(tot_night_kwh, 2),
            "total_grid_kwh": round(tot_g_kwh, 2),
            "day_cost_uah": round(tot_d_cost, 2),
            "night_cost_uah": round(tot_n_cost, 2),
            "total_cost_uah": round(tot_g_cost, 2),
            "night_share_pct": round((tot_night_kwh / tot_g_kwh) * 100.0, 1) if tot_g_kwh > 0 else 0.0,
            "saved_vs_flat_uah": round(max(0.0, (tot_g_kwh * tariff_day) - tot_g_cost), 2),
            "pv_kwh": round(tot_pv, 2),
            "load_kwh": round(tot_load, 2),
            "ford_kwh": round(tot_ford_kwh, 2),
            "ford_cost_uah": round(tot_ford_uah, 2),
            "ford_sessions": tot_ford_sess,
            "ford_est_km": round((tot_ford_kwh / ev_kwh_100) * 100.0, 0),
            "ford_ice_equiv_uah": round(ford_ice_uah, 2),
            "ford_vs_ice_saved_uah": round(max(0.0, ford_ice_uah - tot_ford_uah), 2),
            "bmw_kwh": round(tot_bmw_kwh, 2),
            "bmw_cost_uah": round(tot_bmw_uah, 2),
            "bmw_sessions": tot_bmw_sess,
            "bmw_est_km": round((tot_bmw_kwh / ev_kwh_100) * 100.0, 0),
            "bmw_ice_equiv_uah": round(bmw_ice_uah, 2),
            "bmw_vs_ice_saved_uah": round(max(0.0, bmw_ice_uah - tot_bmw_uah), 2),
            "outages_count": tot_out_cnt,
            "outages_min": round(tot_out_min, 1),
        },
        "days": days_out,
    }


def get_archive_day_detail(
    day_str: str,
    tariff_day: float = 4.32,
    tariff_night: float = 2.16,
    group_id: int = 2,
) -> Dict[str, Any]:
    """Full 'Day Passport' drill-down for a specific YYYY-MM-DD."""
    dt_day = datetime.strptime(day_str, "%Y-%m-%d")
    date_ua = dt_day.strftime("%d.%m.%Y")
    start_ts = int(datetime(dt_day.year, dt_day.month, dt_day.day).timestamp())
    end_ts = start_ts + 86400

    period_res = get_archive_period(day_str, day_str, tariff_day=tariff_day, tariff_night=tariff_night)
    day_summary = period_res["days"][0] if period_res["days"] else {
        "day": day_str, "day_kwh": 0.0, "night_kwh": 0.0, "total_grid_kwh": 0.0,
        "day_cost_uah": 0.0, "night_cost_uah": 0.0, "total_cost_uah": 0.0,
        "night_share_pct": 0.0, "saved_vs_flat_uah": 0.0, "pv_kwh": 0.0,
        "load_kwh": 0.0, "peak_pv_w": 0, "peak_load_w": 0, "ford_kwh": 0.0,
        "ford_cost_uah": 0.0, "ford_sessions": 0, "outages_count": 0, "outages_min": 0.0,
        "temp_min": None, "temp_max": None, "cloud_avg": None, "solar_max_wm2": None,
    }

    bucket = 600  # 10-minute resolution (up to 144 points across 00:00..23:59)
    with get_conn() as conn:
        pts_rows = conn.execute(
            f"""
            SELECT (ts / {bucket}) * {bucket} AS bts,
                   ROUND(AVG(load_w), 0) AS load_w,
                   ROUND(AVG(grid_w), 0) AS grid_w,
                   ROUND(AVG(grid_v), 1) AS grid_v,
                   ROUND(AVG(pv_total_w), 0) AS pv_total_w,
                   ROUND(AVG(bat_soc), 1) AS bat_soc
            FROM deye_samples
            WHERE ts >= ? AND ts < ?
            GROUP BY bts
            ORDER BY bts ASC
            """,
            (start_ts, end_ts),
        ).fetchall()
        ev_pts = conn.execute(
            f"""
            SELECT (ts / {bucket}) * {bucket} AS bts, ROUND(AVG(power_w), 0) AS ev_w
            FROM ev_samples
            WHERE ts >= ? AND ts < ?
            GROUP BY bts
            """,
            (start_ts, end_ts),
        ).fetchall()
        slot_rows = conn.execute(
            """
            SELECT ((ts - ?) / 1800) AS slot, AVG(grid_online) AS avg_on
            FROM deye_samples
            WHERE ts >= ? AND ts < ?
            GROUP BY slot
            """,
            (start_ts, start_ts, end_ts),
        ).fetchall()
        out_events = conn.execute(
            """
            SELECT * FROM grid_outages
            WHERE started_at < ? AND (ended_at IS NULL OR ended_at > ?)
            ORDER BY started_at ASC
            """,
            (end_ts, start_ts),
        ).fetchall()
        ev_sess = conn.execute(
            """
            SELECT * FROM ev_sessions
            WHERE started_at >= ? AND started_at < ?
            ORDER BY started_at ASC
            """,
            (start_ts, end_ts),
        ).fetchall()

    ev_map = {int(r["bts"]): float(r["ev_w"] or 0.0) for r in ev_pts}
    hourly_points = []
    for r in pts_rows:
        d = dict(r)
        ts_val = int(d.pop("bts"))
        d["ts"] = ts_val
        d["ev_w"] = ev_map.get(ts_val, 0.0)
        hourly_points.append(d)

    slot_map = {
        int(r["slot"]): ("on" if float(r["avg_on"]) >= 0.5 else "off")
        for r in slot_rows
        if 0 <= int(r["slot"]) < 48
    }
    actual_slots = [slot_map.get(i, "nodata") for i in range(48)]
    plan_rec = get_outage_schedule(date_ua, group_id)
    plan_slots = plan_rec["slots"] if (plan_rec and len(plan_rec.get("slots") or []) == 48) else []

    return {
        "day": day_str,
        "date_ua": date_ua,
        "tariff_day_uah": round(tariff_day, 2),
        "tariff_night_uah": round(tariff_night, 2),
        "summary": day_summary,
        "hourly_points": hourly_points,
        "outages": {
            "group_id": group_id,
            "plan_slots": plan_slots,
            "actual_slots": actual_slots,
            "events": [dict(o) for o in out_events],
        },
        "ev_sessions": [dict(s) for s in ev_sess],
    }


def add_ev_timer(
    action: str, mode: str, trigger_at: int, label: str, created_at: int, charger_id: str = "ford"
) -> Dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO ev_timers (action, mode, trigger_at, label, status, created_at, charger_id)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            """,
            (action, mode, int(trigger_at), label, int(created_at), charger_id),
        )
        tid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM ev_timers WHERE id = ?", (tid,)).fetchone()
    return dict(row)


def list_ev_timers(
    status: Optional[str] = None, limit: int = 30, charger_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        clauses = []
        params: List[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if charger_id:
            clauses.append("charger_id = ?")
            params.append(charger_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "trigger_at ASC" if status else "CASE WHEN status='pending' THEN 0 ELSE 1 END, trigger_at DESC"
        rows = conn.execute(
            f"SELECT * FROM ev_timers {where} ORDER BY {order} LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_due_ev_timers(now_ts: int) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM ev_timers WHERE status = 'pending' AND trigger_at <= ? ORDER BY trigger_at ASC",
            (int(now_ts),),
        ).fetchall()
    return [dict(r) for r in rows]


def update_ev_timer(
    timer_id: int,
    status: str,
    attempts: Optional[int] = None,
    last_error: Optional[str] = None,
    executed_at: Optional[int] = None,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE ev_timers
            SET status = ?,
                attempts = COALESCE(?, attempts),
                last_error = COALESCE(?, last_error),
                executed_at = COALESCE(?, executed_at)
            WHERE id = ?
            """,
            (status, attempts, last_error, executed_at, int(timer_id)),
        )


def cancel_ev_timer(timer_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE ev_timers SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
            (int(timer_id),),
        )
    return cur.rowcount > 0


def compact_old_samples(retention_days: int = 30) -> Dict[str, int]:
    """Downsample raw 10s samples older than retention_days into 120s buckets (idempotent)."""
    days = max(7, int(retention_days))
    cutoff_ts = int(time.time()) - days * 86400
    deye_removed = 0
    ev_removed = 0

    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   COUNT(DISTINCT (ts / 120) * 120) AS buckets
            FROM deye_samples
            WHERE ts < ?
            """,
            (cutoff_ts,),
        ).fetchone()
        if row and int(row["total"]) > int(row["buckets"]):
            conn.execute(
                """
                CREATE TEMP TABLE IF NOT EXISTS _tmp_deye_compact AS
                SELECT (ts / 120) * 120 AS ts,
                       ROUND(AVG(grid_v), 1) AS grid_v,
                       CAST(ROUND(AVG(grid_w)) AS INTEGER) AS grid_w,
                       CAST(ROUND(AVG(load_w)) AS INTEGER) AS load_w,
                       CAST(ROUND(AVG(pv1_w)) AS INTEGER) AS pv1_w,
                       CAST(ROUND(AVG(pv2_w)) AS INTEGER) AS pv2_w,
                       CAST(ROUND(AVG(pv_total_w)) AS INTEGER) AS pv_total_w,
                       CAST(ROUND(AVG(bat_soc)) AS INTEGER) AS bat_soc,
                       ROUND(AVG(bat_v), 2) AS bat_v,
                       CAST(ROUND(AVG(bat_w)) AS INTEGER) AS bat_w,
                       ROUND(AVG(bat_temp), 1) AS bat_temp,
                       ROUND(AVG(inv_temp), 1) AS inv_temp,
                       CAST(ROUND(AVG(grid_online)) AS INTEGER) AS grid_online,
                       ROUND(MAX(daily_pv_kwh), 2) AS daily_pv_kwh,
                       ROUND(MAX(daily_load_kwh), 2) AS daily_load_kwh,
                       ROUND(MAX(daily_grid_buy_kwh), 2) AS daily_grid_buy_kwh
                FROM deye_samples
                WHERE ts < ?
                GROUP BY (ts / 120) * 120
                """,
                (cutoff_ts,),
            )
            cur_del = conn.execute("DELETE FROM deye_samples WHERE ts < ?", (cutoff_ts,))
            conn.execute("INSERT OR REPLACE INTO deye_samples SELECT * FROM _tmp_deye_compact")
            cnt_after = conn.execute("SELECT COUNT(*) FROM _tmp_deye_compact").fetchone()[0]
            conn.execute("DROP TABLE IF EXISTS _tmp_deye_compact")
            deye_removed = max(0, cur_del.rowcount - int(cnt_after))

        ev_row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   COUNT(DISTINCT COALESCE(session_id, 0) || ':' || ((ts / 120) * 120)) AS buckets
            FROM ev_samples
            WHERE ts < ?
              AND (session_id IS NULL OR session_id IN (SELECT id FROM ev_sessions WHERE status != 'active'))
            """,
            (cutoff_ts,),
        ).fetchone()
        if ev_row and int(ev_row["total"]) > int(ev_row["buckets"]):
            conn.execute(
                """
                CREATE TEMP TABLE IF NOT EXISTS _tmp_ev_compact AS
                SELECT ((ts / 120) * 120) AS ts,
                       session_id,
                       CAST(ROUND(AVG(online)) AS INTEGER) AS online,
                       ROUND(AVG(power_w), 1) AS power_w,
                       ROUND(AVG(current_a), 2) AS current_a,
                       ROUND(AVG(voltage_v), 1) AS voltage_v,
                       ROUND(MAX(session_kwh), 3) AS session_kwh,
                       ROUND(AVG(temp_c), 1) AS temp_c
                FROM ev_samples
                WHERE ts < ?
                  AND (session_id IS NULL OR session_id IN (SELECT id FROM ev_sessions WHERE status != 'active'))
                GROUP BY COALESCE(session_id, 0), ((ts / 120) * 120)
                """,
                (cutoff_ts,),
            )
            cur_ev_del = conn.execute(
                """
                DELETE FROM ev_samples
                WHERE ts < ?
                  AND (session_id IS NULL OR session_id IN (SELECT id FROM ev_sessions WHERE status != 'active'))
                """,
                (cutoff_ts,),
            )
            conn.execute("INSERT INTO ev_samples SELECT * FROM _tmp_ev_compact")
            cnt_ev_after = conn.execute("SELECT COUNT(*) FROM _tmp_ev_compact").fetchone()[0]
            conn.execute("DROP TABLE IF EXISTS _tmp_ev_compact")
            ev_removed = max(0, cur_ev_del.rowcount - int(cnt_ev_after))

        if deye_removed + ev_removed > 5000:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    return {"deye_removed": deye_removed, "ev_removed": ev_removed}


def create_backup_file(backup_dir: Path, keep: int = 7) -> Dict[str, Any]:
    """Create a consistent SQLite Online Backup compressed as .db.gz and rotate old backups."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tmp_db = backup_dir / f".tmp_energy_{stamp}.db"
    gz_path = backup_dir / f"energy_{stamp}.db.gz"

    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(tmp_db)
    try:
        src.backup(dst)
        # Backups may leave the host (e.g. sent to Telegram): never ship secrets inside them
        dst.execute(
            "DELETE FROM settings WHERE key IN (%s)" % ",".join("?" * len(SECRET_SETTING_KEYS)),
            SECRET_SETTING_KEYS,
        )
        dst.commit()
        dst.execute("VACUUM")
    finally:
        dst.close()
        src.close()

    try:
        with open(tmp_db, "rb") as f_in, gzip.open(gz_path, "wb", compresslevel=6) as f_out:
            shutil.copyfileobj(f_in, f_out)
    finally:
        tmp_db.unlink(missing_ok=True)

    existing = sorted(backup_dir.glob("energy_*.db.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in existing[max(1, int(keep)):]:
        old.unlink(missing_ok=True)

    return {
        "ok": True,
        "filename": gz_path.name,
        "path": str(gz_path),
        "size_bytes": gz_path.stat().st_size,
    }
