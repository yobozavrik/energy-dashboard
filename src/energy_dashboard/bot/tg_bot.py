import asyncio
import html
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

from ..core import db
from ..core.logging_setup import get_logger
from ..core.tg_auth import parse_allowed_ids

logger = get_logger()

_BOT_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}")


def _sanitize_error(exc: Any, token: str = "") -> str:
    text = str(exc)
    if token:
        text = text.replace(f"bot{token}", "bot***").replace(token, "***")
    return _BOT_TOKEN_RE.sub("bot***", text)


def _parse_hm_minutes(val: str, default_min: int) -> int:
    try:
        parts = str(val).strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except Exception:
        pass
    return default_min


def _is_quiet_hours(settings: Dict[str, Any], now_dt: Optional[datetime] = None) -> bool:
    if not settings.get("tg_quiet_hours_enabled", True):
        return False
    try:
        tz = ZoneInfo("Europe/Kyiv")
        cur = now_dt.astimezone(tz) if now_dt else datetime.now(tz)
    except Exception:
        cur = now_dt or datetime.now()
    cur_m = cur.hour * 60 + cur.minute
    start_m = _parse_hm_minutes(settings.get("tg_quiet_start", "23:00"), 23 * 60)
    end_m = _parse_hm_minutes(settings.get("tg_quiet_end", "07:00"), 7 * 60)
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


class TelegramBotWorker:
    """Lightweight async Telegram Bot (long-polling + inline controls + push alerts).
    Uses official Bot API over HTTPS via requests in worker threads — zero extra dependencies,
    hot-reloads token/URL/whitelist from SQLite settings without server restart.
    """

    def __init__(
        self,
        get_state: Callable[[], Dict[str, Any]],
        ev_set_power: Callable[[Dict[str, Any], bool], Dict[str, Any]],
        ev_set_current: Callable[[Dict[str, Any], int], Dict[str, Any]],
        create_night_timer: Callable[[], Dict[str, Any]],
        get_outages_detail: Callable[[Dict[str, Any]], Dict[str, Any]],
    ) -> None:
        self._get_state = get_state
        self._ev_set_power = ev_set_power
        self._ev_set_current = ev_set_current
        self._create_night_timer = create_night_timer
        self._get_outages_detail = get_outages_detail

        self._offset: int = 0
        self._configured_sig: str = ""
        self._bot_username: str = ""
        self._running: bool = False
        self._status: Dict[str, Any] = {
            "enabled": False,
            "connected": False,
            "username": "",
            "webapp_url": "",
            "allowed_count": 0,
            "last_error": "",
        }
        self._notify_queue: asyncio.Queue[Tuple[str, str, str, str]] = asyncio.Queue(maxsize=100)

    def get_status(self) -> Dict[str, Any]:
        return dict(self._status)

    def enqueue_notification(self, category: str, level: str, title: str, message: str) -> None:
        try:
            self._notify_queue.put_nowait((category, level, title, message))
        except asyncio.QueueFull:
            pass

    @staticmethod
    def _api(token: str, method: str, payload: Optional[Dict[str, Any]] = None, timeout: int = 15) -> Dict[str, Any]:
        url = f"https://api.telegram.org/bot{token}/{method}"
        resp = requests.post(url, json=payload or {}, timeout=timeout)
        return resp.json()

    def _sync_bot_profile(self, token: str, webapp_url: str) -> None:
        me = self._api(token, "getMe", timeout=10)
        if not me.get("ok"):
            raise RuntimeError(me.get("description") or "getMe failed")
        self._bot_username = str(me.get("result", {}).get("username") or "")
        self._status["username"] = self._bot_username
        self._status["connected"] = True
        self._status["last_error"] = ""

        # Register slash commands
        self._api(
            token,
            "setMyCommands",
            {
                "commands": [
                    {"command": "status", "description": "Зведення: Сонце, АКБ, Мережа, зарядки EV"},
                    {"command": "ev", "description": "Керування зарядками EV (УВІМК/ВИМК, А, таймер)"},
                    {"command": "outages", "description": "Графік відключень (Група 2: сьогодні + завтра)"},
                    {"command": "alerts", "description": "Останні події та тривоги"},
                    {"command": "start", "description": "Меню та запуск Mini App"},
                ]
            },
            timeout=10,
        )

        # Configure Telegram Menu Button to open Mini App when HTTPS URL is set
        if webapp_url.startswith("https://"):
            self._api(
                token,
                "setChatMenuButton",
                {
                    "menu_button": {
                        "type": "web_app",
                        "text": "⚡ Панель",
                        "web_app": {"url": webapp_url},
                    }
                },
                timeout=10,
            )
        else:
            self._api(token, "setChatMenuButton", {"menu_button": {"type": "commands"}}, timeout=10)

        logger.info("Telegram bot @%s connected (webapp=%s)", self._bot_username, webapp_url or "none")

    def _format_status_text(self) -> str:
        st = self._get_state()
        deye = st.get("deye") or {}
        ev = st.get("ev") or {}
        out = st.get("outages") or {}
        w = st.get("weather") or {}

        ts_str = datetime.fromtimestamp(int(st.get("ts") or time.time())).strftime("%H:%M:%S")
        lines = [f"<b>⚡ Home Energy — зведення ({ts_str})</b>", ""]

        if deye.get("online"):
            pv_w = int(deye.get("pv_w") or 0)
            pv_day = float(deye.get("pv_day_kwh") or 0.0)
            bat_soc = int(deye.get("bat_soc") or 0)
            bat_w = int(deye.get("bat_w") or 0)
            bat_dir = "розряд" if bat_w > 30 else ("заряд" if bat_w < -30 else "очікування")
            grid_v = float(deye.get("grid_v") or 0.0)
            load_w = int(deye.get("load_w") or 0)
            grid_ico = "🟢" if grid_v >= 195 else ("🔴" if grid_v < 150 else "🟡")
            lines.append(f"☀️ <b>Сонце:</b> {pv_w} Вт (сьогодні {pv_day:.1f} кВт·год)")
            lines.append(f"🔋 <b>Батарея:</b> {bat_soc}% · {abs(bat_w)} Вт ({bat_dir})")
            lines.append(f"{grid_ico} <b>Мережа / Дім:</b> {grid_v:.0f} В · навантаження {load_w} Вт")
        else:
            lines.append("🔴 <b>Deye:</b> немає зв'язку")

        chargers = st.get("ev_chargers") or {"ford": ev}
        for cid in ("ford", "bmw"):
            c_ev = chargers.get(cid)
            if not c_ev:
                continue
            cname = html.escape(str(c_ev.get("name") or ("Зарядка 1" if cid == "ford" else "Зарядка 2")))
            if bool(c_ev.get("online")):
                sw = c_ev.get("switch_state")
                sw_txt = "УВІМК" if sw is True else ("ВИМК" if sw is False else "—")
                amps = c_ev.get("set_current_a")
                amps_txt = f"{amps} А" if amps else "—"
                lbl = html.escape(str(c_ev.get("status_label") or "Онлайн"))
                sess_kwh = float(c_ev.get("session_kwh") or 0.0)
                timers_cnt = len(c_ev.get("timers") or [])
                tm_part = f" · таймерів: {timers_cnt}" if timers_cnt else ""
                lines.append(f"🔌 <b>{cname}:</b> {lbl} ({sw_txt}, {amps_txt}, сесія {sess_kwh:.2f} кВт·год{tm_part})")
            else:
                lines.append(f"🔌 <b>{cname}:</b> не в мережі")

        if w.get("ok"):
            lines.append(f"🌤 <b>{html.escape(str(w.get('city') or 'Погода'))}:</b> {w.get('temp_c', '—')} °C, {html.escape(str(w.get('desc') or ''))}")

        if out.get("ok"):
            nxt_txt = out.get("next_text") or ""
            if nxt_txt:
                lines.append(f"📅 <b>Відключення (Гр.{out.get('group_id', 2)}):</b> {html.escape(str(nxt_txt))}")

        host = st.get("host") or {}
        if host:
            up_s = int(host.get("uptime_sec") or 0)
            up_str = f"{up_s // 86400}д {(up_s % 86400) // 3600}г" if up_s >= 86400 else f"{up_s // 3600}г {(up_s % 3600) // 60}хв"
            bat_part = f" · АКБ {host['battery_pct']}%" if host.get("battery_pct") is not None else ""
            temp_part = f" ({host['battery_temp_c']:.0f}°C)" if host.get("battery_temp_c") is not None else ""
            lines.append(
                f"📱 <b>Сервер ({html.escape(str(host.get('platform') or 'Host'))}):</b> "
                f"аптайм {up_str} · БД {host.get('db_size_mb', 0):.1f} МБ · вільно {host.get('disk_free_gb', 0):.1f} ГБ{bat_part}{temp_part}"
            )

        return "\n".join(lines)

    def _format_ev_text(self, charger_id: str = "ford") -> str:
        st = self._get_state()
        chargers = st.get("ev_chargers") or {}
        ev = chargers.get(charger_id) or (st.get("ev") if charger_id == "ford" else {}) or {}
        cname = html.escape(str(ev.get("name") or ("Зарядка 1" if charger_id == "ford" else "Зарядка 2")))
        ip = html.escape(str(ev.get("ip") or "—"))
        if not ev.get("online"):
            return f"🔌 <b>{cname} зараз не в мережі.</b>\nПеревірте живлення пристрою <code>{ip}</code>."

        sw = ev.get("switch_state")
        sw_txt = "🟢 УВІМКНЕНО" if sw is True else ("⚪ ВИМКНЕНО" if sw is False else "—")
        lbl = html.escape(str(ev.get("status_label") or "Онлайн"))
        amps = ev.get("set_current_a")
        amps_kw = f"{amps} А (≈ {amps * 230 / 1000:.1f} кВт)" if amps else "—"
        power_w = int(ev.get("power_w") or 0)
        sess_kwh = float(ev.get("session_kwh") or 0.0)
        total_kwh = float(ev.get("total_kwh") or 0.0)
        temp_c = ev.get("temp_c")
        temp_str = f"{temp_c} °C" if temp_c is not None else "—"

        lines = [
            f"<b>🔌 Керування: {cname}</b>",
            "",
            f"• Стан: <b>{lbl}</b>",
            f"• Реле: <b>{sw_txt}</b>",
            f"• Ліміт струму: <b>{amps_kw}</b>",
            f"• Потужність: <b>{power_w} Вт</b> · Темп: {temp_str}",
            f"• Сесія: <b>{sess_kwh:.2f} кВт·год</b> · Всього: {total_kwh:.1f} кВт·год",
        ]
        timers = ev.get("timers") or []
        if timers:
            lines.append("")
            lines.append("<b>⏱ Активні таймери:</b>")
            for t in timers[:5]:
                dt = datetime.fromtimestamp(int(t["trigger_at"])).strftime("%d.%m %H:%M")
                lines.append(f"  — {html.escape(str(t.get('label') or t.get('action')))} ({dt})")
        return "\n".join(lines)

    def _ev_keyboard(self, webapp_url: str, charger_id: str = "ford") -> Dict[str, Any]:
        cid = "bmw" if charger_id == "bmw" else "ford"
        try:
            s = db.get_all_settings()
        except Exception:
            s = {}
        n1 = str(s.get("ev_name") or "Зарядка 1")
        n2 = str(s.get("ev2_name") or "Зарядка 2")
        sel_row = [{"text": f"{'✅ ' if cid == 'ford' else ''}🔌 {n1}", "callback_data": "ev:sel:ford"}]
        if s.get("ev2_enabled", False):
            sel_row.append({"text": f"{'✅ ' if cid == 'bmw' else ''}🔌 {n2}", "callback_data": "ev:sel:bmw"})
        rows: List[List[Dict[str, Any]]] = [
            sel_row,
            [
                {"text": "▶ Увімкнути", "callback_data": f"ev:{cid}:on"},
                {"text": "⏹ Вимкнути", "callback_data": f"ev:{cid}:off"},
            ],
            [
                {"text": "10 А", "callback_data": f"ev:{cid}:amp:10"},
                {"text": "13 А", "callback_data": f"ev:{cid}:amp:13"},
                {"text": "16 А", "callback_data": f"ev:{cid}:amp:16"},
                {"text": "20 А", "callback_data": f"ev:{cid}:amp:20"},
            ],
            [
                {"text": "🌙 Нічний тариф 23:00 → 07:00", "callback_data": f"ev:{cid}:night"},
            ],
            [
                {"text": "🔄 Оновити", "callback_data": f"ev:{cid}:refresh"},
                {"text": "📊 Зведення", "callback_data": "cmd:status"},
            ],
        ]
        if webapp_url.startswith("https://"):
            rows.append([{"text": "⚡ Відкрити повний Mini App", "web_app": {"url": f"{webapp_url}#ev"}}])
        return {"inline_keyboard": rows}

    def _main_keyboard(self, webapp_url: str) -> Dict[str, Any]:
        rows: List[List[Dict[str, Any]]] = []
        if webapp_url.startswith("https://"):
            rows.append([{"text": "⚡ Відкрити Home Energy", "web_app": {"url": webapp_url}}])
        rows.append(
            [
                {"text": "📊 Зведення", "callback_data": "cmd:status"},
                {"text": "🔌 Зарядки EV", "callback_data": "cmd:ev"},
            ]
        )
        rows.append(
            [
                {"text": "📅 Відключення (Гр.2)", "callback_data": "cmd:outages"},
                {"text": "🔔 Події", "callback_data": "cmd:alerts"},
            ]
        )
        return {"inline_keyboard": rows}

    def _format_outages_text(self, settings: Dict[str, Any]) -> str:
        detail = self._get_outages_detail(settings)
        if not detail.get("ok"):
            return "📅 <b>Графік відключень тимчасово недоступний.</b>"
        grp = detail.get("group_id", 2)
        today_date = detail.get("date") or ""
        tm_date = detail.get("tomorrow_date") or ""
        today_rng = detail.get("today_ranges") or []
        plan_h = detail.get("planned_off_hours", 0)

        lines = [f"<b>📅 Чернівціобленерго — Група {grp}</b>", ""]
        if today_rng:
            lines.append(f"<b>Сьогодні ({today_date}) · {plan_h} год:</b>")
            for rng in today_rng:
                lines.append(f"  🔴 {rng}")
        else:
            lines.append(f"🟢 <b>Сьогодні ({today_date}) відключень за графіком немає.</b>")

        lines.append("")
        if detail.get("tomorrow_available"):
            tm_rng = detail.get("tomorrow_ranges") or []
            tm_h = detail.get("tomorrow_off_hours", 0)
            if tm_rng:
                lines.append(f"<b>Завтра ({tm_date}) · {tm_h} год:</b>")
                for rng in tm_rng:
                    lines.append(f"  🔴 {rng}")
            else:
                lines.append(f"🟢 <b>Завтра ({tm_date}) відключень за графіком немає.</b>")
        else:
            lines.append(f"⏳ <b>Завтра ({tm_date}):</b> Обленерго ще не опублікувало графік (перевірка кожні 5 хв).")

        lc = detail.get("latest_change")
        if lc:
            dt = datetime.fromtimestamp(int(lc["ts"])).strftime("%d.%m %H:%M")
            ico = "⚠️" if lc["change_type"] == "updated" else "🆕"
            lines.append("")
            lines.append(f"{ico} <b>Зміна ({dt}, на {lc['date']}):</b>\n{html.escape(str(lc['summary']))}")
        return "\n".join(lines)

    @staticmethod
    def _compress_off_slots(slots: List[Dict[str, Any]]) -> List[str]:
        ranges: List[str] = []
        start_idx: Optional[int] = None
        for i, s in enumerate(slots):
            st = str(s.get("state") or "")
            is_off = st in ("off", "maybe")
            if is_off and start_idx is None:
                start_idx = i
            elif not is_off and start_idx is not None:
                ranges.append(f"{start_idx // 2:02d}:{(start_idx % 2) * 30:02d} – {i // 2:02d}:{(i % 2) * 30:02d}")
                start_idx = None
        if start_idx is not None:
            ranges.append(f"{start_idx // 2:02d}:{(start_idx % 2) * 30:02d} – 24:00")
        return ranges

    @staticmethod
    def _format_alerts_text() -> str:
        rows = db.list_alerts(limit=7)
        if not rows:
            return "🔔 <b>Подій та тривог поки немає.</b>"
        lines = ["<b>🔔 Останні події:</b>", ""]
        for a in rows:
            ico = "🔴" if a["level"] == "critical" else ("🟡" if a["level"] == "warn" else "🟢")
            dt = datetime.fromtimestamp(int(a["ts"])).strftime("%d.%m %H:%M")
            lines.append(f"{ico} <code>{dt}</code> <b>{html.escape(str(a['title']))}</b>\n    {html.escape(str(a['message']))}")
        return "\n".join(lines)

    async def _handle_update(self, token: str, settings: Dict[str, Any], upd: Dict[str, Any]) -> None:
        allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))
        webapp_url = str(settings.get("tg_webapp_url") or "").strip().rstrip("/")

        if "message" in upd:
            msg = upd["message"]
            chat_id = msg.get("chat", {}).get("id")
            from_user = msg.get("from") or {}
            uid = int(from_user.get("id") or 0)
            text = str(msg.get("text") or "").strip()
            if not chat_id or not uid:
                return

            if uid not in allowed_ids:
                if not allowed_ids:
                    reply = (
                        f"👋 Бот Home Energy підключено!\n\n"
                        f"Ваш Telegram ID: <code>{uid}</code>\n"
                        f"Додайте цей ID у <b>Налаштування → Telegram Allowed User IDs</b> "
                        f"у локальній панелі (<code>http://127.0.0.1:8090/#settings</code>), "
                        f"щоб відкрити доступ до керування."
                    )
                else:
                    reply = f"⛔ Доступ обмежено. Ваш ID: <code>{uid}</code>"
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {"chat_id": chat_id, "text": reply, "parse_mode": "HTML"},
                )
                return

            cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
            if cmd in ("/start", "/menu", ""):
                txt = (
                    "<b>⚡ Home Energy Dashboard</b>\n"
                    "Моніторинг Deye SUN-6K (Read-Only), керування зарядками EV та графіки відключень."
                )
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": txt,
                        "parse_mode": "HTML",
                        "reply_markup": self._main_keyboard(webapp_url),
                    },
                )
            elif cmd == "/status":
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": self._format_status_text(),
                        "parse_mode": "HTML",
                        "reply_markup": self._main_keyboard(webapp_url),
                    },
                )
            elif cmd == "/ev":
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {
                        "chat_id": chat_id,
                        "text": self._format_ev_text(),
                        "parse_mode": "HTML",
                        "reply_markup": self._ev_keyboard(webapp_url),
                    },
                )
            elif cmd == "/outages":
                txt = await asyncio.to_thread(self._format_outages_text, settings)
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {"chat_id": chat_id, "text": txt, "parse_mode": "HTML"},
                )
            elif cmd == "/alerts":
                txt = await asyncio.to_thread(self._format_alerts_text)
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {"chat_id": chat_id, "text": txt, "parse_mode": "HTML"},
                )

        elif "callback_query" in upd:
            cq = upd["callback_query"]
            cq_id = cq.get("id")
            uid = int((cq.get("from") or {}).get("id") or 0)
            data = str(cq.get("data") or "")
            msg = cq.get("message") or {}
            chat_id = msg.get("chat", {}).get("id")
            message_id = msg.get("message_id")

            if uid not in allowed_ids:
                await asyncio.to_thread(
                    self._api,
                    token,
                    "answerCallbackQuery",
                    {"callback_query_id": cq_id, "text": "⛔ Немає доступу", "show_alert": True},
                )
                return

            toast = "Готово ✓"
            if data == "cmd:status":
                await asyncio.to_thread(
                    self._api,
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "text": self._format_status_text(),
                        "parse_mode": "HTML",
                        "reply_markup": self._main_keyboard(webapp_url),
                    },
                )
            elif data == "cmd:ev" or data == "ev:refresh":
                await asyncio.to_thread(
                    self._api,
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "text": self._format_ev_text("ford"),
                        "parse_mode": "HTML",
                        "reply_markup": self._ev_keyboard(webapp_url, "ford"),
                    },
                )
            elif data.startswith("ev:sel:") or data.endswith(":refresh"):
                cid = "bmw" if "bmw" in data else "ford"
                await asyncio.to_thread(
                    self._api,
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "text": self._format_ev_text(cid),
                        "parse_mode": "HTML",
                        "reply_markup": self._ev_keyboard(webapp_url, cid),
                    },
                )
            elif data == "cmd:outages":
                txt = await asyncio.to_thread(self._format_outages_text, settings)
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {"chat_id": chat_id, "text": txt, "parse_mode": "HTML"},
                )
            elif data == "cmd:alerts":
                txt = await asyncio.to_thread(self._format_alerts_text)
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {"chat_id": chat_id, "text": txt, "parse_mode": "HTML"},
                )
            elif data in ("ev:on", "ev:off", "ev:ford:on", "ev:ford:off", "ev:bmw:on", "ev:bmw:off"):
                cid = "bmw" if ":bmw:" in data else "ford"
                turn_on = data.endswith(":on")
                res = await asyncio.to_thread(self._ev_set_power, settings, turn_on, cid)
                toast = res.get("message") if res.get("ok") else f"Помилка: {res.get('error')}"
                await asyncio.to_thread(
                    self._api,
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "text": self._format_ev_text(cid),
                        "parse_mode": "HTML",
                        "reply_markup": self._ev_keyboard(webapp_url, cid),
                    },
                )
            elif data.startswith("ev:amp:") or data.startswith("ev:ford:amp:") or data.startswith("ev:bmw:amp:"):
                cid = "bmw" if ":bmw:" in data else "ford"
                amps = int(data.split(":")[-1])
                res = await asyncio.to_thread(self._ev_set_current, settings, amps, cid)
                toast = res.get("message") if res.get("ok") else f"Помилка: {res.get('error')}"
                await asyncio.to_thread(
                    self._api,
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "text": self._format_ev_text(cid),
                        "parse_mode": "HTML",
                        "reply_markup": self._ev_keyboard(webapp_url, cid),
                    },
                )
            elif data in ("ev:night", "ev:ford:night", "ev:bmw:night"):
                cid = "bmw" if ":bmw:" in data else "ford"
                res = await asyncio.to_thread(self._create_night_timer, cid)
                toast = res.get("message") if res.get("ok") else "Помилка створення таймера"
                await asyncio.to_thread(
                    self._api,
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": message_id,
                        "text": self._format_ev_text(cid),
                        "parse_mode": "HTML",
                        "reply_markup": self._ev_keyboard(webapp_url, cid),
                    },
                )

            await asyncio.to_thread(
                self._api,
                token,
                "answerCallbackQuery",
                {"callback_query_id": cq_id, "text": str(toast)[:180]},
            )

    def send_document(self, file_path: Path, caption: str = "", silent: bool = True) -> Dict[str, Any]:
        settings = db.get_all_settings()
        token = str(settings.get("tg_bot_token") or "").strip()
        allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))
        if not token or not allowed_ids:
            return {"ok": False, "error": "Telegram bot not configured"}
        if not file_path.exists():
            return {"ok": False, "error": "Backup file missing"}
        size_bytes = file_path.stat().st_size
        if size_bytes > 45 * 1024 * 1024:
            return {"ok": False, "error": f"Backup too large for Telegram ({size_bytes // (1024 * 1024)} MB)"}
        url = f"https://api.telegram.org/bot{token}/sendDocument"
        target_uid = next(iter(sorted(allowed_ids)))
        try:
            with open(file_path, "rb") as fh:
                resp = requests.post(
                    url,
                    data={
                        "chat_id": target_uid,
                        "caption": caption[:1000],
                        "disable_notification": "true" if silent else "false",
                    },
                    files={"document": (file_path.name, fh, "application/gzip")},
                    timeout=30,
                )
            data = resp.json()
            return {"ok": bool(data.get("ok")), "error": _sanitize_error(data.get("description") or "", token)}
        except Exception as exc:
            safe_err = _sanitize_error(exc, token)
            logger.warning("Telegram sendDocument failed: %s", safe_err)
            return {"ok": False, "error": safe_err}

    async def _send_one_notification(self, category: str, level: str, title: str, message: str) -> None:
        settings = db.get_all_settings()
        token = str(settings.get("tg_bot_token") or "").strip()
        allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))
        if not token or not allowed_ids:
            return
        if category == "outage" and not settings.get("tg_notify_outage", True):
            return
        if category == "battery" and not settings.get("tg_notify_battery", True):
            return
        if category == "ev" and not settings.get("tg_notify_ev", True):
            return

        ico = "🔴" if level == "critical" else ("🟡" if level == "warn" else ("🟢" if level == "success" else "ℹ️"))
        text = f"{ico} <b>{html.escape(title)}</b>\n{html.escape(message)}"
        silent = _is_quiet_hours(settings) and level not in ("critical", "warn")
        payload = {"text": text, "parse_mode": "HTML"}
        if silent:
            payload["disable_notification"] = True
        for uid in allowed_ids:
            try:
                await asyncio.to_thread(
                    self._api,
                    token,
                    "sendMessage",
                    {"chat_id": uid, **payload},
                    10,
                )
            except Exception as exc:
                logger.warning("Telegram push to %s failed: %s", uid, _sanitize_error(exc, token))

    async def _notification_loop(self) -> None:
        """Dedicated instant push dispatcher — sends outage/alert pushes in <1s without waiting for getUpdates."""
        while self._running:
            try:
                category, level, title, message = await self._notify_queue.get()
                await self._send_one_notification(category, level, title, message)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Notification loop error: %s", _sanitize_error(exc))
                await asyncio.sleep(1)

    async def run_forever(self) -> None:
        self._running = True
        notify_task = asyncio.create_task(self._notification_loop())
        try:
            while self._running:
                try:
                    settings = db.get_all_settings()
                    token = str(settings.get("tg_bot_token") or "").strip()
                    webapp_url = str(settings.get("tg_webapp_url") or "").strip().rstrip("/")
                    allowed_ids = parse_allowed_ids(settings.get("tg_allowed_user_ids"))

                    self._status["enabled"] = bool(token)
                    self._status["webapp_url"] = webapp_url
                    self._status["allowed_count"] = len(allowed_ids)

                    if not token:
                        self._status["connected"] = False
                        self._status["username"] = ""
                        self._configured_sig = ""
                        await asyncio.sleep(5)
                        continue

                    sig = f"{token[:10]}|{webapp_url}"
                    if sig != self._configured_sig:
                        await asyncio.to_thread(self._sync_bot_profile, token, webapp_url)
                        self._configured_sig = sig

                    res = await asyncio.to_thread(
                        self._api,
                        token,
                        "getUpdates",
                        {"offset": self._offset, "timeout": 15, "allowed_updates": ["message", "callback_query"]},
                        22,
                    )
                    if res.get("ok"):
                        self._status["connected"] = True
                        self._status["last_error"] = ""
                        for upd in res.get("result") or []:
                            self._offset = max(self._offset, int(upd["update_id"]) + 1)
                            await self._handle_update(token, settings, upd)
                    else:
                        self._status["last_error"] = str(res.get("description") or "getUpdates error")
                        await asyncio.sleep(5)
                except asyncio.CancelledError:
                    self._running = False
                    raise
                except Exception as exc:
                    self._status["connected"] = False
                    safe_err = _sanitize_error(exc, token if "token" in locals() else "")
                    self._status["last_error"] = safe_err
                    logger.warning("Telegram bot loop error: %s", safe_err)
                    await asyncio.sleep(5)
        finally:
            notify_task.cancel()
