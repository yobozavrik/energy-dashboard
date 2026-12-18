import json
import os
import time
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Dict, List

# Location for the Open-Meteo forecast (city-level precision is enough), configurable via .env
WEATHER_LAT = float(os.getenv("WEATHER_LAT", "48.29"))
WEATHER_LON = float(os.getenv("WEATHER_LON", "25.94"))
WEATHER_CITY = os.getenv("WEATHER_CITY", "Чернівці")

WMO_CODES = {
    0: "Ясно",
    1: "Переважно ясно",
    2: "Мінлива хмарність",
    3: "Похмуро",
    45: "Туман",
    48: "Паморозь",
    51: "Легка мряка",
    53: "Мряка",
    55: "Сильна мряка",
    56: "Крижана мряка",
    57: "Сильна крижана мряка",
    61: "Невеликий дощ",
    63: "Дощ",
    65: "Сильний дощ",
    66: "Крижаний дощ",
    67: "Сильний крижаний дощ",
    71: "Невеликий сніг",
    73: "Сніг",
    75: "Сильний сніг",
    77: "Снігові зерна",
    80: "Короткоч. дощ",
    81: "Злива",
    82: "Сильна злива",
    85: "Снігопад",
    86: "Сильний снігопад",
    95: "Гроза",
    96: "Гроза з градом",
    99: "Сильна гроза з градом",
}


def _wmo_desc(code: int) -> str:
    return WMO_CODES.get(int(code), f"Код {code}")


class WeatherCollector:
    def __init__(self, cache_sec: int = 600) -> None:
        self._cache_sec = cache_sec
        self._last_ts = 0
        self._full_cache: Dict[str, Any] = {"ok": False, "city": WEATHER_CITY}

    def _fetch(self) -> Dict[str, Any]:
        now = int(time.time())
        today_str = datetime.now().strftime("%Y-%m-%d")
        tomorrow_str = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        if (
            self._full_cache.get("ok")
            and self._full_cache.get("today_date") == today_str
            and (now - self._last_ts) < self._cache_sec
        ):
            return self._full_cache

        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={WEATHER_LAT}&longitude={WEATHER_LON}"
            f"&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
            f"cloud_cover,wind_speed_10m,surface_pressure,shortwave_radiation"
            f"&hourly=temperature_2m,apparent_temperature,relative_humidity_2m,precipitation_probability,"
            f"weather_code,cloud_cover,wind_speed_10m,shortwave_radiation,uv_index"
            f"&daily=weather_code,temperature_2m_max,temperature_2m_min,apparent_temperature_max,"
            f"precipitation_probability_max,precipitation_sum,wind_speed_10m_max,shortwave_radiation_sum,"
            f"sunrise,sunset,uv_index_max"
            f"&wind_speed_unit=ms&timezone=Europe%2FKyiv&forecast_days=14"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "HomeEnergyDeck/1.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            cur = data.get("current", {})
            hourly = data.get("hourly", {})
            daily = data.get("daily", {})

            h_times = hourly.get("time", [])
            hourly_today: List[Dict[str, Any]] = []
            hourly_tomorrow: List[Dict[str, Any]] = []
            hourly_72h: List[Dict[str, Any]] = []

            for i, t_str in enumerate(h_times[:72]):
                item = {
                    "time": t_str,
                    "hour": t_str[-5:],
                    "date": t_str[:10],
                    "temp_c": round(float(hourly["temperature_2m"][i]), 1),
                    "feels_c": round(float(hourly["apparent_temperature"][i]), 1),
                    "humidity": int(hourly["relative_humidity_2m"][i] or 0),
                    "precip_pct": int(hourly["precipitation_probability"][i] or 0),
                    "desc": _wmo_desc(hourly["weather_code"][i]),
                    "cloud_cover": int(hourly["cloud_cover"][i] or 0),
                    "wind_ms": round(float(hourly["wind_speed_10m"][i] or 0), 1),
                    "solar_wm2": round(float(hourly["shortwave_radiation"][i] or 0), 0),
                    "uv": round(float(hourly["uv_index"][i] or 0), 1),
                }
                hourly_72h.append(item)
                if item["date"] == today_str:
                    hourly_today.append(item)
                elif item["date"] == tomorrow_str:
                    hourly_tomorrow.append(item)

            days: List[Dict[str, Any]] = []
            d_times = daily.get("time", [])
            for i in range(len(d_times)):
                # shortwave_radiation_sum is MJ/m2 -> convert to kWh/m2 (/ 3.6)
                rad_mj = float(daily.get("shortwave_radiation_sum", [0] * len(d_times))[i] or 0)
                days.append(
                    {
                        "date": d_times[i],
                        "desc": _wmo_desc(daily["weather_code"][i]),
                        "t_max": round(float(daily["temperature_2m_max"][i]), 1),
                        "t_min": round(float(daily["temperature_2m_min"][i]), 1),
                        "feels_max": round(float(daily["apparent_temperature_max"][i]), 1),
                        "precip_pct": int(daily["precipitation_probability_max"][i] or 0),
                        "precip_mm": round(float(daily["precipitation_sum"][i] or 0), 1),
                        "wind_max": round(float(daily["wind_speed_10m_max"][i] or 0), 1),
                        "solar_kwh_m2": round(rad_mj / 3.6, 2),
                        "uv_max": round(float(daily["uv_index_max"][i] or 0), 1),
                        "sunrise": (daily["sunrise"][i] or "")[-5:],
                        "sunset": (daily["sunset"][i] or "")[-5:],
                    }
                )

            sunrise = days[0]["sunrise"] if days else ""
            sunset = days[0]["sunset"] if days else ""

            self._full_cache = {
                "ok": True,
                "ts": now,
                "city": WEATHER_CITY,
                "desc": _wmo_desc(cur.get("weather_code", 0)),
                "temp_c": round(float(cur.get("temperature_2m", 0)), 1),
                "feels_c": round(float(cur.get("apparent_temperature", 0)), 1),
                "humidity": int(cur.get("relative_humidity_2m", 0)),
                "cloud_cover": int(cur.get("cloud_cover", 0)),
                "wind_ms": round(float(cur.get("wind_speed_10m", 0)), 1),
                "pressure_hpa": round(float(cur.get("surface_pressure", 0)), 0),
                "solar_wm2": round(float(cur.get("shortwave_radiation", 0)), 0),
                "sunrise": sunrise,
                "sunset": sunset,
                "today_date": today_str,
                "tomorrow_date": tomorrow_str,
                "hourly_today": hourly_today,
                "hourly_tomorrow": hourly_tomorrow,
                "hourly_72h": hourly_72h,
                "daily_14d": days,
            }
            self._last_ts = now
        except Exception as exc:
            if not self._full_cache.get("ok"):
                self._full_cache = {"ok": False, "city": WEATHER_CITY, "error": str(exc)}

        return self._full_cache

    def poll(self) -> Dict[str, Any]:
        """Lightweight summary for /ws/live."""
        full = self._fetch()
        if not full.get("ok"):
            return full
        return {
            "ok": True,
            "ts": full["ts"],
            "city": full["city"],
            "desc": full["desc"],
            "temp_c": full["temp_c"],
            "feels_c": full["feels_c"],
            "humidity": full["humidity"],
            "cloud_cover": full["cloud_cover"],
            "wind_ms": full["wind_ms"],
            "pressure_hpa": full["pressure_hpa"],
            "solar_wm2": full["solar_wm2"],
            "sunrise": full["sunrise"],
            "sunset": full["sunset"],
            "forecast": full["daily_14d"][:4],
        }

    def get_detailed(self) -> Dict[str, Any]:
        return self._fetch()
