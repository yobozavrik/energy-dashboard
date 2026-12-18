import os
import socket
import struct
import time
from typing import Any, Dict, List, Optional, Tuple


WORK_MODES = {
    0: "Selling First",
    1: "Zero Export to Load",
    2: "Zero Export to CT",
}


def _crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if (crc & 1) else (crc >> 1)
    return crc


def _s16(v: int) -> int:
    return v - 65536 if v >= 32768 else v


def _build_solarman_frame(sn: int, start: int, count: int, slave: int = 1) -> bytes:
    """Strictly read-only Modbus function 0x03 wrapped in Solarman V5 frame."""
    modbus = struct.pack(">BBHH", slave, 3, start, count)
    modbus += struct.pack("<H", _crc16_modbus(modbus))
    payload = b"\x02" + b"\x00" * 14 + modbus
    frame = b"\xA5" + struct.pack("<HHHI", len(payload), 0x4510, 0, sn) + payload
    cs = sum(frame[1:]) & 0xFF
    return frame + bytes([cs, 0x15])


def _parse_solarman_resp(resp: bytes) -> Optional[Tuple[int, ...]]:
    if len(resp) < 28 or resp[0] != 0xA5:
        return None
    mb = resp[25:-2]
    if len(mb) < 5 or mb[1] != 3:
        return None
    nbytes = mb[2]
    if len(mb) < 3 + nbytes:
        return None
    return struct.unpack(f">{nbytes // 2}H", mb[3 : 3 + nbytes])


def _read_on_socket(
    sock: socket.socket, sn: int, start: int, count: int, slave: int = 1
) -> Optional[Tuple[int, ...]]:
    sock.sendall(_build_solarman_frame(sn, start, count, slave=slave))
    resp = sock.recv(1024)
    return _parse_solarman_resp(resp)


def _read_holding_registers(
    ip: str, port: int, sn: int, start: int, count: int, slave: int = 1, timeout: float = 4.0
) -> Optional[Tuple[int, ...]]:
    """Strictly read-only Modbus function 0x03 wrapped in Solarman V5 frame."""
    with socket.create_connection((ip, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        return _read_on_socket(sock, sn, start, count, slave=slave)


class DeyeCollector:
    def __init__(self) -> None:
        self._last_daily_ts = 0
        self._last_cfg_ts = 0
        self._last_ok_ts = 0
        self._last_good_result: Optional[Dict[str, Any]] = None
        self._fail_streak = 0
        self._next_retry_ts = 0
        self._inverter_sn = os.getenv("DEYE_INVERTER_SN", "—")
        self._daily_cache: Dict[str, Any] = {
            "daily_bat_charge_kwh": 0.0,
            "daily_bat_discharge_kwh": 0.0,
            "daily_grid_buy_kwh": 0.0,
            "daily_grid_sell_kwh": 0.0,
            "daily_load_kwh": 0.0,
            "daily_pv_kwh": 0.0,
            "total_pv_kwh": 0.0,
            "inv_temp": None,
            "dc_temp": None,
            "pv1_v": 0.0,
            "pv1_a": 0.0,
            "pv2_v": 0.0,
            "pv2_a": 0.0,
        }
        self._config_cache: Dict[str, Any] = {
            "ok": False,
            "read_only": True,
            "work_mode_code": None,
            "work_mode": "—",
            "tou_enabled": False,
            "tou_days_mask": 0,
            "max_charge_a": None,
            "max_discharge_a": None,
            "grid_charge_a": None,
            "grid_charge_start_soc": None,
            "grid_charge_enabled": None,
            "tou_slots": [],
        }

    def get_config(self) -> Dict[str, Any]:
        return self._config_cache

    def _poll_config(self, sock: socket.socket, sn: int, slave: int, ts: int) -> None:
        """Read-only poll of Deye inverter settings & 6-slot TOU schedule (every 120s) over reused socket."""
        try:
            time.sleep(0.15)
            r_bat = _read_on_socket(sock, sn, 200, 35, slave=slave)
            time.sleep(0.15)
            r_mode = _read_on_socket(sock, sn, 244, 1, slave=slave)
            time.sleep(0.15)
            r_tou = _read_on_socket(sock, sn, 248, 32, slave=slave)
            if not (r_bat and r_tou):
                return

            wm_code = r_mode[0] if r_mode else 1
            tou_mask = r_tou[0]
            slots: List[Dict[str, Any]] = []
            for i in range(6):
                t = r_tou[250 - 248 + i]
                p = r_tou[256 - 248 + i]
                soc = r_tou[268 - 248 + i]
                en = r_tou[274 - 248 + i]
                slots.append(
                    {
                        "slot": i + 1,
                        "time": f"{t // 100:02d}:{t % 100:02d}",
                        "max_w": int(p),
                        "target_soc": int(soc),
                        "grid_charge": bool(en & 1),
                        "raw_enable": int(en),
                    }
                )

            self._config_cache = {
                "ok": True,
                "ts": ts,
                "read_only": True,
                "inverter_model": "Deye SUN-6K-SG05LP1-EU",
                "inverter_sn": self._inverter_sn,
                "logger_sn": sn,
                "work_mode_code": int(wm_code),
                "work_mode": WORK_MODES.get(int(wm_code), f"Mode {wm_code}"),
                "tou_enabled": bool(tou_mask & 1),
                "tou_days_mask": int(tou_mask),
                "max_charge_a": int(r_bat[10]),
                "max_discharge_a": int(r_bat[11]),
                "grid_charge_a": int(r_bat[30]),
                "grid_charge_start_soc": int(r_bat[31]),
                "grid_charge_enabled": bool(r_bat[32]),
                "tou_slots": slots,
            }
            self._last_cfg_ts = ts
        except Exception:
            pass

    def poll(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        ts = int(time.time())
        ip = settings["deye_ip"]
        port = int(settings["deye_port"])
        sn = int(settings["deye_logger_sn"])
        slave = int(settings.get("deye_slave_id", 1))
        cap_kwh = float(settings.get("deye_battery_capacity_kwh", 10.0))
        if not ip or not sn:
            return {"online": False, "ts": ts, "ip": ip, "error": "не налаштовано (DEYE_IP / DEYE_LOGGER_SN)"}

        # Soft backoff when logger is recovering so we don't flood its TCP stack
        if self._next_retry_ts > ts:
            if self._last_good_result and (ts - self._last_ok_ts) <= 30:
                cached = dict(self._last_good_result)
                cached["stale"] = True
                return cached
            return {"online": False, "ts": ts, "ip": ip, "error": "backoff (recovery)"}

        try:
            # Single reused TCP connection per poll cycle (gentle on Solarman logger)
            with socket.create_connection((ip, port), timeout=4.0) as sock:
                sock.settimeout(4.0)

                # Block 1: Live power, grid, battery, PV watts (150..195)
                r1 = _read_on_socket(sock, sn, 150, 46, slave=slave)
                if not r1 or len(r1) < 42:
                    raise RuntimeError("Invalid Modbus response")

                grid_v = round(r1[150 - 150] / 10.0, 1)
                grid_w = _s16(r1[169 - 150])
                load_w = _s16(r1[178 - 150])
                raw_bat_temp = r1[182 - 150]
                bat_temp = round((raw_bat_temp - 1000) / 10.0, 1) if raw_bat_temp > 100 else None
                bat_v = round(r1[183 - 150] / 100.0, 2)
                bat_soc = int(r1[184 - 150])
                pv1_w = int(r1[186 - 150])
                pv2_w = int(r1[187 - 150])
                pv_total_w = pv1_w + pv2_w
                bat_w = _s16(r1[190 - 150])  # negative = charging, positive = discharging
                bat_a = round(_s16(r1[191 - 150]) / 100.0, 2)

                # Block 2: Daily counters + temps + PV1/PV2 V & A (70..113) every 20s
                if ts - self._last_daily_ts >= 20:
                    try:
                        time.sleep(0.15)
                        rd = _read_on_socket(sock, sn, 70, 44, slave=slave)
                        if rd and len(rd) >= 43:
                            raw_inv_t = rd[90 - 70]
                            raw_dc_t = rd[91 - 70]
                            total_pv = round((rd[96 - 70] + (rd[97 - 70] << 16)) / 10.0, 1)
                            self._daily_cache = {
                                "daily_bat_charge_kwh": round(rd[70 - 70] / 10.0, 1),
                                "daily_bat_discharge_kwh": round(rd[71 - 70] / 10.0, 1),
                                "daily_grid_buy_kwh": round(rd[76 - 70] / 10.0, 1),
                                "daily_grid_sell_kwh": round(rd[77 - 70] / 10.0, 1),
                                "daily_load_kwh": round(rd[84 - 70] / 10.0, 1),
                                "daily_pv_kwh": round(rd[108 - 70] / 10.0, 1),
                                "total_pv_kwh": total_pv,
                                "inv_temp": round((raw_inv_t - 1000) / 10.0, 1) if raw_inv_t > 100 else None,
                                "dc_temp": round((raw_dc_t - 1000) / 10.0, 1) if raw_dc_t > 100 else None,
                                "pv1_v": round(rd[109 - 70] / 10.0, 1),
                                "pv1_a": round(rd[110 - 70] / 10.0, 1),
                                "pv2_v": round(rd[111 - 70] / 10.0, 1),
                                "pv2_a": round(rd[112 - 70] / 10.0, 1),
                            }
                            self._last_daily_ts = ts
                    except Exception:
                        pass

                # Block 3: Inverter settings & TOU schedule (every 120s, read-only)
                if ts - self._last_cfg_ts >= 120:
                    self._poll_config(sock, sn, slave, ts)

            bat_eta_text = "Очікування"
            bat_state = "idle"
            if bat_w < -30:
                bat_state = "charging"
                rem_kwh = max(0.0, (100 - bat_soc) / 100.0 * cap_kwh)
                hrs = rem_kwh / (abs(bat_w) / 1000.0) if abs(bat_w) > 0 else 0
                bat_eta_text = f"~{max(1, int(hrs * 60))} хв до 100%" if hrs < 1 else f"~{hrs:.1f} год до 100%"
            elif bat_w > 30:
                bat_state = "discharging"
                reserve = int(settings.get("battery_reserve_soc", 15) or 0)
                usable_kwh = max(0.0, (bat_soc - reserve) / 100.0 * cap_kwh)
                hrs = usable_kwh / (bat_w / 1000.0) if bat_w > 0 else 0
                bat_eta_text = f"~{max(1, int(hrs * 60))} хв запасу" if hrs < 1 else f"~{hrs:.1f} год запасу"

            result = {
                "online": True,
                "stale": False,
                "ts": ts,
                "ip": ip,
                "inverter_sn": self._inverter_sn,
                "logger_sn": sn,
                "grid_v": grid_v,
                "grid_w": grid_w,
                "grid_online": grid_v >= 150.0,
                "load_w": load_w,
                "pv1_w": pv1_w,
                "pv2_w": pv2_w,
                "pv_total_w": pv_total_w,
                "bat_soc": bat_soc,
                "bat_v": bat_v,
                "bat_w": bat_w,
                "bat_a": bat_a,
                "bat_state": bat_state,
                "bat_eta_text": bat_eta_text,
                "bat_temp": bat_temp,
                "config_summary": {
                    "work_mode": self._config_cache.get("work_mode", "—"),
                    "tou_enabled": self._config_cache.get("tou_enabled", False),
                    "max_charge_a": self._config_cache.get("max_charge_a"),
                    "max_discharge_a": self._config_cache.get("max_discharge_a"),
                },
                **self._daily_cache,
            }
            self._fail_streak = 0
            self._next_retry_ts = 0
            self._last_ok_ts = ts
            self._last_good_result = result
            return result
        except Exception as exc:
            self._fail_streak += 1
            # Gentle backoff: 10s after 2 fails, 15s after 4+ fails
            if self._fail_streak >= 4:
                self._next_retry_ts = ts + 15
            elif self._fail_streak >= 2:
                self._next_retry_ts = ts + 10
            # Grace period (30s): keep last valid telemetry on UI instead of flashing dashes
            if self._last_good_result and (ts - self._last_ok_ts) <= 30:
                cached = dict(self._last_good_result)
                cached["stale"] = True
                return cached
            return {"online": False, "ts": ts, "ip": ip, "error": str(exc)}
