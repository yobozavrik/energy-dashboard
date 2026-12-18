import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..core.config import BACKUP_DIR, DATA_DIR, DB_PATH

_PROCESS_START_TS = int(time.time())


def _read_android_battery() -> Dict[str, Any]:
    """Best-effort battery telemetry on Termux/Android. Returns None values if SELinux/API unavailable."""
    out: Dict[str, Any] = {"battery_pct": None, "battery_temp_c": None, "battery_status": None}
    termux_cmd = shutil.which("termux-battery-status")
    if termux_cmd:
        try:
            proc = subprocess.run([termux_cmd], capture_output=True, text=True, timeout=2.5)
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                out["battery_pct"] = int(data.get("percentage")) if data.get("percentage") is not None else None
                out["battery_temp_c"] = float(data.get("temperature")) if data.get("temperature") is not None else None
                out["battery_status"] = str(data.get("status") or "") or None
                return out
        except Exception:
            pass

    cap_path = Path("/sys/class/power_supply/battery/capacity")
    if cap_path.exists():
        try:
            out["battery_pct"] = int(cap_path.read_text(encoding="utf-8").strip())
            temp_path = Path("/sys/class/power_supply/battery/temp")
            if temp_path.exists():
                out["battery_temp_c"] = round(int(temp_path.read_text(encoding="utf-8").strip()) / 10.0, 1)
            st_path = Path("/sys/class/power_supply/battery/status")
            if st_path.exists():
                out["battery_status"] = st_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return out


class HostHealthCollector:
    def __init__(self) -> None:
        self._cache: Optional[Dict[str, Any]] = None
        self._cache_ts: float = 0.0

    def collect(self, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        if not force and self._cache is not None and (now - self._cache_ts) < 60.0:
            return dict(self._cache)

        is_termux = Path("/data/data/com.termux").exists() or "TERMUX_VERSION" in os.environ
        usage = shutil.disk_usage(DATA_DIR)
        db_bytes = DB_PATH.stat().st_size if DB_PATH.exists() else 0
        wal_path = Path(f"{DB_PATH}-wal")
        if wal_path.exists():
            db_bytes += wal_path.stat().st_size

        backups = sorted(BACKUP_DIR.glob("energy_*.db.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
        last_bk = backups[0] if backups else None

        res: Dict[str, Any] = {
            "ts": int(now),
            "platform": "Android · Termux" if is_termux else os.name.upper(),
            "is_android": is_termux,
            "uptime_sec": max(0, int(now) - _PROCESS_START_TS),
            "disk_free_gb": round(usage.free / (1024**3), 2),
            "disk_total_gb": round(usage.total / (1024**3), 1),
            "disk_used_pct": round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0,
            "db_size_mb": round(db_bytes / (1024**2), 2),
            "backup_count": len(backups),
            "last_backup_name": last_bk.name if last_bk else "",
            "last_backup_ts": int(last_bk.stat().st_mtime) if last_bk else 0,
        }
        if is_termux:
            res.update(_read_android_battery())
        else:
            res.update({"battery_pct": None, "battery_temp_c": None, "battery_status": None})

        self._cache = res
        self._cache_ts = now
        return dict(res)
