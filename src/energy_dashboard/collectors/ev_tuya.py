import base64
import socket
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional
from ..core import db


WORK_STATE_RU = {
    "charger_free": "Вільна (немає авто)",
    "charger_insert": "Пістолет підключено",
    "charger_wait": "Очікування старту",
    "charger_charging": "Заряджається",
    "charger_pause": "Пауза",
    "charger_end": "Зарядку завершено",
    "charger_fault": "Помилка зарядки",
    "charger_free_fault": "Помилка зарядки",
}


def _decode_phase_a(raw_b64: str) -> Dict[str, float]:
    """Decode standard Tuya qccdz DP 6 (phase_a) 8-byte big-endian Base64 frame:
    bytes[0:2] = Voltage * 10 (V)
    bytes[2:5] = Current * 1000 (A)
    bytes[5:8] = Active Power (W)
    """
    try:
        b = base64.b64decode(raw_b64)
        if len(b) >= 8:
            v = int.from_bytes(b[0:2], "big") / 10.0
            a = int.from_bytes(b[2:5], "big") / 1000.0
            p = float(int.from_bytes(b[5:8], "big"))
            if p > 50000:
                p = p / 1000.0
            return {"voltage_v": round(v, 1), "current_a": round(a, 2), "power_w": round(p, 1)}
    except Exception:
        pass
    return {}


def _is_night_tariff(ts: int) -> bool:
    hour = datetime.fromtimestamp(ts).hour
    return hour >= 23 or hour < 7


def _probe_tcp(ip: str, port: int, timeout: float = 1.2) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except Exception:
        return False


def _parse_dps_dict(dps: Dict[str, Any], dp6_fresh: bool = True) -> Dict[str, Any]:
    """Parse merged Tuya DPS snapshot + live DP 6 push frame into structured EV metrics."""
    power_w = 0.0
    current_a = 0.0
    voltage_v = 0.0
    session_kwh = 0.0
    total_kwh = None
    set_current_a = None
    temp_c = None
    work_state = str(dps.get("3") or "")
    work_mode = str(dps.get("14") or "")
    fault_code = int(dps.get("10") or 0) if isinstance(dps.get("10"), (int, float)) else 0
    fw_version = str(dps.get("23") or "")

    # DP 1: forward_energy_total (scale 2 -> kWh)
    if "1" in dps and isinstance(dps["1"], (int, float)) and not isinstance(dps["1"], bool):
        total_kwh = round(float(dps["1"]) / 100.0, 2)

    # DP 4: charge_cur_set (Amperes limit, e.g., 6..32 A)
    if "4" in dps and isinstance(dps["4"], (int, float)) and not isinstance(dps["4"], bool):
        set_current_a = int(dps["4"])

    # DP 6: phase_a (Base64 8-byte live V/A/W telemetry pushed during active charging)
    if dp6_fresh and "6" in dps and isinstance(dps["6"], str):
        ph = _decode_phase_a(dps["6"])
        if ph:
            voltage_v = ph["voltage_v"]
            current_a = ph["current_a"]
            power_w = ph["power_w"]

    # DP 9: power_total (W; if small float/int in kW, scale to W)
    if "9" in dps and isinstance(dps["9"], (int, float)) and not isinstance(dps["9"], bool):
        val = float(dps["9"])
        p9 = val * 1000.0 if 0 < val < 50 else val
        if p9 > 0 and power_w == 0:
            power_w = p9

    # Fallback voltage / current for non-qccdz firmware variants
    if voltage_v == 0.0:
        for key in ("20", "103", "122"):
            if key in dps and isinstance(dps[key], (int, float)) and not isinstance(dps[key], bool):
                val = float(dps[key])
                voltage_v = val / 10.0 if val > 300 else val
                break
    if current_a == 0.0:
        for key in ("104", "123"):
            if key in dps and isinstance(dps[key], (int, float)) and not isinstance(dps[key], bool):
                val = float(dps[key])
                current_a = val / 1000.0 if val > 100 else val
                break

    # DP 25: charge_energy_once (scale 2 -> kWh)
    if "25" in dps and isinstance(dps["25"], (int, float)) and not isinstance(dps["25"], bool):
        session_kwh = round(float(dps["25"]) / 100.0, 3)
    else:
        for key in ("17", "106", "125"):
            if key in dps and isinstance(dps[key], (int, float)) and not isinstance(dps[key], bool):
                val = float(dps[key])
                session_kwh = val / 100.0 if val > 200 else val
                break

    # DP 24: temp_current (°C)
    for key in ("24", "107"):
        if key in dps and isinstance(dps[key], (int, float)) and not isinstance(dps[key], bool):
            temp_c = float(dps[key])
            break

    # DP 18: switch (boolean ON/OFF on qccdz EV chargers)
    switch_state = None
    for skey in ("18", "1", "101", "124"):
        if skey in dps and isinstance(dps[skey], bool):
            switch_state = dps[skey]
            break

    return {
        "power_w": round(power_w, 1),
        "current_a": round(current_a, 2),
        "voltage_v": round(voltage_v, 1),
        "session_kwh": round(session_kwh, 3),
        "total_kwh": total_kwh,
        "set_current_a": set_current_a,
        "work_state": work_state,
        "work_mode": work_mode,
        "fault_code": fault_code,
        "fw_version": fw_version,
        "temp_c": temp_c,
        "switch_state": switch_state,
        "raw_dps": dict(dps),
    }


class EvCollector:
    def __init__(self, charger_id: str = "ford", label: str = "Зарядка 1", settings_prefix: str = "") -> None:
        self.charger_id = charger_id
        self.label = label
        self.settings_prefix = settings_prefix
        self._lock = threading.Lock()
        self._dev: Any = None
        self._dev_sig: str = ""
        self._dps_cache: Dict[str, Any] = {}
        self._last_rx_ts: int = 0
        self._last_dp6_ts: int = 0
        self._listener_thread: Optional[threading.Thread] = None
        self._listener_cfg: Optional[tuple] = None

        self._last_ts: Optional[int] = None
        self._offline_streak = 0
        self._peak_kw = 0.0
        self._energy_accum_kwh = 0.0
        self._cost_accum_uah = 0.0
        self._power_samples = 0
        self._power_sum_kw = 0.0
        self._last_switch_state: Optional[bool] = None
        self._restored_sess_id: Optional[int] = None

    def _reset_dev(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
        self._dev = None
        self._dev_sig = ""

    def _cfg(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        p = self.settings_prefix
        if not p:
            return {
                "enabled": True,
                "name": str(settings.get("ev_name") or self.label),
                "ip": str(settings.get("ev_ip") or ""),
                "port": int(settings.get("ev_port") or 6668),
                "dev_id": str(settings.get("tuya_device_id") or "").strip(),
                "local_key": str(settings.get("tuya_local_key") or "").strip(),
                "version": str(settings.get("tuya_version") or "3.5"),
                "switch_dps": str(settings.get("tuya_switch_dps") or "18").strip(),
            }
        return {
            "enabled": bool(settings.get(f"{p}enabled", True)),
            "name": str(settings.get(f"{p}name") or self.label),
            "ip": str(settings.get(f"{p}ip") or ""),
            "port": int(settings.get(f"{p}port") or 6668),
            "dev_id": str(settings.get(f"{p}tuya_device_id") or "").strip(),
            "local_key": str(settings.get(f"{p}tuya_local_key") or "").strip(),
            "version": str(settings.get(f"{p}tuya_version") or "3.5"),
            "switch_dps": str(settings.get(f"{p}tuya_switch_dps") or "18").strip(),
        }

    def _ensure_listener(self, ip: str, dev_id: str, local_key: str, version: str) -> None:
        cfg = (ip, dev_id, local_key, version)
        if self._listener_cfg == cfg and self._listener_thread and self._listener_thread.is_alive():
            return
        self._listener_cfg = cfg
        t = threading.Thread(target=self._push_worker, args=(cfg,), daemon=True, name=f"tuya-ev-push-{self.charger_id}")
        self._listener_thread = t
        t.start()

    def _push_worker(self, cfg: tuple) -> None:
        """Background persistent Tuya v3.5 listener: captures live DP 6 (phase_a V/A/W) PUSH frames."""
        import tinytuya  # type: ignore

        ip, dev_id, local_key, version = cfg
        while self._listener_cfg == cfg:
            dev = None
            try:
                dev = tinytuya.Device(dev_id, ip, local_key)
                dev.set_version(float(version))
                dev.set_socketPersistent(True)
                dev.set_socketTimeout(3.0)

                # Initial snapshot
                st = dev.status()
                now = int(time.time())
                if isinstance(st, dict) and isinstance(st.get("dps"), dict):
                    with self._lock:
                        self._dev = dev
                        self._dev_sig = "|".join(cfg)
                        self._dps_cache.update(st["dps"])
                        self._last_rx_ts = now
                        if "6" in st["dps"]:
                            self._last_dp6_ts = now
                else:
                    time.sleep(3.0)
                    continue

                last_hb = 0.0
                last_status = tnow_start = time.time()
                while self._listener_cfg == cfg:
                    tnow = time.time()
                    if tnow - last_hb >= 9.0:
                        with self._lock:
                            dev.heartbeat(nowait=True)
                        last_hb = tnow

                    # Actively refresh status() every 20s while charging if DP6 hasn't updated, or every 25s if idle
                    need_dp6 = (
                        tnow - last_status >= 20.0
                        and str(self._dps_cache.get("3") or "") == "charger_charging"
                        and (tnow - float(self._last_dp6_ts or 0)) >= 20.0
                    )
                    if need_dp6 or (tnow - max(last_status, float(self._last_rx_ts or tnow_start)) >= 25.0):
                        with self._lock:
                            st2 = dev.status()
                        last_status = time.time()
                        if isinstance(st2, dict) and isinstance(st2.get("dps"), dict):
                            now_s = int(last_status)
                            with self._lock:
                                self._dps_cache.update(st2["dps"])
                                self._last_rx_ts = now_s
                                if "6" in st2["dps"]:
                                    self._last_dp6_ts = now_s
                        else:
                            break

                    with self._lock:
                        pkt = dev.receive()
                    if pkt and isinstance(pkt, dict):
                        if pkt.get("Error"):
                            break
                        pushed = pkt.get("dps") or (pkt.get("data") or {}).get("dps")
                        now_i = int(time.time())
                        with self._lock:
                            self._last_rx_ts = now_i
                            if isinstance(pushed, dict):
                                self._dps_cache.update(pushed)
                                if "6" in pushed:
                                    self._last_dp6_ts = now_i
                    time.sleep(0.05)
            except Exception:
                time.sleep(3.0)
            finally:
                with self._lock:
                    if self._dev is dev:
                        self._dev = None
                if dev is not None:
                    try:
                        dev.close()
                    except Exception:
                        pass
                time.sleep(1.0)

    def _poll_tuya_persistent(
        self, ip: str, dev_id: str, local_key: str, version: str, ts: int
    ) -> Optional[Dict[str, Any]]:
        self._ensure_listener(ip, dev_id, local_key, version)
        with self._lock:
            if not self._dps_cache or (self._last_rx_ts and (ts - self._last_rx_ts) > 180):
                return None
            ws = str(self._dps_cache.get("3") or "")
            dp6_fresh = self._last_dp6_ts > 0 and (
                (ws == "charger_charging" and (ts - self._last_dp6_ts) <= 600)
                or (ts - self._last_dp6_ts) <= 12
            )
            return _parse_dps_dict(self._dps_cache, dp6_fresh=dp6_fresh)

    def _ensure_dev(self, ip: str, dev_id: str, local_key: str, version: str) -> Any:
        if self._dev is not None:
            return self._dev
        import tinytuya  # type: ignore

        dev = tinytuya.Device(dev_id, ip, local_key)
        dev.set_version(float(version))
        dev.set_socketTimeout(3.0)
        return dev

    def set_power(self, settings: Dict[str, Any], turn_on: bool) -> Dict[str, Any]:
        ts = int(time.time())
        c = self._cfg(settings)
        ip, port, dev_id, local_key, version, switch_dps, name = (
            c["ip"], c["port"], c["dev_id"], c["local_key"], c["version"], c["switch_dps"], c["name"]
        )

        if not dev_id or not local_key:
            return {
                "ok": False,
                "error": f"Не задано Tuya Device ID та Local Key для {name} — вкажіть їх у ⚙ Налаштування.",
            }
        if not _probe_tcp(ip, port, timeout=1.5):
            return {
                "ok": False,
                "error": f"{name} ({ip}:{port}) зараз не в мережі (відключено від живлення / Wi-Fi).",
            }
        with self._lock:
            try:
                dev = self._ensure_dev(ip, dev_id, local_key, version)
                dev.set_socketTimeout(3.0)
                dps_key: Any = int(switch_dps) if switch_dps.isdigit() else switch_dps
                res = dev.set_value(dps_key, bool(turn_on))
                if isinstance(res, dict) and res.get("Error"):
                    self._reset_dev()
                    return {"ok": False, "error": f"Помилка Tuya: {res.get('Error')}"}
                self._last_switch_state = bool(turn_on)
                self._dps_cache[str(dps_key)] = bool(turn_on)
                label = "увімкнено" if turn_on else "вимкнено"
                db.log_alert(ts, "info", f"ev_{self.charger_id}_switch_{'on' if turn_on else 'off'}", f"{name}: {label}", f"Команду надіслано на {ip} (DPS {switch_dps}).")
                return {"ok": True, "charger_id": self.charger_id, "switch_state": bool(turn_on), "message": f"{name}: {label} ✓", "raw": res}
            except Exception as exc:
                self._reset_dev()
                return {"ok": False, "error": f"Збій надсилання команди Tuya: {exc}"}

    def set_current(self, settings: Dict[str, Any], amps: int) -> Dict[str, Any]:
        ts = int(time.time())
        c = self._cfg(settings)
        ip, port, dev_id, local_key, version, name = (
            c["ip"], c["port"], c["dev_id"], c["local_key"], c["version"], c["name"]
        )

        if amps not in (10, 13, 16, 20):
            return {"ok": False, "error": "Допустима сила струму: 10, 13, 16 або 20 А (ліміт вводу мережі 24 А)."}
        if not dev_id or not local_key:
            return {"ok": False, "error": f"Не задано Tuya Device ID та Local Key для {name} — вкажіть їх у ⚙ Налаштування."}
        if not _probe_tcp(ip, port, timeout=1.5):
            return {"ok": False, "error": f"{name} ({ip}:{port}) зараз не в мережі."}
        with self._lock:
            try:
                dev = self._ensure_dev(ip, dev_id, local_key, version)
                dev.set_socketTimeout(3.0)
                res = dev.set_value(4, int(amps))
                if isinstance(res, dict) and res.get("Error"):
                    self._reset_dev()
                    return {"ok": False, "error": f"Помилка Tuya: {res.get('Error')}"}
                self._dps_cache["4"] = int(amps)
                est_kw = round(amps * 0.23, 1)
                db.log_alert(ts, "info", f"ev_{self.charger_id}_current_set", f"{name} · струм: {amps} А", f"Встановлено ліміт {amps} А (≈ {est_kw} кВт) на {ip} (DPS 4).")
                return {
                    "ok": True,
                    "charger_id": self.charger_id,
                    "set_current_a": int(amps),
                    "message": f"{name}: {amps} А (≈ {est_kw} кВт) ✓",
                    "raw": res,
                }
            except Exception as exc:
                self._reset_dev()
                return {"ok": False, "error": f"Збій встановлення струму Tuya: {exc}"}

    def poll(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        ts = int(time.time())
        c = self._cfg(settings)
        ip, port, dev_id, local_key, version, name = (
            c["ip"], c["port"], c["dev_id"], c["local_key"], c["version"], c["name"]
        )
        has_tuya = bool(dev_id and local_key)

        if not c["enabled"] or not ip:
            self._reset_dev()
            return {
                "charger_id": self.charger_id,
                "name": name,
                "enabled": False,
                "online": False,
                "ts": ts,
                "ip": ip,
                "mode": "disabled",
                "tuya_configured": has_tuya,
                "switch_state": None,
                "status_label": "Вимкнено в налаштуваннях",
                "power_w": 0.0,
                "power_kw": 0.0,
                "current_a": 0.0,
                "set_current_a": None,
                "voltage_v": 0.0,
                "temp_c": None,
                "total_kwh": None,
                "work_state": "",
                "work_mode": "",
                "fault_code": 0,
                "fw_version": "",
                "session_kwh": 0.0,
                "session_cost_uah": 0.0,
                "session_duration_sec": 0,
                "last_session": None,
                "event": None,
            }

        # Keep persistent Tuya socket intact: do NOT open a competing _probe_tcp when self._dev is active!
        tuya_data: Optional[Dict[str, Any]] = None
        if has_tuya:
            tuya_data = self._poll_tuya_persistent(ip, dev_id, local_key, version, ts)
            online = tuya_data is not None or _probe_tcp(ip, port)
        else:
            online = _probe_tcp(ip, port)
        open_sess = db.get_open_ev_session(charger_id=self.charger_id)

        power_w = 0.0
        current_a = 0.0
        voltage_v = 0.0
        session_kwh = 0.0
        total_kwh = None
        set_current_a = None
        work_state = ""
        work_mode = ""
        fault_code = 0
        fw_version = ""
        temp_c = None
        mode = "tuya" if has_tuya else "presence"
        status_label = "Відключено"
        event: Optional[str] = None

        is_charging = False
        if online:
            self._offline_streak = 0
            if tuya_data:
                power_w = tuya_data["power_w"]
                current_a = tuya_data["current_a"]
                voltage_v = tuya_data["voltage_v"]
                session_kwh = tuya_data["session_kwh"]
                total_kwh = tuya_data.get("total_kwh")
                set_current_a = tuya_data.get("set_current_a")
                work_state = tuya_data.get("work_state") or ""
                work_mode = tuya_data.get("work_mode") or ""
                fault_code = int(tuya_data.get("fault_code") or 0)
                fw_version = tuya_data.get("fw_version") or ""
                temp_c = tuya_data["temp_c"]
                if tuya_data.get("switch_state") is not None:
                    self._last_switch_state = tuya_data["switch_state"]
                is_charging = bool(power_w >= 100.0 or work_state == "charger_charging")
                if power_w >= 50.0:
                    self._last_good_telemetry = (power_w, current_a, voltage_v)
                elif is_charging and work_state == "charger_charging":
                    cached = getattr(self, "_last_good_telemetry", None)
                    if cached:
                        power_w, current_a, voltage_v = cached
                    elif open_sess:
                        try:
                            with db.get_conn() as conn:
                                row = conn.execute(
                                    "SELECT power_w, current_a, voltage_v FROM ev_samples "
                                    "WHERE session_id = ? AND power_w > 50 ORDER BY ts DESC LIMIT 1",
                                    (int(open_sess["id"]),),
                                ).fetchone()
                            if row:
                                power_w = float(row[0] or 0.0)
                                current_a = float(row[1] or 0.0)
                                voltage_v = float(row[2] or 0.0)
                                self._last_good_telemetry = (power_w, current_a, voltage_v)
                        except Exception:
                            pass
                else:
                    self._last_good_telemetry = None
                if is_charging:
                    status_label = "Заряджається"
                elif work_state in WORK_STATE_RU:
                    status_label = WORK_STATE_RU[work_state]
                else:
                    status_label = "Увімкнено (очікування)" if self._last_switch_state else "У мережі (вимк)"
            else:
                status_label = "У мережі (автодетектор)" if not has_tuya else "У мережі (очікування Tuya)"

            # Only open / track a charging session when actual charging is happening (never on idle Wi-Fi reconnect!)
            if is_charging:
                self._idle_streak = 0
                if not open_sess:
                    sess_id = db.start_ev_session(ts, source=mode, charger_id=self.charger_id)
                    open_sess = db.get_open_ev_session(charger_id=self.charger_id)
                    self._peak_kw = 0.0
                    self._energy_accum_kwh = 0.0
                    self._cost_accum_uah = 0.0
                    self._power_samples = 0
                    self._power_sum_kw = 0.0
                    self._restored_sess_id = sess_id
                    event = "ev_charging_started"
                else:
                    sess_id = int(open_sess["id"])
                    if self._restored_sess_id != sess_id:
                        self._energy_accum_kwh = max(self._energy_accum_kwh, float(open_sess.get("kwh_total") or 0.0))
                        self._cost_accum_uah = max(self._cost_accum_uah, float(open_sess.get("cost_uah") or 0.0))
                        self._peak_kw = max(self._peak_kw, float(open_sess.get("peak_kw") or 0.0))
                        self._restored_sess_id = sess_id

                dt_h = max(0.0, min(0.05, (ts - self._last_ts) / 3600.0)) if self._last_ts else 0.0
                kw = power_w / 1000.0
                if kw > self._peak_kw:
                    self._peak_kw = kw
                if kw > 0.05:
                    self._power_samples += 1
                    self._power_sum_kw += kw
                    delta_kwh = kw * dt_h
                    self._energy_accum_kwh += delta_kwh
                    tariff = (
                        float(settings["tariff_night_uah"])
                        if _is_night_tariff(ts)
                        else float(settings["tariff_day_uah"])
                    )
                    self._cost_accum_uah += delta_kwh * tariff

                effective_kwh = max(session_kwh, self._energy_accum_kwh)
                avg_kw = (self._power_sum_kw / self._power_samples) if self._power_samples else 0.0
                db.update_ev_session(
                    sess_id,
                    kwh_total=effective_kwh,
                    peak_kw=self._peak_kw,
                    avg_kw=avg_kw,
                    cost_uah=self._cost_accum_uah,
                    status="charging",
                )
                db.insert_ev_sample(ts, sess_id, True, power_w, current_a, voltage_v, effective_kwh, temp_c, charger_id=self.charger_id)
                duration_sec = ts - int(open_sess["started_at"]) if open_sess else 0
            elif open_sess and tuya_data is not None:
                # Charger is online, Tuya data is valid, and it stopped charging -> close session after 6 idle polls (~30s)
                self._idle_streak = getattr(self, "_idle_streak", 0) + 1
                duration_sec = ts - int(open_sess["started_at"])
                if self._idle_streak >= 6:
                    sess_id = int(open_sess["id"])
                    avg_kw = (self._power_sum_kw / self._power_samples) if self._power_samples else 0.0
                    effective_kwh = max(float(open_sess.get("kwh_total") or 0.0), self._energy_accum_kwh)
                    db.update_ev_session(
                        sess_id,
                        kwh_total=effective_kwh,
                        peak_kw=max(float(open_sess.get("peak_kw") or 0.0), self._peak_kw),
                        avg_kw=avg_kw,
                        cost_uah=max(float(open_sess.get("cost_uah") or 0.0), self._cost_accum_uah),
                        status="finished",
                        ended_at=ts,
                    )
                    if effective_kwh >= 0.05:
                        event = "ev_charging_finished"
                    open_sess = None
                    self._idle_streak = 0
                    duration_sec = 0
            else:
                duration_sec = 0
        else:
            self._reset_dev()
            self._offline_streak += 1
            duration_sec = 0
            if open_sess and self._offline_streak >= 6:
                sess_id = int(open_sess["id"])
                avg_kw = (self._power_sum_kw / self._power_samples) if self._power_samples else 0.0
                effective_kwh = max(float(open_sess.get("kwh_total") or 0.0), self._energy_accum_kwh)
                db.update_ev_session(
                    sess_id,
                    kwh_total=effective_kwh,
                    peak_kw=max(float(open_sess.get("peak_kw") or 0.0), self._peak_kw),
                    avg_kw=avg_kw,
                    cost_uah=max(float(open_sess.get("cost_uah") or 0.0), self._cost_accum_uah),
                    status="finished",
                    ended_at=ts,
                )
                if effective_kwh >= 0.05:
                    event = "ev_charging_finished"
                open_sess = None

        self._last_ts = ts
        last_sessions = db.list_ev_sessions(limit=1, charger_id=self.charger_id)
        last_sess = last_sessions[0] if last_sessions else None

        return {
            "charger_id": self.charger_id,
            "name": name,
            "enabled": True,
            "online": online,
            "ts": ts,
            "ip": ip,
            "mode": mode,
            "tuya_configured": has_tuya,
            "switch_state": self._last_switch_state if online else None,
            "status_label": status_label,
            "power_w": power_w,
            "power_kw": round(power_w / 1000.0, 2),
            "current_a": current_a,
            "set_current_a": set_current_a,
            "voltage_v": voltage_v,
            "temp_c": temp_c,
            "total_kwh": total_kwh,
            "work_state": work_state,
            "work_mode": work_mode,
            "fault_code": fault_code,
            "fw_version": fw_version,
            "session_kwh": round(max(session_kwh, self._energy_accum_kwh), 3) if online else 0.0,
            "session_cost_uah": round(self._cost_accum_uah, 2) if online else 0.0,
            "session_duration_sec": duration_sec,
            "last_session": last_sess,
            "event": event,
        }
