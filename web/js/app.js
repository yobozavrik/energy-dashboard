const $ = (id) => document.getElementById(id);

function ipTail(ip) {
  if (!ip) return "—";
  const parts = String(ip).split(".");
  return parts.length === 4 ? `.${parts[3]}` : String(ip);
}

function escHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

let activeRoute = "overview";
let lastState = null;
let weatherDetailed = null;
let weatherPeriod = "today";
let solarHours = 6;
let batHours = 6;
let gridHours = 6;

const charts = {};

function refreshIcons() {
  if (window.lucide) window.lucide.createIcons();
}

// Theme toggle
function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("energy_theme", theme);
  if (window.TGBridge) window.TGBridge.syncChrome(theme);
  const ic = $("theme-icon");
  if (ic) {
    ic.setAttribute("data-lucide", theme === "dark" ? "sun" : "moon");
    refreshIcons();
  }
  loadRouteData(activeRoute);
}
$("theme-toggle").addEventListener("click", () => {
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  applyTheme(cur === "dark" ? "light" : "dark");
});
document.documentElement.setAttribute("data-theme", localStorage.getItem("energy_theme") || "dark");

// Segmented bars helper
function initSegBar(id, count = 30) {
  const el = $(id);
  if (el) el.innerHTML = Array.from({ length: count }, () => `<div class="seg-cell"></div>`).join("");
}
["bd-seg-bat", "seg-pv1", "seg-pv2"].forEach((id) => initSegBar(id, 30));

const RING_CIRC = 289.03;
function setRingGauge(elId, pct, color) {
  const el = $(elId);
  if (!el) return;
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  el.style.strokeDashoffset = (RING_CIRC * (1 - clamped / 100)).toFixed(2);
  if (color) el.style.stroke = color;
}
function loadZoneColor(watts, maxW) {
  // 4-color gradation for 6 kW limit: green (0-2.5), yellow (2.5-4.0), orange (4.0-5.2), red (5.2-6.0+)
  const ratio = watts / Math.max(1, maxW);
  if (ratio >= 0.867) return "#f43f5e"; // red (>= 5.2 kW)
  if (ratio >= 0.667) return "#f97316"; // orange (4.0 - 5.2 kW)
  if (ratio >= 0.417) return "#eab308"; // yellow (2.5 - 4.0 kW)
  return "#10b981"; // green (0 - 2.5 kW)
}
function socZoneColor(soc) {
  if (soc < 20) return "#f43f5e";
  if (soc < 35) return "#f97316";
  if (soc < 60) return "#eab308";
  return "#10b981";
}
function gridVoltStatus(v) {
  const num = Number(v || 0);
  const diff = num - 230;
  const sign = diff >= 0 ? "+" : "";
  const devStr = `${sign}${diff.toFixed(1)} В`;
  if (num < 150) return { label: "Немає мережі", cls: "crit", devStr: "0 В" };
  if (num < 195) return { label: `Крит. низька (${devStr})`, cls: "crit", devStr };
  if (num < 207) return { label: `Просідання (${devStr})`, cls: "warn", devStr };
  if (num <= 245) return { label: `Норма (${devStr})`, cls: "ok", devStr };
  if (num <= 253) return { label: `Підвищена (${devStr})`, cls: "warn", devStr };
  return { label: `Крит. висока (${devStr})`, cls: "crit", devStr };
}

function setSegBar(id, pct, cls) {
  const cells = $(id)?.children;
  if (!cells) return;
  const n = Math.round((Math.max(0, Math.min(100, pct)) / 100) * cells.length);
  for (let i = 0; i < cells.length; i++) cells[i].className = i < n ? `seg-cell ${cls}` : "seg-cell";
}

function setStackedSegBar(id, pctA, pctB) {
  const cells = $(id)?.children;
  if (!cells) return;
  const nA = Math.round((Math.max(0, Math.min(100, pctA)) / 100) * cells.length);
  const nB = Math.round((Math.max(0, Math.min(100 - pctA, pctB)) / 100) * cells.length);
  for (let i = 0; i < cells.length; i++) {
    cells[i].className = i < nA ? "seg-cell on-indigo" : i < nA + nB ? "seg-cell on-violet" : "seg-cell";
  }
}

function wmoToLucide(desc) {
  const d = (desc || "").toLowerCase();
  if (d.includes("гроз")) return "cloud-lightning";
  if (d.includes("сніг") || d.includes("памороз") || d.includes("снег")) return "cloud-snow";
  if (d.includes("дощ") || d.includes("злив") || d.includes("мряк") || d.includes("дожд")) return "cloud-rain";
  if (d.includes("туман")) return "cloud-fog";
  if (d.includes("похмур") || d.includes("пасмур")) return "cloud";
  if (d.includes("хмар") || d.includes("облач")) return "cloud-sun";
  return "sun";
}

/* ===== Charger display names (from settings: ev_name / ev2_name) ===== */
function evName(cid) {
  const cfg = (typeof lastState !== "undefined" && lastState && lastState.settings_public) || {};
  return cid === "bmw" ? (cfg.ev2_name || "Зарядка 2") : (cfg.ev_name || "Зарядка 1");
}
function ev2Enabled() {
  const cfg = (typeof lastState !== "undefined" && lastState && lastState.settings_public) || {};
  return Boolean(cfg.ev2_enabled);
}

/* ===== Forecast, freshness, energy mix & economics (P1) ===== */
let _freshTs = 0;
let _freshOnline = false;
function renderFreshness(deye) {
  _freshTs = Number(deye?.ts || 0);
  _freshOnline = Boolean(deye?.online);
  tickFreshness();
}
function tickFreshness() {
  const el = $("pf-fresh-badge");
  if (!el) return;
  if (!_freshTs) { el.textContent = "—"; el.className = "reui-badge"; return; }
  const age = Math.max(0, Math.floor(Date.now() / 1000) - _freshTs);
  const ago = age < 60 ? `${age} с тому` : age < 3600 ? `${Math.floor(age / 60)} хв тому` : `${Math.floor(age / 3600)} год тому`;
  const live = _freshOnline && age <= 60;
  el.textContent = live ? `● Наживо · ${ago}` : `Застаріло · ${ago}`;
  el.className = `reui-badge ${live ? "ok" : age <= 300 ? "warn" : "crit"}`;
  $("ov-pf-frame")?.classList.toggle("is-stale", !live);
}
setInterval(tickFreshness, 1000);

function setText(id, txt) { const el = $(id); if (el) el.textContent = txt; }
function fmtKwh(v) { return v == null ? "—" : `${Number(v).toFixed(v >= 10 ? 1 : 2)} кВт·год`; }
function fmtW(v) { if (v == null) return "—"; return v >= 1000 ? `${(v / 1000).toFixed(2)} кВт` : `${Math.round(v)} Вт`; }
function fmtUah(v) { return v == null ? "—" : `${Math.round(Number(v)).toLocaleString("uk-UA")} грн`; }

function renderForecast(fc) {
  if (!$("fc-frame")) return;
  if (!fc || !fc.ok) {
    setText("fc-badge", fc?.reason || "Немає даних");
    $("fc-badge").className = "reui-badge warn";
    return;
  }
  const a = fc.autonomy, n = fc.night, c = fc.charge;
  const autH = a.hours_now ?? 0;
  const autCls = autH >= 6 ? "ok" : autH >= 2 ? "warn" : "crit";
  setText("fc-badge", `АКБ ${a.soc}% · резерв ${a.reserve_soc}% · доступно ${fmtKwh(a.available_kwh)}`);
  $("fc-badge").className = `reui-badge ${autCls}`;

  setText("fc-aut-now", a.text_now);
  $("fc-aut-now").className = `fc-val ${autCls}`;
  setText("fc-aut-range", `Діапазон ±15 %: ${a.range_text}`);
  setText("fc-aut-avg", a.hours_avg30 != null ? `За 30 хв (сер. ${fmtW(a.house_avg30_w)}): ${a.text_avg30}` : "За 30 хв: накопичуємо дані");
  const barPct = Math.max(0, Math.min(100, ((a.soc - a.reserve_soc) / Math.max(1, 100 - a.reserve_soc)) * 100));
  $("fc-aut-bar").style.width = `${barPct}%`;
  $("fc-aut-bar").className = autCls === "ok" ? "" : autCls;
  setText("fc-aut-note", `Дім бере ${fmtW(a.house_now_w)}${a.ev_excluded_w ? ` (без EV ${fmtW(a.ev_excluded_w)})` : ""} · сонце не враховано`);

  setText("fc-night-until", `до ${n.until}`);
  setText("fc-night-val", n.enough ? "Так" : "Ні");
  $("fc-night-val").className = `fc-val ${n.enough ? "ok" : "crit"}`;
  setText("fc-night-sub", `Потрібно ~${fmtKwh(n.need_kwh)} · є ${fmtKwh(n.available_kwh)}`);
  const margin = n.margin_kwh >= 0 ? `запас ${fmtKwh(n.margin_kwh)}` : `бракує ${fmtKwh(-n.margin_kwh)}`;
  const basis = n.profile_hours >= 12 ? `профіль споживання за ${n.profile_days} днів` : "профіль ще накопичується — за поточним навантаженням";
  setText("fc-night-note", `${margin} · ${basis}${n.daytime_note ? " · вдень сонце ще додасть" : ""}`);

  if (c.full) {
    setText("fc-chg-now", "Заряджено");
    $("fc-chg-now").className = "fc-val ok";
    setText("fc-chg-avg", "АКБ 100 %");
    setText("fc-chg-grid", "—");
  } else {
    setText("fc-chg-now", c.charging_now_w ? c.eta_now : "Не заряджається");
    $("fc-chg-now").className = `fc-val ${c.charging_now_w ? "ok" : ""}`;
    setText("fc-chg-avg", c.charging_now_w ? `Зараз ${fmtW(c.charging_now_w)} · за 30 хв: ${c.eta_avg30}` : `За 30 хв: ${c.eta_avg30}`);
    setText("fc-chg-grid", c.grid_power_w ? `Від мережі (${c.grid_charge_a} А ≈ ${fmtW(c.grid_power_w)}): ${c.eta_grid}${c.done_at_grid ? `, до ${c.done_at_grid}` : ""}` : "Від мережі: немає даних TOU");
  }
  setText("fc-chg-note", c.full ? "—" : `Потрібно ${fmtKwh(c.need_kwh)} · від мережі ≈ ${fmtUah(c.grid_cost_uah)} (${c.tariff_zone}, ${c.tariff_now_uah} грн/кВт·год)`);

  const headPct = fc.max_power_w ? Math.min(100, (fc.load_w / fc.max_power_w) * 100) : 0;
  setText("fc-head-val", `+${fmtW(fc.headroom_w)}`);
  $("fc-head-val").className = `fc-val ${headPct >= 90 ? "crit" : headPct >= 70 ? "warn" : "ok"}`;
  setText("fc-head-sub", `Навантаження ${fmtW(fc.load_w)} з ${fmtW(fc.max_power_w)}`);
  $("fc-head-bar").style.width = `${headPct}%`;
  $("fc-head-bar").className = headPct >= 90 ? "crit" : headPct >= 70 ? "warn" : "";

  const list = $("fc-out-list");
  const outs = fc.outages || [];
  if (!outs.length) {
    list.innerHTML = `<li class="muted">Відключень за графіком попереду немає</li>`;
  } else {
    list.innerHTML = outs.map((o) => {
      const cls = o.enough ? "ok" : "crit";
      const when = o.ongoing ? "зараз" : o.starts_in_min < 60 ? `через ${o.starts_in_min} хв` : o.day;
      const kind = o.kind === "maybe" ? " (можливе)" : "";
      const msg = o.enough
        ? `Вистачить: потрібно ~${o.need_kwh} кВт·год, є ${o.available_kwh}`
        : `Може не вистачити: потрібно ~${o.need_kwh} кВт·год, є ${o.available_kwh} → зарядіть до ${o.required_soc}%`;
      return `<li><span class="reui-badge ${cls}">${o.enough ? "✓" : "⚠"}</span>`
        + `<span class="fc-out-when">${escHtml(o.label)} · ${escHtml(when)}${kind}</span>`
        + `<span class="fc-out-msg">${escHtml(o.duration_text)} · ${escHtml(msg)}</span></li>`;
    }).join("");
  }
}

function renderEnergyMix(mix) {
  const bar = $("eco-mix-bar");
  if (!bar) return;
  if (!mix || !mix.ok) {
    setText("eco-offgrid-badge", "Немає даних");
    setText("eco-mix-legend", "Дані з'являться після першого споживання за добу");
    return;
  }
  const [s, b, g] = bar.children;
  s.style.width = `${mix.sun_pct}%`;
  b.style.width = `${mix.battery_pct}%`;
  g.style.width = `${mix.grid_pct}%`;
  setText("eco-offgrid-badge", `Без мережі сьогодні: ${Math.round(mix.offgrid_pct)} %`);
  $("eco-offgrid-badge").className = `reui-badge ${mix.offgrid_pct >= 70 ? "ok" : mix.offgrid_pct >= 30 ? "warn" : ""}`;
  $("eco-mix-legend").innerHTML =
    `<span><i class="mix-sun"></i>Сонце ${escHtml(mix.sun_kwh)} кВт·год · ${escHtml(Math.round(mix.sun_pct))}%</span>`
    + `<span><i class="mix-bat"></i>АКБ ${escHtml(mix.battery_kwh)} · ${escHtml(Math.round(mix.battery_pct))}%</span>`
    + `<span><i class="mix-grid"></i>Мережа ${escHtml(mix.grid_kwh)} · ${escHtml(Math.round(mix.grid_pct))}%</span>`
    + `<span>Дім усього ${escHtml(mix.load_kwh)} кВт·год</span>`;
}

let _ecoLoadedAt = 0;
async function loadEconomics(force = false) {
  if (!$("eco-frame")) return;
  if (!force && Date.now() - _ecoLoadedAt < 300000) return;
  _ecoLoadedAt = Date.now();
  try {
    const r = await fetch("/api/economics", { credentials: "same-origin" });
    if (!r.ok) return;
    const e = await r.json();
    const put = (key, p) => {
      setText(`eco-${key}`, fmtUah(p.saved_uah));
      setText(`eco-${key}-k`, `${p.saved_kwh} кВт·год не куплено`);
    };
    put("today", e.today); put("week", e.week); put("month", e.month); put("year", e.year);
    const pb = e.payback || {};
    if (pb.enabled) {
      const etaTxt = (d) => (d >= 365 ? `≈ ${(d / 365).toFixed(1)} р.` : `≈ ${d} дн.`);
      const eta = pb.eta_days === 0 ? "окупилась 🎉" : pb.eta_days ? `${etaTxt(pb.eta_days)} (до ${pb.eta_date})` : `темп оцінимо після 7 днів даних (зараз ${pb.history_days})`;
      setText("eco-payback", `Окупність: ${pb.pct}% (${fmtUah(pb.returned_uah)} з ${fmtUah(pb.station_cost_uah)}) · залишилось ${eta}`);
    } else {
      setText("eco-payback", "Окупність: вкажіть вартість станції в Налаштуваннях");
    }
    setText("eco-note", `за денним тарифом ${e.tariff_uah} грн/кВт·год${e.since ? ` · дані з ${e.since}` : ""}`);
  } catch (_) { /* offline: keep previous values */ }
}
setInterval(() => loadEconomics(false), 60000);

function fmtTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
}
function fmtDateTime(ts) {
  return ts ? new Date(ts * 1000).toLocaleString("uk-UA", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
}
function fmtDur(sec) {
  if (!sec || sec <= 0) return "—";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return h > 0 ? `${h}г ${m}хв` : `${m} хв`;
}

// Hash-based Drill-Down Router (supports browser Back/Forward)
const VALID_ROUTES = ["overview", "solar", "battery", "grid", "ev", "weather", "outages", "history", "alerts", "settings"];

let activeSolarTab = "pv";

function switchSolarTab(tab) {
  if (!["pv", "config", "manual"].includes(tab)) tab = "pv";
  activeSolarTab = tab;
  document.querySelectorAll("[data-solar-tab]").forEach((b) => b.classList.toggle("active", b.dataset.solarTab === tab));
  const elPv = $("solar-sub-pv");
  const elCfg = $("inv-sub-config");
  const elMan = $("inv-sub-manual");
  if (elPv) elPv.style.display = tab === "pv" ? "block" : "none";
  if (elCfg) elCfg.style.display = tab === "config" ? "block" : "none";
  if (elMan) elMan.style.display = tab === "manual" ? "block" : "none";
  const pCtrl = $("solar-period-ctrl");
  const roBadge = $("solar-ro-badge");
  if (pCtrl) pCtrl.style.display = tab === "pv" ? "inline-flex" : "none";
  if (roBadge) roBadge.style.display = tab === "config" ? "inline-flex" : "none";

  if (tab === "pv") loadSolarCharts();
  if (tab === "config") loadInverterConfig();
  if (tab === "manual" && window.renderDeyeManual) window.renderDeyeManual();
  refreshIcons();
}

function navigate(route, pushHash = true, solarSubTab = null) {
  // Backward-compatible route alias: #inverter -> #solar (Настройки и TOU)
  if (route === "inverter") {
    route = "solar";
    solarSubTab = solarSubTab || "config";
  }
  if (!VALID_ROUTES.includes(route)) route = "overview";
  activeRoute = route;
  if (pushHash && location.hash !== `#${route}`) location.hash = `#${route}`;

  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  const target = $(`view-${route}`);
  if (target) target.classList.add("active");

  document.querySelectorAll(".tabs .tab").forEach((t) => {
    const r = t.dataset.route;
    const isActive = r === route || (r === "overview" && !["history", "alerts", "settings"].includes(route));
    t.classList.toggle("active", isActive);
  });

  if (route === "solar") {
    switchSolarTab(solarSubTab || "pv");
  } else {
    loadRouteData(route);
  }
  if (window.TGBridge) window.TGBridge.onRouteChange(route);
  window.scrollTo({ top: 0, behavior: "instant" });
  refreshIcons();
}
window.navigate = navigate;

document.addEventListener("click", (e) => {
  const sTab = e.target.closest("#view-solar [data-solar-tab]");
  if (sTab && !sTab.dataset.route) {
    e.preventDefault();
    switchSolarTab(sTab.dataset.solarTab);
    return;
  }
  const el = e.target.closest("[data-route]");
  if (el) {
    e.preventDefault();
    navigate(el.dataset.route, true, el.dataset.solarTab || null);
  }
});
// Keyboard access for non-button clickable cards (div[data-route])
function enhanceClickableCards(root = document) {
  root.querySelectorAll("[data-route]:not(button):not(a)").forEach((el) => {
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "0");
    if (!el.hasAttribute("role")) el.setAttribute("role", "link");
  });
}
enhanceClickableCards();
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const el = e.target.closest && e.target.closest("[data-route]:not(button):not(a)");
  if (!el || el !== e.target) return;
  e.preventDefault();
  navigate(el.dataset.route, true, el.dataset.solarTab || null);
});
window.addEventListener("hashchange", () => {
  const r = (location.hash || "#overview").slice(1);
  if (r !== activeRoute) navigate(r, false);
});

// Period buttons inside drill-down views
document.querySelectorAll("[data-solar-h]").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("[data-solar-h]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    solarHours = Number(b.dataset.solarH);
    loadSolarCharts();
  })
);
document.querySelectorAll("[data-bat-h]").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("[data-bat-h]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    batHours = Number(b.dataset.batH);
    loadBatteryChart();
  })
);
document.querySelectorAll("[data-grid-h]").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("[data-grid-h]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    gridHours = Number(b.dataset.gridH);
    loadGridCharts();
  })
);
document.querySelectorAll("[data-w-period]").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("[data-w-period]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    weatherPeriod = b.dataset.wPeriod;
    renderWeatherDetail();
  })
);

function loadRouteData(route) {
  if (route === "solar") loadSolarCharts();
  if (route === "weather") loadWeatherDetail();
  if (route === "inverter") loadInverterConfig();
  if (route === "battery") loadBatteryChart();
  if (route === "grid") loadGridCharts();
  if (route === "ev") { loadEvSessions(); refreshEvTimers(); }
  if (route === "outages") loadOutagesDetail();
  if (route === "history") loadHistorySummary();
  if (route === "alerts") loadAlertsHistory();
  if (route === "settings") loadSettings();
}

// Render Live State (updates Overview + live KPIs inside all detail views)
let selectedEvId = localStorage.getItem("ev_selected_charger") || "ford";

function getActiveEv(state) {
  const s = state || lastState || {};
  if (s.ev_chargers && s.ev_chargers[selectedEvId]) return s.ev_chargers[selectedEvId];
  return s.ev || {};
}

function renderState(state) {
  lastState = state;
  const deye = state.deye || {};
  const chargers = state.ev_chargers || {};
  const evFord = chargers.ford || state.ev || {};
  const evBmw = chargers.bmw || {};
  const ev = getActiveEv(state);
  const w = state.weather || {};
  const cfg = state.settings_public || {};
  const alerts = state.alerts || [];
  renderHostHealth(state.host);

  $("clock-sub").textContent = `Оновлено ${fmtTime(state.ts)}`;
  renderFreshness(deye);
  if (w.city) document.querySelectorAll(".w-city").forEach((n) => { n.textContent = w.city; });
  renderForecast(state.forecast);
  renderEnergyMix(state.energy_mix);
  const fordIpOct = ipTail(evFord.ip || cfg.ev_ip);
  const bmwIpOct = ipTail(evBmw.ip || cfg.ev2_ip);
  if ($("pill-deye-ip")) $("pill-deye-ip").textContent = ipTail(deye.ip || cfg.deye_ip);
  if ($("inv-ip-port")) $("inv-ip-port").textContent = cfg.deye_ip ? `${cfg.deye_ip}:${cfg.deye_port || 8899}` : "—";
  if ($("hist-ev-ip")) $("hist-ev-ip").textContent = cfg.ev_ip || "—";
  $("pill-deye").className = `pill ${deye.online ? "online" : "offline"}`;
  $("pill-ev").className = `pill ${(evFord.online || evBmw.online) ? "online" : "offline"}`;
  if ($("pill-ev-lbl") && $("pill-ev-ip")) {
    if (evFord.online && evBmw.online) {
      const fChg = Number(evFord.power_w || 0) >= 100;
      const bChg = Number(evBmw.power_w || 0) >= 100;
      $("pill-ev-lbl").textContent = bChg && !fChg ? evName("bmw") : (fChg && !bChg ? evName("ford") : `${evName("ford")} · ${evName("bmw")}`);
      $("pill-ev-ip").textContent = bChg && !fChg ? bmwIpOct : (fChg && !bChg ? fordIpOct : `${fordIpOct}/${bmwIpOct}`);
    } else if (evBmw.online) {
      $("pill-ev-lbl").textContent = evName("bmw");
      $("pill-ev-ip").textContent = bmwIpOct;
    } else if (evFord.online) {
      $("pill-ev-lbl").textContent = evName("ford");
      $("pill-ev-ip").textContent = fordIpOct;
    } else {
      $("pill-ev-lbl").textContent = "EV офлайн";
      $("pill-ev-ip").textContent = `${fordIpOct}/${bmwIpOct}`;
    }
  }
  if ($("ev-tab-ford")) {
    $("ev-tab-ford").textContent = evFord.online && Number(evFord.power_w || 0) >= 100
      ? `🔌 ${evName("ford")} · ${(Number(evFord.power_kw || 0)).toFixed(1)} кВт`
      : `🔌 ${evName("ford")}${evFord.online ? "" : " (офл.)"}`;
    $("ev-tab-ford").classList.toggle("active", selectedEvId === "ford");
  }
  if ($("ev-tab-bmw")) {
    $("ev-tab-bmw").textContent = evBmw.online && Number(evBmw.power_w || 0) >= 100
      ? `🔌 ${evName("bmw")} · ${(Number(evBmw.power_kw || 0)).toFixed(1)} кВт`
      : `🔌 ${evName("bmw")}${evBmw.online ? "" : " (офл.)"}`;
    $("ev-tab-bmw").classList.toggle("active", selectedEvId === "bmw");
    $("ev-tab-bmw").hidden = !ev2Enabled();
  }

  const cnt = $("alert-count");
  cnt.textContent = alerts.length;
  cnt.className = alerts.length ? "badge" : "badge zero";

  $("alert-banners").innerHTML = alerts
    .map(
      (a) => `<div class="alert-banner ${escHtml(a.level)}">
        <div><strong>${escHtml(a.title)}</strong> — ${escHtml(a.message)}</div>
        <span class="mono">${fmtTime(a.ts)}</span>
      </div>`
    )
    .join("");

  if (window.PowerFlow) {
    window.PowerFlow.update(state, gridVoltStatus);
  }

  if (deye.online) {
    const soc = Number(deye.bat_soc || 0);
    const batW = Number(deye.bat_w || 0);
    const batSign = batW < -20 ? "Заряд" : batW > 20 ? "Розряд" : "Очікування";
    const loadW = Number(deye.load_w || 0);
    const pv1 = Number(deye.pv1_w || 0);
    const pv2 = Number(deye.pv2_w || 0);
    const pvTot = Number(deye.pv_total_w || 0);

    // Detail: Solar PV
    $("sol-now").textContent = pvTot;
    $("sol-day").textContent = deye.daily_pv_kwh ?? 0;
    $("sol-total").textContent = deye.total_pv_kwh ?? 0;
    $("sol-dc-temp").textContent = `${deye.dc_temp ?? "—"} °C`;
    $("sol-pv1-w").textContent = `${pv1} Вт`;
    $("sol-pv1-v").textContent = `${deye.pv1_v ?? 0} В`;
    $("sol-pv1-a").textContent = `${deye.pv1_a ?? 0} А`;
    $("sol-pv2-w").textContent = `${pv2} Вт`;
    $("sol-pv2-v").textContent = `${deye.pv2_v ?? 0} В`;
    $("sol-pv2-a").textContent = `${deye.pv2_a ?? 0} А`;
    const s1 = pvTot > 0 ? Math.round((pv1 / pvTot) * 100) : 0;
    const s2 = pvTot > 0 ? 100 - s1 : 0;
    $("sol-pv1-share").textContent = `${s1}%`;
    $("sol-pv2-share").textContent = `${s2}%`;
    setSegBar("seg-pv1", Math.min(100, (pv1 / 3900) * 100), "on-amber");
    setSegBar("seg-pv2", Math.min(100, (pv2 / 3900) * 100), "on-emerald");

    // Detail: Battery
    $("bd-soc").textContent = soc;
    $("bd-eta").textContent = deye.bat_eta_text || "—";
    $("bd-state").textContent = batSign;
    $("bd-w").textContent = `${batW > 0 ? "+" : ""}${batW}`;
    $("bd-v").textContent = `${deye.bat_v ?? "—"} В`;
    $("bd-a").textContent = `${deye.bat_a ?? "—"} А`;
    $("bd-chg-day").textContent = deye.daily_bat_charge_kwh ?? 0;
    $("bd-dis-day").textContent = `${deye.daily_bat_discharge_kwh ?? 0} кВт·год`;
    $("bd-temp").textContent = deye.bat_temp ?? "—";
    $("bd-seg-label").textContent = `${soc}% (${deye.bat_v ?? "—"} В)`;
    setSegBar("bd-seg-bat", soc, soc <= 20 ? "on-rose" : soc <= 50 ? "on-amber" : "on-emerald");

    // Detail: Grid
    $("gd-load-w").textContent = loadW;
    $("gd-load-day").textContent = `${deye.daily_load_kwh ?? 0} кВт·год`;
    $("gd-grid-w").textContent = deye.grid_w ?? 0;
    $("gd-buy-day").textContent = `${deye.daily_grid_buy_kwh ?? 0} кВт·год`;
    $("gd-v").textContent = deye.grid_v ?? "—";
    const vsGd = gridVoltStatus(deye.grid_v);
    $("gd-v-badge").textContent = vsGd.label.split(" ")[0];
    $("gd-v-badge").className = `reui-badge ${vsGd.cls}`;
    const pctDev = (((Number(deye.grid_v || 230) - 230) / 230) * 100).toFixed(1);
    $("gd-v-dev").textContent = `${vsGd.devStr} (${pctDev > 0 ? "+" : ""}${pctDev}%)`;
    $("gd-sell-day").textContent = deye.daily_grid_sell_kwh ?? 0;
    $("gd-volt-text").textContent = `${deye.grid_v ?? "—"} В · ${vsGd.label}`;
    const vPct = Math.max(0, Math.min(100, ((Number(deye.grid_v || 220) - 180) / 80) * 100));
    $("gd-volt-marker").style.left = `${vPct}%`;

    // Detail: Inverter temps
    $("inv-t-ac").textContent = `${deye.inv_temp ?? "—"} °C`;
    $("inv-t-dc").textContent = `${deye.dc_temp ?? "—"} °C`;
  }

  // Detail: EV (selected charger slot)
  const evTitle = ev.name || evName(selectedEvId);
  const evIp = ev.ip || (selectedEvId === "bmw" ? cfg.ev2_ip : cfg.ev_ip) || "—";
  const evPort = (selectedEvId === "bmw" ? cfg.ev2_port : cfg.ev_port) || 6668;
  if ($("ev-view-title")) $("ev-view-title").textContent = evTitle;
  if ($("ev-ip-footer")) $("ev-ip-footer").textContent = `${evIp}:${evPort}`;
  if ($("ev-ctrl-title")) $("ev-ctrl-title").textContent = `Пульт керування · ${evTitle}`;
  if ($("ev-ctrl-desc")) $("ev-ctrl-desc").textContent = `Локальна команда Tuya (${evIp}:${evPort})`;
  $("evd-status").textContent = ev.status_label || "Офлайн";
  $("evd-mode").textContent = ev.tuya_configured
    ? `Tuya Local${ev.temp_c !== null && ev.temp_c !== undefined ? ` · ${ev.temp_c}°C` : ""}`
    : "Автодетектор";
  $("evd-kw").textContent = (ev.power_kw ?? 0).toFixed(2);
  const limStr = ev.set_current_a ? ` (ліміт ${ev.set_current_a} А)` : "";
  $("evd-av").textContent = ev.voltage_v
    ? `${ev.current_a} А · ${ev.voltage_v} В${limStr}`
    : `${ev.current_a ?? 0} А${limStr}`;
  $("evd-dur").textContent = fmtDur(ev.session_duration_sec);
  $("evd-kwh").textContent = (ev.session_kwh ?? 0).toFixed(2);
  $("evd-cost").textContent = ev.total_kwh != null
    ? `${(ev.session_cost_uah ?? 0).toFixed(2)} грн · усього ${ev.total_kwh} кВт·год`
    : `${(ev.session_cost_uah ?? 0).toFixed(2)} грн`;
  $("evd-tuya-st").textContent = ev.tuya_configured
    ? (ev.fault_code ? `Помилка #${ev.fault_code}` : `Підключено ✓ (v${ev.fw_version || "3.5"})`)
    : "Очікує ключ";

  const swBadge = $("ev-switch-badge");
  const pBtn = $("btn-ev-power-main");
  const pLbl = $("ev-power-btn-lbl");
  if (swBadge) {
    if (!ev.online) {
      swBadge.textContent = "Немає в мережі";
      swBadge.className = "reui-badge";
    } else if (!ev.tuya_configured) {
      swBadge.textContent = "Потрібен Tuya ключ";
      swBadge.className = "reui-badge warn";
    } else if (ev.switch_state === true) {
      swBadge.textContent = "Живлення: УВІМК";
      swBadge.className = "reui-badge ok";
    } else if (ev.deferred_until_100 === true) {
      swBadge.textContent = "У черзі (100% Deye)";
      swBadge.className = "reui-badge warn";
    } else if (ev.switch_state === false) {
      swBadge.textContent = "Живлення: ВИМК";
      swBadge.className = "reui-badge crit";
    } else {
      swBadge.textContent = "У мережі";
      swBadge.className = "reui-badge ok";
    }
  }
  if (pBtn && pLbl) {
    const isOn = ev.switch_state === true;
    const isWait = !isOn && ev.deferred_until_100 === true;
    pBtn.dataset.nextAction = (isOn || isWait) ? "off" : "on";
    pBtn.classList.toggle("is-on", isOn);
    pBtn.classList.toggle("is-wait", isWait);
    pBtn.classList.toggle("is-off", !isOn && !isWait);
    if (isOn) {
      pLbl.textContent = "Зупинити зарядку";
    } else if (isWait) {
      const socTxt = deye.bat_soc != null ? ` (${deye.bat_soc}%)` : "";
      pLbl.textContent = `⏳ Очікує 100% Deye${socTxt} · Скасувати`;
    } else {
      pLbl.textContent = "Увімкнути зарядку";
    }
  }
  const gChk = $("chk-ev-guard-100");
  const gSub = $("ev-guard-sub");
  const gQueue = $("ev-guard-queue");
  const gQueueTxt = $("ev-guard-queue-txt");
  if (gChk && typeof ev.guard_wait_deye_100 === "boolean") {
    gChk.checked = ev.guard_wait_deye_100;
  }
  if (gSub) {
    if (ev.guard_wait_deye_100 === false) {
      gSub.textContent = `Захист вимкнено — ${evTitle} може вмикатись до 100% АКБ Deye`;
    } else if (ev.guard_reason) {
      gSub.textContent = `Активний захист (24 А) · зараз: ${ev.guard_reason}`;
    } else {
      gSub.textContent = `АКБ Deye 100% · запуск ${evTitle} безпечний ✓`;
    }
  }
  if (gQueue) {
    const isDef = Boolean(ev.deferred_until_100);
    gQueue.classList.toggle("hidden", !isDef);
    if (isDef && gQueueTxt) {
      gQueueTxt.textContent = `⏳ Очікує 100% АКБ Deye (${ev.guard_reason || "зарядка батареї"}) — автозапуск у черзі`;
    }
  }
  if (ev.set_current_a) {
    evSavedAmps = Number(ev.set_current_a);
    if (!evAmpsDirty) {
      updateFordAmpUI(evSavedAmps, false);
    } else {
      updateFordDeyeBudget(evSelectedAmps);
    }
  } else {
    evSavedAmps = 0;
    if (!evAmpsDirty) {
      document.querySelectorAll("#ev-amps-presets [data-ev-amp]").forEach((b) => b.classList.remove("active"));
      if ($("ev-amps-live")) $("ev-amps-live").textContent = "— А";
    }
    updateFordDeyeBudget(evSelectedAmps);
  }
  if (Array.isArray(ev.timers)) {
    renderEvTimers(ev.timers);
  }

  // Overview Card 6: Weather + Solar link
  if (w.ok) {
    const ic = wmoToLucide(w.desc);
    $("ov-w-ic").innerHTML = `<i data-lucide="${ic}"></i>`;
    $("ov-w-temp").textContent = `${w.temp_c > 0 ? "+" : ""}${w.temp_c}°`;
    $("ov-w-desc").textContent = w.desc || "";
    $("ov-w-rad").textContent = `${w.solar_wm2} Вт/м²`;
    $("ov-w-wind").textContent = `${w.wind_ms} м/с · ${w.cloud_cover}%`;
    $("ov-w-sun").textContent = `${w.sunrise} — ${w.sunset}`;
    $("sol-rad-now").textContent = `${w.solar_wm2} Вт/м²`;
    $("sol-cloud").textContent = w.cloud_cover ?? "—";
    $("sol-sun-hrs").textContent = `${w.sunrise} — ${w.sunset}`;
    refreshIcons();
  }

  // Overview Card 7: Power Outages (Chernivtsi)
  const out = state.outages || {};
  if (out.group_id) {
    $("ov-out-grp").textContent = `Група ${out.group_id}`;
    const ob = $("ov-out-badge");
    ob.textContent = out.status_text || "—";
    ob.className = `reui-badge ${out.current_state === "off" ? "crit" : out.current_state === "maybe" ? "warn" : "ok"}`;
    const chgBadge = $("ov-out-changed-badge");
    if (chgBadge) {
      const lc = out.latest_change;
      if (lc && (Math.floor(Date.now() / 1000) - Number(lc.ts || 0)) <= 43200) {
        chgBadge.classList.remove("hidden");
        const tStr = fmtTime(lc.ts).slice(0, 5);
        chgBadge.textContent = lc.change_type === "updated" ? `⚡ Змінено о ${tStr}` : `🆕 Завтра (${tStr})`;
      } else {
        chgBadge.classList.add("hidden");
      }
    }
    $("ov-out-next").textContent = out.next_text || "—";
    $("ov-out-plan").textContent = `${out.planned_off_hours ?? 0} год`;
    $("ov-out-fact").textContent = `${out.today_actual_count ?? 0} відкл. (${out.today_actual_min ?? 0} хв)`;
    renderOutageStrip("ov-out-strip", out.slots || [], out.current_slot, out.today_changed_indices || []);

    const tmEl = $("ov-out-tomorrow");
    if (tmEl) {
      if (out.tomorrow_available) {
        const rngs = (out.tomorrow_ranges || []).map(escHtml).join(", ");
        tmEl.innerHTML = `<strong>Завтра (${escHtml(out.tomorrow_date || "")}):</strong> ${escHtml(out.tomorrow_off_hours ?? 0)} год відкл.${rngs ? ` · <span class="mono">${rngs}</span>` : " · без відключень"}`;
      } else {
        tmEl.innerHTML = `<span class="muted">Завтра (${escHtml(out.tomorrow_date || "")}): ще не опубліковано (перевірка кожні 2 хв)</span>`;
      }
    }
  }

  // Auto-refresh Outages view live whenever grid_online or oblenergo data changes
  const curGridOnline = deye.online ? Boolean(deye.grid_online) : null;
  const gridChanged = curGridOnline !== null && window._lastGridOnline !== undefined && window._lastGridOnline !== curGridOnline;
  const outKey = `${out.fetched_at || 0}|${out.updated_label || ""}|${out.date || ""}|${out.latest_change?.id || 0}`;
  const outChanged = window._lastOutagesKey !== undefined && window._lastOutagesKey !== outKey;
  if (activeRoute === "outages") {
    if ($("outd-status")) $("outd-status").textContent = out.status_text || "—";
    if ($("outd-next")) $("outd-next").textContent = out.next_text || "—";
    if ($("outd-fact-min")) $("outd-fact-min").textContent = out.today_actual_min ?? 0;
    if ($("outd-fact-cnt")) $("outd-fact-cnt").textContent = out.today_actual_count ?? 0;
    if (gridChanged || outChanged) loadOutagesDetail(false);
  }
  if (curGridOnline !== null) window._lastGridOnline = curGridOnline;
  if (out.group_id) window._lastOutagesKey = outKey;
}

function renderOutageStrip(elId, slots, curSlot, changedIndices = []) {
  const el = $(elId);
  if (!el) return;
  const chgSet = new Set(changedIndices || []);
  const arr = slots.length === 48 ? slots : Array(48).fill("nodata");
  el.innerHTML = arr
    .map((st, i) => {
      const h = Math.floor(i / 2);
      const m = i % 2 ? "30" : "00";
      const label = st === "on" ? "Світло є" : st === "off" ? "Відключення" : st === "maybe" ? "Можл. заживлення" : "Немає даних";
      const chgCls = chgSet.has(i) ? " changed" : "";
      const chgNote = chgSet.has(i) ? " · ЗМІНЕНО" : "";
      return `<div class="os-cell ${st}${i === curSlot ? " now" : ""}${chgCls}" title="${String(h).padStart(2, "0")}:${m} — ${label}${chgNote}"></div>`;
    })
    .join("");
}

async function loadOutagesDetail(forceRefresh = false) {
  const btn = $("btn-outage-refresh");
  const btnSpan = btn?.querySelector("span");
  if (forceRefresh && btn) {
    btn.disabled = true;
    if (btnSpan) btnSpan.textContent = "Оновлення...";
  }
  let res = null;
  try {
    res = await fetch(`/api/outages${forceRefresh ? "?refresh=true" : ""}`, { cache: "no-store" }).then((r) => r.json());
  } catch (err) {
    if (btn && forceRefresh) {
      btn.disabled = false;
      if (btnSpan) btnSpan.textContent = "Оновити";
    }
    return;
  }
  if (btn && forceRefresh) {
    btn.disabled = false;
    if (btnSpan) btnSpan.textContent = "Оновити";
  }
  if (!res) return;
  window._lastOutagesKey = `${res.fetched_at || 0}|${res.updated_label || ""}|${res.date || ""}|${res.latest_change?.id || 0}`;
  const sel = $("outage-group-select");
  if (sel && res.group_id) sel.value = String(res.group_id);
  $("outd-status").textContent = res.status_text || "—";
  $("outd-date").textContent = res.date || "—";
  $("outd-upd").textContent = res.updated_label ? `Оновл.: ${res.updated_label}` : "";
  $("outd-next").textContent = res.next_text || "—";
  $("outd-plan-h").textContent = res.planned_off_hours ?? 0;
  $("outd-maybe-h").textContent = `${res.planned_maybe_hours ?? 0} год`;
  const ta = res.today_actual || {};
  $("outd-fact-min").textContent = ta.minutes ?? 0;
  $("outd-fact-cnt").textContent = ta.count ?? 0;

  // Change banner
  const banner = $("outd-change-banner");
  if (banner) {
    const lc = res.latest_change;
    if (lc) {
      banner.classList.remove("hidden");
      const verb = lc.change_type === "updated" ? "Графік ЗМІНЕНО Обленерго" : "Опубліковано новий графік";
      banner.innerHTML = `<strong>⚡ ${verb}</strong> (на ${escHtml(lc.date)}, виявлено ${escHtml(fmtDateTime(lc.ts))}): <span>${escHtml(lc.summary)}</span>`;
    } else {
      banner.classList.add("hidden");
    }
  }

  renderOutageStrip("outd-plan-strip", res.slots || [], res.current_slot, res.today_changed_indices || []);
  renderOutageStrip("outd-fact-strip", res.actual_slots || [], res.current_slot);

  if ($("outd-main-fresh")) {
    const sitePart = res.updated_label ? `станом на ${res.updated_label}` : (res.date || "—");
    const pollPart = res.fetched_at ? ` · перевірено ${fmtTime(res.fetched_at).slice(0, 5)}` : "";
    $("outd-main-fresh").textContent = `${sitePart}${pollPart}`;
  }
  const syncBadge = $("outd-sync-badge");
  if (syncBadge) {
    if (res.fetch_error) {
      syncBadge.className = "reui-badge warn";
      syncBadge.textContent = res.ok ? "Помилка оновлення (кеш)" : "Обленерго недоступне";
      syncBadge.title = res.fetch_error;
    } else if (res.ok) {
      syncBadge.className = "reui-badge ok";
      syncBadge.textContent = res.updated_label ? `Сайт: ${res.updated_label}` : "Актуально";
      syncBadge.title = res.fetched_at ? `Останнє опитування: ${fmtDateTime(res.fetched_at)}` : "";
    } else {
      syncBadge.className = "reui-badge";
      syncBadge.textContent = "Очікування даних";
      syncBadge.title = "";
    }
  }

  // Tomorrow schedule card
  if ($("outd-tm-date")) $("outd-tm-date").textContent = res.tomorrow_date || "—";
  const tmBadge = $("outd-tm-badge");
  const tmBody = $("outd-tm-body");
  const tmEmpty = $("outd-tm-empty");
  if (res.tomorrow_available) {
    if (tmBadge) {
      tmBadge.className = `reui-badge ${(res.tomorrow_off_hours || 0) > 0 ? "crit" : "ok"}`;
      tmBadge.textContent = `${res.tomorrow_off_hours ?? 0} год без світла`;
    }
    if (tmBody) tmBody.classList.remove("hidden");
    if (tmEmpty) tmEmpty.classList.add("hidden");
    renderOutageStrip("outd-tm-strip", res.tomorrow_slots || [], -1, res.tomorrow_changed_indices || []);
    const tmR = $("outd-tm-ranges");
    if (tmR) {
      const rngs = res.tomorrow_ranges || [];
      tmR.innerHTML = rngs.length
        ? `<span class="muted">Відключення завтра:</span> ${rngs.map((x) => `<span class="reui-badge crit mono">${x}</span>`).join(" ")}`
        : `<span class="reui-badge ok">Завтра відключень за графіком немає</span>`;
    }
  } else {
    if (tmBadge) {
      tmBadge.className = "reui-badge";
      tmBadge.textContent = "Ще не опубліковано";
    }
    if (tmBody) tmBody.classList.add("hidden");
    if (tmEmpty) tmEmpty.classList.remove("hidden");
  }

  // Schedule changes history table
  const chgBody = $("outd-changes-body");
  if (chgBody) {
    const chgs = res.schedule_changes || [];
    chgBody.innerHTML = chgs.length
      ? chgs
          .map(
            (c) => `<tr>
              <td class="mono">${fmtDateTime(c.ts)}</td>
              <td class="mono">${c.date}</td>
              <td><span class="reui-badge ${c.change_type === "updated" ? "warn" : "ok"}">${c.change_type === "updated" ? "Змінено" : "Опубліковано"}</span></td>
              <td>${c.summary}</td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="muted">Змін графіка поки не зафіксовано. Щойно Обленерго змінить слоти або опублікує завтра — запис з'явиться тут і надійде Push у Telegram.</td></tr>`;
  }

  const hist = res.history || [];
  $("outd-history-body").innerHTML = hist.length
    ? hist
        .map(
          (o) => `<tr>
            <td>${o.id}</td>
            <td>${fmtDateTime(o.started_at)}</td>
            <td>${o.ended_at ? fmtDateTime(o.ended_at) : "Триває зараз"}</td>
            <td><strong>${fmtDur(o.duration_sec)}</strong></td>
            <td>${o.start_soc ?? "—"}% → ${o.min_soc ?? "—"}% → ${o.end_soc ?? "—"}%</td>
            <td>${Math.round(o.avg_load_w || 0)} Вт</td>
            <td><span class="reui-badge ${o.status === "finished" ? "ok" : "crit"}">${o.status === "finished" ? "Завершено" : "Відключено"}</span></td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="muted">Фактичних відключень поки не зафіксовано.</td></tr>`;
}

$("outage-group-select")?.addEventListener("change", async (e) => {
  const grp = Number(e.target.value);
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ outage_group: grp }),
  });
  await loadOutagesDetail(false);
});
$("btn-outage-refresh")?.addEventListener("click", () => loadOutagesDetail(true));

// Chart.js theme helper
function baseChartOpts() {
  const isLight = document.documentElement.getAttribute("data-theme") === "light";
  const tick = isLight ? "#71717a" : "#a1a1aa";
  const grid = isLight ? "rgba(9,9,11,0.06)" : "rgba(255,255,255,0.06)";
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: "index", intersect: false },
    plugins: { legend: { labels: { color: tick, boxWidth: 10, usePointStyle: true, font: { family: "Inter", size: 11 } } } },
    scales: {
      x: { ticks: { color: tick, maxTicksLimit: 12, font: { size: 11 } }, grid: { color: grid } },
      y: { ticks: { color: tick, font: { size: 11 } }, grid: { color: grid } },
    },
  };
}
function mountChart(key, canvasId, config) {
  if (charts[key]) charts[key].destroy();
  charts[key] = new Chart($(canvasId), config);
}

// 1. Solar PV Charts
async function loadSolarCharts() {
  const [hist, daily] = await Promise.all([
    fetch(`/api/history?hours=${solarHours}`).then((r) => r.json()),
    fetch("/api/daily?days=14").then((r) => r.json()),
  ]);
  const pts = hist.points || [];
  const labels = pts.map((p) =>
    solarHours <= 24
      ? new Date(p.ts * 1000).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" })
      : new Date(p.ts * 1000).toLocaleString("uk-UA", { day: "2-digit", month: "2-digit", hour: "2-digit" })
  );
  mountChart("solarLive", "chart-solar-live", {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "PV1 (Вт)", data: pts.map((p) => p.pv1_w || 0), borderColor: "#f59e0b", backgroundColor: "rgba(245,158,11,0.16)", fill: true, tension: 0.3, borderWidth: 2, pointRadius: 0 },
        { label: "PV2 (Вт)", data: pts.map((p) => p.pv2_w || 0), borderColor: "#10b981", backgroundColor: "rgba(16,185,129,0.14)", fill: true, tension: 0.3, borderWidth: 2, pointRadius: 0 },
        { label: "Усього PV (Вт)", data: pts.map((p) => p.pv_total_w || 0), borderColor: "#fafafa", borderDash: [4, 4], tension: 0.3, borderWidth: 1.5, pointRadius: 0 },
      ],
    },
    options: baseChartOpts(),
  });
  const dRows = daily.days || [];
  mountChart("solarDaily", "chart-solar-daily", {
    type: "bar",
    data: {
      labels: dRows.map((d) => d.day),
      datasets: [{ label: "Сонце (кВт·год)", data: dRows.map((d) => d.pv_kwh), backgroundColor: "#f59e0b", borderRadius: 5 }],
    },
    options: baseChartOpts(),
  });
}

// 2. Weather Detail (Today hourly / 3d / 7d / 14d)
async function loadWeatherDetail() {
  weatherDetailed = await fetch("/api/weather").then((r) => r.json());
  renderWeatherDetail();
}

function renderWeatherDetail() {
  const w = weatherDetailed;
  if (!w || !w.ok) return;

  $("wd-icon").innerHTML = `<i data-lucide="${wmoToLucide(w.desc)}"></i>`;
  $("wd-temp").textContent = `${w.temp_c > 0 ? "+" : ""}${w.temp_c}°C`;
  $("wd-desc").textContent = w.desc;
  $("wd-feels").textContent = `${w.feels_c > 0 ? "+" : ""}${w.feels_c}°C`;
  $("wd-wind").textContent = `${w.wind_ms} м/с`;
  $("wd-hum").textContent = `${w.humidity}%`;
  $("wd-cloud").textContent = `${w.cloud_cover}%`;
  $("wd-press").textContent = `${w.pressure_hpa} гПа`;
  $("wd-rad").textContent = `${w.solar_wm2} Вт/м²`;
  $("wd-rise").textContent = w.sunrise;
  $("wd-set").textContent = w.sunset;

  const opts = baseChartOpts();
  opts.scales.y1 = { position: "right", ticks: { color: "#f59e0b" }, grid: { drawOnChartArea: false } };

  if (weatherPeriod === "today" || weatherPeriod === "tomorrow") {
    const isTomorrow = weatherPeriod === "tomorrow";
    const tmDate = w.tomorrow_date || w.daily_14d?.[1]?.date || "";
    const hrs = isTomorrow
      ? (w.hourly_tomorrow?.length ? w.hourly_tomorrow : (w.hourly_72h || []).filter((h) => h.date === tmDate))
      : (w.hourly_today || []);
    const tmLabel = tmDate
      ? new Date(tmDate + "T12:00:00").toLocaleDateString("uk-UA", { weekday: "short", day: "2-digit", month: "2-digit" })
      : "завтра";
    $("wd-chart-title").textContent = isTomorrow
      ? `Погодинний прогноз на завтра (${tmLabel}): Температура (°C) та Сонячна радіація (Вт/м²)`
      : "Погодинний прогноз на сьогодні: Температура (°C) та Сонячна радіація (Вт/м²)";
    $("wd-table-title").textContent = isTomorrow
      ? `Детально по годинах на завтра (${tmLabel})`
      : "Детально по годинах на сьогодні";
    mountChart("weather", "chart-weather", {
      type: "line",
      data: {
        labels: hrs.map((h) => h.hour),
        datasets: [
          { label: "Температура (°C)", data: hrs.map((h) => h.temp_c), borderColor: "#0ea5e9", tension: 0.35, borderWidth: 2, yAxisID: "y", pointRadius: 2 },
          { label: "Сон. радіація (Вт/м²)", data: hrs.map((h) => h.solar_wm2), borderColor: "#f59e0b", backgroundColor: "rgba(245,158,11,0.16)", fill: true, tension: 0.35, borderWidth: 2, yAxisID: "y1", pointRadius: 0 },
        ],
      },
      options: opts,
    });
    $("wd-thead").innerHTML = `<tr><th>Час</th><th>Погода</th><th>Темп.</th><th>Відчут.</th><th>Вітер</th><th>Хмари</th><th>Опади</th><th>Сонце</th></tr>`;
    $("wd-tbody").innerHTML = hrs
      .map(
        (h) => `<tr>
          <td><strong>${h.hour}</strong></td>
          <td>${h.desc}</td>
          <td><strong>${h.temp_c > 0 ? "+" : ""}${h.temp_c}°</strong></td>
          <td class="muted">${h.feels_c > 0 ? "+" : ""}${h.feels_c}°</td>
          <td>${h.wind_ms} м/с</td>
          <td>${h.cloud_cover}%</td>
          <td>${h.precip_pct}%</td>
          <td><strong>${h.solar_wm2} Вт/м²</strong></td>
        </tr>`
      )
      .join("");
  } else {
    const n = weatherPeriod === "3d" ? 3 : weatherPeriod === "7d" ? 7 : 14;
    const days = (w.daily_14d || []).slice(0, n);
    $("wd-chart-title").textContent = `Прогноз на ${n} дн.: Температура макс/мін (°C) та Сонячна енергія (кВт·год/м²)`;
    $("wd-table-title").textContent = `Прогноз по днях (${n} дн.)`;
    const labels = days.map((d) => new Date(d.date + "T12:00:00").toLocaleDateString("uk-UA", { weekday: "short", day: "2-digit", month: "2-digit" }));
    mountChart("weather", "chart-weather", {
      type: "bar",
      data: {
        labels,
        datasets: [
          { type: "line", label: "Макс (°C)", data: days.map((d) => d.t_max), borderColor: "#f43f5e", tension: 0.3, borderWidth: 2, yAxisID: "y" },
          { type: "line", label: "Мін (°C)", data: days.map((d) => d.t_min), borderColor: "#0ea5e9", tension: 0.3, borderWidth: 2, yAxisID: "y" },
          { type: "bar", label: "Сонце (кВт·год/м²)", data: days.map((d) => d.solar_kwh_m2), backgroundColor: "rgba(245,158,11,0.35)", borderRadius: 5, yAxisID: "y1" },
        ],
      },
      options: opts,
    });
    $("wd-thead").innerHTML = `<tr><th>Дата</th><th>Погода</th><th>Макс / Мін</th><th>Вітер</th><th>Опади</th><th>Сонце (кВт·год/м²)</th><th>Світл. день</th></tr>`;
    $("wd-tbody").innerHTML = days
      .map(
        (d, i) => `<tr>
          <td><strong>${labels[i]}</strong></td>
          <td>${d.desc}</td>
          <td><strong>${d.t_max}°</strong> / <span class="muted">${d.t_min}°</span></td>
          <td>${d.wind_max} м/с</td>
          <td>${d.precip_pct}% (${d.precip_mm} мм)</td>
          <td><strong>${d.solar_kwh_m2}</strong></td>
          <td class="muted">${d.sunrise}–${d.sunset}</td>
        </tr>`
      )
      .join("");
  }
  refreshIcons();
}

// 3. Inverter Read-Only Config
async function loadInverterConfig() {
  const c = await fetch("/api/inverter/config").then((r) => r.json());
  if (!c || !c.ok) return;
  $("inv-sn").textContent = c.inverter_sn || "—";
  if ($("manual-inv-sn")) $("manual-inv-sn").textContent = `SN ${c.inverter_sn || "—"}`;
  $("inv-log-sn").textContent = c.logger_sn || "—";
  $("inv-wm").textContent = c.work_mode || "—";
  $("inv-tou-state").textContent = c.tou_enabled ? `Увімкнено (маска ${c.tou_days_mask})` : "Вимкнено";
  $("inv-max-chg").textContent = `${c.max_charge_a ?? "—"} А`;
  $("inv-max-dis").textContent = `${c.max_discharge_a ?? "—"} А`;
  $("inv-grid-en").textContent = c.grid_charge_enabled ? "Увімкнено" : "Вимкнено";
  $("inv-grid-a").textContent = `${c.grid_charge_a ?? "—"} А`;
  $("inv-grid-soc").textContent = `${c.grid_charge_start_soc ?? "—"}%`;

  const slots = c.tou_slots || [];
  $("inv-tou-body").innerHTML = slots
    .map(
      (s) => `<tr>
        <td><strong>#${s.slot}</strong></td>
        <td class="mono">${s.time}</td>
        <td>${s.max_w} Вт</td>
        <td><strong>${s.target_soc}%</strong></td>
        <td><span class="reui-badge ${s.grid_charge ? "ok" : ""}">${s.grid_charge ? "Увімк" : "Вимк"}</span></td>
      </tr>`
    )
    .join("");
}

// 4. Battery Chart
async function loadBatteryChart() {
  const hist = await fetch(`/api/history?hours=${batHours}`).then((r) => r.json());
  const pts = hist.points || [];
  const labels = pts.map((p) => new Date(p.ts * 1000).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" }));
  const opts = baseChartOpts();
  opts.scales.y = { min: 0, max: 100, ticks: { color: "#10b981" }, grid: opts.scales.y.grid };
  opts.scales.y1 = { position: "right", ticks: { color: "#0ea5e9" }, grid: { drawOnChartArea: false } };
  mountChart("battery", "chart-battery", {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Заряд SOC (%)", data: pts.map((p) => p.bat_soc), borderColor: "#10b981", backgroundColor: "rgba(16,185,129,0.14)", fill: true, yAxisID: "y", borderWidth: 2, pointRadius: 0 },
        { label: "Потужність батареї (Вт)", data: pts.map((p) => p.bat_w), borderColor: "#0ea5e9", yAxisID: "y1", borderWidth: 1.8, pointRadius: 0 },
      ],
    },
    options: opts,
  });
}

// 5. Grid & Home Charts + Day/Night Cost Accounting
async function loadGridCharts() {
  const [hist, daily, costs, qual] = await Promise.all([
    fetch(`/api/history?hours=${gridHours}`).then((r) => r.json()),
    fetch("/api/daily?days=14").then((r) => r.json()),
    fetch("/api/grid/costs?days=30").then((r) => r.json()).catch(() => null),
    fetch("/api/grid/quality?days=30").then((r) => r.json()).catch(() => null),
  ]);
  if (qual) {
    if ($("gd-q-minmax")) $("gd-q-minmax").textContent = qual.min_v != null ? `${qual.min_v}–${qual.max_v}` : "—";
    if ($("gd-q-avg")) $("gd-q-avg").textContent = qual.avg_v != null ? `${qual.avg_v} В` : "—";
    const lowN = Number(qual.low_v_samples || 0);
    const highN = Number(qual.high_v_samples || 0);
    if ($("gd-q-anom")) $("gd-q-anom").textContent = String(lowN + highN);
    if ($("gd-q-low")) $("gd-q-low").textContent = `<${qual.v_low_threshold ?? 195}В: ${lowN}`;
    if ($("gd-q-high")) $("gd-q-high").textContent = `>${qual.v_high_threshold ?? 248}В: ${highN}`;
    if ($("gd-q-planfact")) $("gd-q-planfact").textContent = qual.matched_days > 0 ? `${qual.matched_planned_hours} / ${qual.matched_actual_hours}` : "—";
    if ($("gd-q-matched-days")) $("gd-q-matched-days").textContent = `За ${qual.matched_days || 0} дн. з графіком`;
    if ($("gd-q-diff")) {
      const diff = Number(qual.matched_actual_hours || 0) - Number(qual.matched_planned_hours || 0);
      $("gd-q-diff").textContent = qual.matched_days > 0 ? (diff <= 0 ? `Менше на ${Math.abs(diff).toFixed(1)} год` : `Більше на +${diff.toFixed(1)} год`) : "Немає даних";
    }
    if ($("gd-q-out-hours")) $("gd-q-out-hours").textContent = Number(qual.actual_total_hours || 0).toFixed(1);
    if ($("gd-q-out-cnt")) $("gd-q-out-cnt").textContent = `Подій: ${qual.actual_outage_count ?? 0}`;
    if ($("gd-q-out-max")) $("gd-q-out-max").textContent = `Макс: ${Math.round(qual.longest_outage_min || 0)} хв`;
  }
  if (costs && costs.today) {
    const td = costs.today;
    const mo = costs.month || {};
    if ($("gd-cost-today")) $("gd-cost-today").textContent = Number(td.total_cost_uah || 0).toFixed(2);
    if ($("gd-kwh-today")) $("gd-kwh-today").textContent = `${Number(td.total_kwh || 0).toFixed(2)} кВт·год`;
    if ($("gd-day-cost")) $("gd-day-cost").textContent = Number(td.day_cost_uah || 0).toFixed(2);
    if ($("gd-day-kwh")) $("gd-day-kwh").textContent = `${Number(td.day_kwh || 0).toFixed(2)} кВт·год`;
    if ($("gd-day-rate")) $("gd-day-rate").textContent = `${costs.tariff_day_uah ?? 4.32} грн/кВт·год`;
    if ($("gd-night-cost")) $("gd-night-cost").textContent = Number(td.night_cost_uah || 0).toFixed(2);
    if ($("gd-night-kwh")) $("gd-night-kwh").textContent = `${Number(td.night_kwh || 0).toFixed(2)} кВт·год`;
    if ($("gd-night-rate")) $("gd-night-rate").textContent = `${costs.tariff_night_uah ?? 2.16} грн/кВт·год`;
    if ($("gd-month-cost")) $("gd-month-cost").textContent = Number(mo.total_cost_uah || 0).toFixed(2);
    if ($("gd-month-kwh")) $("gd-month-kwh").textContent = `${Number(mo.total_kwh || 0).toFixed(2)} кВт·год (ніч ${mo.night_share_pct ?? 0}%)`;
    if ($("gd-month-saved")) $("gd-month-saved").textContent = `Економія: ${Number(mo.saved_vs_flat_uah || 0).toFixed(2)} грн`;

    const cBody = $("gd-costs-body");
    if (cBody) {
      const cRows = costs.days || [];
      cBody.innerHTML = cRows.length
        ? cRows
            .map(
              (r) => `<tr>
                <td class="mono"><strong>${r.day}</strong></td>
                <td>${Number(r.day_kwh).toFixed(2)}</td>
                <td>${Number(r.night_kwh).toFixed(2)}</td>
                <td><strong>${Number(r.total_kwh).toFixed(2)}</strong></td>
                <td>${Number(r.day_cost_uah).toFixed(2)} грн</td>
                <td>${Number(r.night_cost_uah).toFixed(2)} грн</td>
                <td><strong>${Number(r.total_cost_uah).toFixed(2)} грн</strong></td>
              </tr>`
            )
            .join("")
        : `<tr><td colspan="7" class="muted">Даних споживання з мережі поки немає.</td></tr>`;
    }
    refreshIcons();
  }
  const pts = hist.points || [];
  const labels = pts.map((p) => new Date(p.ts * 1000).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" }));
  const opts = baseChartOpts();
  opts.scales.y1 = { position: "right", min: 170, max: 260, ticks: { color: "#10b981" }, grid: { drawOnChartArea: false } };
  mountChart("gridLive", "chart-grid-live", {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Дім (Вт)", data: pts.map((p) => p.load_w), borderColor: "#6366f1", backgroundColor: "rgba(99,102,241,0.14)", fill: true, tension: 0.3, borderWidth: 2, pointRadius: 0, yAxisID: "y" },
        { label: "Мережа (Вт)", data: pts.map((p) => p.grid_w), borderColor: "#0ea5e9", tension: 0.3, borderWidth: 1.8, pointRadius: 0, yAxisID: "y" },
        { label: "Напруга (В)", data: pts.map((p) => p.grid_v), borderColor: "#10b981", borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0, yAxisID: "y1" },
      ],
    },
    options: opts,
  });
  const dRows = daily.days || [];
  mountChart("gridDaily", "chart-grid-daily", {
    type: "bar",
    data: {
      labels: dRows.map((d) => d.day),
      datasets: [
        { label: "З мережі (кВт·год)", data: dRows.map((d) => d.grid_buy_kwh), backgroundColor: "#0ea5e9", borderRadius: 4 },
        { label: "Сонце (кВт·год)", data: dRows.map((d) => d.pv_kwh), backgroundColor: "#f59e0b", borderRadius: 4 },
        { label: "Зарядки EV (кВт·год)", data: dRows.map((d) => d.ev_kwh), backgroundColor: "#a855f7", borderRadius: 4 },
      ],
    },
    options: baseChartOpts(),
  });
}

let archPeriodMode = "7";
let archSelectedDay = null;

function fmtDayLabelUA(ymd) {
  if (!ymd) return "—";
  const [y, m, d] = ymd.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  const dows = ["Нд", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"];
  const now = new Date();
  const isToday = dt.getFullYear() === now.getFullYear() && dt.getMonth() === now.getMonth() && dt.getDate() === now.getDate();
  const dd = String(d).padStart(2, "0");
  const mm = String(m).padStart(2, "0");
  return `${dd}.${mm}.${y} · ${dows[dt.getDay()]}${isToday ? " (сьогодні)" : ""}`;
}

function getArchiveRangeParams() {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const toYmd = (dt) => `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}`;
  const todayStr = toYmd(now);
  if (archPeriodMode === "custom") {
    const f = ($("hist-from") && $("hist-from").value) || todayStr;
    const t = ($("hist-to") && $("hist-to").value) || todayStr;
    return { from: f, to: t, label: `Період ${f} → ${t}` };
  }
  if (archPeriodMode === "month") {
    const first = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-01`;
    const mName = now.toLocaleString("uk-UA", { month: "long", year: "numeric" });
    return { from: first, to: todayStr, label: `Підсумок за ${mName}` };
  }
  const days = Number(archPeriodMode) || 7;
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (days - 1));
  return { from: toYmd(start), to: todayStr, label: `Підсумок за ${days} днів` };
}

function closeDayPassport() {
  archSelectedDay = null;
  if ($("hist-day-passport")) $("hist-day-passport").classList.add("hidden");
  if ($("hist-list-view")) $("hist-list-view").classList.remove("hidden");
}

async function openDayPassport(dayStr) {
  archSelectedDay = dayStr;
  if ($("hist-list-view")) $("hist-list-view").classList.add("hidden");
  if ($("hist-day-passport")) $("hist-day-passport").classList.remove("hidden");
  if ($("hp-title")) $("hp-title").textContent = fmtDayLabelUA(dayStr);
  window.scrollTo({ top: 0, behavior: "smooth" });
  if (window.tgBridge && typeof window.tgBridge.haptic === "function") window.tgBridge.haptic("light");

  const res = await fetch(`/api/archive/day/${encodeURIComponent(dayStr)}`).then((r) => r.json());
  if (!res || !res.summary) return;
  const s = res.summary;
  const totKwh = Number(s.total_grid_kwh || 0);
  const dayPct = totKwh > 0 ? Math.round((Number(s.day_kwh || 0) / totKwh) * 100) : 0;

  $("hp-tot-uah").textContent = `${Number(s.total_cost_uah || 0).toFixed(2)} грн`;
  $("hp-day-uah").textContent = `${Number(s.day_cost_uah || 0).toFixed(2)} грн`;
  $("hp-day-kwh").textContent = `${Number(s.day_kwh || 0).toFixed(2)} кВт·год (${res.tariff_day_uah} грн)`;
  $("hp-night-uah").textContent = `${Number(s.night_cost_uah || 0).toFixed(2)} грн`;
  $("hp-night-kwh").textContent = `${Number(s.night_kwh || 0).toFixed(2)} кВт·год (${res.tariff_night_uah} грн)`;
  $("hp-pv-load").textContent = `${Number(s.pv_kwh || 0).toFixed(1)} / ${Number(s.load_kwh || 0).toFixed(1)} кВт·год`;
  $("hp-weather").textContent = s.temp_min != null ? `${s.temp_min}°..${s.temp_max}°C · хмари ${s.cloud_avg ?? "—"}%` : "Погода: немає даних";
  $("hp-ford-kwh").textContent = `${Number(s.ford_kwh || 0).toFixed(2)} кВт·год`;
  $("hp-ford-sub").textContent = `${s.ford_sessions || 0} сес. · ${Number(s.ford_cost_uah || 0).toFixed(2)} грн`;
  $("hp-bar-day").style.width = `${dayPct}%`;
  $("hp-bar-night").style.width = `${100 - dayPct}%`;
  $("hp-tot-kwh").textContent = `Всього з міста: ${totKwh.toFixed(2)} кВт·год`;
  $("hp-saved").textContent = `Економія ночі: ${Number(s.saved_vs_flat_uah || 0).toFixed(2)} грн`;

  // Hourly chart for this day (00:00 -> 23:59)
  const pts = res.hourly_points || [];
  const labels = pts.map((p) => new Date(p.ts * 1000).toLocaleTimeString("uk-UA", { hour: "2-digit", minute: "2-digit" }));
  const opts = baseChartOpts();
  opts.scales.y1 = { position: "right", min: 0, max: 100, ticks: { color: "#10b981" }, grid: { drawOnChartArea: false } };
  mountChart("dayPassport", "chart-day-passport", {
    type: "line",
    data: {
      labels,
      datasets: [
        { label: "Дім (Вт)", data: pts.map((p) => p.load_w), borderColor: "#6366f1", backgroundColor: "rgba(99,102,241,0.12)", fill: true, tension: 0.3, borderWidth: 2, pointRadius: 0, yAxisID: "y" },
        { label: "Мережа (Вт)", data: pts.map((p) => p.grid_w), borderColor: "#0ea5e9", tension: 0.3, borderWidth: 1.8, pointRadius: 0, yAxisID: "y" },
        { label: "Сонце (Вт)", data: pts.map((p) => p.pv_total_w), borderColor: "#f59e0b", tension: 0.3, borderWidth: 1.6, pointRadius: 0, yAxisID: "y" },
        { label: "SOC (%)", data: pts.map((p) => p.bat_soc), borderColor: "#10b981", borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0, yAxisID: "y1" },
      ],
    },
    options: opts,
  });

  // Outages Plan vs Fact
  const out = res.outages || {};
  const badge = $("hp-out-badge");
  if (badge) {
    badge.className = `reui-badge ${(s.outages_count || 0) > 0 ? "crit" : "ok"}`;
    badge.textContent = (s.outages_count || 0) > 0 ? `${s.outages_count} відкл. · ${s.outages_min} хв` : "Без відключень";
  }
  renderOutageStrip("hp-out-plan", out.plan_slots || [], -1);
  renderOutageStrip("hp-out-fact", out.actual_slots || [], -1);
  const evBox = $("hp-out-events");
  const evts = out.events || [];
  evBox.innerHTML = evts.length
    ? evts
        .map(
          (o) => `<div class="arch-ev-row">
            <strong class="mono">${fmtTime(o.started_at)} → ${o.ended_at ? fmtTime(o.ended_at) : "триває"}</strong>
            <span>${fmtDur(o.duration_sec)}</span>
            <span class="muted">SOC: ${o.start_soc ?? "—"}% → ${o.min_soc ?? "—"}% → ${o.end_soc ?? "—"}%</span>
          </div>`
        )
        .join("")
    : `<div class="muted" style="font-size:12px;">Фактичних відключень у цей день не зафіксовано.</div>`;

  // EV sessions for this day (both chargers)
  const sessBox = $("hp-ev-sessions");
  const sess = res.ev_sessions || [];
  sessBox.innerHTML = sess.length
    ? sess
        .map(
          (e) => `<div class="arch-ev-row" style="margin-bottom:6px;">
            <span class="reui-badge">🔌 ${escHtml(evName(e.charger_id))}</span>
            <strong class="mono">${fmtTime(e.started_at)} → ${e.ended_at ? fmtTime(e.ended_at) : "активна"}</strong>
            <span><strong>${e.kwh_total} кВт·год</strong> · пік ${e.peak_kw} кВт</span>
            <strong class="emerald">${e.cost_uah} грн</strong>
          </div>`
        )
        .join("")
    : `Сесій зарядки у цей день не було.`;
  refreshIcons();
}

async function loadHistorySummary() {
  closeDayPassport();
  const rng = getArchiveRangeParams();
  if ($("hist-from") && !$("hist-from").value) $("hist-from").value = rng.from;
  if ($("hist-to") && !$("hist-to").value) $("hist-to").value = rng.to;

  const [meta, arch] = await Promise.all([
    fetch("/api/history/summary?days=60").then((r) => r.json()).catch(() => ({})),
    fetch(`/api/archive/period?date_from=${encodeURIComponent(rng.from)}&date_to=${encodeURIComponent(rng.to)}`).then((r) => r.json()).catch(() => null),
  ]);

  const st = meta.stats || {};
  if ($("hist-cnt-deye")) $("hist-cnt-deye").textContent = st.deye_samples ?? 0;
  if ($("hist-cnt-weather")) $("hist-cnt-weather").textContent = st.weather_samples ?? 0;
  if ($("hist-cnt-ev")) $("hist-cnt-ev").textContent = `${st.ev_sessions ?? 0} / ${st.ev_samples ?? 0}`;
  if ($("hist-db-size")) $("hist-db-size").textContent = st.db_size_kb ?? 0;
  if ($("hist-first")) $("hist-first").textContent = st.first_ts ? fmtDateTime(st.first_ts) : "—";

  if (!arch || !arch.summary) return;
  const s = arch.summary;
  const totKwh = Number(s.total_grid_kwh || 0);
  const dayPct = totKwh > 0 ? Math.round((Number(s.day_kwh || 0) / totKwh) * 100) : 0;

  $("hist-sum-title").textContent = rng.label;
  $("hist-sum-range").textContent = `${arch.date_from} → ${arch.date_to} (${s.days_count || 0} дн.)`;
  $("hist-sum-saved").textContent = `Економія ніч: ${Number(s.saved_vs_flat_uah || 0).toFixed(2)} грн`;
  $("hist-sum-uah").textContent = `${Number(s.total_cost_uah || 0).toFixed(2)} грн`;
  $("hist-sum-kwh").textContent = `${totKwh.toFixed(2)} кВт·год`;
  $("hist-sum-dn").textContent = `${Number(s.day_kwh || 0).toFixed(1)} / ${Number(s.night_kwh || 0).toFixed(1)}`;
  $("hist-sum-npct").textContent = `Ніч: ${s.night_share_pct ?? 0}%`;
  $("hist-sum-pv").textContent = `${Number(s.pv_kwh || 0).toFixed(1)} кВт·год`;
  $("hist-sum-load").textContent = `Дім: ${Number(s.load_kwh || 0).toFixed(1)} кВт·год`;
  $("hist-sum-ford").textContent = `${Number(s.ford_kwh || 0).toFixed(1)} / ${Number(s.bmw_kwh || 0).toFixed(1)} кВт·г`;
  $("hist-sum-out").textContent = `${s.outages_count || 0} відкл. (${(Number(s.outages_min || 0) / 60).toFixed(1)} год)`;
  $("hist-bar-day").style.width = `${dayPct}%`;
  $("hist-bar-night").style.width = `${100 - dayPct}%`;
  $("hist-leg-day").textContent = `☀️ День (${arch.tariff_day_uah} грн)`;
  $("hist-leg-night").textContent = `🌙 Ніч (${arch.tariff_night_uah} грн)`;
  if ($("hist-ev-savings-line")) {
    const fKwh = Number(s.ford_kwh || 0).toFixed(1);
    const fKm = Math.round(Number(s.ford_est_km || 0));
    const fSav = Number(s.ford_vs_ice_saved_uah || 0).toFixed(0);
    const bKwh = Number(s.bmw_kwh || 0).toFixed(1);
    const bKm = Math.round(Number(s.bmw_est_km || 0));
    const bSav = Number(s.bmw_vs_ice_saved_uah || 0).toFixed(0);
    $("hist-ev-savings-line").textContent = `🔌 ${evName("ford")}: ${fKwh} кВт·г (${fKm} км, +${fSav} грн)` + (ev2Enabled() || Number(s.bmw_kwh || 0) > 0 ? ` · 🔌 ${evName("bmw")}: ${bKwh} кВт·г (${bKm} км, +${bSav} грн)` : "");
  }

  const listEl = $("hist-day-cards");
  const days = arch.days || [];
  listEl.innerHTML = days.length
    ? days
        .map((d) => {
          const gKwh = Number(d.total_grid_kwh || 0);
          const dPct = gKwh > 0 ? Math.round((Number(d.day_kwh || 0) / gKwh) * 100) : 0;
          return `<div class="arch-day-card" data-arch-day="${d.day}">
            <div class="arch-day-top">
              <span class="arch-day-date">${fmtDayLabelUA(d.day)}</span>
              <span class="arch-day-cost">${Number(d.total_cost_uah || 0).toFixed(2)} грн ›</span>
            </div>
            <div class="arch-split-bar" style="height:5px;margin:2px 0;">
              <div class="arch-split-day" style="width:${dPct}%"></div>
              <div class="arch-split-night" style="width:${100 - dPct}%"></div>
            </div>
            <div class="arch-badges">
              <span class="arch-bdg">🔌 ${gKwh.toFixed(2)} кВт·год (☀️${Number(d.day_kwh).toFixed(1)} / 🌙${Number(d.night_kwh).toFixed(1)})</span>
              <span class="arch-bdg amber">☀️ PV ${Number(d.pv_kwh || 0).toFixed(1)}</span>
              ${Number(d.ford_kwh || 0) > 0 ? `<span class="arch-bdg indigo">🔌 ${escHtml(evName("ford"))} ${Number(d.ford_kwh).toFixed(1)}</span>` : ""}
              ${Number(d.bmw_kwh || 0) > 0 ? `<span class="arch-bdg violet">🔌 ${escHtml(evName("bmw"))} ${Number(d.bmw_kwh).toFixed(1)}</span>` : ""}
              ${(d.outages_count || 0) > 0 ? `<span class="arch-bdg rose">⚡ ${d.outages_count} відкл · ${d.outages_min} хв</span>` : ""}
            </div>
          </div>`;
        })
        .join("")
    : `<div class="reui-frame"><div class="reui-card muted">За обраний період даних поки немає.</div></div>`;

  listEl.querySelectorAll("[data-arch-day]").forEach((card) => {
    card.addEventListener("click", () => openDayPassport(card.dataset.archDay));
  });
  refreshIcons();
}

document.querySelectorAll("#hist-period-chips [data-arch-p]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#hist-period-chips [data-arch-p]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    archPeriodMode = btn.dataset.archP;
    if ($("hist-custom-range")) $("hist-custom-range").classList.toggle("hidden", archPeriodMode !== "custom");
    if (archPeriodMode !== "custom") loadHistorySummary();
  });
});
if ($("btn-hist-apply")) $("btn-hist-apply").addEventListener("click", () => loadHistorySummary());
if ($("btn-hist-back")) $("btn-hist-back").addEventListener("click", () => closeDayPassport());

// 6. EV Sessions, Alerts, Settings
async function loadEvSessions() {
  const csvLink = $("ev-csv-link");
  if (csvLink) csvLink.href = `/api/ev/sessions.csv?charger_id=${encodeURIComponent(selectedEvId)}`;
  const res = await fetch(`/api/ev/sessions?charger_id=${encodeURIComponent(selectedEvId)}`).then((r) => r.json());
  const rows = res.sessions || [];
  $("ev-sessions-body").innerHTML = rows.length
    ? rows
        .map(
          (s) => `<tr>
            <td>${s.id}</td><td>${fmtDateTime(s.started_at)}</td><td>${s.ended_at ? fmtDateTime(s.ended_at) : "Активна"}</td>
            <td><span class="reui-badge ${s.status === "finished" ? "ok" : "warn"}">${s.status}</span></td>
            <td><strong>${s.kwh_total} кВт·год</strong></td><td>${s.peak_kw} кВт</td><td>${s.cost_uah} грн</td><td>${s.source}</td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="8" class="muted">Поки немає записаних сесій. Щойно зарядка з'явиться в мережі, запис почнеться автоматично.</td></tr>`;
}

async function loadAlertsHistory() {
  const res = await fetch("/api/alerts").then((r) => r.json());
  const rows = res.history || [];
  $("alerts-history-body").innerHTML = rows.length
    ? rows
        .map(
          (a) => `<tr>
            <td>${fmtDateTime(a.ts)}</td>
            <td><span class="reui-badge ${a.level === "critical" ? "crit" : a.level === "warn" ? "warn" : "ok"}">${escHtml(a.level)}</span></td>
            <td><strong>${escHtml(a.title)}</strong></td><td>${escHtml(a.message)}</td>
            <td>${a.resolved_at ? `Закрито ${fmtTime(a.resolved_at)}` : "Активна"}</td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="muted">Подій поки немає.</td></tr>`;
}

const BOOL_SETTINGS = ["tg_auth_required_external", "tg_notify_outage", "tg_notify_outage_reminder", "tg_notify_battery", "tg_notify_ev", "tg_quiet_hours_enabled", "ev2_enabled"];

async function refreshTgBotStatus() {
  const badge = $("tg-bot-status-badge");
  if (!badge) return;
  try {
    const st = await fetch("/api/telegram/status").then((r) => r.json());
    if (st.connected && st.username) {
      badge.className = "reui-badge ok";
      badge.textContent = `@${st.username} · онлайн (${st.allowed_count} ID)`;
    } else if (st.enabled && st.last_error) {
      badge.className = "reui-badge crit";
      badge.textContent = `Помилка: ${st.last_error.slice(0, 40)}`;
    } else if (st.enabled) {
      badge.className = "reui-badge warn";
      badge.textContent = "Підключення...";
    } else {
      badge.className = "reui-badge";
      badge.textContent = "Не налаштовано";
    }
  } catch (err) {
    console.warn("[TG status]", err);
  }
}

async function loadSettings() {
  const s = await fetch("/api/settings").then((r) => r.json());
  const form = $("settings-form");
  Object.keys(s).forEach((k) => {
    const el = form.elements[k];
    if (!el) return;
    if (el.type === "checkbox") el.checked = Boolean(s[k]);
    else el.value = s[k] ?? "";
  });
  refreshTgBotStatus();
}

$("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const payload = {};
  for (const [k, v] of new FormData(form).entries()) {
    if (BOOL_SETTINGS.includes(k)) continue;
    if (["deye_logger_sn", "deye_max_power_w", "alert_low_soc", "alert_overload_w", "battery_reserve_soc", "station_cost_uah", "outage_reminder_min"].includes(k)) payload[k] = Number(v);
    else if (["deye_battery_capacity_kwh", "ev_target_kwh", "tariff_day_uah", "tariff_night_uah", "ev_consumption_kwh_per_100km", "ice_fuel_l_per_100km", "ice_fuel_price_uah"].includes(k)) payload[k] = parseFloat(v);
    else payload[k] = v;
  }
  BOOL_SETTINGS.forEach((k) => {
    if (form.elements[k]) payload[k] = Boolean(form.elements[k].checked);
  });
  const msgEl = $("settings-msg");
  try {
    const res = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) {
      msgEl.textContent = `Помилка: ${data.error || res.status}`;
      return;
    }
    msgEl.textContent = "Збережено ✓";
    setTimeout(refreshTgBotStatus, 1200);
    loadEconomics(true);
  } catch (err) {
    msgEl.textContent = `Помилка мережі: ${err.message}`;
    return;
  }
  setTimeout(() => (msgEl.textContent = ""), 2500);
});

if ($("btn-tg-test-push")) {
  $("btn-tg-test-push").addEventListener("click", async () => {
    const msg = $("settings-msg");
    msg.textContent = "Надсилання тестового Push...";
    try {
      const res = await fetch("/api/telegram/test-push", { method: "POST" }).then((r) => r.json());
      msg.textContent = res.ok ? (res.message || "Надіслано ✓") : (res.error || "Помилка надсилання");
    } catch (e) {
      msg.textContent = `Помилка: ${e.message}`;
    }
    setTimeout(() => (msg.textContent = ""), 3500);
  });
}

function renderHostHealth(host) {
  if (!host || !$("host-platform-badge")) return;
  $("host-platform-badge").textContent = host.platform || "—";
  const up = Number(host.uptime_sec || 0);
  const upStr = up >= 86400 ? `${Math.floor(up / 86400)}д ${Math.floor((up % 86400) / 3600)}г` : `${Math.floor(up / 3600)}г ${Math.floor((up % 3600) / 60)}хв`;
  $("host-uptime").textContent = upStr;
  $("host-disk").textContent = `${host.disk_free_gb ?? "—"} / ${host.disk_total_gb ?? "—"} ГБ`;
  $("host-db-size").textContent = host.db_size_mb != null ? Number(host.db_size_mb).toFixed(2) : "—";
  $("host-bk-count").textContent = host.last_backup_name ? `${host.backup_count} (${host.last_backup_name.slice(7, 15)})` : String(host.backup_count ?? 0);
  const batCard = $("host-bat-card");
  if (batCard) {
    if (host.battery_pct != null) {
      batCard.style.display = "";
      $("host-bat-pct").textContent = host.battery_pct;
      $("host-bat-status").textContent = host.battery_status || "—";
      $("host-bat-temp").textContent = host.battery_temp_c != null ? `${host.battery_temp_c}°C` : "—";
    } else {
      batCard.style.display = "none";
    }
  }
}

if ($("btn-system-backup")) {
  $("btn-system-backup").addEventListener("click", async () => {
    const msg = $("backup-msg");
    msg.textContent = "Створення резервної копії...";
    try {
      const res = await fetch("/api/system/backup?send_tg=true", { method: "POST" }).then((r) => r.json());
      if (res.ok) {
        const kb = (Number(res.size_bytes || 0) / 1024).toFixed(1);
        const tgNote = res.tg && res.tg.ok ? " · надіслано в TG ✓" : "";
        msg.textContent = `${res.filename} (${kb} КБ)${tgNote}`;
      } else {
        msg.textContent = res.error || "Помилка бекапу";
      }
    } catch (e) {
      msg.textContent = `Помилка: ${e.message}`;
    }
    setTimeout(() => (msg.textContent = ""), 5000);
  });
}

// EV Unified Power Toggle + Amps Slider + Deye 6kW Budget (Variant 1)
let evSavedAmps = 16;
let evSelectedAmps = 16;
let evAmpsDirty = false;

function updateFordDeyeBudget(amps) {
  const txt = $("ev-deye-budget-txt");
  const bar = $("ev-deye-budget-bar");
  if (!txt || !bar) return;
  const deye = (lastState && lastState.deye) || {};
  const maxKw = Number((lastState && lastState.settings_public && lastState.settings_public.deye_max_power_w) || 6000) / 1000;
  const chargers = (lastState && lastState.ev_chargers) || {};
  const fordKwNow = Number((chargers.ford && chargers.ford.power_kw) || (lastState && lastState.ev && lastState.ev.power_kw) || 0);
  const bmwKwNow = Number((chargers.bmw && chargers.bmw.power_kw) || 0);
  const otherEvKw = selectedEvId === "bmw" ? fordKwNow : bmwKwNow;
  const homeOnlyKw = Math.max(0, Number(deye.load_w || 0) / 1000 - fordKwNow - bmwKwNow);
  const selKw = Number(amps) * 0.23;
  const totalKw = homeOnlyKw + otherEvKw + selKw;
  const pct = Math.min(100, Math.round((totalKw / Math.max(1, maxKw)) * 100));
  const selLbl = evName(selectedEvId);
  const otherLbl = otherEvKw >= 0.1 ? ` + ${evName(selectedEvId === "bmw" ? "ford" : "bmw")} ${otherEvKw.toFixed(1)}` : "";
  txt.textContent = `${totalKw.toFixed(1)} / ${maxKw.toFixed(1)} кВт (Дім ${homeOnlyKw.toFixed(1)}${otherLbl} + ${selLbl} ${selKw.toFixed(1)})`;
  bar.style.width = `${pct}%`;
  bar.style.background = totalKw > maxKw * 0.9 ? "#f43f5e" : totalKw > maxKw * 0.7 ? "#f59e0b" : "#10b981";
}

const EV_ALLOWED_AMPS = [10, 13, 16, 20];

function updateFordAmpUI(val, markDirty = true) {
  const parsed = parseInt(val, 10) || 16;
  const clamped = markDirty
    ? (EV_ALLOWED_AMPS.includes(parsed) ? parsed : 16)
    : Math.max(6, Math.min(32, parsed));
  evSelectedAmps = clamped;
  evAmpsDirty = markDirty && clamped !== evSavedAmps;
  const estKw = (clamped * 0.23).toFixed(1);
  if ($("ev-amps-live")) $("ev-amps-live").textContent = `${clamped} А · ≈ ${estKw} кВт`;
  document.querySelectorAll("#ev-amps-presets [data-ev-amp]").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.evAmp) === clamped);
  });
  const applyBtn = $("btn-ev-amps-apply");
  if (applyBtn) {
    applyBtn.classList.toggle("hidden", !evAmpsDirty);
    if ($("ev-amps-apply-lbl")) $("ev-amps-apply-lbl").textContent = `${clamped} А`;
  }
  updateFordDeyeBudget(clamped);
}

async function sendEvControl(action) {
  const btn = $("btn-ev-power-main");
  const msg = $("ev-ctrl-msg");
  if (btn) btn.disabled = true;
  msg.className = "ev-ctrl-feedback muted";
  msg.textContent = action === "on" ? "Надсилання команди увімкнення..." : "Надсилання команди вимкнення...";
  try {
    const res = await fetch("/api/ev/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, charger_id: selectedEvId }),
    }).then((r) => r.json());
    if (res.ok) {
      msg.className = "ev-ctrl-feedback ok";
      msg.textContent = res.message || "Готово ✓";
      if (btn && $("ev-power-btn-lbl")) {
        if (res.deferred) {
          btn.dataset.nextAction = "off";
          btn.classList.remove("is-off", "is-on");
          btn.classList.add("is-wait");
          $("ev-power-btn-lbl").textContent = "⏳ Очікує 100% Deye · Скасувати";
          if ($("ev-switch-badge")) {
            $("ev-switch-badge").textContent = "У черзі (100% Deye)";
            $("ev-switch-badge").className = "reui-badge warn";
          }
          if ($("ev-guard-queue")) $("ev-guard-queue").classList.remove("hidden");
        } else if (action === "off") {
          btn.dataset.nextAction = "on";
          btn.classList.remove("is-on", "is-wait");
          btn.classList.add("is-off");
          $("ev-power-btn-lbl").textContent = "Увімкнути зарядку";
          if ($("ev-guard-queue")) $("ev-guard-queue").classList.add("hidden");
        }
      }
      if (window.TGBridge) window.TGBridge.haptic("success");
    } else {
      msg.className = "ev-ctrl-feedback err";
      msg.textContent = res.error || "Помилка керування";
      if (window.TGBridge) window.TGBridge.haptic("error");
    }
  } catch (e) {
    msg.className = "ev-ctrl-feedback err";
    msg.textContent = `Помилка мережі: ${e.message}`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

if ($("btn-ev-power-main")) {
  $("btn-ev-power-main").addEventListener("click", () => {
    const action = $("btn-ev-power-main").dataset.nextAction || "on";
    const question = action === "on" ? `Увімкнути «${evName(selectedEvId)}»?` : `Зупинити «${evName(selectedEvId)}»?`;
    if (window.TGBridge) {
      window.TGBridge.confirm(question, () => {
        window.TGBridge.haptic("medium");
        sendEvControl(action);
      });
    } else {
      sendEvControl(action);
    }
  });
}

async function sendEvCurrent(amps) {
  const val = parseInt(amps, 10);
  const msg = $("ev-ctrl-msg");
  if (!val || val < 6 || val > 32) {
    msg.className = "ev-ctrl-feedback err";
    msg.textContent = "Введіть струм від 6 до 32 А";
    return;
  }
  const applyBtn = $("btn-ev-amps-apply");
  if (applyBtn) applyBtn.disabled = true;
  msg.className = "ev-ctrl-feedback muted";
  msg.textContent = `Встановлення сили струму ${val} А...`;
  try {
    const res = await fetch("/api/ev/current", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ amps: val, charger_id: selectedEvId }),
    }).then((r) => r.json());
    if (res.ok) {
      evSavedAmps = val;
      evAmpsDirty = false;
      updateFordAmpUI(val, false);
      msg.className = "ev-ctrl-feedback ok";
      msg.textContent = res.message || `Встановлено ${val} А ✓`;
      if (window.TGBridge) window.TGBridge.haptic("success");
    } else {
      msg.className = "ev-ctrl-feedback err";
      msg.textContent = res.error || "Помилка встановлення струму";
    }
  } catch (e) {
    msg.className = "ev-ctrl-feedback err";
    msg.textContent = `Помилка мережі: ${e.message}`;
  } finally {
    if (applyBtn) applyBtn.disabled = false;
  }
}

document.querySelectorAll("#ev-amps-presets [data-ev-amp]").forEach((btn) =>
  btn.addEventListener("click", () => {
    if (window.TGBridge) window.TGBridge.haptic("light");
    updateFordAmpUI(btn.dataset.evAmp, true);
  })
);
if ($("btn-ev-amps-apply")) {
  $("btn-ev-amps-apply").addEventListener("click", () => sendEvCurrent(evSelectedAmps));
}
if ($("chk-ev-guard-100")) {
  $("chk-ev-guard-100").addEventListener("change", async (e) => {
    const enabled = Boolean(e.target.checked);
    try {
      const res = await fetch("/api/ev/guard", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled, charger_id: selectedEvId }),
      }).then((r) => r.json());
      const msg = $("ev-ctrl-msg");
      if (msg && res.ok) {
        msg.className = "ev-ctrl-feedback ok";
        msg.textContent = enabled
          ? "🛡 Пріоритет АКБ Deye 100% увімкнено ✓"
          : "Пріоритет АКБ Deye 100% вимкнено";
      }
    } catch (_) {}
  });
}
if ($("btn-ev-guard-cancel")) {
  $("btn-ev-guard-cancel").addEventListener("click", async () => {
    try {
      await fetch("/api/ev/guard", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cancel_deferred: true, charger_id: selectedEvId }),
      });
      if ($("ev-guard-queue")) $("ev-guard-queue").classList.add("hidden");
    } catch (_) {}
  });
}
updateFordAmpUI(16, false);

// EV Timers (3-Tab Card: Night / Countdown / Schedule)
let evTmAction = "off";

function renderEvTimers(list) {
  const wrap = $("ev-tm-active-list");
  const cnt = $("ev-tm-count");
  if (!wrap) return;
  const items = list || [];
  if (cnt) cnt.textContent = `${items.length} активн.`;
  if (!items.length) {
    wrap.innerHTML = `<div class="muted" style="font-size:12px;">Активних таймерів немає</div>`;
    return;
  }
  wrap.innerHTML = items
    .map((t) => {
      const isOn = t.action === "on";
      const badgeCls = isOn ? "ok" : "crit";
      const badgeTxt = isOn ? "УВІМК" : "ВИМК";
      const targetStr = fmtDateTime(t.trigger_at);
      const rem = fmtDur(t.remaining_sec ?? Math.max(0, t.trigger_at - Math.floor(Date.now() / 1000)));
      return `<div class="ev-tm-item">
        <div class="ev-tm-left">
          <span class="reui-badge ${badgeCls}">${badgeTxt}</span>
          <strong>${t.label || badgeTxt}</strong>
          <span class="muted mono">${targetStr}</span>
        </div>
        <div class="ev-tm-right">
          <span class="mono muted">залишилось ${rem}</span>
          <button type="button" class="ev-tm-cancel" data-cancel-tm="${t.id}">✕</button>
        </div>
      </div>`;
    })
    .join("");
}

async function refreshEvTimers() {
  try {
    const res = await fetch(`/api/ev/timers?charger_id=${encodeURIComponent(selectedEvId)}`).then((r) => r.json());
    renderEvTimers(res.pending || []);
  } catch (err) {
    console.warn("[EV timers]", err);
  }
}

document.querySelectorAll("[data-ev-sel]").forEach((btn) =>
  btn.addEventListener("click", () => {
    selectedEvId = btn.dataset.evSel === "bmw" ? "bmw" : "ford";
    localStorage.setItem("ev_selected_charger", selectedEvId);
    evAmpsDirty = false;
    if ($("ev-ctrl-msg")) $("ev-ctrl-msg").textContent = "";
    if (lastState) renderState(lastState);
    loadEvSessions();
    refreshEvTimers();
  })
);

async function createEvTimer(payload) {
  const msg = $("ev-tm-msg");
  msg.className = "ev-ctrl-feedback muted";
  msg.textContent = "Збереження таймера...";
  try {
    const res = await fetch("/api/ev/timers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, charger_id: selectedEvId }),
    }).then((r) => r.json());
    if (res.ok) {
      msg.className = "ev-ctrl-feedback ok";
      msg.textContent = res.message || "Таймер встановлено ✓";
      if (window.TGBridge) window.TGBridge.haptic("success");
      refreshEvTimers();
    } else {
      msg.className = "ev-ctrl-feedback err";
      msg.textContent = res.error || "Помилка встановлення таймера";
    }
  } catch (e) {
    msg.className = "ev-ctrl-feedback err";
    msg.textContent = `Помилка мережі: ${e.message}`;
  }
}

document.querySelectorAll("#ev-tm-tabs [data-tm-tab]").forEach((tab) =>
  tab.addEventListener("click", () => {
    const key = tab.dataset.tmTab;
    document.querySelectorAll("#ev-tm-tabs [data-tm-tab]").forEach((x) => x.classList.toggle("active", x === tab));
    ["night", "after", "clock"].forEach((k) => {
      const pane = $(`ev-tm-pane-${k}`);
      if (pane) pane.classList.toggle("hidden", k !== key);
    });
    if (window.TGBridge) window.TGBridge.haptic("light");
  })
);

document.querySelectorAll("#ev-tm-action [data-tm-action]").forEach((b) =>
  b.addEventListener("click", () => {
    evTmAction = b.dataset.tmAction;
    document.querySelectorAll("#ev-tm-action [data-tm-action]").forEach((x) => {
      x.classList.remove("active-off", "active-on");
      if (x === b) x.classList.add(evTmAction === "off" ? "active-off" : "active-on");
    });
  })
);

document.querySelectorAll("#ev-tm-presets-after [data-tm-min]").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("#ev-tm-presets-after [data-tm-min]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    const m = Number(b.dataset.tmMin);
    $("ev-tm-hours").value = Math.floor(m / 60);
    $("ev-tm-mins").value = m % 60;
  })
);

if ($("btn-ev-tm-add-after")) {
  $("btn-ev-tm-add-after").addEventListener("click", () => {
    const mins = (parseInt($("ev-tm-hours").value, 10) || 0) * 60 + (parseInt($("ev-tm-mins").value, 10) || 0);
    createEvTimer({ action: evTmAction, mode: "after", minutes: mins });
  });
}

if ($("btn-ev-tm-add-sched")) {
  $("btn-ev-tm-add-sched").addEventListener("click", async () => {
    const useOn = $("ev-tm-use-on") && $("ev-tm-use-on").checked;
    const useOff = $("ev-tm-use-off") && $("ev-tm-use-off").checked;
    const msg = $("ev-tm-msg");
    if (!useOn && !useOff) {
      msg.className = "ev-ctrl-feedback err";
      msg.textContent = "Оберіть хоча б один час (Увімкнути або Вимкнути)";
      return;
    }
    if (useOn) await createEvTimer({ action: "on", mode: "at", time_hm: $("ev-tm-clock-on").value });
    if (useOff) await createEvTimer({ action: "off", mode: "at", time_hm: $("ev-tm-clock-off").value });
  });
}

if ($("btn-ev-timer-night")) {
  $("btn-ev-timer-night").addEventListener("click", () => {
    createEvTimer({ preset: "night_tariff" });
  });
}
document.addEventListener("click", async (e) => {
  const cBtn = e.target.closest("[data-cancel-tm]");
  if (!cBtn) return;
  const tid = cBtn.dataset.cancelTm;
  await fetch(`/api/ev/timers/${tid}`, { method: "DELETE" });
  refreshEvTimers();
});

// Live WebSocket
let liveWs = null;
function connectWS() {
  if (liveWs && (liveWs.readyState === WebSocket.OPEN || liveWs.readyState === WebSocket.CONNECTING)) return;
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const qs = window.TGBridge && window.TGBridge.isMiniApp
    ? `?initData=${encodeURIComponent(window.TGBridge.initData)}`
    : "";
  const ws = new WebSocket(`${proto}://${location.host}/ws/live${qs}`);
  liveWs = ws;
  ws.onmessage = (ev) => {
    try {
      renderState(JSON.parse(ev.data));
    } catch (err) {
      console.error("[EnergyWS] renderState error:", err);
    }
  };
  ws.onclose = (ev) => {
    liveWs = null;
    if (ev && ev.code === 4401) return;
    setTimeout(connectWS, 3000);
  };
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    connectWS();
    fetch("/api/live").then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) renderState(d); }).catch(() => {});
  }
});

(async function startDashboard() {
  refreshIcons();
  if (window.PowerFlow) window.PowerFlow.init();
  const ok = window.TGBridge ? await window.TGBridge.boot() : true;
  if (!ok) return;
  navigate((location.hash || "#overview").slice(1), false);
  fetch("/api/live").then((r) => (r.ok ? r.json() : null)).then((d) => { if (d) renderState(d); }).catch(() => {});
  connectWS();
  loadEconomics(true);
})();
