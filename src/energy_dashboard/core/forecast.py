"""Energy forecasts: battery autonomy, "enough until morning", charge ETA,
readiness for scheduled outages, and money/self-sufficiency analytics.

Pure computation lives in the ``compute_*`` functions (unit-tested with synthetic data);
the ``load_*`` helpers read history from SQLite and are cached by the caller.
"""

import math
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from . import db

MORNING_HOUR = 7          # "до ранку" = until next 07:00 (end of night tariff)
MIN_LOAD_W = 50.0         # avoid infinite autonomy at near-zero load
RANGE_PCT = 0.15          # autonomy range for ±15% load variation
PROFILE_DAYS = 7          # house load profile window
MIN_PAYBACK_DAYS = 7      # history needed before estimating payback date


# ---------------------------------------------------------------------------
# History loaders (SQLite)
# ---------------------------------------------------------------------------

def _house_minutes(since_ts: int) -> List[Tuple[int, float, float]]:
    """Per-minute (ts, house_w, bat_w) where house_w = Deye load minus EV charging power."""
    with db.get_conn() as conn:
        deye_rows = conn.execute(
            """
            SELECT (ts / 60) * 60 AS m, AVG(load_w) AS load_w, AVG(bat_w) AS bat_w
            FROM deye_samples WHERE ts >= ? GROUP BY m
            """,
            (since_ts,),
        ).fetchall()
        ev_rows = conn.execute(
            """
            SELECT m, SUM(ev_w) AS ev_w FROM (
                SELECT (ts / 60) * 60 AS m, charger_id, AVG(COALESCE(power_w, 0)) AS ev_w
                FROM ev_samples WHERE ts >= ? GROUP BY m, charger_id
            ) GROUP BY m
            """,
            (since_ts,),
        ).fetchall()
    ev_map = {int(r["m"]): float(r["ev_w"] or 0.0) for r in ev_rows}
    out = []
    for r in deye_rows:
        m = int(r["m"])
        load_w = float(r["load_w"] or 0.0)
        out.append((m, max(0.0, load_w - ev_map.get(m, 0.0)), float(r["bat_w"] or 0.0)))
    return out


def load_hourly_profile(days: int = PROFILE_DAYS, now_ts: Optional[int] = None) -> Dict[int, float]:
    """Average house load (W, EV excluded) by local hour of day over the last ``days`` days."""
    now_ts = int(now_ts or time.time())
    buckets: Dict[int, List[float]] = {}
    for m, house_w, _bat in _house_minutes(now_ts - days * 86400):
        h = datetime.fromtimestamp(m).hour
        buckets.setdefault(h, []).append(house_w)
    return {h: sum(v) / len(v) for h, v in buckets.items() if v}


def load_recent_avg(seconds: int = 1800, now_ts: Optional[int] = None) -> Dict[str, Optional[float]]:
    """Average house load and battery power over the last ``seconds`` (default 30 min)."""
    now_ts = int(now_ts or time.time())
    rows = _house_minutes(now_ts - seconds)
    if not rows:
        return {"house_w": None, "bat_w": None, "minutes": 0}
    return {
        "house_w": sum(r[1] for r in rows) / len(rows),
        "bat_w": sum(r[2] for r in rows) / len(rows),
        "minutes": len(rows),
    }


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def fmt_duration(hours: Optional[float]) -> str:
    """1.5 -> '1 год 30 хв', 30 -> '1 доба 6 год'."""
    if hours is None or hours < 0 or math.isinf(hours) or math.isnan(hours):
        return "—"
    total_min = int(round(hours * 60))
    d, rem = divmod(total_min, 1440)
    h, m = divmod(rem, 60)
    if d:
        return f"{d} доб{'а' if d == 1 else 'и'} {h} год"
    if h:
        return f"{h} год {m:02d} хв"
    return f"{m} хв"


def energy_need_kwh(profile: Dict[int, float], start: datetime, end: datetime, fallback_w: float) -> float:
    """Integrate an hourly load profile (W) over [start, end) → kWh."""
    if end <= start:
        return 0.0
    total_wh = 0.0
    cur = start
    while cur < end:
        nxt = min(end, (cur + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0))
        frac_h = (nxt - cur).total_seconds() / 3600.0
        w = profile.get(cur.hour)
        total_wh += (w if w is not None else fallback_w) * frac_h
        cur = nxt
    return total_wh / 1000.0


def _next_morning(now: datetime) -> datetime:
    target = now.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


def _end_label(dt: datetime) -> str:
    return "24:00" if (dt.hour, dt.minute) == (0, 0) else dt.strftime("%H:%M")


def _is_night(dt: datetime) -> bool:
    return dt.hour >= 23 or dt.hour < MORNING_HOUR


def outage_windows(outages: Dict[str, Any], now: datetime, limit: int = 4) -> List[Dict[str, Any]]:
    """Upcoming/ongoing outage windows from today's + tomorrow's 48-slot schedules."""
    today = outages.get("slots") or []
    tomorrow = outages.get("tomorrow_slots") or []
    if len(today) != 48:
        return []
    slots = list(today) + (list(tomorrow) if len(tomorrow) == 48 else [])
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    windows: List[Dict[str, Any]] = []
    i = 0
    while i < len(slots):
        if slots[i] not in ("off", "maybe"):
            i += 1
            continue
        j = i
        has_off = False
        while j < len(slots) and slots[j] in ("off", "maybe"):
            has_off = has_off or slots[j] == "off"
            j += 1
        start = midnight + timedelta(minutes=30 * i)
        end = midnight + timedelta(minutes=30 * j)
        if end > now:
            windows.append(
                {
                    "start": start,
                    "end": end,
                    "kind": "off" if has_off else "maybe",
                    "ongoing": start <= now,
                    "day": "сьогодні" if start.date() == now.date() else "завтра",
                }
            )
        i = j
    return windows[:limit]


# ---------------------------------------------------------------------------
# Forecast
# ---------------------------------------------------------------------------

def compute_forecast(
    deye: Dict[str, Any],
    settings: Dict[str, Any],
    outages: Dict[str, Any],
    inverter_cfg: Dict[str, Any],
    profile: Dict[int, float],
    recent: Dict[str, Optional[float]],
    ev_power_w: float = 0.0,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    now = now or datetime.now()
    if not deye or not deye.get("online"):
        return {"ok": False, "reason": "Немає даних інвертора"}

    cap = float(settings.get("deye_battery_capacity_kwh") or 10.0)
    reserve = int(settings.get("battery_reserve_soc", 15) or 0)
    max_w = float(settings.get("deye_max_power_w") or 6000)
    soc = int(deye.get("bat_soc") or 0)
    bat_w = float(deye.get("bat_w") or 0.0)
    bat_v = float(deye.get("bat_v") or 0.0)
    load_w = float(deye.get("load_w") or 0.0)
    house_now = max(0.0, load_w - max(0.0, ev_power_w))
    house_avg = recent.get("house_w")
    tariff_day = float(settings.get("tariff_day_uah") or 0.0)
    tariff_night = float(settings.get("tariff_night_uah") or 0.0)

    available_kwh = max(0.0, (soc - reserve) / 100.0 * cap)

    # 1) Autonomy on battery only (solar not counted, EV excluded: the guard stops it on blackout)
    def hours_for(w: Optional[float]) -> Optional[float]:
        if w is None:
            return None
        return available_kwh * 1000.0 / max(MIN_LOAD_W, w)

    h_now = hours_for(house_now)
    h_avg = hours_for(house_avg)
    eff_w = max(MIN_LOAD_W, house_now)
    autonomy = {
        "soc": soc,
        "reserve_soc": reserve,
        "capacity_kwh": cap,
        "available_kwh": round(available_kwh, 2),
        "house_now_w": round(house_now),
        "house_avg30_w": round(house_avg) if house_avg is not None else None,
        "hours_now": round(h_now, 2) if h_now is not None else None,
        "hours_avg30": round(h_avg, 2) if h_avg is not None else None,
        "text_now": fmt_duration(h_now),
        "text_avg30": fmt_duration(h_avg),
        "range_text": (
            f"{fmt_duration(available_kwh * 1000 / (eff_w * (1 + RANGE_PCT)))} – "
            f"{fmt_duration(available_kwh * 1000 / (eff_w * (1 - RANGE_PCT)))}"
        ),
        "ev_excluded_w": round(max(0.0, ev_power_w)),
    }

    # 2) Enough until morning?
    morning = _next_morning(now)
    fallback = house_avg if house_avg is not None else house_now
    need_night = energy_need_kwh(profile, now, morning, fallback)
    night = {
        "until": morning.strftime("%H:%M"),
        "need_kwh": round(need_night, 2),
        "available_kwh": round(available_kwh, 2),
        "enough": available_kwh >= need_night,
        "margin_kwh": round(available_kwh - need_night, 2),
        "profile_days": PROFILE_DAYS,
        "profile_hours": len(profile),
        "daytime_note": not _is_night(now) and now.hour < 17,
    }

    # 3) Charge to 100%
    need_charge = max(0.0, (100 - soc) / 100.0 * cap)

    def eta_h(power_w: Optional[float]) -> Optional[float]:
        if power_w is None or power_w <= 30:
            return None
        return need_charge * 1000.0 / power_w

    grid_a = inverter_cfg.get("grid_charge_a") if inverter_cfg else None
    grid_w = float(grid_a) * bat_v if grid_a and bat_v else None
    if grid_w:
        grid_w = min(grid_w, max_w)
    tariff_now = tariff_night if _is_night(now) else tariff_day
    eta_grid = eta_h(grid_w)
    charge = {
        "need_kwh": round(need_charge, 2),
        "charging_now_w": round(-bat_w) if bat_w < 0 else 0,
        "eta_now": fmt_duration(eta_h(-bat_w)) if bat_w < -30 else "—",
        "eta_avg30": fmt_duration(eta_h(-(recent.get("bat_w") or 0.0))) if (recent.get("bat_w") or 0.0) < -30 else "—",
        "grid_charge_a": grid_a,
        "grid_power_w": round(grid_w) if grid_w else None,
        "eta_grid": fmt_duration(eta_grid),
        "done_at_grid": (now + timedelta(hours=eta_grid)).strftime("%H:%M") if eta_grid else None,
        "grid_cost_uah": round(need_charge * tariff_now, 2),
        "tariff_now_uah": tariff_now,
        "tariff_zone": "ніч" if _is_night(now) else "день",
        "full": soc >= 100,
    }

    # 4) Readiness for each scheduled outage
    ready: List[Dict[str, Any]] = []
    for wnd in outage_windows(outages or {}, now):
        start = max(wnd["start"], now)
        need = energy_need_kwh(profile, start, wnd["end"], fallback)
        required_soc = min(100, reserve + int(math.ceil(need / cap * 100))) if cap > 0 else 100
        dur_h = (wnd["end"] - start).total_seconds() / 3600.0
        ready.append(
            {
                "label": f"{wnd['start'].strftime('%H:%M')}–{_end_label(wnd['end'])}",
                "day": wnd["day"],
                "kind": wnd["kind"],
                "ongoing": wnd["ongoing"],
                "start_ts": int(wnd["start"].timestamp()),
                "end_ts": int(wnd["end"].timestamp()),
                "starts_in_min": max(0, int((wnd["start"] - now).total_seconds() // 60)),
                "duration_text": fmt_duration(dur_h),
                "need_kwh": round(need, 2),
                "available_kwh": round(available_kwh, 2),
                "enough": available_kwh >= need,
                "required_soc": required_soc,
            }
        )

    return {
        "ok": True,
        "ts": int(now.timestamp()),
        "autonomy": autonomy,
        "night": night,
        "charge": charge,
        "outages": ready,
        "headroom_w": round(max(0.0, max_w - load_w)),
        "max_power_w": round(max_w),
        "load_w": round(load_w),
    }


# ---------------------------------------------------------------------------
# Self-sufficiency & money
# ---------------------------------------------------------------------------

def compute_today_mix(deye: Dict[str, Any]) -> Dict[str, Any]:
    """Where today's house consumption came from (approximate, from Deye daily counters)."""
    load = float(deye.get("daily_load_kwh") or 0.0)
    if load <= 0:
        return {"ok": False}
    from_grid = min(load, float(deye.get("daily_grid_buy_kwh") or 0.0))
    from_bat = min(load - from_grid, float(deye.get("daily_bat_discharge_kwh") or 0.0))
    from_sun = max(0.0, load - from_grid - from_bat)

    def pct(x: float) -> float:
        return round(x / load * 100.0, 1)

    return {
        "ok": True,
        "load_kwh": round(load, 2),
        "sun_kwh": round(from_sun, 2),
        "battery_kwh": round(from_bat, 2),
        "grid_kwh": round(from_grid, 2),
        "sun_pct": pct(from_sun),
        "battery_pct": pct(from_bat),
        "grid_pct": pct(from_grid),
        "offgrid_pct": round(100.0 - pct(from_grid), 1),
    }


def compute_economics(days_rows: List[Dict[str, Any]], settings: Dict[str, Any], today: Optional[str] = None) -> Dict[str, Any]:
    """Savings ("сонце в гривнях") for day/week/month/year and station payback.

    Saved energy per day = house load not bought from the grid, valued at the day tariff.
    """
    tariff = float(settings.get("tariff_day_uah") or 0.0)
    cost = float(settings.get("station_cost_uah") or 0.0)
    today = today or datetime.now().strftime("%Y-%m-%d")
    today_dt = datetime.strptime(today, "%Y-%m-%d")

    per_day = []
    for r in days_rows:
        load = float(r.get("load_kwh") or 0.0)
        grid = float(r.get("grid_buy_kwh") or 0.0)
        saved = max(0.0, load - grid)
        per_day.append({"day": r["day"], "saved_kwh": saved, "pv_kwh": float(r.get("pv_kwh") or 0.0)})

    def period(n_days: int) -> Dict[str, float]:
        since = (today_dt - timedelta(days=n_days - 1)).strftime("%Y-%m-%d")
        rows = [d for d in per_day if since <= d["day"] <= today]
        kwh = sum(d["saved_kwh"] for d in rows)
        return {
            "saved_kwh": round(kwh, 1),
            "saved_uah": round(kwh * tariff, 0),
            "pv_kwh": round(sum(d["pv_kwh"] for d in rows), 1),
            "days": len(rows),
        }

    total_kwh = sum(d["saved_kwh"] for d in per_day)
    total_uah = total_kwh * tariff
    first_day = min((d["day"] for d in per_day), default=None)
    m30 = period(30)
    # Need at least a week of history for a meaningful payback pace
    rate_uah_day = (m30["saved_uah"] / m30["days"]) if m30["days"] >= MIN_PAYBACK_DAYS else 0.0

    payback: Dict[str, Any] = {"enabled": cost > 0}
    if cost > 0:
        left = max(0.0, cost - total_uah)
        payback.update(
            {
                "station_cost_uah": round(cost),
                "returned_uah": round(total_uah),
                "pct": round(min(100.0, total_uah / cost * 100.0), 1),
                "left_uah": round(left),
                "rate_uah_day": round(rate_uah_day, 1),
                "history_days": m30["days"],
                "eta_days": int(math.ceil(left / rate_uah_day)) if rate_uah_day > 0 and left > 0 else (0 if left <= 0 else None),
            }
        )
        if payback["eta_days"] is not None:
            payback["eta_date"] = (today_dt + timedelta(days=payback["eta_days"])).strftime("%Y-%m-%d")

    return {
        "tariff_uah": tariff,
        "since": first_day,
        "today": period(1),
        "week": period(7),
        "month": m30,
        "year": period(365),
        "total": {"saved_kwh": round(total_kwh, 1), "saved_uah": round(total_uah, 0)},
        "payback": payback,
    }
