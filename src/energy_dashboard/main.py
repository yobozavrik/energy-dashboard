import asyncio
import csv
import io
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Set

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .core import db
from .core import forecast as fc
from .core.alerts import AlertEngine
from .core.config import BACKUP_DIR, LOG_FILE, WEB_DIR
from .core.logging_setup import _BOT_TOKEN_RE, get_logger
from .core.tg_auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SEC,
    check_request_auth,
    check_ws_auth,
    is_same_origin,
    create_session_token,
    parse_allowed_ids,
    verify_telegram_init_data,
)
from .bot.tg_bot import TelegramBotWorker
from .collectors.deye import DeyeCollector
from .collectors.ev_tuya import EvCollector
from .collectors.weather import WeatherCollector
from .collectors.outages import OutageCollector
from .collectors.host_health import HostHealthCollector

logger = get_logger()

deye_collector = DeyeCollector()
ev_collectors: Dict[str, EvCollector] = {
    "ford": EvCollector(charger_id="ford", label="Зарядка 1", settings_prefix=""),
    "bmw": EvCollector(charger_id="bmw", label="Зарядка 2", settings_prefix="ev2_"),
}
ev_collector = ev_collectors["ford"]
weather_collector = WeatherCollector()
outage_collector = OutageCollector()
host_collector = HostHealthCollector()
alert_engine = AlertEngine()

latest_state: Dict[str, Any] = {
    "ts": int(time.time()),
    "deye": {"online": False},
    "ev": {"charger_id": "ford", "name": "Зарядка 1", "online": False, "status_label": "Ініціалізація..."},
    "ev_chargers": {
        "ford": {"charger_id": "ford", "name": "Зарядка 1", "online": False, "status_label": "Ініціалізація..."},
        "bmw": {"charger_id": "bmw", "name": "Зарядка 2", "online": False, "status_label": "Ініціалізація..."},
    },
    "weather": {"ok": False, "city": ""},
    "outages": {"ok": False, "group_id": 1},
    "alerts": [],
    "settings_public": {},
}
ws_clients: Set[WebSocket] = set()
_last_db_save_ts = 0
_last_weather_save_ts = 0
_ev_deferred_until_100: Dict[str, bool] = {"ford": False, "bmw": False}
_ev_guard_last_off_ts: Dict[str, int] = {"ford": 0, "bmw": 0}
_deye_full_streak = 0
_profile_cache: Dict[str, Any] = {"ts": 0, "data": {}}
_recent_cache: Dict[str, Any] = {"ts": 0, "data": {"house_w": None, "bat_w": None, "minutes": 0}}
_outage_reminded: Set[str] = set()


def _forecast_inputs(now: int) -> tuple:
    """History-based inputs for the forecast, cached (profile 10 min, recent average 60 s)."""
    if now - int(_profile_cache["ts"]) >= 600:
        try:
            _profile_cache["data"] = fc.load_hourly_profile()
        except Exception as exc:
            logger.warning("Load profile failed: %s", exc)
        _profile_cache["ts"] = now
    if now - int(_recent_cache["ts"]) >= 60:
        try:
            _recent_cache["data"] = fc.load_recent_avg()
        except Exception as exc:
            logger.warning("Recent average failed: %s", exc)
        _recent_cache["ts"] = now
    return _profile_cache["data"], _recent_cache["data"]


def _ev_power_total(ev_results: Dict[str, Dict[str, Any]]) -> float:
    return sum(float(r.get("power_w") or 0.0) for r in ev_results.values() if r.get("online"))


def _maybe_remind_outage(forecast: Dict[str, Any], settings: Dict[str, Any], now: int) -> None:
    """Telegram reminder N minutes before the next scheduled outage, with the battery forecast."""
    lead = int(settings.get("outage_reminder_min", 45) or 0)
    if lead <= 0 or not settings.get("tg_notify_outage_reminder", True) or not forecast.get("ok"):
        return
    for o in forecast.get("outages") or []:
        if o["ongoing"] or o["kind"] != "off" or o["starts_in_min"] > lead:
            continue
        key = str(o["start_ts"])
        if key in _outage_reminded:
            continue
        if db.alert_code_exists(f"outage_reminder_{key}", now - 86400):
            _outage_reminded.add(key)  # already sent before a restart
            continue
        _outage_reminded.add(key)
        a = forecast["autonomy"]
        if o["enough"]:
            verdict = f"✅ Запасу АКБ вистачить: потрібно ~{o['need_kwh']} кВт·год, доступно {o['available_kwh']} кВт·год."
            level = "info"
        else:
            verdict = (
                f"⚠️ Може не вистачити: потрібно ~{o['need_kwh']} кВт·год, доступно {o['available_kwh']} кВт·год. "
                f"Бажано зарядити АКБ до {o['required_soc']}%."
            )
            level = "warn"
        title = f"⏰ Відключення о {o['label'].split('–')[0]} (через {o['starts_in_min']} хв)"
        msg = (
            f"За графіком: {o['label']} ({o['duration_text']}).\n"
            f"АКБ {a['soc']}% · резерв {a['reserve_soc']}% · запас ходу {a['text_now']} при {a['house_now_w']} Вт.\n"
            f"{verdict}"
        )
        db.log_alert(now, level, f"outage_reminder_{key}", title, msg)
        tg_bot.enqueue_notification("outage", level, title, msg)
        logger.info("Outage reminder sent for %s", o["label"])
    for k in list(_outage_reminded):
        if int(k) < now - 86400:
            _outage_reminded.discard(k)


def _norm_charger(charger_id: str) -> str:
    cid = str(charger_id or "ford").strip().lower()
    return cid if cid in ev_collectors else "ford"


def _other_charger_busy(cid: str, chargers_map: Optional[Dict[str, Any]] = None) -> Optional[str]:
    other = "bmw" if cid == "ford" else "ford"
    cmap = chargers_map if chargers_map is not None else (latest_state.get("ev_chargers") or {})
    o_st = cmap.get(other) or {}
    if bool(o_st.get("online")) and (
        o_st.get("switch_state") is True
        or o_st.get("work_state") == "charger_charging"
        or float(o_st.get("power_w") or 0.0) >= 100.0
    ):
        return str(o_st.get("name") or ev_collectors[other].label)
    return None


def _ev_guard_enabled(settings: Dict[str, Any], charger_id: str = "ford") -> bool:
    key = "ev_wait_deye_100" if charger_id == "ford" else "ev2_wait_deye_100"
    val = settings.get(key, True)
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() not in ("0", "false", "no", "off", "")


def _is_deye_battery_ready(deye: Dict[str, Any]) -> tuple[bool, str]:
    if not isinstance(deye, dict) or not deye.get("online"):
        return True, ""
    soc = int(deye.get("bat_soc") or 0)
    bat_w = int(deye.get("bat_w") or 0)
    if not deye.get("grid_online"):
        return False, f"немає міської мережі (АКБ Deye {soc}%)"
    if soc == 99 and abs(bat_w) <= 80:
        return True, "АКБ Deye 99% (BMS очікування)"
    if soc < 100:
        chg = abs(min(0, bat_w))
        return False, f"АКБ Deye {soc}% (заряд {chg} Вт)"
    if bat_w < -150:
        return False, f"АКБ Deye дозаряджається ({abs(bat_w)} Вт)"
    return True, "АКБ Deye 100%"


def _public_settings(s: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(s)
    # Mask Tuya local keys and Telegram bot token when broadcasting over WebSocket / API
    for k in ("tuya_local_key", "ev2_tuya_local_key", "tg_bot_token"):
        if out.get(k):
            out[f"{k}_set"] = True
            out[k] = "********"
        else:
            out[f"{k}_set"] = False
    return out


def _bot_ev_set_power(settings: Dict[str, Any], turn_on: bool, charger_id: str = "ford") -> Dict[str, Any]:
    cid = _norm_charger(charger_id)
    col = ev_collectors[cid]
    if not turn_on:
        _ev_deferred_until_100[cid] = False
    else:
        busy_name = _other_charger_busy(cid)
        if busy_name:
            return {"ok": False, "error": f"Зараз активна {busy_name} — одночасна робота двох зарядок заборонена."}
        if _ev_guard_enabled(settings, cid):
            ready, reason = _is_deye_battery_ready(latest_state.get("deye") or {})
            if not ready:
                _ev_deferred_until_100[cid] = True
                return {
                    "ok": True,
                    "deferred": True,
                    "message": f"⏳ Очікування 100% АКБ Deye ({reason}). {col.label} запуститься автоматично!",
                }
    res = col.set_power(settings, turn_on)
    if res.get("ok"):
        if isinstance(latest_state.get("ev_chargers", {}).get(cid), dict):
            latest_state["ev_chargers"][cid]["switch_state"] = turn_on
            latest_state["ev_chargers"][cid]["deferred_until_100"] = _ev_deferred_until_100[cid]
        if cid == "ford" and isinstance(latest_state.get("ev"), dict):
            latest_state["ev"]["switch_state"] = turn_on
            latest_state["ev"]["deferred_until_100"] = _ev_deferred_until_100[cid]
    return res


def _bot_ev_set_current(settings: Dict[str, Any], amps: int, charger_id: str = "ford") -> Dict[str, Any]:
    cid = _norm_charger(charger_id)
    res = ev_collectors[cid].set_current(settings, amps)
    if res.get("ok"):
        if isinstance(latest_state.get("ev_chargers", {}).get(cid), dict):
            latest_state["ev_chargers"][cid]["set_current_a"] = amps
        if cid == "ford" and isinstance(latest_state.get("ev"), dict):
            latest_state["ev"]["set_current_a"] = amps
    return res


def _bot_create_night_timer(charger_id: str = "ford") -> Dict[str, Any]:
    return api_create_ev_timer({"preset": "night_tariff", "charger_id": _norm_charger(charger_id)})


tg_bot = TelegramBotWorker(
    get_state=lambda: latest_state,
    ev_set_power=_bot_ev_set_power,
    ev_set_current=_bot_ev_set_current,
    create_night_timer=_bot_create_night_timer,
    get_outages_detail=lambda s: outage_collector.get_detailed(s, force=False),
)
alert_engine.set_event_callback(tg_bot.enqueue_notification)
outage_collector.set_change_callback(tg_bot.enqueue_notification)


async def _poll_loop() -> None:
    global _last_db_save_ts, _last_weather_save_ts, _deye_full_streak
    while True:
        interval = 5
        try:
            settings = db.get_all_settings()
            try:
                interval = max(3, int(settings.get("poll_interval_sec", 5)))
            except (TypeError, ValueError):
                interval = 5
            deye_res, ev_ford, ev_bmw = await asyncio.gather(
                asyncio.to_thread(deye_collector.poll, settings),
                asyncio.to_thread(ev_collectors["ford"].poll, settings),
                asyncio.to_thread(ev_collectors["bmw"].poll, settings),
            )
            ev_results: Dict[str, Dict[str, Any]] = {"ford": ev_ford, "bmw": ev_bmw}
            weather_res = await asyncio.to_thread(weather_collector.poll)
            outage_res = await asyncio.to_thread(outage_collector.poll, deye_res, settings)
            host_res = await asyncio.to_thread(host_collector.collect)
            active_alerts = alert_engine.evaluate(
                deye_res, ev_ford, settings, host=host_res, ev_list=[ev_ford, ev_bmw]
            )

            now = int(time.time())
            deye_ready, guard_reason = _is_deye_battery_ready(deye_res)

            # 1) Auto-guard per charger: protect 24A input until Deye battery reaches 100%
            if deye_res.get("online"):
                if deye_ready:
                    _deye_full_streak += 1
                else:
                    _deye_full_streak = 0

                for cid, col in ev_collectors.items():
                    ev_r = ev_results[cid]
                    guard_on = _ev_guard_enabled(settings, cid)
                    if not guard_on:
                        continue
                    if not deye_ready:
                        ev_active = bool(ev_r.get("online")) and (
                            ev_r.get("switch_state") is True
                            or ev_r.get("work_state") == "charger_charging"
                            or float(ev_r.get("power_w") or 0.0) >= 80.0
                        )
                        if ev_active and (now - _ev_guard_last_off_ts[cid] >= 6):
                            off_res = await asyncio.to_thread(col.set_power, settings, False)
                            _ev_guard_last_off_ts[cid] = now
                            if off_res.get("ok"):
                                _ev_deferred_until_100[cid] = True
                                ev_r["switch_state"] = False
                                msg_txt = (
                                    f"Причина: {guard_reason}. Автозапуск відбудеться автоматично, "
                                    "щойно АКБ Deye зарядиться до 100%."
                                )
                                title_txt = f"🛡 Захист вводу (24 А): {col.label} призупинено"
                                db.log_alert(now, "warn", f"ev_guard_paused_{cid}", title_txt, msg_txt)
                                tg_bot.enqueue_notification("ev", "warn", title_txt, msg_txt)
                                logger.warning("EV auto-guard paused %s (%s)", col.label, guard_reason)
                            else:
                                logger.warning("EV auto-guard failed to pause %s: %s", col.label, off_res.get("error"))
                    elif _ev_deferred_until_100[cid] and _deye_full_streak >= 2 and ev_r.get("online"):
                        if _other_charger_busy(cid, ev_results):
                            continue
                        on_res = await asyncio.to_thread(col.set_power, settings, True)
                        if on_res.get("ok"):
                            _ev_deferred_until_100[cid] = False
                            ev_r["switch_state"] = True
                            msg_txt = f"Батарея Deye повністю заряджена (100%). Безпечно запущено «{col.label}»."
                            title_txt = f"✅ АКБ Deye 100% — {col.label} запущено"
                            db.log_alert(now, "info", f"ev_guard_resumed_{cid}", title_txt, msg_txt)
                            tg_bot.enqueue_notification("ev", "success", title_txt, msg_txt)
                            logger.info("EV auto-guard resumed %s after Deye reached 100%%", col.label)
            else:
                _deye_full_streak = 0

            # 2) Execute any due EV timers (per charger_id)
            due_timers = db.get_due_ev_timers(now)
            for tm in due_timers:
                cid = _norm_charger(tm.get("charger_id") or "ford")
                col = ev_collectors[cid]
                ev_r = ev_results[cid]
                guard_on = _ev_guard_enabled(settings, cid)
                turn_on = tm["action"] == "on"
                if not turn_on:
                    _ev_deferred_until_100[cid] = False
                elif _other_charger_busy(cid, ev_results):
                    db.update_ev_timer(tm["id"], "failed", attempts=int(tm.get("attempts") or 0) + 1, last_error="Інша зарядка активна", executed_at=now)
                    logger.warning("EV timer #%s (%s) skipped: other charger active", tm["id"], cid)
                    continue
                elif guard_on and deye_res.get("online") and not deye_ready:
                    db.update_ev_timer(tm["id"], "done", attempts=int(tm.get("attempts") or 0) + 1, last_error="", executed_at=now)
                    _ev_deferred_until_100[cid] = True
                    msg_txt = f"{tm.get('label') or 'Таймер'}: {guard_reason}. Зарядка запуститься автоматично на 100%."
                    db.log_alert(now, "info", f"ev_timer_deferred_{tm['id']}", f"⏳ Таймер {col.label} відкладено до 100% Deye", msg_txt)
                    tg_bot.enqueue_notification("ev", "info", f"⏳ Таймер {col.label} відкладено до 100% Deye", msg_txt)
                    logger.info("EV timer #%s (%s) deferred until Deye reaches 100%% (%s)", tm["id"], cid, guard_reason)
                    continue
                res = await asyncio.to_thread(col.set_power, settings, turn_on)
                attempts = int(tm.get("attempts") or 0) + 1
                if res.get("ok"):
                    db.update_ev_timer(tm["id"], "done", attempts=attempts, last_error="", executed_at=now)
                    ev_r["switch_state"] = turn_on
                    act_ru = "увімкнено" if turn_on else "вимкнено"
                    db.log_alert(now, "info", f"ev_timer_done_{tm['id']}", f"Таймер: {col.label} {act_ru}", tm.get("label") or "")
                    tg_bot.enqueue_notification("ev", "success", f"Таймер: {col.label} {act_ru}", tm.get("label") or "")
                    logger.info("EV timer #%s (%s) executed (%s)", tm["id"], cid, tm["action"])
                else:
                    err = str(res.get("error") or "unknown")
                    if attempts >= 5:
                        db.update_ev_timer(tm["id"], "failed", attempts=attempts, last_error=err, executed_at=now)
                        db.log_alert(now, "warn", f"ev_timer_fail_{tm['id']}", f"Збій таймера «{col.label}»", f"{tm.get('label')}: {err}")
                        tg_bot.enqueue_notification("ev", "warn", f"Збій таймера «{col.label}»", f"{tm.get('label')}: {err}")
                        logger.warning("EV timer #%s (%s) failed after %s attempts: %s", tm["id"], cid, attempts, err)
                    else:
                        db.update_ev_timer(tm["id"], "pending", attempts=attempts, last_error=err)

            pending_all = db.list_ev_timers(status="pending", limit=40)
            for pt in pending_all:
                pt["remaining_sec"] = max(0, int(pt["trigger_at"]) - now)
            for cid, ev_r in ev_results.items():
                ev_r["timers"] = [pt for pt in pending_all if _norm_charger(pt.get("charger_id") or "ford") == cid]
                ev_r["guard_wait_deye_100"] = _ev_guard_enabled(settings, cid)
                ev_r["deferred_until_100"] = _ev_deferred_until_100[cid]
                ev_r["guard_reason"] = "" if deye_ready else guard_reason

            profile, recent = _forecast_inputs(now)
            forecast_res = fc.compute_forecast(
                deye_res,
                settings,
                outage_res,
                deye_collector.get_config(),
                profile,
                recent,
                ev_power_w=_ev_power_total(ev_results),
            )
            energy_mix = fc.compute_today_mix(deye_res) if deye_res.get("online") else {"ok": False}
            try:
                _maybe_remind_outage(forecast_res, settings, now)
            except Exception as exc:
                logger.warning("Outage reminder error: %s", exc)

            if deye_res.get("online") and (now - _last_db_save_ts >= 10):
                db.insert_deye_sample(deye_res)
                _last_db_save_ts = now
            if weather_res.get("ok") and weather_res.get("ts") and int(weather_res["ts"]) != _last_weather_save_ts:
                db.insert_weather_sample(weather_res)
                _last_weather_save_ts = int(weather_res["ts"])

            latest_state.update(
                {
                    "ts": now,
                    "deye": deye_res,
                    "ev": ev_ford,
                    "ev_chargers": ev_results,
                    "weather": weather_res,
                    "outages": outage_res,
                    "host": host_res,
                    "forecast": forecast_res,
                    "energy_mix": energy_mix,
                    "alerts": active_alerts,
                    "settings_public": _public_settings(settings),
                }
            )

            if not deye_res.get("online"):
                logger.warning("Deye poll failed: %s", deye_res.get("error", "offline"))
            if not weather_res.get("ok"):
                logger.warning("Weather poll failed: %s", weather_res.get("error", "unknown"))
            if not outage_res.get("ok"):
                logger.warning("Outage schedule poll failed")

            dead = []
            for ws in list(ws_clients):
                try:
                    await ws.send_json(latest_state)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                ws_clients.discard(ws)
        except Exception as exc:
            logger.exception("Poll loop error: %s", exc)

        await asyncio.sleep(interval)


async def _maintenance_loop() -> None:
    """Periodic DB compaction (retention) and daily SQLite Online Backup."""
    await asyncio.sleep(60)
    last_compact_day = ""
    while True:
        try:
            settings = db.get_all_settings()
            today_str = datetime.now().strftime("%Y%m%d")
            retention_days = int(settings.get("db_raw_retention_days", 30))
            if retention_days > 0 and last_compact_day != today_str:
                res = await asyncio.to_thread(db.compact_old_samples, retention_days)
                last_compact_day = today_str
                if res["deye_removed"] or res["ev_removed"]:
                    logger.info("DB compacted: deye=-%s, ev=-%s rows", res["deye_removed"], res["ev_removed"])

            if settings.get("db_auto_backup_enabled", True):
                existing_today = list(BACKUP_DIR.glob(f"energy_{today_str}_*.db.gz"))
                if not existing_today and datetime.now().hour >= 4:
                    bk = await asyncio.to_thread(db.create_backup_file, BACKUP_DIR, 7)
                    logger.info("Daily DB backup created: %s (%s bytes)", bk["filename"], bk["size_bytes"])
                    if settings.get("db_auto_backup_tg", True):
                        size_kb = round(bk["size_bytes"] / 1024.0, 1)
                        await asyncio.to_thread(
                            tg_bot.send_document,
                            Path(bk["path"]),
                            f"💾 Автобекап energy.db ({today_str}, {size_kb} КБ)",
                            True,
                        )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Maintenance loop error: %s", exc)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    poll_task = asyncio.create_task(_poll_loop())
    bot_task = asyncio.create_task(tg_bot.run_forever())
    maint_task = asyncio.create_task(_maintenance_loop())
    try:
        yield
    finally:
        poll_task.cancel()
        bot_task.cancel()
        maint_task.cancel()


app = FastAPI(title="Home Energy Dashboard (Deye + EV)", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

_PUBLIC_API_PATHS = {"/api/health", "/api/auth/telegram"}


@app.middleware("http")
async def telegram_auth_middleware(request: Request, call_next):
    path = request.url.path
    if request.method not in ("GET", "HEAD", "OPTIONS") and not is_same_origin(
        request.headers, str(db.get_all_settings().get("tg_webapp_url") or "")
    ):
        # CSRF: browsers always send Origin on cross-site POST/DELETE; reject foreign origins
        return JSONResponse({"ok": False, "error": "Cross-origin request blocked"}, status_code=403)
    if path.startswith("/api/") and path not in _PUBLIC_API_PATHS:
        settings = db.get_all_settings()
        ok, reason = check_request_auth(request, settings)
        if not ok:
            return JSONResponse({"ok": False, "error": reason, "auth_required": True}, status_code=401)
    resp = await call_next(request)
    if path == "/" or path.startswith("/static/js/") or path.startswith("/static/css/"):
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


@app.get("/api/health")
def api_health():
    return {"ok": True, "ts": int(time.time())}


@app.post("/api/auth/telegram")
def api_auth_telegram(payload: Dict[str, Any], response: Response):
    init_data = str(payload.get("initData") or "").strip()
    settings = db.get_all_settings()
    bot_token = str(settings.get("tg_bot_token") or "").strip()
    allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))
    ok, user, msg = verify_telegram_init_data(init_data, bot_token, allowed_ids)
    if not ok or not user:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    token = create_session_token(user, bot_token)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SEC,
        httponly=True,
        secure=True,
        samesite="none",
        path="/",
    )
    return {
        "ok": True,
        "user": {
            "id": user.get("id"),
            "first_name": user.get("first_name"),
            "username": user.get("username"),
        },
    }


@app.get("/api/telegram/status")
def api_telegram_status():
    return tg_bot.get_status()


@app.post("/api/telegram/test-push")
def api_telegram_test_push():
    st = tg_bot.get_status()
    if not st.get("enabled"):
        return {"ok": False, "error": "Спочатку вкажіть TG_BOT_TOKEN у Налаштуваннях"}
    if not st.get("allowed_count"):
        return {"ok": False, "error": "Вкажіть хоча б один Telegram User ID у Налаштуваннях"}
    tg_bot.enqueue_notification("system", "success", "Тест Home Energy", "Push-сповіщення Telegram працюють коректно ✓")
    return {"ok": True, "message": "Тестове сповіщення поставлено в чергу надсилання ✓"}


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


@app.get("/api/live")
def api_live():
    return latest_state


@app.get("/api/forecast")
def api_forecast():
    return latest_state.get("forecast") or {"ok": False, "reason": "Ще немає даних"}


@app.get("/api/economics")
def api_economics():
    s = db.get_all_settings()
    eco = fc.compute_economics(db.get_daily_stats(days=3650), s)
    eco["today_mix"] = latest_state.get("energy_mix") or {"ok": False}
    return eco


@app.get("/api/weather")
def api_weather():
    return weather_collector.get_detailed()


@app.get("/api/inverter/config")
def api_inverter_config():
    return deye_collector.get_config()


@app.get("/api/outages")
def api_outages(refresh: bool = False):
    return outage_collector.get_detailed(db.get_all_settings(), force=refresh)


@app.get("/api/outages.csv")
def api_outages_csv():
    rows = db.list_outages(limit=500)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "started_at", "ended_at", "duration_sec", "start_soc", "min_soc", "end_soc", "avg_load_w", "status"])
    for r in rows:
        writer.writerow([r["id"], r["started_at"], r["ended_at"], r["duration_sec"], r["start_soc"], r["min_soc"], r["end_soc"], r["avg_load_w"], r["status"]])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


@app.get("/api/history")
def api_history(hours: int = 6):
    hours = max(1, min(168, hours))
    return {"hours": hours, "points": db.get_history(hours=hours)}


@app.get("/api/daily")
def api_daily(days: int = 14):
    days = max(1, min(90, days))
    return {"days": list(reversed(db.get_daily_stats(days=days)))}


@app.get("/api/grid/costs")
def api_grid_costs(days: int = 30):
    days = max(1, min(90, days))
    s = db.get_all_settings()
    t_day = float(s.get("tariff_day_uah", 4.32) or 4.32)
    t_night = float(s.get("tariff_night_uah", 2.16) or 2.16)
    return db.get_grid_tariff_summary(days=days, tariff_day=t_day, tariff_night=t_night)


@app.get("/api/grid/quality")
def api_grid_quality(days: int = 30):
    days = max(1, min(90, days))
    s = db.get_all_settings()
    return db.get_grid_quality_summary(
        days=days,
        group_id=int(s.get("outage_group", 2) or 2),
        v_low=float(s.get("alert_grid_v_low", 195.0) or 195.0),
        v_high=float(s.get("alert_grid_v_high", 248.0) or 248.0),
    )


@app.get("/api/archive/period")
def api_archive_period(
    date_from: str = "",
    date_to: str = "",
    days: int = 7,
):
    from datetime import datetime, timedelta

    now = datetime.now()
    if not date_to:
        date_to = now.strftime("%Y-%m-%d")
    if not date_from:
        days = max(1, min(365, days))
        date_from = (now - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    try:
        d_from = datetime.strptime(date_from, "%Y-%m-%d")
        d_to = datetime.strptime(date_to, "%Y-%m-%d")
    except ValueError:
        return JSONResponse({"ok": False, "error": "Некоректний формат дати (потрібно YYYY-MM-DD)"}, status_code=400)
    if abs((d_to - d_from).days) > 366:
        return JSONResponse({"ok": False, "error": "Максимальний період архіву — 366 днів"}, status_code=400)
    s = db.get_all_settings()
    t_day = float(s.get("tariff_day_uah", 4.32) or 4.32)
    t_night = float(s.get("tariff_night_uah", 2.16) or 2.16)
    return db.get_archive_period(
        date_from=date_from,
        date_to=date_to,
        tariff_day=t_day,
        tariff_night=t_night,
        ev_kwh_per_100km=float(s.get("ev_consumption_kwh_per_100km", 18.0) or 18.0),
        ice_l_per_100km=float(s.get("ice_fuel_l_per_100km", 9.0) or 9.0),
        ice_price_uah=float(s.get("ice_fuel_price_uah", 56.0) or 56.0),
    )


@app.get("/api/archive/day/{day}")
def api_archive_day(day: str):
    s = db.get_all_settings()
    t_day = float(s.get("tariff_day_uah", 4.32) or 4.32)
    t_night = float(s.get("tariff_night_uah", 2.16) or 2.16)
    grp = int(s.get("outage_group", 2) or 2)
    try:
        return db.get_archive_day_detail(day_str=day, tariff_day=t_day, tariff_night=t_night, group_id=grp)
    except ValueError:
        return JSONResponse({"ok": False, "error": "Некоректний формат дати (потрібно YYYY-MM-DD)"}, status_code=400)


@app.get("/api/history/summary")
def api_history_summary(days: int = 30):
    days = max(1, min(365, days))
    return {"stats": db.get_storage_stats(), "days": db.get_daily_stats(days=days)}


@app.get("/api/history/export.csv")
def api_history_export_csv(days: int = 90):
    rows = db.get_daily_stats(days=max(1, min(365, days)))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["day", "pv_kwh", "peak_pv_w", "load_kwh", "peak_load_w", "grid_buy_kwh", "ev_kwh", "ev_cost_uah", "ev_sessions", "temp_min_c", "temp_max_c", "cloud_avg_pct", "solar_max_wm2"])
    for r in rows:
        writer.writerow([r["day"], r["pv_kwh"], r["peak_pv_w"], r["load_kwh"], r["peak_load_w"], r["grid_buy_kwh"], r["ev_kwh"], r["ev_cost_uah"], r["ev_sessions"], r["temp_min"], r["temp_max"], r["cloud_avg"], r["solar_max_wm2"]])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


@app.get("/api/ev/sessions")
def api_ev_sessions(limit: int = 50, charger_id: str = ""):
    limit = max(1, min(500, limit))
    cid = _norm_charger(charger_id) if charger_id else None
    return {"sessions": db.list_ev_sessions(limit=limit, charger_id=cid)}


@app.post("/api/ev/control")
async def api_ev_control(payload: Dict[str, Any]):
    cid = _norm_charger(payload.get("charger_id") or "ford")
    col = ev_collectors[cid]
    action = str(payload.get("action", "")).lower().strip()
    if action == "set_current":
        return await api_ev_current(payload)
    if action not in ("on", "off"):
        return {"ok": False, "error": "Вкажіть action: 'on', 'off' або 'set_current'"}
    settings = db.get_all_settings()
    if action == "off":
        _ev_deferred_until_100[cid] = False
    else:
        busy_name = _other_charger_busy(cid)
        if busy_name and not payload.get("force"):
            return {
                "ok": False,
                "charger_id": cid,
                "error": f"Зараз активна {busy_name} — одночасна робота двох зарядок заборонена.",
            }
        if _ev_guard_enabled(settings, cid) and not payload.get("force"):
            ready, reason = _is_deye_battery_ready(latest_state.get("deye") or {})
            if not ready:
                _ev_deferred_until_100[cid] = True
                if isinstance(latest_state.get("ev_chargers", {}).get(cid), dict):
                    latest_state["ev_chargers"][cid]["deferred_until_100"] = True
                    latest_state["ev_chargers"][cid]["guard_reason"] = reason
                if cid == "ford" and isinstance(latest_state.get("ev"), dict):
                    latest_state["ev"]["deferred_until_100"] = True
                    latest_state["ev"]["guard_reason"] = reason
                return {
                    "ok": True,
                    "charger_id": cid,
                    "deferred": True,
                    "message": f"⏳ Очікування 100% АКБ Deye ({reason}). {col.label} запуститься автоматично!",
                }
    res = await asyncio.to_thread(col.set_power, settings, action == "on")
    if res.get("ok"):
        if isinstance(latest_state.get("ev_chargers", {}).get(cid), dict):
            latest_state["ev_chargers"][cid]["switch_state"] = action == "on"
            latest_state["ev_chargers"][cid]["deferred_until_100"] = _ev_deferred_until_100[cid]
        if cid == "ford" and isinstance(latest_state.get("ev"), dict):
            latest_state["ev"]["switch_state"] = action == "on"
            latest_state["ev"]["deferred_until_100"] = _ev_deferred_until_100[cid]
    return res


@app.post("/api/ev/guard")
def api_ev_guard(payload: Dict[str, Any]):
    cid = _norm_charger(payload.get("charger_id") or "ford")
    key = "ev_wait_deye_100" if cid == "ford" else "ev2_wait_deye_100"
    if "enabled" in payload:
        enabled = bool(payload.get("enabled"))
        db.save_settings({key: enabled})
        if not enabled:
            _ev_deferred_until_100[cid] = False
    if payload.get("cancel_deferred"):
        _ev_deferred_until_100[cid] = False
    settings = db.get_all_settings()
    guard_on = _ev_guard_enabled(settings, cid)
    if isinstance(latest_state.get("ev_chargers", {}).get(cid), dict):
        latest_state["ev_chargers"][cid]["guard_wait_deye_100"] = guard_on
        latest_state["ev_chargers"][cid]["deferred_until_100"] = _ev_deferred_until_100[cid]
    if cid == "ford" and isinstance(latest_state.get("ev"), dict):
        latest_state["ev"]["guard_wait_deye_100"] = guard_on
        latest_state["ev"]["deferred_until_100"] = _ev_deferred_until_100[cid]
    return {
        "ok": True,
        "charger_id": cid,
        "guard_wait_deye_100": guard_on,
        "deferred_until_100": _ev_deferred_until_100[cid],
    }


@app.post("/api/ev/current")
async def api_ev_current(payload: Dict[str, Any]):
    cid = _norm_charger(payload.get("charger_id") or "ford")
    try:
        amps = int(payload.get("amps", 0))
    except Exception:
        return {"ok": False, "error": "Вкажіть значення amps: 10, 13, 16 або 20 А"}
    settings = db.get_all_settings()
    res = await asyncio.to_thread(ev_collectors[cid].set_current, settings, amps)
    if res.get("ok"):
        if isinstance(latest_state.get("ev_chargers", {}).get(cid), dict):
            latest_state["ev_chargers"][cid]["set_current_a"] = amps
        if cid == "ford" and isinstance(latest_state.get("ev"), dict):
            latest_state["ev"]["set_current_a"] = amps
    return res


def _next_clock_ts(time_hm: str) -> int:
    from datetime import datetime, timedelta

    parts = time_hm.strip().split(":")
    if len(parts) != 2:
        raise ValueError("Формат часу: ГГ:ХХ")
    try:
        hh, mm = int(parts[0]), int(parts[1])
    except ValueError:
        raise ValueError("Формат часу: ГГ:ХХ") from None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("Некоректний час ГГ:ХХ")
    now_dt = datetime.now()
    target = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if target <= now_dt + timedelta(seconds=10):
        target += timedelta(days=1)
    return int(target.timestamp())


@app.get("/api/ev/timers")
def api_ev_timers(charger_id: str = ""):
    now = int(time.time())
    cid = _norm_charger(charger_id) if charger_id else None
    all_rows = db.list_ev_timers(limit=25, charger_id=cid)
    pending = []
    history = []
    for r in all_rows:
        if r["status"] == "pending":
            r["remaining_sec"] = max(0, int(r["trigger_at"]) - now)
            pending.append(r)
        else:
            history.append(r)
    pending.sort(key=lambda x: x["trigger_at"])
    return {"pending": pending, "history": history[:10]}


@app.post("/api/ev/timers")
def api_create_ev_timer(payload: Dict[str, Any]):
    now = int(time.time())
    cid = _norm_charger(payload.get("charger_id") or "ford")
    col = ev_collectors[cid]
    preset = str(payload.get("preset") or "").strip().lower()
    if preset == "night_tariff":
        t_on = _next_clock_ts("23:00")
        t_off = _next_clock_ts("07:00")
        if t_off <= t_on:
            t_off += 86400
        a = db.add_ev_timer("on", "at", t_on, f"{col.label} · Нічний: УВІМК 23:00", now, charger_id=cid)
        b = db.add_ev_timer("off", "at", t_off, f"{col.label} · Нічний: ВИМК 07:00", now, charger_id=cid)
        return {"ok": True, "charger_id": cid, "timers": [a, b], "message": f"{col.label}: нічний тариф 23:00 → 07:00 ✓"}

    action = str(payload.get("action") or "").strip().lower()
    mode = str(payload.get("mode") or "").strip().lower()
    if action not in ("on", "off"):
        return {"ok": False, "error": "Вкажіть action: 'on' або 'off'"}
    if mode not in ("after", "at"):
        return {"ok": False, "error": "Вкажіть mode: 'after' (через час) або 'at' (у заданий час)"}

    act_uk = "Увімкнути" if action == "on" else "Вимкнути"
    try:
        if mode == "after":
            try:
                minutes = int(payload.get("minutes") or 0)
            except (TypeError, ValueError):
                return {"ok": False, "error": "Інтервал має бути цілим числом хвилин."}
            if minutes < 1 or minutes > 1440:
                return {"ok": False, "error": "Інтервал має бути від 1 хвилини до 24 годин (1440 хв)."}
            trigger_at = now + minutes * 60
            if minutes >= 60 and minutes % 60 == 0:
                dur_str = f"{minutes // 60} год"
            elif minutes >= 60:
                dur_str = f"{minutes // 60} год {minutes % 60} хв"
            else:
                dur_str = f"{minutes} хв"
            label = f"{act_uk} через {dur_str}"
        else:
            time_hm = str(payload.get("time_hm") or "").strip()
            trigger_at = _next_clock_ts(time_hm)
            label = f"{act_uk} о {time_hm}"
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    row = db.add_ev_timer(action, mode, trigger_at, label, now, charger_id=cid)
    return {"ok": True, "charger_id": cid, "timer": row, "message": f"Таймер ({col.label}) встановлено: {label} ✓"}


@app.delete("/api/ev/timers/{timer_id}")
def api_delete_ev_timer(timer_id: int):
    ok = db.cancel_ev_timer(timer_id)
    return {"ok": ok, "message": "Таймер скасовано ✓" if ok else "Таймер не знайдено"}


@app.get("/api/ev/sessions.csv")
def api_ev_sessions_csv(charger_id: str = ""):
    cid = _norm_charger(charger_id) if charger_id else None
    rows = db.list_ev_sessions(limit=500, charger_id=cid)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "charger_id", "started_at", "ended_at", "status", "kwh_total", "peak_kw", "avg_kw", "cost_uah", "source"])
    for r in rows:
        writer.writerow([r["id"], r.get("charger_id", "ford"), r["started_at"], r["ended_at"], r["status"], r["kwh_total"], r["peak_kw"], r["avg_kw"], r["cost_uah"], r["source"]])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv")


@app.get("/api/alerts")
def api_alerts(limit: int = 50):
    limit = max(1, min(500, limit))
    return {"active": list(alert_engine.active.values()), "history": db.list_alerts(limit=limit)}


@app.get("/api/logs")
def api_logs(lines: int = 100):
    lines = max(10, min(500, lines))
    if not LOG_FILE.exists():
        return {"file": str(LOG_FILE), "lines": []}
    content = [_BOT_TOKEN_RE.sub("bot***", ln) for ln in LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()]
    return {"file": str(LOG_FILE), "total_lines": len(content), "lines": content[-lines:]}


@app.get("/api/settings")
def api_get_settings():
    return _public_settings(db.get_all_settings())


@app.post("/api/settings")
def api_save_settings(payload: Dict[str, Any]):
    # Never overwrite secret keys with masked stars
    if payload.get("tuya_local_key") == "********":
        payload.pop("tuya_local_key", None)
    if payload.get("ev2_tuya_local_key") == "********":
        payload.pop("ev2_tuya_local_key", None)
    if payload.get("tg_bot_token") == "********":
        payload.pop("tg_bot_token", None)
    try:
        saved = db.save_settings(payload)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    latest_state["settings_public"] = _public_settings(saved)
    return _public_settings(saved)


@app.post("/api/system/backup")
async def api_system_backup(send_tg: bool = False):
    bk = await asyncio.to_thread(db.create_backup_file, BACKUP_DIR, 7)
    tg_res = None
    if send_tg:
        size_kb = round(bk["size_bytes"] / 1024.0, 1)
        tg_res = await asyncio.to_thread(
            tg_bot.send_document,
            Path(bk["path"]),
            f"💾 Ручний бекап energy.db ({size_kb} КБ)",
            True,
        )
    return {"ok": True, **bk, "tg": tg_res}


@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket):
    settings = db.get_all_settings()
    ok, _reason = check_ws_auth(websocket, settings)
    if not ok:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    ws_clients.add(websocket)
    try:
        await websocket.send_json(latest_state)
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_clients.discard(websocket)
    except Exception:
        ws_clients.discard(websocket)
