import re
import time
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from ..core import db

OBLENERGO_URL = "https://oblenergo.cv.ua/shutdowns/"
OBLENERGO_NEXT_URL = "https://oblenergo.cv.ua/shutdowns/?next"


def _slot_label(idx: int) -> str:
    h = (idx // 2) % 24
    m = 30 if idx % 2 else 0
    return f"{h:02d}:{m:02d}"


def _end_slot_label(idx: int) -> str:
    if idx >= 48:
        return "24:00"
    return _slot_label(idx)


def _tokens_to_slots(tokens: List[Tuple[str, str]]) -> List[str]:
    out: List[str] = []
    for tag, _txt in tokens:
        t = tag.lower()
        if t == "u":
            out.append("on")
        elif t == "o":
            out.append("off")
        else:
            out.append("maybe")
    return out


def _slots_to_ranges(slots: List[str], states: Tuple[str, ...] = ("off",)) -> List[str]:
    ranges: List[str] = []
    start: Optional[int] = None
    for i, s in enumerate(slots[:48]):
        match = s in states
        if match and start is None:
            start = i
        elif not match and start is not None:
            ranges.append(f"{_slot_label(start)}–{_end_slot_label(i)}")
            start = None
    if start is not None:
        ranges.append(f"{_slot_label(start)}–24:00")
    return ranges


def _diff_schedules(old_slots: List[str], new_slots: List[str]) -> Tuple[List[int], str, float, float]:
    """Compare two 48-slot schedules and build human-readable summary."""
    changed: List[int] = []
    added_off = ["on"] * 48
    removed_off = ["on"] * 48
    for i in range(min(48, len(old_slots), len(new_slots))):
        if old_slots[i] != new_slots[i]:
            changed.append(i)
            if new_slots[i] == "off" and old_slots[i] != "off":
                added_off[i] = "off"
            elif old_slots[i] == "off" and new_slots[i] != "off":
                removed_off[i] = "off"

    old_h = round(sum(0.5 for s in old_slots[:48] if s == "off"), 1)
    new_h = round(sum(0.5 for s in new_slots[:48] if s == "off"), 1)
    add_rng = _slots_to_ranges(added_off, ("off",))
    rem_rng = _slots_to_ranges(removed_off, ("off",))

    parts: List[str] = []
    if add_rng:
        parts.append(f"+ відкл: {', '.join(add_rng)}")
    if rem_rng:
        parts.append(f"− знято: {', '.join(rem_rng)}")
    if not parts and changed:
        # Only 'maybe' <-> 'on' shifted
        chg_rng = _slots_to_ranges(["off" if i in changed else "on" for i in range(48)], ("off",))
        parts.append(f"правки: {', '.join(chg_rng)}")

    delta_str = f"{old_h} год → {new_h} год" if old_h != new_h else f"{new_h} год"
    summary = f"({delta_str}) " + "; ".join(parts) if parts else f"Оновлено ({delta_str})"
    return changed, summary.strip(), old_h, new_h


def _parse_oblenergo_html(html: str, now_dt: Optional[datetime] = None) -> Dict[str, Any]:
    """Parse today and (if published) tomorrow schedules from oblenergo.cv.ua/shutdowns/.
    Handles:
      1) 96 half-hour tokens inside #inf{g} (48 today + 48 tomorrow)
      2) Two separate #inf{g} blocks on page (today + tomorrow)
      3) Single 48-slot schedule whose date already switched to tomorrow
    """
    now_dt = now_dt or datetime.now()
    today_str = now_dt.strftime("%d.%m.%Y")
    tomorrow_str = (now_dt + timedelta(days=1)).strftime("%d.%m.%Y")

    # Prefer dates inside #gsv block first, then full page
    gsv_m = re.search(r'<div[^>]*id="gsv"[^>]*>(.*?)<div[^>]*id="pa_search"', html, re.S)
    search_zone = gsv_m.group(1) if gsv_m else html
    found_dates = re.findall(r"\b(\d{2}\.\d{2}\.\d{4})\b", search_zone)
    unique_dates: List[str] = []
    for d in found_dates:
        if d not in unique_dates:
            unique_dates.append(d)

    upd_m = re.search(r"актуальний\s+станом\s+на\s*<b>([^<]+)</b>", html, re.I)
    if not upd_m:
        upd_m = re.search(r"Відкрито\s+о\s*<b>([^<]+)</b>", html, re.I)
    updated_label = upd_m.group(1).strip() if upd_m else ""

    today_groups: Dict[int, List[str]] = {}
    tomorrow_groups: Dict[int, List[str]] = {}

    for g in range(1, 13):
        matches = re.findall(rf'<div[^>]*id="inf{g}"[^>]*>(.*?)</div>', html, re.S)
        if not matches:
            continue
        if len(matches) >= 2:
            s1 = _tokens_to_slots(re.findall(r"<(u|o|s)>([^<]*)</\1>", matches[0], re.I)[:48])
            s2 = _tokens_to_slots(re.findall(r"<(u|o|s)>([^<]*)</\1>", matches[1], re.I)[:48])
            if len(s1) == 48:
                today_groups[g] = s1
            if len(s2) == 48:
                tomorrow_groups[g] = s2
        else:
            tokens = re.findall(r"<(u|o|s)>([^<]*)</\1>", matches[0], re.I)
            if len(tokens) >= 96:
                today_groups[g] = _tokens_to_slots(tokens[:48])
                tomorrow_groups[g] = _tokens_to_slots(tokens[48:96])
            elif len(tokens) >= 48:
                slots = _tokens_to_slots(tokens[:48])
                page_date = unique_dates[0] if unique_dates else today_str
                if page_date == tomorrow_str:
                    tomorrow_groups[g] = slots
                else:
                    today_groups[g] = slots

    date_today = unique_dates[0] if (unique_dates and unique_dates[0] != tomorrow_str) else today_str
    date_tomorrow = tomorrow_str
    if len(unique_dates) >= 2:
        date_tomorrow = unique_dates[1]

    return {
        "ok": len(today_groups) > 0 or len(tomorrow_groups) > 0,
        "date": date_today,
        "tomorrow_date": date_tomorrow,
        "updated_label": updated_label,
        "groups": today_groups,
        "tomorrow_groups": tomorrow_groups,
    }


def _analyze_schedule(slots: List[str]) -> Dict[str, Any]:
    now = datetime.now()
    cur_idx = min(47, now.hour * 2 + (1 if now.minute >= 30 else 0))
    cur_state = slots[cur_idx] if cur_idx < len(slots) else "on"

    next_idx = None
    for i in range(cur_idx + 1, len(slots)):
        if slots[i] != cur_state:
            next_idx = i
            break

    next_time = _slot_label(next_idx) if next_idx is not None else "24:00"
    next_state = slots[next_idx] if next_idx is not None else None

    now_min = now.hour * 60 + now.minute
    target_min = (next_idx * 30) if next_idx is not None else 1440
    rem_min = max(0, target_min - now_min)
    rh, rm = divmod(rem_min, 60)
    countdown = f"{rh}г {rm:02d}хв" if rh > 0 else f"{rm} хв"

    if cur_state == "off":
        status_text = "Відключення (графік)"
        next_text = f"До включення ({next_time}): {countdown}" if next_state == "on" else f"Перемикання о {next_time} ({countdown})"
    elif cur_state == "maybe":
        status_text = "Можл. заживлення"
        next_text = f"Зміна о {next_time} ({countdown})"
    else:
        status_text = "Світло є (графік)"
        next_text = f"До відключення ({next_time}): {countdown}" if next_state in ("off", "maybe") else "Відключень до кінця дня немає"

    planned_off_h = round(sum(0.5 for s in slots if s == "off"), 1)
    planned_maybe_h = round(sum(0.5 for s in slots if s == "maybe"), 1)

    return {
        "current_slot": cur_idx,
        "current_state": cur_state,
        "status_text": status_text,
        "next_time": next_time,
        "next_state": next_state,
        "next_text": next_text,
        "planned_off_hours": planned_off_h,
        "planned_maybe_hours": planned_maybe_h,
        "today_ranges": _slots_to_ranges(slots, ("off",)),
    }


class OutageCollector:
    def __init__(self, cache_sec: int = 120) -> None:
        self._cache_sec = cache_sec  # 2 minutes for fast detection of oblenergo.cv.ua updates & tomorrow publish
        self._last_fetch_ts = 0
        self._last_fetch_error = ""
        self._schedule_cache: Dict[str, Any] = {"ok": False, "groups": {}, "tomorrow_groups": {}}
        self._down_streak = 0
        self._load_sum = 0.0
        self._load_cnt = 0
        self._min_soc = 100
        self._on_change: Optional[Callable[[str, str, str, str], None]] = None

    def set_change_callback(self, cb: Callable[[str, str, str, str], None]) -> None:
        self._on_change = cb

    def _emit_change(self, level: str, title: str, message: str) -> None:
        if self._on_change:
            try:
                self._on_change("outage", level, title, message)
            except Exception:
                pass

    def _process_day_groups(
        self,
        date_str: str,
        groups: Dict[int, List[str]],
        updated_label: str,
        active_group: int,
        is_tomorrow: bool,
        now_ts: int,
    ) -> None:
        day_label = f"завтра ({date_str})" if is_tomorrow else f"сьогодні ({date_str})"
        for g_id, new_slots in groups.items():
            if len(new_slots) != 48:
                continue
            prev = db.get_outage_schedule(date_str, g_id)
            if prev and len(prev.get("slots") or []) == 48:
                old_slots = prev["slots"]
                if old_slots != new_slots:
                    changed_idx, summary, old_h, new_h = _diff_schedules(old_slots, new_slots)
                    db.record_outage_schedule_change(
                        now_ts,
                        date_str,
                        g_id,
                        "updated",
                        summary,
                        old_h,
                        new_h,
                        changed_idx,
                        old_slots,
                        new_slots,
                        updated_label,
                    )
                    if g_id == active_group:
                        title = f"Графік ЗМІНЕНО на {day_label} · Гр.{g_id}"
                        db.log_alert(now_ts, "warn", f"outage_sched_upd_{date_str}_{g_id}", title, summary)
                        self._emit_change("warn", title, summary)
            elif is_tomorrow:
                # First time tomorrow schedule is published!
                off_h = round(sum(0.5 for s in new_slots if s == "off"), 1)
                rngs = _slots_to_ranges(new_slots, ("off",))
                summary = f"Опубліковано ({off_h} год): {', '.join(rngs)}" if rngs else "Опубліковано: відключень немає (0 год)"
                db.record_outage_schedule_change(
                    now_ts,
                    date_str,
                    g_id,
                    "published",
                    summary,
                    0.0,
                    off_h,
                    [],
                    [],
                    new_slots,
                    updated_label,
                )
                if g_id == active_group:
                    title = f"Опубліковано графік на {day_label} · Гр.{g_id}"
                    db.log_alert(now_ts, "info", f"outage_sched_pub_{date_str}_{g_id}", title, summary)
                    self._emit_change("info", title, summary)

            db.save_outage_schedule(date_str, g_id, updated_label, new_slots)

    def _fetch_schedule(self, active_group: int = 2, force: bool = False) -> Dict[str, Any]:
        now = int(time.time())
        today_str = datetime.now().strftime("%d.%m.%Y")
        cache_date = self._schedule_cache.get("date")
        if (
            not force
            and self._schedule_cache.get("ok")
            and cache_date == today_str
            and (now - self._last_fetch_ts) < self._cache_sec
        ):
            return self._schedule_cache

        headers = {
            "User-Agent": "Mozilla/5.0 (HomeEnergyDashboard/2.7)",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        }
        try:
            req = urllib.request.Request(OBLENERGO_URL, headers=headers)
            with urllib.request.urlopen(req, timeout=6) as resp:
                html = resp.read().decode("utf-8", "ignore")
            parsed = _parse_oblenergo_html(html)

            # Chernivtsi Oblenergo publishes tomorrow's schedule on /shutdowns/?next
            if parsed.get("ok") and not parsed.get("tomorrow_groups") and "?next" in html:
                try:
                    req_next = urllib.request.Request(OBLENERGO_NEXT_URL, headers=headers)
                    with urllib.request.urlopen(req_next, timeout=6) as resp_n:
                        html_next = resp_n.read().decode("utf-8", "ignore")
                    parsed_next = _parse_oblenergo_html(html_next)
                    tm_groups = parsed_next.get("tomorrow_groups") or (
                        parsed_next.get("groups") if parsed_next.get("date") != parsed.get("date") else {}
                    )
                    if tm_groups:
                        parsed["tomorrow_groups"] = tm_groups
                        if parsed_next.get("tomorrow_date") and parsed_next["tomorrow_date"] != parsed.get("date"):
                            parsed["tomorrow_date"] = parsed_next["tomorrow_date"]
                        elif parsed_next.get("date") and parsed_next["date"] != parsed.get("date"):
                            parsed["tomorrow_date"] = parsed_next["date"]
                except Exception:
                    pass

            if parsed.get("ok"):
                parsed["ts"] = now
                # If site already switched to tomorrow only, keep today from SQLite
                if not parsed["groups"]:
                    for g in range(1, 13):
                        saved_today = db.get_outage_schedule(today_str, g)
                        if saved_today and len(saved_today.get("slots") or []) == 48:
                            parsed["groups"][g] = saved_today["slots"]
                self._process_day_groups(
                    parsed["date"], parsed["groups"], parsed["updated_label"], active_group, False, now
                )
                if parsed["tomorrow_groups"]:
                    self._process_day_groups(
                        parsed["tomorrow_date"],
                        parsed["tomorrow_groups"],
                        parsed["updated_label"],
                        active_group,
                        True,
                        now,
                    )
                self._schedule_cache = parsed
                self._last_fetch_ts = now
                self._last_fetch_error = ""
            else:
                self._last_fetch_error = "Не вдалося розпізнати графік на oblenergo.cv.ua"
                if not self._schedule_cache.get("ok"):
                    self._schedule_cache = {"ok": False, "groups": {}, "tomorrow_groups": {}, "error": self._last_fetch_error}
        except Exception as exc:
            self._last_fetch_error = str(exc)
            if not self._schedule_cache.get("ok"):
                self._schedule_cache = {"ok": False, "groups": {}, "tomorrow_groups": {}, "error": self._last_fetch_error}
        return self._schedule_cache

    def _track_actual_outage(self, deye: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not deye.get("online"):
            return db.get_open_outage()

        ts = int(time.time())
        grid_v = float(deye.get("grid_v") or 0.0)
        soc = int(deye.get("bat_soc") or 0)
        load_w = float(deye.get("load_w") or 0.0)
        open_out = db.get_open_outage()

        if grid_v < 150.0:
            self._down_streak += 1
            if not open_out and self._down_streak >= 2:
                db.start_outage(ts, soc)
                self._min_soc = soc
                self._load_sum = load_w
                self._load_cnt = 1
                open_out = db.get_open_outage()
            elif open_out:
                self._min_soc = min(self._min_soc, soc)
                self._load_sum += load_w
                self._load_cnt += 1
                avg_w = self._load_sum / max(1, self._load_cnt)
                dur = ts - int(open_out["started_at"])
                db.update_outage(int(open_out["id"]), self._min_soc, avg_w, dur)
                open_out = db.get_open_outage()
        elif grid_v >= 190.0:
            self._down_streak = 0
            if open_out:
                avg_w = self._load_sum / max(1, self._load_cnt) if self._load_cnt else 0.0
                db.finish_outage(int(open_out["id"]), ts, soc, min(self._min_soc, soc), avg_w)
                open_out = None
                self._load_sum = 0.0
                self._load_cnt = 0
                self._min_soc = 100

        return open_out

    def _build_tomorrow_and_changes(self, sched: Dict[str, Any], group_id: int) -> Dict[str, Any]:
        today_date = sched.get("date") or datetime.now().strftime("%d.%m.%Y")
        tomorrow_date = sched.get("tomorrow_date") or (datetime.now() + timedelta(days=1)).strftime("%d.%m.%Y")

        tm_slots = sched.get("tomorrow_groups", {}).get(group_id, [])
        if len(tm_slots) != 48:
            saved_tm = db.get_outage_schedule(tomorrow_date, group_id)
            if saved_tm and len(saved_tm.get("slots") or []) == 48:
                tm_slots = saved_tm["slots"]

        tm_available = len(tm_slots) == 48
        tm_off_h = round(sum(0.5 for s in tm_slots if s == "off"), 1) if tm_available else 0.0
        tm_maybe_h = round(sum(0.5 for s in tm_slots if s == "maybe"), 1) if tm_available else 0.0
        tm_ranges = _slots_to_ranges(tm_slots, ("off",)) if tm_available else []

        recent_changes = db.list_outage_schedule_changes(group_id, limit=15)
        today_changed: List[int] = []
        tm_changed: List[int] = []
        latest_change: Optional[Dict[str, Any]] = None
        now_ts = int(time.time())

        for ch in recent_changes:
            if not latest_change and (now_ts - int(ch["ts"])) <= 86400:
                latest_change = {
                    "id": ch["id"],
                    "ts": ch["ts"],
                    "date": ch["date"],
                    "change_type": ch["change_type"],
                    "summary": ch["summary"],
                    "old_off_hours": ch["old_off_hours"],
                    "new_off_hours": ch["new_off_hours"],
                }
            if ch["date"] == today_date and ch["change_type"] == "updated" and not today_changed:
                today_changed = ch.get("changed_indices") or []
            if ch["date"] == tomorrow_date and ch["change_type"] == "updated" and not tm_changed:
                tm_changed = ch.get("changed_indices") or []

        return {
            "tomorrow_date": tomorrow_date,
            "tomorrow_available": tm_available,
            "tomorrow_slots": tm_slots if tm_available else [],
            "tomorrow_off_hours": tm_off_h,
            "tomorrow_maybe_hours": tm_maybe_h,
            "tomorrow_ranges": tm_ranges,
            "today_changed_indices": today_changed,
            "tomorrow_changed_indices": tm_changed,
            "latest_change": latest_change,
            "schedule_changes": [
                {
                    "id": c["id"],
                    "ts": c["ts"],
                    "date": c["date"],
                    "change_type": c["change_type"],
                    "summary": c["summary"],
                    "old_off_hours": c["old_off_hours"],
                    "new_off_hours": c["new_off_hours"],
                    "changed_count": len(c.get("changed_indices") or []),
                }
                for c in recent_changes
            ],
        }

    def poll(self, deye: Dict[str, Any], settings: Dict[str, Any]) -> Dict[str, Any]:
        group_id = int(settings.get("outage_group", 2))
        sched = self._fetch_schedule(active_group=group_id)
        active_outage = self._track_actual_outage(deye)

        slots = sched.get("groups", {}).get(group_id, [])
        analysis = _analyze_schedule(slots) if len(slots) == 48 else {
            "current_slot": 0,
            "current_state": "unknown",
            "status_text": "Немає даних графіка",
            "next_time": "—",
            "next_state": None,
            "next_text": "Очікування oblenergo.cv.ua",
            "planned_off_hours": 0.0,
            "planned_maybe_hours": 0.0,
            "today_ranges": [],
        }
        today_actual = db.get_today_outage_totals()
        extra = self._build_tomorrow_and_changes(sched, group_id)

        return {
            "ok": bool(sched.get("ok")),
            "group_id": group_id,
            "date": sched.get("date", ""),
            "updated_label": sched.get("updated_label", ""),
            "fetched_at": self._last_fetch_ts,
            "fetch_error": self._last_fetch_error,
            "slots": slots,
            "active_outage": active_outage,
            "today_actual_count": today_actual["count"],
            "today_actual_min": today_actual["minutes"],
            **analysis,
            **extra,
        }

    def get_detailed(self, settings: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        group_id = int(settings.get("outage_group", 2))
        sched = self._fetch_schedule(active_group=group_id, force=force)
        slots = sched.get("groups", {}).get(group_id, [])
        analysis = _analyze_schedule(slots) if len(slots) == 48 else {}
        extra = self._build_tomorrow_and_changes(sched, group_id)
        return {
            "ok": bool(sched.get("ok")),
            "group_id": group_id,
            "date": sched.get("date", ""),
            "updated_label": sched.get("updated_label", ""),
            "fetched_at": self._last_fetch_ts,
            "fetch_error": self._last_fetch_error,
            "slots": slots,
            "actual_slots": db.get_today_actual_slots(),
            "today_actual": db.get_today_outage_totals(),
            "history": db.list_outages(limit=50),
            "groups_available": sorted(sched.get("groups", {}).keys()),
            **analysis,
            **extra,
        }
