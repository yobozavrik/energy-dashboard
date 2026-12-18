import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"
WEB_DIR = BASE_DIR / "web"
BACKUP_DIR = BASE_DIR / "backups"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)
BACKUP_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "energy.log"

load_dotenv(BASE_DIR / ".env")

DEFAULT_SETTINGS = {
    "deye_ip": os.getenv("DEYE_IP", ""),
    "deye_port": int(os.getenv("DEYE_PORT", "8899")),
    "deye_logger_sn": int(os.getenv("DEYE_LOGGER_SN", "0")),
    "deye_slave_id": int(os.getenv("DEYE_SLAVE_ID", "1")),
    "deye_max_power_w": int(os.getenv("DEYE_MAX_POWER_W", "6000")),
    "deye_battery_capacity_kwh": float(os.getenv("DEYE_BATTERY_CAPACITY_KWH", "10.0")),
    "ev_name": os.getenv("EV_NAME", "Зарядка 1"),
    "ev_ip": os.getenv("EV_IP", ""),
    "ev_port": int(os.getenv("EV_PORT", "6668")),
    "ev_target_kwh": float(os.getenv("EV_TARGET_KWH", "30.0")),
    "ev_wait_deye_100": True,
    "tuya_device_id": os.getenv("TUYA_DEVICE_ID", ""),
    "tuya_local_key": os.getenv("TUYA_LOCAL_KEY", ""),
    "tuya_version": os.getenv("TUYA_VERSION", "3.5"),
    "tuya_switch_dps": os.getenv("TUYA_SWITCH_DPS", "18"),
    # Second EV charger (optional)
    "ev2_enabled": os.getenv("EV2_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on"),
    "ev2_name": os.getenv("EV2_NAME", "Зарядка 2"),
    "ev2_ip": os.getenv("EV2_IP", ""),
    "ev2_port": int(os.getenv("EV2_PORT", "6668")),
    "ev2_target_kwh": float(os.getenv("EV2_TARGET_KWH", "30.0")),
    "ev2_wait_deye_100": True,
    "ev2_tuya_device_id": os.getenv("EV2_TUYA_DEVICE_ID", ""),
    "ev2_tuya_local_key": os.getenv("EV2_TUYA_LOCAL_KEY", ""),
    "ev2_tuya_version": os.getenv("EV2_TUYA_VERSION", "3.5"),
    "ev2_tuya_switch_dps": os.getenv("EV2_TUYA_SWITCH_DPS", "18"),
    "tariff_day_uah": float(os.getenv("TARIFF_DAY_UAH", "4.32")),
    "tariff_night_uah": float(os.getenv("TARIFF_NIGHT_UAH", "2.16")),
    "ev_consumption_kwh_per_100km": float(os.getenv("EV_KWH_PER_100KM", "18.0")),
    "ice_fuel_l_per_100km": float(os.getenv("ICE_L_PER_100KM", "9.0")),
    "ice_fuel_price_uah": float(os.getenv("ICE_PRICE_UAH", "56.0")),
    "alert_low_soc": int(os.getenv("ALERT_LOW_SOC", "20")),
    "alert_overload_w": int(os.getenv("ALERT_OVERLOAD_W", "5500")),
    "alert_grid_v_low": float(os.getenv("ALERT_GRID_V_LOW", "195.0")),
    "alert_grid_v_high": float(os.getenv("ALERT_GRID_V_HIGH", "248.0")),
    "phonebox_webhook_url": os.getenv("PHONEBOX_WEBHOOK_URL", ""),
    "poll_interval_sec": int(os.getenv("POLL_INTERVAL_SEC", "5")),
    "outage_group": int(os.getenv("OUTAGE_GROUP", "1")),
    # Telegram Bot & Mini App
    "tg_bot_token": os.getenv("TG_BOT_TOKEN", ""),
    "tg_allowed_user_ids": os.getenv("TG_ALLOWED_USER_IDS", ""),
    "tg_webapp_url": os.getenv("TG_WEBAPP_URL", ""),
    "tg_auth_required_external": True,
    "tg_notify_outage": True,
    "tg_notify_battery": True,
    "tg_notify_ev": True,
    "tg_quiet_hours_enabled": True,
    "tg_quiet_start": "23:00",
    "tg_quiet_end": "07:00",
    # Forecast & analytics
    "battery_reserve_soc": int(os.getenv("BATTERY_RESERVE_SOC", "15")),
    "station_cost_uah": float(os.getenv("STATION_COST_UAH", "0")),
    "outage_reminder_min": int(os.getenv("OUTAGE_REMINDER_MIN", "45")),
    "tg_notify_outage_reminder": True,
    "db_raw_retention_days": 30,
    "db_auto_backup_enabled": True,
    "db_auto_backup_tg": True,
}

HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8090"))
DB_PATH = DATA_DIR / "energy.db"
