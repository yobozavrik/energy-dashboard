import time
import urllib.request
import json
from typing import Any, Callable, Dict, List, Optional
from . import db


class AlertEngine:
    def __init__(self) -> None:
        self.active: Dict[str, Dict[str, Any]] = {}
        self._deye_fail_streak = 0
        self._grid_down_since: int = 0
        self._on_event: Optional[Callable[[str, str, str, str], None]] = None

    def set_event_callback(self, cb: Callable[[str, str, str, str], None]) -> None:
        self._on_event = cb

    def _emit(self, category: str, level: str, title: str, message: str) -> None:
        if self._on_event:
            try:
                self._on_event(category, level, title, message)
            except Exception:
                pass

    def _fire(
        self,
        code: str,
        level: str,
        title: str,
        message: str,
        ts: int,
        webhook_url: str = "",
        category: str = "system",
    ) -> None:
        if code not in self.active:
            alert_id = db.log_alert(ts, level, code, title, message)
            self.active[code] = {
                "id": alert_id,
                "ts": ts,
                "level": level,
                "code": code,
                "title": title,
                "message": message,
            }
            if webhook_url:
                self._push_webhook(webhook_url, level, title, message)
            self._emit(category, level, title, message)
        else:
            self.active[code]["message"] = message

    def _resolve(self, code: str, ts: int) -> None:
        if code in self.active:
            del self.active[code]
            db.resolve_alert_by_code(code, ts)

    @staticmethod
    def _push_webhook(url: str, level: str, title: str, message: str) -> None:
        try:
            payload = json.dumps({"level": level, "title": title, "message": message}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            urllib.request.urlopen(req, timeout=2)
        except Exception:
            pass

    def evaluate(
        self,
        deye: Dict[str, Any],
        ev: Dict[str, Any],
        settings: Dict[str, Any],
        host: Optional[Dict[str, Any]] = None,
        ev_list: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        ts = int(time.time())
        webhook = (settings.get("phonebox_webhook_url") or "").strip()

        # 1. Deye connection health
        if not deye.get("online"):
            self._deye_fail_streak += 1
            if self._deye_fail_streak >= 3:
                self._fire(
                    "deye_offline",
                    "warn",
                    "Немає зв'язку з Deye",
                    f"Інвертор {settings['deye_ip']} не відповідає ({deye.get('error', 'timeout')})",
                    ts,
                    webhook,
                )
        else:
            self._deye_fail_streak = 0
            self._resolve("deye_offline", ts)

            grid_v = float(deye.get("grid_v") or 0.0)
            load_w = int(deye.get("load_w") or 0)
            bat_soc = int(deye.get("bat_soc") or 0)
            bat_w = int(deye.get("bat_w") or 0)

            # 2. Grid outage (instant notification on power loss & restoration)
            if grid_v < 150.0:
                if not self._grid_down_since:
                    self._grid_down_since = ts
                self._fire(
                    "grid_outage",
                    "critical",
                    "Світло відключили!",
                    f"Немає напруги мережі ({grid_v:.0f} В). Працюємо від батареї Deye ({bat_soc}%), навантаження дому {load_w} Вт.",
                    ts,
                    webhook,
                    category="outage",
                )
            elif grid_v >= 190.0:
                if "grid_outage" in self.active:
                    dur_sec = max(0, ts - self._grid_down_since) if self._grid_down_since else 0
                    if dur_sec >= 3600:
                        dur_str = f"{dur_sec // 3600} год {(dur_sec % 3600) // 60} хв"
                    elif dur_sec >= 60:
                        dur_str = f"{dur_sec // 60} хв"
                    else:
                        dur_str = f"{dur_sec} сек"
                    self._resolve("grid_outage", ts)
                    msg = f"Напруга мережі {grid_v:.0f} В. Світла не було {dur_str}. Батарея {bat_soc}%."
                    db.log_alert(ts, "success", "grid_restored", "Світло включили!", msg)
                    self._emit("outage", "success", "Світло включили!", msg)
                self._grid_down_since = 0

            # 3. Low battery SOC (hysteresis 20% -> 25%)
            low_soc = int(settings.get("alert_low_soc", 20))
            if bat_soc <= low_soc and bat_w > 0:
                self._fire(
                    "low_soc",
                    "critical",
                    f"Низький заряд батареї ({bat_soc}%)",
                    f"Батарея розряджається ({bat_w} Вт). Рекомендується знизити навантаження.",
                    ts,
                    webhook,
                    category="battery",
                )
            elif bat_soc >= low_soc + 5 or bat_w < 0:
                self._resolve("low_soc", ts)

            # 4. Overload (hysteresis)
            max_w = int(settings.get("alert_overload_w", 4500))
            if load_w >= max_w:
                self._fire(
                    "overload",
                    "critical",
                    f"Високе навантаження ({load_w} Вт)",
                    f"Перевищено поріг {max_w} Вт на виході Deye.",
                    ts,
                    webhook,
                    category="battery",
                )
            elif load_w < max_w - 400:
                self._resolve("overload", ts)

            # 5. Grid voltage anomaly (when grid is present)
            v_low = float(settings.get("alert_grid_v_low", 195.0))
            v_high = float(settings.get("alert_grid_v_high", 248.0))
            if 150.0 <= grid_v < v_low or grid_v > v_high:
                self._fire(
                    "grid_voltage",
                    "warn",
                    f"Нестабільна напруга ({grid_v} В)",
                    f"Допустимий діапазон: {v_low:.0f}–{v_high:.0f} В.",
                    ts,
                    webhook,
                    category="outage",
                )
            elif v_low + 4 <= grid_v <= v_high - 4:
                self._resolve("grid_voltage", ts)

        # 6. EV charger events (ONLY real charging start/finish — never Wi-Fi flap or 0.0 kWh)
        for ev_item in (ev_list if ev_list is not None else [ev]):
            cid = str(ev_item.get("charger_id") or "ford")
            cname = str(ev_item.get("name") or "Зарядка Ford")
            ev_event = ev_item.get("event")
            if ev_event == "ev_charging_started":
                pw = float(ev_item.get("power_kw") or 0.0)
                db.log_alert(ts, "info", f"ev_charging_started_{cid}", f"{cname}: почато зарядку", f"Активна зарядка ({pw:.2f} кВт).")
                self._emit("ev", "info", f"{cname}: почато зарядку", f"Активна зарядка ({pw:.2f} кВт).")
            elif ev_event == "ev_charging_finished":
                last = ev_item.get("last_session") or {}
                kwh = float(last.get("kwh_total") or 0.0)
                cost = float(last.get("cost_uah") or 0.0)
                if kwh >= 0.05:
                    db.log_alert(
                        ts,
                        "success",
                        f"ev_finished_{cid}",
                        f"Сесію «{cname}» завершено",
                        f"Спожито {kwh:.2f} кВт·год (≈ {cost:.2f} грн).",
                    )
                    self._emit("ev", "success", f"Сесію «{cname}» завершено", f"Спожито {kwh:.2f} кВт·год (≈ {cost:.2f} грн).")

        # 7. Host health (disk / optional Android battery)
        if host:
            free_gb = float(host.get("disk_free_gb") or 99.0)
            if free_gb < 1.0:
                self._fire(
                    "host_disk_low",
                    "warn",
                    "Мало місця на сервері",
                    f"Залишилось {free_gb:.2f} ГБ вільного місця.",
                    ts,
                    webhook,
                    category="system",
                )
            elif free_gb >= 1.5:
                self._resolve("host_disk_low", ts)

            bat_pct = host.get("battery_pct")
            bat_st = str(host.get("battery_status") or "").lower()
            if bat_pct is not None and int(bat_pct) <= 25 and bat_st == "discharging":
                self._fire(
                    "host_battery_low",
                    "critical",
                    f"Розряджається сервер (Android) ({bat_pct}%)",
                    "Телефон-сервер працює від батареї та має низький заряд.",
                    ts,
                    webhook,
                    category="system",
                )
            elif bat_pct is not None and (int(bat_pct) >= 35 or bat_st != "discharging"):
                self._resolve("host_battery_low", ts)

            bat_temp = host.get("battery_temp_c")
            if bat_temp is not None and float(bat_temp) >= 42.0:
                self._fire(
                    "host_temp_high",
                    "warn",
                    f"Перегрів сервера ({bat_temp:.1f}°C)",
                    "Температура батареї телефона-сервера перевищила 42°C.",
                    ts,
                    webhook,
                    category="system",
                )
            elif bat_temp is not None and float(bat_temp) <= 38.0:
                self._resolve("host_temp_high", ts)

        return list(self.active.values())
