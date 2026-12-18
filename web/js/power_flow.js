/* Live Deye Cloud Isometric SVG Power Flow for Home Energy Dashboard */
(function () {
  const DEADBAND_PV_W = 25;
  const DEADBAND_BAT_W = 35;
  const DEADBAND_GRID_W = 35;
  const DEADBAND_LOAD_W = 25;
  const DEADBAND_EV_W = 25;

  let initialized = false;
  const prevWireSig = {};

  function el(id) {
    return document.getElementById(id);
  }

  function evLbl(cid) {
    if (typeof window.evName === "function") return window.evName(cid);
    return cid === "bmw" ? "Зарядка 2" : "Зарядка 1";
  }

  function setTxt(id, value) {
    const node = el(id);
    if (node) node.textContent = value;
  }

  function fmtWatts(w) {
    const a = Math.abs(Number(w) || 0);
    if (a >= 1000) return `${(a / 1000).toFixed(2)} кВт`;
    return `${Math.round(a)} Вт`;
  }

  function speedBucket(w) {
    const a = Math.abs(Number(w) || 0);
    if (a < 25) return null;
    if (a < 400) return "2.6s";
    if (a < 1500) return "1.8s";
    if (a < 3000) return "1.25s";
    return "0.85s";
  }

  function wireMarkup(key, d) {
    return `
      <g class="pf-wire-grp" id="pf-wg-${key}">
        <path id="pf-path-${key}" d="${d}" class="pf-wire-bg" />
        <path id="pf-act-${key}" d="${d}" class="pf-wire-active" filter="url(#pf-glow)" style="display:none" />
        <circle id="pf-dot1-${key}" class="pf-dot" r="3.4" filter="url(#pf-glow)" style="display:none">
          <animateMotion id="pf-an1-${key}" dur="2s" repeatCount="indefinite" keyPoints="0;1" keyTimes="0;1" calcMode="linear">
            <mpath href="#pf-path-${key}" />
          </animateMotion>
        </circle>
        <circle id="pf-dot2-${key}" class="pf-dot" r="2.3" fill="#ffffff" opacity="0.9" style="display:none">
          <animateMotion id="pf-an2-${key}" dur="2s" begin="-1s" repeatCount="indefinite" keyPoints="0;1" keyTimes="0;1" calcMode="linear">
            <mpath href="#pf-path-${key}" />
          </animateMotion>
        </circle>
      </g>`;
  }

  function buildSvg() {
    const defs = `
      <defs>
        <linearGradient id="pf-inv-grad" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="#f1f5f9" />
          <stop offset="100%" stop-color="#94a3b8" />
        </linearGradient>
        <filter id="pf-glow" x="-40%" y="-40%" width="180%" height="180%">
          <feGaussianBlur stdDeviation="2.2" result="b" />
          <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
      </defs>`;

    const wires = [
      wireMarkup("grid", "M 175 45 L 175 88"),
      wireMarkup("pv", "M 159 134 L 159 146 L 44 146 L 44 166"),
      wireMarkup("bat", "M 170 138 L 170 150 L 130 150 L 130 166"),
      wireMarkup("house", "M 180 138 L 180 150 L 220 150 L 220 166"),
      wireMarkup("ford", "M 191 134 L 191 146 L 306 146 L 306 166"),
    ].join("");

    return `
      <svg class="pf-svg" viewBox="0 0 350 256" role="img" aria-label="Ізометрична схема потоків енергії Deye">
        ${defs}
        ${wires}

        <!-- Top: Grid Pylon -->
        <g class="pf-node" data-route="grid">
          <rect x="118" y="0" width="114" height="84" rx="10" fill="transparent" />
          <g transform="translate(157,2)">
            <path id="pf-ico-pylon" d="M18 2L11 36M18 2L25 36M7 12h22M5 21h26M12 24l12-12M24 24L12 12M9 36h18" fill="none" stroke="#94a3b8" stroke-width="1.65" stroke-linejoin="round" />
            <g id="pf-grid-off-x" style="display:none">
              <circle cx="29" cy="8" r="5.5" fill="#f43f5e" />
              <path d="M27 6l4 4M31 6l-4 4" stroke="#ffffff" stroke-width="1.4" />
            </g>
          </g>
          <text id="pf-grid-sub" x="175" y="56" text-anchor="middle" class="pf-iso-lbl">Мережа · — В</text>
          <text id="pf-grid-val" x="175" y="72" text-anchor="middle" class="pf-iso-val">—</text>
        </g>

        <!-- Center: Isometric Deye Inverter -->
        <g class="pf-node" data-route="solar" data-solar-tab="config">
          <rect x="138" y="84" width="74" height="58" rx="10" fill="transparent" />
          <g transform="translate(153,88)">
            <rect x="6" y="4" width="32" height="44" rx="5" fill="url(#pf-inv-grad)" stroke="#475569" stroke-width="1.1" />
            <rect x="11" y="10" width="22" height="20" rx="2" fill="#0b1220" />
            <rect x="14" y="13" width="16" height="8" rx="1" fill="#1e293b" />
            <path id="pf-inv-led" d="M10 38h24" stroke="#38bdf8" stroke-width="2.6" stroke-linecap="round" />
            <circle id="pf-inv-dot" cx="22" cy="25" r="2" fill="#10b981" />
          </g>
          <text id="pf-inv-temp" x="205" y="116" class="pf-iso-mini">—° / —°</text>
        </g>

        <!-- Bottom 1: Solar Panel (PV) -->
        <g class="pf-node" data-route="solar">
          <rect x="4" y="162" width="80" height="88" rx="10" fill="transparent" />
          <g transform="translate(22,168)">
            <polygon id="pf-ico-solar-face" points="8,4 38,0 34,24 2,28" fill="#1e293b" stroke="#64748b" stroke-width="1.2" />
            <path d="M17 3L13 27M27 2L23 25M6 12l30-3M4 20l30-3" stroke="#94a3b8" stroke-width="0.9" opacity="0.7" />
            <path d="M18 26v7M12 33h14" stroke="#64748b" stroke-width="1.6" stroke-linecap="round" />
          </g>
          <text x="44" y="218" text-anchor="middle" class="pf-iso-lbl">Сонце PV</text>
          <text id="pf-pv-val" x="44" y="234" text-anchor="middle" class="pf-iso-val">—</text>
          <text id="pf-pv-sub" x="44" y="247" text-anchor="middle" class="pf-iso-mini">PV1 · PV2</text>
        </g>

        <!-- Bottom 2: Battery ESS -->
        <g class="pf-node" data-route="battery">
          <rect x="88" y="162" width="84" height="88" rx="10" fill="transparent" />
          <g transform="translate(112,166)">
            <rect x="6" y="6" width="24" height="28" rx="4" fill="#cbd5e1" stroke="#64748b" stroke-width="1.2" />
            <rect x="12" y="2" width="12" height="4" rx="1.5" fill="#94a3b8" />
            <rect id="pf-bat-fill" x="10" y="12" width="16" height="18" rx="2" fill="#10b981" opacity="0.88" />
            <rect x="10" y="12" width="16" height="18" rx="2" fill="none" stroke="#475569" stroke-width="1" />
          </g>
          <text id="pf-bat-soc" x="130" y="218" text-anchor="middle" class="pf-iso-lbl">АКБ —%</text>
          <text id="pf-bat-val" x="130" y="234" text-anchor="middle" class="pf-iso-val">—</text>
          <text id="pf-bat-sub" x="130" y="247" text-anchor="middle" class="pf-iso-mini">—</text>
        </g>

        <!-- Bottom 3: Home Load -->
        <g class="pf-node" data-route="grid">
          <rect x="176" y="162" width="88" height="88" rx="10" fill="transparent" />
          <g transform="translate(198,166)">
            <polygon points="22,2 40,14 22,22 4,14" fill="#475569" stroke="#94a3b8" stroke-width="1" />
            <polygon points="6,15 22,22 22,35 6,28" fill="#cbd5e1" />
            <polygon points="22,22 38,15 38,28 22,35" fill="#94a3b8" />
            <rect x="11" y="21" width="5" height="6" fill="#38bdf8" opacity="0.88" />
            <rect x="27" y="21" width="5" height="6" fill="#fbbf24" opacity="0.8" />
          </g>
          <text id="pf-house-lbl" x="220" y="218" text-anchor="middle" class="pf-iso-lbl">Дім</text>
          <text id="pf-house-val" x="220" y="234" text-anchor="middle" class="pf-iso-val">—</text>
          <text id="pf-house-sub" x="220" y="247" text-anchor="middle" class="pf-iso-mini">—% із 6 кВт</text>
        </g>

        <!-- Bottom 4: EV Charger -->
        <g class="pf-node" data-route="ev">
          <rect x="266" y="162" width="80" height="88" rx="10" fill="transparent" />
          <g transform="translate(286,168)">
            <rect id="pf-ico-ford-box" x="4" y="6" width="32" height="20" rx="5" fill="#1e293b" stroke="#64748b" stroke-width="1.5" />
            <path id="pf-ico-ford-bolt" d="M18 10l-4 7h4l-1 6 5-7h-4l1-6z" fill="#64748b" />
            <path d="M10 26v5M30 26v5" stroke="#64748b" stroke-width="2" stroke-linecap="round" />
          </g>
          <text id="pf-ford-lbl" x="306" y="218" text-anchor="middle" class="pf-iso-lbl">EV</text>
          <text id="pf-ford-val" x="306" y="234" text-anchor="middle" class="pf-iso-val">—</text>
          <text id="pf-ford-iso-sub" x="306" y="247" text-anchor="middle" class="pf-iso-mini">—</text>
        </g>
      </svg>`;
  }

  function updateWire(key, active, dir, color, watts, offline) {
    const bg = el(`pf-path-${key}`);
    const act = el(`pf-act-${key}`);
    const d1 = el(`pf-dot1-${key}`);
    const d2 = el(`pf-dot2-${key}`);
    const an1 = el(`pf-an1-${key}`);
    const an2 = el(`pf-an2-${key}`);
    if (!bg || !act || !d1 || !d2 || !an1 || !an2) return;

    const dur = active ? speedBucket(watts) : null;
    const isOn = Boolean(active && dur && !offline);
    const sig = `${isOn ? 1 : 0}:${dir}:${color}:${dur || ""}:${offline ? 1 : 0}`;
    if (prevWireSig[key] === sig) return;
    prevWireSig[key] = sig;

    bg.setAttribute("class", offline ? "pf-wire-off" : "pf-wire-bg");

    if (!isOn) {
      act.style.display = "none";
      d1.style.display = "none";
      d2.style.display = "none";
      return;
    }

    const kp = dir < 0 ? "1;0" : "0;1";
    const halfSec = -(parseFloat(dur) / 2).toFixed(2) + "s";
    act.setAttribute("stroke", color);
    act.style.display = "";
    d1.setAttribute("fill", color);
    d1.style.display = "";
    d2.style.display = "";

    an1.setAttribute("dur", dur);
    an1.setAttribute("keyPoints", kp);
    an2.setAttribute("dur", dur);
    an2.setAttribute("begin", halfSec);
    an2.setAttribute("keyPoints", kp);
    try {
      if (typeof an1.beginElement === "function") an1.beginElement();
    } catch {}
  }

  function init() {
    const stage = el("pf-stage");
    if (!stage || initialized) return;
    stage.innerHTML = buildSvg();
    initialized = true;
  }

  function update(state, voltFn) {
    init();
    if (!initialized) return;

    const deye = state.deye || {};
    const ev = state.ev || {};
    const cfg = state.settings_public || {};
    const maxW = Number(cfg.deye_max_power_w || 5000);

    const modeBadge = el("pf-mode-badge");
    const subEl = el("pf-subtitle");
    const okRing = el("pf-plant-ok");

    if (!deye.online) {
      if (okRing) {
        okRing.textContent = "!";
        okRing.classList.add("offline");
      }
      if (modeBadge) {
        modeBadge.textContent = deye.ip ? `Deye офлайн (.${String(deye.ip).split(".").pop()})` : "Deye офлайн";
        modeBadge.className = "reui-badge crit";
      }
      if (subEl) subEl.textContent = "Немає зв'язку з інвертором · перепідключення";
      setTxt("pf-grid-sub", "Мережа");
      setTxt("pf-grid-val", "Офлайн");
      setTxt("pf-inv-temp", "—");
      setTxt("pf-pv-val", "—");
      setTxt("pf-pv-sub", "офлайн");
      setTxt("pf-bat-soc", "АКБ —%");
      setTxt("pf-bat-val", "—");
      setTxt("pf-bat-sub", "—");
      setTxt("pf-house-val", "—");
      setTxt("pf-house-sub", "офлайн");
      const invDot = el("pf-inv-dot");
      if (invDot) invDot.setAttribute("fill", "#f43f5e");
      updateWire("grid", false, 1, "#0ea5e9", 0, true);
      updateWire("pv", false, 1, "#f59e0b", 0, true);
      updateWire("bat", false, 1, "#10b981", 0, true);
      updateWire("house", false, 1, "#6366f1", 0, true);
    } else {
      if (okRing) {
        okRing.textContent = "✓";
        okRing.classList.remove("offline");
      }
      const pv1 = Number(deye.pv1_w || 0);
      const pv2 = Number(deye.pv2_w || 0);
      const pvTot = Number(deye.pv_total_w || 0);
      const batSoc = Number(deye.bat_soc || 0);
      const batW = Number(deye.bat_w || 0);
      const gridOnline = Boolean(deye.grid_online);
      const gridW = Number(deye.grid_w || 0);
      const loadW = Number(deye.load_w || 0);
      const chargers = state.ev_chargers || {};
      const evFord = chargers.ford || ev;
      const evBmw = chargers.bmw || {};
      const fordW = evFord.online ? Number(evFord.power_w || 0) : 0;
      const bmwW = evBmw.online ? Number(evBmw.power_w || 0) : 0;
      const evW = fordW + bmwW;
      const bothCharging = fordW >= DEADBAND_EV_W && bmwW >= DEADBAND_EV_W;
      const houseOnlyW = Math.max(0, loadW - evW);

      if (modeBadge) {
        if (!gridOnline) {
          modeBadge.textContent = "БЛЕКАУТ · Від АКБ";
          modeBadge.className = "reui-badge crit";
        } else if (evFord.deferred_until_100 || evBmw.deferred_until_100) {
          modeBadge.textContent = "Захист 24А · Черга EV";
          modeBadge.className = "reui-badge warn";
        } else if (evW >= DEADBAND_EV_W) {
          const evTag = bothCharging ? "EV×2" : (bmwW >= DEADBAND_EV_W ? evLbl("bmw") : evLbl("ford"));
          modeBadge.textContent = `${evTag} ${fmtWatts(evW)} · Норма`;
          modeBadge.className = "reui-badge violet";
        } else {
          modeBadge.textContent = `Мережа · ${Math.round(Number(deye.grid_v || 0))} В`;
          modeBadge.className = "reui-badge ok";
        }
      }
      if (subEl) {
        const cs = deye.config_summary || {};
        subEl.textContent = deye.stale
          ? "Дані застаріли · оновлення..."
          : `Deye 6K · ${cs.work_mode || "Zero Export"}`;
      }

      // Grid pylon
      const offX = el("pf-grid-off-x");
      const pylon = el("pf-ico-pylon");
      if (offX) offX.style.display = gridOnline ? "none" : "";
      if (pylon) pylon.setAttribute("stroke", gridOnline ? "#94a3b8" : "#f43f5e");
      if (!gridOnline) {
        setTxt("pf-grid-sub", "Мережа · 0 В");
        setTxt("pf-grid-val", "Блекаут");
      } else {
        setTxt("pf-grid-sub", `Мережа · ${deye.grid_v ?? 0} В`);
        setTxt("pf-grid-val", gridW < -DEADBAND_GRID_W ? `Експ. ${fmtWatts(gridW)}` : fmtWatts(gridW));
      }

      // Inverter
      const invLed = el("pf-inv-led");
      const invDot = el("pf-inv-dot");
      if (invLed) invLed.setAttribute("stroke", gridOnline ? "#38bdf8" : "#f59e0b");
      if (invDot) invDot.setAttribute("fill", "#10b981");
      setTxt("pf-inv-temp", `${Math.round(Number(deye.inv_temp || 0))}°/${Math.round(Number(deye.dc_temp || 0))}°`);

      // Solar PV
      const solarFace = el("pf-ico-solar-face");
      if (solarFace) solarFace.setAttribute("fill", pvTot >= DEADBAND_PV_W ? "#1d4ed8" : "#1e293b");
      setTxt("pf-pv-val", fmtWatts(pvTot));
      setTxt("pf-pv-sub", pvTot > 0 ? `${pv1} + ${pv2}` : "ніч / 0 Вт");

      // Battery fill & text
      const batFill = el("pf-bat-fill");
      const batColor = batSoc < 20 ? "#f43f5e" : batSoc < 50 ? "#f59e0b" : "#10b981";
      if (batFill) {
        const h = Math.max(3, Math.round((Math.max(0, Math.min(100, batSoc)) / 100) * 18));
        batFill.setAttribute("y", String(30 - h));
        batFill.setAttribute("height", String(h));
        batFill.setAttribute("fill", batColor);
      }
      setTxt("pf-bat-soc", `АКБ ${batSoc}%`);
      if (batW <= -DEADBAND_BAT_W) {
        setTxt("pf-bat-val", `+${fmtWatts(batW)}`);
        setTxt("pf-bat-sub", "Заряд");
      } else if (batW >= DEADBAND_BAT_W) {
        setTxt("pf-bat-val", `-${fmtWatts(batW)}`);
        setTxt("pf-bat-sub", "Розряд");
      } else {
        setTxt("pf-bat-val", `${Math.abs(batW)} Вт`);
        setTxt("pf-bat-sub", "Очікування");
      }

      // House
      const loadPct = Math.round((loadW / Math.max(1, maxW)) * 100);
      setTxt("pf-house-val", fmtWatts(houseOnlyW));
      setTxt("pf-house-sub", evW >= DEADBAND_EV_W ? `Інв: ${fmtWatts(loadW)}` : `${loadPct}% із ${(maxW / 1000).toFixed(0)} кВт`);

      // Side panel: voltage + 4 day tiles
      if (typeof voltFn === "function") {
        const vs = voltFn(deye.grid_v);
        const vb = el("pf-volt-badge");
        if (vb) {
          vb.textContent = vs.label;
          vb.className = `reui-badge ${vs.cls}`;
        }
        const vm = el("pf-volt-marker");
        if (vm) {
          const pct = Math.max(0, Math.min(100, ((Number(deye.grid_v || 230) - 180) / 80) * 100));
          vm.style.left = `${pct}%`;
        }
      }
      setTxt("pf-day-pv", `${deye.daily_pv_kwh ?? 0} кВт·год`);
      setTxt("pf-total-pv", `Усього: ${deye.total_pv_kwh ?? 0} кВт·год`);
      setTxt("pf-day-bat", `${deye.daily_bat_charge_kwh ?? 0} / ${deye.daily_bat_discharge_kwh ?? 0}`);
      setTxt("pf-bat-meta", `${deye.bat_v ?? "—"} В · ${deye.bat_temp ?? "—"} °C`);
      setTxt("pf-day-buy", `${deye.daily_grid_buy_kwh ?? 0} кВт·год`);
      setTxt("pf-day-load", `Дім: ${deye.daily_load_kwh ?? 0} кВт·год`);

      // Animated isometric wires
      updateWire(
        "grid",
        gridOnline && Math.abs(gridW) >= DEADBAND_GRID_W,
        gridW < 0 ? -1 : 1,
        gridW < 0 ? "#10b981" : "#38bdf8",
        gridW,
        !gridOnline
      );
      updateWire("pv", pvTot >= DEADBAND_PV_W, 1, "#fbbf24", pvTot, false);
      updateWire(
        "bat",
        Math.abs(batW) >= DEADBAND_BAT_W,
        batW < 0 ? 1 : -1,
        batW < 0 ? "#10b981" : "#fbbf24",
        batW,
        false
      );
      updateWire("house", houseOnlyW >= DEADBAND_LOAD_W, 1, "#38bdf8", houseOnlyW, false);
    }

    // EV node (charger 1 / charger 2 / combined)
    const chargers2 = state.ev_chargers || {};
    const evF2 = chargers2.ford || ev;
    const evB2 = chargers2.bmw || {};
    const fW2 = evF2.online ? Number(evF2.power_w || 0) : 0;
    const bW2 = evB2.online ? Number(evB2.power_w || 0) : 0;
    const bothChg = fW2 >= DEADBAND_EV_W && bW2 >= DEADBAND_EV_W;
    const activeEv = (bW2 >= DEADBAND_EV_W && fW2 < DEADBAND_EV_W)
      ? evB2
      : (!evF2.online && evB2.online ? evB2 : evF2);
    const evW = bothChg ? (fW2 + bW2) : (activeEv.online ? Number(activeEv.power_w || 0) : 0);
    setTxt("pf-ford-lbl", bothChg ? "EV×2" : evLbl(activeEv.charger_id));
    setTxt("pf-ford-title", bothChg ? `${evLbl("ford")} + ${evLbl("bmw")}` : (activeEv.name || evLbl(activeEv.charger_id)));
    const isWait = activeEv.switch_state !== true && activeEv.deferred_until_100 === true;
    const fordBox = el("pf-ico-ford-box");
    const fordBolt = el("pf-ico-ford-bolt");
    const fordValEl = el("pf-ford-val");

    if (!activeEv.online && !bothChg) {
      setTxt("pf-ford-val", "Відкл.");
      const last = activeEv.last_session;
      setTxt("pf-ford-iso-sub", last ? `Ост: ${Number(last.kwh_total || 0).toFixed(1)} кВт·г` : "офлайн");
      if (fordBox) fordBox.setAttribute("stroke", "#64748b");
      if (fordBolt) fordBolt.setAttribute("fill", "#64748b");
      if (fordValEl) fordValEl.style.fill = "var(--muted)";

      setTxt("pf-day-ford", activeEv.status_label || "Відключено");
      setTxt("pf-ford-sub", last ? `Ост. сесія: ${Number(last.cost_uah || 0).toFixed(0)} грн` : "Немає в мережі");
    } else if (isWait) {
      setTxt("pf-ford-val", "Черга");
      setTxt("pf-ford-iso-sub", `Чекає 100% (${deye.bat_soc ?? "—"}%)`);
      if (fordBox) fordBox.setAttribute("stroke", "#f59e0b");
      if (fordBolt) fordBolt.setAttribute("fill", "#f59e0b");
      if (fordValEl) fordValEl.style.fill = "var(--amber)";

      setTxt("pf-day-ford", "⏳ У черзі 100%");
      setTxt("pf-ford-sub", activeEv.guard_reason || "Пріоритет АКБ Deye");
    } else if (bothChg || activeEv.switch_state === true || evW >= DEADBAND_EV_W) {
      const aTxt = bothChg
        ? `${(Number(evF2.current_a || 0) + Number(evB2.current_a || 0)).toFixed(0)}А`
        : (activeEv.set_current_a ? `${activeEv.set_current_a}А` : `${Number(activeEv.current_a || 0).toFixed(0)}А`);
      const sKwh = bothChg
        ? (Number(evF2.session_kwh || 0) + Number(evB2.session_kwh || 0))
        : Number(activeEv.session_kwh || 0);
      setTxt("pf-ford-val", evW >= DEADBAND_EV_W ? fmtWatts(evW) : "Готова");
      setTxt("pf-ford-iso-sub", `${aTxt} · ${sKwh.toFixed(1)} кВт·г`);
      if (fordBox) fordBox.setAttribute("stroke", "#a855f7");
      if (fordBolt) fordBolt.setAttribute("fill", "#a855f7");
      if (fordValEl) fordValEl.style.fill = "var(--violet)";

      const sCost = bothChg
        ? (Number(evF2.session_cost_uah || 0) + Number(evB2.session_cost_uah || 0))
        : Number(activeEv.session_cost_uah ?? 0);
      setTxt("pf-day-ford", bothChg ? `${(evW / 1000).toFixed(2)} кВт · 2 зарядки` : `${(activeEv.power_kw ?? 0).toFixed(2)} кВт · ${Number(activeEv.current_a ?? 0).toFixed(1)} А`);
      setTxt("pf-ford-sub", `Сесія: ${sKwh.toFixed(2)} кВт·г (${sCost.toFixed(0)} грн)`);
    } else {
      setTxt("pf-ford-val", "Вимк.");
      setTxt("pf-ford-iso-sub", activeEv.set_current_a ? `Ліміт ${activeEv.set_current_a}А` : "Очікування");
      if (fordBox) fordBox.setAttribute("stroke", "#10b981");
      if (fordBolt) fordBolt.setAttribute("fill", "#10b981");
      if (fordValEl) fordValEl.style.fill = "var(--text)";

      setTxt("pf-day-ford", "Вимкнено");
      setTxt("pf-ford-sub", activeEv.guard_wait_deye_100 ? "🛡 Захист 100% Deye" : "Готова до запуску");
    }

    updateWire("ford", (bothChg || (activeEv.online && evW >= DEADBAND_EV_W)), 1, "#a855f7", evW, false);
  }

  window.PowerFlow = { init, update };
})();
