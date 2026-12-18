from datetime import datetime

from energy_dashboard.core import forecast as fc

SETTINGS = {
    "deye_battery_capacity_kwh": 10.0,
    "battery_reserve_soc": 15,
    "deye_max_power_w": 6000,
    "tariff_day_uah": 4.32,
    "tariff_night_uah": 2.16,
}
FLAT_500W = {h: 500.0 for h in range(24)}


def deye(**kw):
    base = {"online": True, "bat_soc": 65, "bat_w": 500, "bat_v": 52.0, "load_w": 500}
    base.update(kw)
    return base


def slots_with_off(start_idx, end_idx):
    s = ["on"] * 48
    for i in range(start_idx, end_idx):
        s[i] = "off"
    return s


def test_fmt_duration():
    assert fc.fmt_duration(0.5) == "30 хв"
    assert fc.fmt_duration(1.5) == "1 год 30 хв"
    assert fc.fmt_duration(30) == "1 доба 6 год"
    assert fc.fmt_duration(None) == "—"


def test_energy_need_integrates_profile():
    start = datetime(2026, 12, 18, 22, 30)
    end = datetime(2026, 12, 19, 1, 0)
    # 2.5 h at 500 W = 1.25 kWh
    assert abs(fc.energy_need_kwh(FLAT_500W, start, end, 0) - 1.25) < 1e-9


def test_autonomy_and_night():
    now = datetime(2026, 12, 18, 22, 0)
    res = fc.compute_forecast(deye(), SETTINGS, {}, {}, FLAT_500W, {"house_w": 1000.0, "bat_w": 900.0}, now=now)
    a = res["autonomy"]
    assert a["available_kwh"] == 5.0          # (65-15)% of 10 kWh
    assert a["hours_now"] == 10.0             # 5 kWh / 0.5 kW
    assert a["hours_avg30"] == 5.0            # 5 kWh / 1 kW
    n = res["night"]
    assert n["until"] == "07:00"
    assert n["need_kwh"] == 4.5               # 9 h * 0.5 kW
    assert n["enough"] is True


def test_ev_power_excluded_from_house_load():
    now = datetime(2026, 12, 18, 22, 0)
    res = fc.compute_forecast(deye(load_w=3500), SETTINGS, {}, {}, FLAT_500W, {}, ev_power_w=3000, now=now)
    assert res["autonomy"]["house_now_w"] == 500
    assert res["autonomy"]["ev_excluded_w"] == 3000


def test_charge_eta_and_grid_cost():
    now = datetime(2026, 12, 18, 23, 30)  # night tariff
    res = fc.compute_forecast(deye(bat_soc=50, bat_w=-2500), SETTINGS, {}, {"grid_charge_a": 40}, FLAT_500W, {}, now=now)
    c = res["charge"]
    assert c["need_kwh"] == 5.0
    assert c["eta_now"] == "2 год 00 хв"      # 5 kWh / 2.5 kW
    assert c["grid_power_w"] == 2080           # 40 A * 52 V
    assert c["tariff_zone"] == "ніч"
    assert c["grid_cost_uah"] == round(5.0 * 2.16, 2)


def test_outage_readiness_not_enough_requires_soc():
    now = datetime(2026, 12, 18, 17, 0)
    outages = {"slots": slots_with_off(38, 46)}  # 19:00-23:00, 4 h * 0.5 kW = 2 kWh
    low = fc.compute_forecast(deye(bat_soc=25), SETTINGS, outages, {}, FLAT_500W, {}, now=now)
    o = low["outages"][0]
    assert o["label"] == "19:00–23:00"
    assert o["starts_in_min"] == 120
    assert o["need_kwh"] == 2.0
    assert o["enough"] is False               # only 1 kWh above reserve
    assert o["required_soc"] == 35            # 15% reserve + 20%
    ok = fc.compute_forecast(deye(bat_soc=80), SETTINGS, outages, {}, FLAT_500W, {}, now=now)
    assert ok["outages"][0]["enough"] is True


def test_outage_windows_span_midnight_and_skip_past():
    now = datetime(2026, 12, 18, 12, 0)
    today = slots_with_off(2, 6)               # 01:00-03:00, already past
    for i in range(44, 48):                    # 22:00-24:00
        today[i] = "off"
    tomorrow = slots_with_off(0, 4)            # 00:00-02:00
    w = fc.outage_windows({"slots": today, "tomorrow_slots": tomorrow}, now)
    assert len(w) == 1
    assert w[0]["start"] == datetime(2026, 12, 18, 22, 0)
    assert w[0]["end"] == datetime(2026, 12, 19, 2, 0)


def test_offline_inverter():
    assert fc.compute_forecast({"online": False}, SETTINGS, {}, {}, {}, {})["ok"] is False


def test_today_mix():
    mix = fc.compute_today_mix({"daily_load_kwh": 10, "daily_grid_buy_kwh": 2, "daily_bat_discharge_kwh": 3})
    assert (mix["sun_kwh"], mix["battery_kwh"], mix["grid_kwh"]) == (5.0, 3.0, 2.0)
    assert mix["offgrid_pct"] == 80.0


def test_economics_and_payback():
    rows = [
        {"day": "2026-12-18", "load_kwh": 10, "grid_buy_kwh": 2, "pv_kwh": 8},
        {"day": "2026-12-12", "load_kwh": 10, "grid_buy_kwh": 0, "pv_kwh": 9},
        {"day": "2026-01-01", "load_kwh": 10, "grid_buy_kwh": 10, "pv_kwh": 0},
    ]
    eco = fc.compute_economics(rows, {"tariff_day_uah": 5.0, "station_cost_uah": 1000}, today="2026-12-18")
    assert eco["today"]["saved_kwh"] == 8.0
    assert eco["week"]["saved_kwh"] == 18.0
    assert eco["total"]["saved_uah"] == 90.0
    pb = eco["payback"]
    assert pb["pct"] == 9.0
    assert pb["left_uah"] == 910
    assert pb["eta_days"] is None             # only 2 days of history in the last 30
    week_rows = [{"day": f"2026-12-{d:02d}", "load_kwh": 10, "grid_buy_kwh": 0, "pv_kwh": 10} for d in range(10, 19)]
    pb2 = fc.compute_economics(week_rows, {"tariff_day_uah": 5.0, "station_cost_uah": 1000}, today="2026-12-18")["payback"]
    assert pb2["rate_uah_day"] == 50.0
    assert pb2["eta_days"] == 11              # (1000 - 450) / 50


def test_settings_validation_new_keys(tmp_db):
    import pytest
    from energy_dashboard.core import db

    with pytest.raises(ValueError):
        db.validate_settings({"battery_reserve_soc": 95})
    with pytest.raises(ValueError):
        db.validate_settings({"station_cost_uah": -1})
    assert db.validate_settings({"outage_reminder_min": "30"})["outage_reminder_min"] == 30
