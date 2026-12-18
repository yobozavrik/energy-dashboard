// Повна інтерактивна документація та інструкція з обслуговування Deye SUN-6K-SG05LP1-EU
(function () {
  const PHOTOS = [
    {
      src: "/static/assets/img/eti_panel.jpg",
      title: "Ваш щиток ETI (автомати та байпас)",
      caption:
        "Зліва направо: [1–2] ПАНЕЛІ (два 2P автомати ETI C16 DC — PV1 та PV2) · [3] Сірий рубильник ETI SSQ 240 40A (верх = ІНВЕНТ, середина = 0, низ = МЕРЕЖ байпас) · [4] Вхід ETI C32 (міська мережа GRID) · [5] Вихід ETI C32 (навантаження дому LOAD).",
    },
    {
      src: "/static/assets/img/deye_bottom.jpg",
      title: "Нижня панель Deye SUN-6K-SG05LP1-EU",
      caption:
        "Зліва: чорний поворотний PV SWITCH (вимикач сонячних панелей) · По центру: кругла кнопка ON/OFF із синім кільцем · Знизу: входи PV1/PV2, силові проводи батареї (+ червоний / − чорний), жовтий кабель COM2 (зв'язок BMS батареї), справа Wi-Fi логер Solarman (2 зелені індикатори).",
    },
    {
      src: "/static/assets/img/deye_spec.jpg",
      title: "Заводська табличка Deye SUN-6K",
      caption:
        "Модель SUN-6K-SG05LP1-EU · Номінал AC 6000 Вт (пік 12000 Вт 10с) · Сонце макс. 7800 Вт, MPPT 150–425 В (13 А + 13 А) · Батарея 48 В (40–60 В, до 135 А) · IP65 · Значок 5 min — обов'язкова пауза розряду конденсаторів.",
    },
  ];

  const SECTIONS = [
    {
      id: "reboot-pv",
      cat: "reboot",
      catLabel: "Перезапуск",
      title: "Швидкий скид сонячного входу PV (світло в домі НЕ зникне)",
      tags: "скид pv панелі mppt завис перезапуск перезагрузка без відключення світла c16 dc",
      type: "checklist",
      steps: [
        "Знизу зліва на Deye поверніть чорний поворотний PV SWITCH у положення OFF.",
        "У щитку ETI опустіть вниз обидва ліві автомати ПАНЕЛІ (C16 DC).",
        "Зачекайте 30–60 секунд (на вкладці #solar напруга PV1/PV2 впаде нижче 30 В).",
        "Підніміть вгору обидва автомати ПАНЕЛІ (C16 DC) у щитку.",
        "Поверніть PV SWITCH знизу Deye назад у положення ON.",
        "Зачекайте 30 секунд і перевірте генерацію на вкладці «Сонце PV» (#solar).",
      ],
    },
    {
      id: "reboot-full",
      cat: "reboot",
      catLabel: "Перезапуск",
      title: "Повний перезапуск Deye SUN-6K-SG05LP1-EU (з байпасом ETI SSQ 240)",
      tags: "повний перезапуск вимкнення увімкнення байпас ssq 240 мереж інвент 5 хвилин конденсатори",
      type: "checklist",
      hasTimer: true,
      steps: [
        "У щитку переведіть сірий рубильник ETI SSQ 240 зверху (ІНВЕНТ) → через 0 → вниз (МЕРЕЖ). Дім перейде на міську мережу, світло залишиться.",
        "Знизу Deye натисніть круглу кнопку ON/OFF із синім підсвічуванням — кільце й екран почнуть згасати.",
        "У щитку опустіть вниз праві автомати: спочатку Вихід (C32), потім Вхід (C32).",
        "Знизу Deye поверніть PV SWITCH у OFF, потім у щитку опустіть вниз обидва ліві автомати ПАНЕЛІ (C16 DC).",
        "Вимкніть батарею (автомат та/або кнопку живлення на акумуляторі). Переконайтеся, що екран Deye і Wi-Fi логер повністю погасли.",
        "ПАУЗА 5 ХВИЛИН (як зазначено на заводській табличці: 5 min) — повний розряд конденсаторів. Використовуйте таймер нижче.",
        "Увімкніть батарею (автомат / кнопка на батареї) та зачекайте ~10 секунд, поки прокинеться BMS.",
        "У щитку підніміть вгору Вхід (C32), потім Вихід (C32).",
        "У щитку підніміть вгору обидва ліві автомати ПАНЕЛІ (C16 DC), потім поверніть PV SWITCH знизу Deye в ON.",
        "Знизу Deye натисніть круглу кнопку ON/OFF — засвітиться синє кільце та екран.",
        "Зачекайте 60–90 секунд, поки завершиться Self-Check і з'явиться статус Normal.",
        "У щитку переведіть сірий рубильник ETI SSQ 240 знизу (МЕРЕЖ) → через 0 → вгору (ІНВЕНТ).",
      ],
    },
    {
      id: "bypass",
      cat: "reboot",
      catLabel: "Перезапуск",
      title: "Як перевести дім на міську мережу (ручний байпас ETI SSQ 240)",
      tags: "байпас рубильник ssq 240 мереж інвент аварія відключити інвертор",
      type: "text",
      body: `
        <p>У вашому щитку встановлено трипозиційний перекидний рубильник <strong>ETI SSQ 240 (40A)</strong>:</p>
        <ul>
          <li><strong>Положення ВГОРУ (II — «ІНВЕНТ»):</strong> штатна робота. Дім живиться від виходу інвертора Deye (сонце + батарея + мережа).</li>
          <li><strong>Положення СЕРЕДИНА (0):</strong> дім повністю знеструмлено. Перемикайте через «0» із паузою 1–2 секунди.</li>
          <li><strong>Положення ВНИЗ (I — «МЕРЕЖ»):</strong> прямий байпас. Дім живиться напряму від міської мережі в обхід інвертора — зручно для обслуговування або перезапуску Deye.</li>
        </ul>
      `,
    },
    {
      id: "specs",
      cat: "specs",
      catLabel: "Характеристики",
      title: "Технічні характеристики Deye SUN-6K-SG05LP1-EU (з вашої таблички)",
      tags: "характеристики потужність 6000 7800 mppt 150 425 500 13a батарея 48v 135a ip65 пік 12000",
      type: "kv",
      rows: [
        ["Модель", "SUN-6K-SG05LP1-EU"],
        ["Тип інвертора", "Однофазний гібридний, низьковольтний (48 В), Non-isolated"],
        ["Ступінь захисту / Температура", "IP65 · від -40°C до +60°C (зниження потужності > +45°C)"],
        ["Номінальна потужність AC (Grid / UPS)", "6 000 Вт (6 600 ВА) · Номінальний струм 26.1 А (макс. 28.7 А)"],
        ["Пікова потужність (Stand Alone)", "12 000 Вт протягом 10 секунд · Макс. наскрізний струм байпасу 40 А"],
        ["Макс. потужність сонячних панелей (PV)", "7 800 Вт (2 незалежні MPPT входи)"],
        ["Вхідна напруга PV", "Номінал 370 В · Робочий діапазон 125–500 В · MPPT 150–425 В"],
        ["Вхідний струм PV (PV1 + PV2)", "13 А + 13 А (макс. струм короткого замикання Isc: 17 А + 17 А)"],
        ["Діапазон напруги батареї", "48 В DC (40–60 В DC) · Макс. струм заряду/розряду: 135 А (6000 Вт)"],
        ["Wi-Fi логер", "Solarman V5 (локальний порт 8899)"],
      ],
    },
    {
      id: "modes",
      cat: "modes",
      catLabel: "Режими та TOU",
      title: "Режими роботи (System Work Mode) та Time of Use (TOU)",
      tags: "режими work mode selling first zero export load ct time of use tou grid charge battery first load first",
      type: "text",
      body: `
        <ul>
          <li><strong>Zero Export to Load (встановлено у вас):</strong> інвертор живить лише вихід LOAD (дім) і не віддає енергію в міську мережу. Надлишки сонця йдуть у батарею; коли батарея 100%, генерація обмежується поточним споживанням дому.</li>
          <li><strong>Zero Export to CT:</strong> те саме, але з урахуванням зовнішнього датчика струму (CT) на вводі — дозволяє живити від сонця прилади, підключені до інвертора.</li>
          <li><strong>Selling First:</strong> продаж надлишків у мережу («зелений тариф», потрібне ввімкнення Solar Sell).</li>
          <li><strong>Load First / Battery First (Energy Pattern):</strong> у вас стоїть <strong>Load First</strong> — сонце спочатку живить дім, а залишок заряджає батарею.</li>
          <li><strong>Time of Use (TOU — 6 часових слотів):</strong> задає цільовий рівень заряду батареї (SOC %) по годинах доби. Якщо у слоті стоїть галочка <strong>Grid Charge</strong> і ціль <code>100%</code>, інвертор триматиме батарею зарядженою від мережі на випадок відключень світла (як зараз налаштовано у всіх 6 слотах).</li>
          <li><strong>Рекомендація для економії вдень:</strong> якщо світло стабільне і хочеться максимально використовувати сонце, зніміть галочку <code>Grid Charge</code> у денних слотах (<code>09:00–17:00</code>) і поставте цільовий SOC <code>85–90%</code>.</li>
        </ul>
      `,
    },
    {
      id: "faults",
      cat: "faults",
      catLabel: "Коди помилок",
      title: "Довідник кодів помилок Deye (F01 – F64)",
      tags: "помилки коди fault f13 f18 f20 f22 f23 f24 f26 f29 f34 f35 f41 f42 f56 f58 f63 f64 аварія",
      type: "faults",
      faults: [
        ["F13", "Зміна режиму роботи / скидання", "Штатно при зміні режиму Grid/Work Mode. Перезапустіть інвертор, якщо не зникло за 1 хв."],
        ["F18", "Перевантаження за струмом AC (AC Overcurrent)", "Завелике навантаження на виході LOAD (>6 кВт) або пусковий струм. Вимкніть зайві прилади, перевірте Вихід C32."],
        ["F20", "Перевантаження за струмом DC (DC Overcurrent)", "Стрибок струму з боку батареї або PV. Перевірте автомат батареї та виконайте повний перезапуск."],
        ["F23", "Струм витоку AC (Leakage Current)", "Витік на землю в проводці дому або на вологих панелях. Вимкніть PV і перевірте, чи зникла помилка."],
        ["F24", "Низький опір ізоляції DC", "Потрапила волога в конектор MC4 або пошкоджено кабель панелей на даху. Вимкніть PV, викличте монтажника."],
        ["F26", "Небаланс шини DC (DC Bus Unbalanced)", "Тимчасовий збій внутрішньої шини. Вимкніть інвертор повністю на 5 хвилин і увімкніть знову."],
        ["F29", "Помилка паралельного зв'язку", "Актуально лише для 2+ інверторів. Переконайтеся, що Parallel у налаштуваннях вимкнено."],
        ["F34", "Перевантаження виходу AC (Overload)", "Сумарна потужність у домі перевищила 6000 Вт. Вимкніть потужний прилад (чайник/пральну/Зарядка Ford)."],
        ["F35", "Немає міської мережі (No AC Grid)", "Зникло світло на вводі або вибило автомат Вхід C32. Дім працює від батареї, інвертор сам відновиться."],
        ["F41 / F42", "Напруга мережі поза нормою", "Напруга в мережі нижче ~180 В або вище ~265 В. Перевірте стабілізатор/ввід, Deye чекає нормалізації."],
        ["F56", "Низька напруга шини DC / батареї", "Батарея сильно розряджена (<42 В) або спрацював захист BMS. Перевірте батарею та заряд від мережі."],
        ["F58", "Помилка зв'язку з BMS батареї", "Втрачено зв'язок по жовтому кабелю COM2 (CAN/RS485). Перевірте роз'єм COM2 на Deye та на батареї."],
        ["F63 / F64", "Перегрів радіатора / IGBT (>85°C)", "Перевірте вентилятори знизу/зверху Deye, очистьте пил із ребер охолодження, дайте охолонути."],
      ],
    },
    {
      id: "maintenance",
      cat: "maintenance",
      catLabel: "ТО та безпека",
      title: "Регламент обслуговування (ТО) та техніка безпеки",
      tags: "обслуговування то регламент чистка пил вентилятори зима сніг лід безпека клеми",
      type: "text",
      body: `
        <ul>
          <li><strong>Раз на місяць:</strong> перевіряйте відсутність пилу на повітрозабірниках і вентиляторах Deye; контролюйте температури AC/DC на вкладці <code>#solar</code> (норма AC &lt; 65°C).</li>
          <li><strong>Раз на 6 місяців (весна / осінь):</strong> при повністю знеструмленому щитку (після 5-хвилинної паузи) перевірте затяжку клем у щитку ETI (Вхід/Вихід/ПАНЕЛІ) та візуально стан кабелів батареї.</li>
          <li><strong>Взимку (сніг і мороз):</strong> чистьте панелі лише м'якою щіткою без металевих скребків, щоб не подряпати скло. Пам'ятайте: при <code>-8°C</code> навіть тонка матова кірка льоду або тінь на 1–2 комірках ріже струм усієї послідовної лінії до <code>0.1–0.2 А</code>.</li>
          <li><strong>Головні правила безпеки:</strong>
            <ol>
              <li>Ніколи не роз'єднуйте конектори <code>MC4</code> сонячних панелей під навантаженням (постійний струм 300–400 В дає сильну дугу!). Спочатку завжди вимикайте <code>PV SWITCH</code> і автомати <code>ПАНЕЛІ C16 DC</code>.</li>
              <li>Після повного вимкнення інвертора чекайте щонайменше <strong>5 хвилин</strong> перед будь-якими роботами з клемами.</li>
              <li>Не перекривайте простір навколо Deye (мінімум 30 см зверху/знизу для охолодження).</li>
            </ol>
          </li>
        </ul>
      `,
    },
  ];

  let activeCat = "all";
  let searchQuery = "";
  let timerInterval = null;
  let timerLeft = 300;

  function formatMMSS(sec) {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function renderManual() {
    const host = document.getElementById("inv-manual-root");
    if (!host) return;

    const q = searchQuery.trim().toLowerCase();

    const showPhotos =
      (activeCat === "all" || activeCat === "photos") &&
      (!q || PHOTOS.some((p) => (p.title + " " + p.caption).toLowerCase().includes(q)));

    let html = "";

    if (showPhotos) {
      const matchedPhotos = !q
        ? PHOTOS
        : PHOTOS.filter((p) => (p.title + " " + p.caption).toLowerCase().includes(q));
      html += `
        <div class="reui-frame" style="margin-bottom:14px;">
          <div class="reui-card">
            <div class="card-head">
              <div>
                <div class="card-title">Фото вашої установки (натисніть для збільшення)</div>
                <div class="card-desc">Реальний щиток ETI, нижня панель Deye та заводська табличка</div>
              </div>
            </div>
            <div class="manual-photo-grid">
              ${matchedPhotos
                .map(
                  (p) => `
                <figure class="manual-photo-card" data-zoom="${p.src}" data-zoom-title="${p.title}">
                  <img src="${p.src}" alt="${p.title}" loading="lazy" />
                  <figcaption>
                    <strong>${p.title}</strong>
                    <p>${p.caption}</p>
                  </figcaption>
                </figure>`
                )
                .join("")}
            </div>
          </div>
        </div>
      `;
    }

    const filtered = SECTIONS.filter((sec) => {
      if (activeCat !== "all" && activeCat !== "photos" && sec.cat !== activeCat) return false;
      if (activeCat === "photos") return false;
      if (!q) return true;
      const blob = [
        sec.title,
        sec.tags || "",
        sec.body || "",
        (sec.steps || []).join(" "),
        (sec.rows || []).map((r) => r.join(" ")).join(" "),
        (sec.faults || []).map((f) => f.join(" ")).join(" "),
      ]
        .join(" ")
        .toLowerCase();
      return blob.includes(q);
    });

    if (!filtered.length && !showPhotos) {
      html = `<div class="reui-frame"><div class="reui-card muted">За запитом «${searchQuery}» нічого не знайдено. Спробуйте: <code>перезапуск</code>, <code>F58</code>, <code>байпас</code>, <code>MPPT</code>, <code>TOU</code>.</div></div>`;
    } else {
      html += filtered
        .map((sec) => {
          let inner = "";
          if (sec.type === "checklist") {
            inner = `<ol class="manual-checklist">${sec.steps
              .map(
                (st, i) => `<li><label><input type="checkbox" /><span><strong>Крок ${i + 1}.</strong> ${st}</span></label></li>`
              )
              .join("")}</ol>`;
            if (sec.hasTimer) {
              inner += `
                <div class="manual-timer-box">
                  <div>
                    <strong>Таймер паузи розряду конденсаторів (5 хв)</strong>
                    <div class="card-desc">Запустіть на Кроці 6 після повного вимкнення</div>
                  </div>
                  <div class="manual-timer-ctrl">
                    <span class="mono timer-val" id="reboot-timer-val">${formatMMSS(timerLeft)}</span>
                    <button type="button" class="btn-outline" id="btn-timer-start">Старт 5:00</button>
                    <button type="button" class="btn-outline" id="btn-timer-reset">Скинути</button>
                  </div>
                </div>`;
            }
          } else if (sec.type === "kv") {
            inner = `<div class="detail-list">${sec.rows
              .map(([k, v]) => `<div><span>${k}</span><strong>${v}</strong></div>`)
              .join("")}</div>`;
          } else if (sec.type === "faults") {
            const rows = !q
              ? sec.faults
              : sec.faults.filter((f) => f.join(" ").toLowerCase().includes(q));
            const useRows = rows.length ? rows : sec.faults;
            inner = `<div class="table-wrap"><table>
              <thead><tr><th>Код</th><th>Причина</th><th>Що робити</th></tr></thead>
              <tbody>${useRows
                .map(
                  ([code, reason, fix]) =>
                    `<tr><td><span class="reui-badge crit">${code}</span></td><td><strong>${reason}</strong></td><td>${fix}</td></tr>`
                )
                .join("")}</tbody></table></div>`;
          } else {
            inner = `<div class="manual-prose">${sec.body}</div>`;
          }

          return `
            <div class="reui-frame" style="margin-bottom:14px;">
              <div class="reui-card">
                <div class="card-head">
                  <div class="card-title">${sec.title}</div>
                  <span class="reui-badge">${sec.catLabel}</span>
                </div>
                ${inner}
              </div>
            </div>`;
        })
        .join("");
    }

    host.innerHTML = html;

    // Bind timer buttons if rendered
    const btnStart = document.getElementById("btn-timer-start");
    const btnReset = document.getElementById("btn-timer-reset");
    if (btnStart) {
      btnStart.onclick = () => {
        if (timerInterval) {
          clearInterval(timerInterval);
          timerInterval = null;
          btnStart.textContent = "Продовжити";
          return;
        }
        btnStart.textContent = "Пауза";
        timerInterval = setInterval(() => {
          timerLeft = Math.max(0, timerLeft - 1);
          const v = document.getElementById("reboot-timer-val");
          if (v) v.textContent = formatMMSS(timerLeft);
          if (timerLeft === 0) {
            clearInterval(timerInterval);
            timerInterval = null;
            if (btnStart) btnStart.textContent = "Готово ✓";
          }
        }, 1000);
      };
    }
    if (btnReset) {
      btnReset.onclick = () => {
        if (timerInterval) clearInterval(timerInterval);
        timerInterval = null;
        timerLeft = 300;
        const v = document.getElementById("reboot-timer-val");
        if (v) v.textContent = "05:00";
        if (btnStart) btnStart.textContent = "Старт 5:00";
      };
    }
  }

  function initManual() {
    window.renderDeyeManual = renderManual;

    const searchEl = document.getElementById("manual-search");
    if (searchEl) {
      searchEl.addEventListener("input", (e) => {
        searchQuery = e.target.value;
        renderManual();
      });
    }

    document.querySelectorAll("[data-m-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-m-cat]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        activeCat = btn.dataset.mCat;
        renderManual();
      });
    });

    document.addEventListener("click", (e) => {
      const card = e.target.closest("[data-zoom]");
      const lb = document.getElementById("photo-lightbox");
      if (card && lb) {
        document.getElementById("lb-img").src = card.dataset.zoom;
        document.getElementById("lb-title").textContent = card.dataset.zoomTitle || "";
        lb.classList.add("open");
      } else if (lb && (e.target === lb || e.target.id === "lb-close")) {
        lb.classList.remove("open");
      }
    });

    renderManual();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initManual);
  } else {
    initManual();
  }
})();
