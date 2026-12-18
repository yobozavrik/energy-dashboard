# Home Energy Dashboard — технічна документація та архітектура (v2.8.1)

**Версія:** `2.8.1` (прогноз запасу енергії, дві зарядки EV, захист вводу 24 А, графіки Обленерго, погода)  
**Дата актуалізації:** `2026-12-18`  
**Мова інтерфейсу:** українська (`uk`) — веб-панель, Mini App, сповіщення та Telegram-бот.  
**Сервер 24/7 (приклад):** Android + Termux, `http://<HOST_IP>:8090` (SSH `:8022`, сесія `tmux` `energy`: вікна `api` + `tunnel`)  
**Telegram Bot / Mini App:** `@your_energy_bot` (HTTPS через `cloudflared`)

---

## 1. Паспорт системи та склад обладнання

Автономна система моніторингу, обліку, аналітики та керування домашньою енергетикою в стилі **ReUI Monochrome Ops (Dark/Light)** з ізометричною схемою потоків енергії. Працює 24/7 у локальній мережі без залежності від хмар Deye та Tuya, із захищеним доступом через **Telegram Bot + Telegram Mini App (iOS / Android)**.

| Компонент | Модель / джерело | Адреса / ідентифікатор | Режим роботи |
|---|---|---|---|
| **Сервер 24/7** | Android + Termux (будь-який ARM64), Windows або Linux | `<HOST_IP>:8090` · SSH `:8022` · `Termux:Boot` | `tmux` (`api` = `uvicorn`, `tunnel` = `cloudflared`), Python 3.11+ |
| **Інвертор** | **Deye SUN-6K-SG05LP1-EU** (6 кВт AC / 7.8 кВт PV, 1 фаза, 48 В) | `<DEYE_IP>:8899` · логер Solarman V5 | **Лише читання** (`Modbus 0x03` через Solarman V5) |
| **Зарядки EV (1–2 шт.)** | **Tuya Smart EV Charger (`qccdz`)** · FW `2.0.0` | `<EV_IP>:6668` · протокол `v3.5` | Локальний `tinytuya` + постійний PUSH-потік (`DPS 6` В/А/Вт), УВІМК/ВИМК (`DPS 18`), струм **лише `10 / 13 / 16 / 20 А`** (`DPS 4`), взаємне блокування, автозахист **100% АКБ Deye**. Інструкція: [EV_CHARGERS.md](EV_CHARGERS.md) |
| **Роутер** | Будь-який з Wi-Fi 2.4 ГГц | DHCP-резервації для інвертора й зарядок | Рекомендації — розділ 5.2 |
| **Погода** | **Open-Meteo API** (без ключа) | `WEATHER_LAT` / `WEATHER_LON` / `WEATHER_CITY` у `.env` | HTTP GET, кеш 10 хв, «Сьогодні» / «Завтра» + запис у SQLite |
| **Графіки відключень** | **АТ «Чернівціобленерго»** | `https://oblenergo.cv.ua/shutdowns/` + `?next` · група `OUTAGE_GROUP` (1–12) | Парсер «Сьогодні + Завтра» (48 слотів), кеш **120 с**, детектор змін графіка |
| **Telegram Bot & Mini App** | `@your_energy_bot` | Bot API long-polling + миттєві Push (`< 1 с`) + HTTPS Mini App | HMAC-SHA256 `initData` + `HttpOnly` cookie + білий список `TG_ALLOWED_USER_IDS` |
| **Сховище** | **SQLite (WAL)** | `data/energy.db` | **10 таблиць**, один переносний файл + архів `/api/archive/*` |
| **Логи та бекапи** | `logs/energy.log` + `backups/` | 2 МБ × 3 файли, маскування токена | Щоденний SQLite Online Backup (`.db.gz`, 7 копій + Telegram, без секретів) · стиснення семплів > 30 днів у 120-секундні відрізки |

---

## 2. Граф архітектури

```mermaid
flowchart TB
    subgraph HW["Обладнання в LAN та зовнішні джерела"]
        DEYE["Deye SUN-6K-SG05LP1-EU\n:8899 · Solarman V5\nModbus 0x03 (лише читання)"]
        EVS["Зарядки EV 1–2 шт. (Tuya v3.5)\n:6668\nDPS 18 (реле) · DPS 4 (10/13/16/20 А) · DPS 6"]
        METEO["Open-Meteo API\n24 год Сьогодні/Завтра + 14 днів"]
        OBL["oblenergo.cv.ua/shutdowns/ + ?next\n48 слотів на добу"]
    end

    subgraph COLLECTORS["Колектори, автозахист і рушії (asyncio)"]
        LOOP["Цикл опитування (5 с)\n+ автозахист 24 А (100% Deye) + блокування двох EV"]
        DC["collectors/deye.py\n1 TCP-сокет · Live 5 с · PV 20 с · TOU 120 с"]
        EC["collectors/ev_tuya.py\n2× EvCollector · PUSH DPS 6\nжорсткий фільтр струму (10,13,16,20)"]
        WC["collectors/weather.py\nкеш 10 хв · радіація"]
        OC["collectors/outages.py\nкеш 120 с · детектор змін · План vs Факт"]
        FC["core/forecast.py\nзапас ходу · до ранку · заряд · відключення\nнезалежність · «Сонце в гривнях»"]
        AE["core/alerts.py\nсвітло є/немає, SOC, перевантаження"]
        TM["Виконавець таймерів EV\nперевірка 5 с · відкладений старт до 100% АКБ"]
    end

    subgraph DB["SQLite WAL: data/energy.db (10 таблиць)"]
        T_DEYE["deye_samples (10 с)"]
        T_EV["ev_sessions + ev_samples + ev_timers\n(charger_id: ford / bmw — внутрішні ідентифікатори слотів)"]
        T_OUT["grid_outages + outage_schedules\n+ outage_schedule_changes"]
        T_W["weather_samples (10 хв)"]
        T_SYS["alerts_log + settings"]
    end

    subgraph API_LAYER["FastAPI + безпека (:8090)"]
        AUTH["core/tg_auth.py\nHMAC-SHA256 + cookie + довіра LAN\nперевірка Origin/Host (CSRF, DNS rebinding)"]
        REST["main.py\nREST API (/api/forecast, /api/economics, /api/archive/* …)\nмаскування секретів ********"]
        WS["WebSocket /ws/live\nlatest_state кожні 5 с"]
        LOG["core/logging_setup.py\nlogs/energy.log (2 МБ × 3)"]
    end

    subgraph TG_LAYER["Telegram-бот і HTTPS-тунель"]
        BOT["bot/tg_bot.py\n/status /ev /outages /alerts"]
        PUSH["Черга Push\nasyncio.Queue (< 1 с)"]
        TUN["HTTPS-тунель (tmux: tunnel)\ncloudflared Quick/Named"]
    end

    subgraph CLIENTS["Клієнти"]
        WEB_LOCAL["Браузер у LAN\nhttp://<HOST_IP>:8090"]
        TG_APP["Telegram Mini App\npower_flow.js + app.js + tg_bridge.js"]
        TG_CHAT["Чат із ботом\nкоманди + inline-кнопки + Push"]
    end

    DEYE -->|Modbus 0x03| DC
    EVS <-->|TCP 6668 · Local Key| EC
    METEO -->|HTTPS JSON| WC
    OBL -->|HTTPS HTML| OC

    LOOP --> DC & EC & WC & OC & TM & FC
    DC & EC --> AE
    LOOP -->|автозахист: пауза <100% / автостарт 100%| EC
    TM -->|set_power / черга| EC
    DC --> T_DEYE
    EC --> T_EV
    TM <--> T_EV
    WC --> T_W
    OC --> T_OUT
    AE --> T_SYS
    T_DEYE --> FC
    OC -->|зміна графіка / завтра| PUSH
    FC -->|нагадування перед відключенням| PUSH
    AE -->|світло, SOC, перевантаження| PUSH
    TM -->|таймер / автозахист| PUSH

    T_DEYE & T_EV & T_OUT & T_W & T_SYS <--> REST
    LOOP -->|latest_state| REST & WS
    AUTH --> REST & WS
    DC & EC & OC & BOT -.-> LOG

    BOT <--> REST & EC
    PUSH -->|Telegram Bot API| TG_CHAT
    BOT <-->|Telegram Bot API| TG_CHAT
    WEB_LOCAL <-->|LAN напряму| AUTH
    TG_APP <-->|HTTPS + WSS + initData| TUN
    TUN <--> AUTH
```

---

## 3. Діаграми послідовності

### 3.1. Цикл опитування, детектор змін графіка та миттєвий Push

```mermaid
sequenceDiagram
    participant Loop as _poll_loop (5 с)
    participant Deye as Deye :8899 (читання)
    participant EV as Зарядка EV :6668
    participant Obl as oblenergo.cv.ua
    participant Alerts as AlertEngine / детектор змін
    participant FC as forecast.py
    participant DB as SQLite
    participant Push as Черга Push (<1 с)
    participant Clients as Mini App / браузер

    loop Кожні 5 секунд
        Loop->>Deye: Modbus 0x03 (1 сокет: Live 5 с / PV 20 с / TOU 120 с)
        Loop->>EV: tinytuya (PUSH DPS 6 В/А/Вт + статус)
        opt Кеш 120 с минув
            Loop->>Obl: GET /shutdowns/ + /shutdowns/?next
            Obl-->>Alerts: порівняння 48 слотів із SQLite
            opt Графік змінено або з'явилося «Завтра»
                Alerts->>DB: INSERT outage_schedule_changes + alerts_log
                Alerts->>Push: enqueue("outage", diff)
            end
        end
        Loop->>FC: прогноз (SOC, профіль навантаження за 7 днів, графік)
        opt Відключення за графіком через ≤ N хв
            FC->>DB: alerts_log (outage_reminder_<ts>, без дублів)
            FC->>Push: нагадування з прогнозом АКБ
        end
        Loop->>Alerts: evaluate(deye, ev, settings)
        opt Світло зникло / з'явилося / SOC < порогу
            Alerts->>DB: INSERT alerts_log
            Alerts->>Push: enqueue("outage" / "battery")
        end
        Loop->>DB: перевірка ev_timers → set_power(DPS 18)
        Loop->>DB: запис deye_samples (10 с), погоди (10 хв)
        Loop->>Clients: WebSocket /ws/live — JSON latest_state
    end
```

### 3.2. Безпека та авторизація Telegram Mini App

```mermaid
sequenceDiagram
    participant User as Користувач (iOS / Android)
    participant TG as Telegram WebApp SDK
    participant Proxy as HTTPS-тунель
    participant Auth as core/tg_auth.py
    participant API as FastAPI + WS /ws/live

    User->>TG: Натискає «⚡ Панель»
    TG->>Proxy: GET / (HTML + tg_bridge.js)
    TG->>Proxy: POST /api/auth/telegram { initData }
    Proxy->>Auth: X-Forwarded-For + initData
    Auth->>Auth: HMAC-SHA256("WebAppData", TG_BOT_TOKEN)
    Auth->>Auth: auth_date (< 24 год) і user.id у TG_ALLOWED_USER_IDS
    alt Підпис дійсний і ID у білому списку
        Auth-->>TG: 200 OK + Set-Cookie: energy_tg_session (HttpOnly; Secure; SameSite=None)
        TG->>API: GET /api/live + WSS /ws/live
        API-->>TG: живі дані
    else Чужий ID / підроблений підпис / звичайний браузер з інтернету
        Auth-->>TG: 401 (WS close 4401) + екран tg-auth-gate
    end
```

---

## 4. Карта файлів проєкту

```text
energy-dashboard/
├── .env.example                             # Шаблон конфігурації (.env не комітиться)
├── README.md                                # Огляд, скриншоти, швидкий старт
├── requirements.txt / requirements.lock.txt # Залежності Python
├── requirements-dev.txt                     # pytest, pyflakes, httpx2
├── scripts/
│   ├── run.bat                              # Запуск сервера в 1 клік (Windows)
│   ├── verify.ps1                           # Автоперевірка приймання з 7 пунктів
│   └── android/                             # setup_termux.sh, start_energy.sh
├── docs/
│   ├── ARCHITECTURE.md                      # Цей файл
│   ├── EV_CHARGERS.md                       # Підключення зарядок Tuya
│   ├── TELEGRAM_DEPLOY.md                   # Бот, сімейний доступ, HTTPS
│   ├── ACCEPTANCE_CRITERIA.md               # Критерії приймання
│   ├── AUDIT_AND_EDGE_CASES.md              # Нештатні ситуації
│   ├── TECH_DEBT.md                         # Технічний борг
│   ├── CHANGELOG.md                         # Журнал змін
│   └── screenshots/                         # Скриншоти для README (демо-дані)
├── tests/                                   # pytest: авторизація, налаштування, API, прогноз
├── src/energy_dashboard/
│   ├── main.py                              # FastAPI, middleware, цикл опитування, REST + WS
│   ├── bot/tg_bot.py                        # Telegram-бот (polling + inline + Push + бекап)
│   ├── core/
│   │   ├── config.py                        # Шляхи, DEFAULT_SETTINGS (значення з .env)
│   │   ├── db.py                            # SQLite WAL, 10 таблиць, міграції, валідація налаштувань
│   │   ├── forecast.py                      # Прогноз запасу, готовність до відключень, економіка
│   │   ├── alerts.py                        # AlertEngine
│   │   ├── tg_auth.py                       # initData, cookie, довіра LAN, перевірка Origin/Host
│   │   └── logging_setup.py                 # Ротація логів + маскування токена
│   └── collectors/
│       ├── deye.py                          # Deye Solarman V5 (лише Modbus 0x03)
│       ├── ev_tuya.py                       # Зарядки Tuya v3.5 (DPS 4/6/18, сесії)
│       ├── outages.py                       # Обленерго (Сьогодні + Завтра + детектор змін + Факт)
│       ├── weather.py                       # Open-Meteo (24 год + 14 днів + радіація)
│       └── host_health.py                   # Стан сервера (диск, БД, аптайм, батарея Termux)
├── web/
│   ├── index.html                           # SPA-оболонка (10 екранів)
│   ├── css/style.css                        # Теми Dark/Light, мобільна верстка від 360 px
│   ├── js/tg_bridge.js                      # Telegram WebApp SDK, BackButton, Haptics, Auth Gate
│   ├── js/power_flow.js                     # Ізометрична схема потоків енергії
│   ├── js/app.js                            # Роутер, WebSocket, Chart.js, EV, графіки, історія, прогноз
│   ├── js/deye_manual.js                    # Довідник і ТО Deye з пошуком і фото
│   └── assets/img/                          # Фото інвертора, щитка, аватар бота
├── data/energy.db                           # SQLite (не комітиться)
├── logs/                                    # Логи (не комітяться)
└── backups/                                 # Знімки БД (не комітяться)
```

---

## 5. Інтеграції з обладнанням і зовнішніми джерелами

### 5.1. Deye SUN-6K-SG05LP1-EU (`collectors/deye.py`)
- **Протокол:** Solarman V5 поверх TCP (`<DEYE_IP>:8899`), функція **лише `0x03` (Read Holding Registers)**. Функцій запису (`0x06`, `0x10`) у коді немає.
- **Якщо `DEYE_IP` або `DEYE_LOGGER_SN` не задані,** колектор не звертається в мережу й повертає статус «не налаштовано».
- **Дбайливе опитування (захист від зависання стіка Solarman):**
  - **1 TCP-сокет на цикл** (`_read_on_socket`) з паузою **`0.15 с`** між кадрами — навантаження на слабкий TCP-стек логера в 3–5 разів менше.
  - **Інтервали:** кожні **5 с** — оперативна потужність (`pv_w`, `load_w`, `grid_w`, `grid_v`, `bat_soc`, `bat_w`, `bat_v`); кожні **20 с** — PV1/PV2, добові лічильники, температури; кожні **120 с** — `Work Mode`, ліміти заряду/розряду, 6 слотів `Time of Use (TOU)`.
  - **М'який backoff:** після 2 таймаутів поспіль пауза **`10 с`**, після 4+ — **`15 с`**.
  - **Пільговий період (`30 с`, `stale: True`):** при поодиноких втратах пакетів UI тримає останні дійсні показники; `online: False` — лише коли зв'язку немає довше 30 с.
- **Обмеження заліза:**
  - Логер Solarman стабільно тримає **1 TCP-з'єднання** — сторонні скрипти мають брати дані з `/api/live`, а не напряму з `:8899`.
  - Deye вимірює **2 стрінги (`PV1`, `PV2`)**; моніторинг кожної панелі окремо можливий лише з оптимізаторами або мікроінверторами.

### 5.2. Рекомендації щодо мережі (роутер)

| Параметр роутера | Рекомендація | Навіщо |
|---|---|---|
| **Smart Connect / Band steering** | Вимкнути, розділити мережі 2.4 і 5 ГГц | IoT-модулі працюють лише в 2.4 ГГц і зависають під час перекидання між діапазонами |
| **Канал 2.4 ГГц** | Фіксований (1 / 6 / 11) замість «Авто» | Модуль Solarman зависає при автозміні каналу |
| **Ширина каналу 2.4 ГГц** | `20 МГц` | Максимальна стабільність і дальність |
| **Захист** | `WPA2-PSK / AES` | Сумісність зі старими IoT-чипами |
| **DHCP-резервації** | Закріпити IP за MAC інвертора й кожної зарядки | Адреси в `.env` не «пливуть» після перезавантаження роутера |
| **Зовнішній доступ** | Без проброса портів, лише вихідний тунель (`cloudflared`) | Працює й за CGNAT, сервер не відкритий в інтернет |

### 5.3. Зарядки EV — Tuya Local v3.5 (`collectors/ev_tuya.py`)
Локальний протокол `tinytuya` (`v3.5`, `<EV_IP>:6668`), без хмари Smart Life. Покрокове підключення — **[EV_CHARGERS.md](EV_CHARGERS.md)**.

Система підтримує **два слоти зарядок**. Внутрішні ідентифікатори слотів у БД та API — `ford` (зарядка 1) і `bmw` (зарядка 2); це історичні назви ключів, які збережено для сумісності з наявними базами. Відображувані назви задаються в налаштуваннях (`ev_name`, `ev2_name`).

#### Особливість прошивки `qccdz` v3.5 FW `2.0.0`
- Звичайний запит `status()` **не повертає** `DPS 6` (`phase_a`), а під час заряджання `DPS 9` і `DPS 25` залишаються `0`.
- Живі напруга, струм і потужність приходять **лише асинхронними PUSH-кадрами `DPS 6`** через постійне TCP-з'єднання.
- **Рішення:** фоновий потік тримає постійний сокет (`socketPersistent(True)`) з `heartbeat()` і читає кадри через `receive()`. Конкурентні TCP-проби вимкнено, поки сокет активний, щоб станція не скидала з'єднання.
- **Формат `DPS 6`:** 8 байт big-endian у Base64: байти `[0:2] / 10` → напруга (В), `[2:5] / 1000` → струм (А), `[5:8]` → потужність (Вт). Приклад: `B+4ASKgADr8=` → `203.0 В`, `18.6 А`, `3775 Вт`.
- **Облік кВт·год і вартості:** енергія сесії інтегрується з живої потужності (`dt × power_w / 3 600 000`) за двозонним тарифом (день / ніч `23:00–07:00`). Після перезапуску відкрита сесія (`status = 'active'`) відновлює накопичені `kwh_total`, `cost_uah`, `peak_kw`.
- **Екран керування (`#ev`):** кнопка УВІМК/ВИМК, пресети струму **`10 / 13 / 16 / 20 А`**, шкала бюджету потужності Deye (дім + EV) з попередженням про перевантаження, таймери (`🌙 Ніч 23–07`, `⏳ Через час`, `🕐 Розклад`).

| DPS | Ім'я Tuya | Тип | Призначення та масштаб | Доступ |
|---:|---|---|---|---|
| `1` | `forward_energy_total` | int | Загальний лічильник енергії (`val / 100` → кВт·год) | Читання |
| `3` | `work_state` | enum | `charger_free`, `charger_insert`, `charger_wait`, `charger_charging`, `charger_pause`, `charger_end`, `charger_fault` | Читання |
| `4` | `charge_cur_set` | int | Ліміт струму заряджання (система дозволяє лише `10/13/16/20 А`) | **Читання / запис** |
| `6` | `phase_a` | raw (Base64) | 8-байтний PUSH-кадр під час заряджання (В / А / Вт) | Читання (PUSH) |
| `9` | `power_total` | int | Активна потужність (Вт; у FW 2.0.0 може бути `0`, пріоритет у `DPS 6`) | Читання |
| `10` | `fault` | bitmap | Код помилки (`0` = норма) | Читання |
| `14` | `work_mode` | enum | Режим роботи (`charge_now`) | Читання |
| `18` | `switch` | bool | **Реле УВІМК / ВИМК** (кнопки й таймери) | **Читання / запис** |
| `23` | `system_version` | str | Версія прошивки | Читання |
| `24` | `temp_current` | int | Температура корпусу (°C) | Читання |
| `25` | `charge_energy_once` | int | Енергія сесії (`val / 100` → кВт·год) | Читання |
| `27` | `online_state` | enum | Стан підключення | Читання |

### 5.4. Графіки відключень Обленерго (`collectors/outages.py`)
- **Джерела:** сьогодні — `https://oblenergo.cv.ua/shutdowns/` (група з налаштувань, 1–12); завтра — `https://oblenergo.cv.ua/shutdowns/?next`, підвантажується щойно на сторінці з'являється посилання на наступну дату.
- **Період опитування:** кожні **120 секунд**.
- **Резервні формати:** 96 слотів в одному блоці, два блоки, перехід дати сторінки на завтра зі збереженням сьогоднішнього графіка з SQLite.
- **Детектор змін:** порівнює нові 48 слотів із попередньою версією в `outage_schedules`. При першій публікації завтрашнього дня (`published`) або зміні слотів (`updated`) обчислює різницю інтервалів, зберігає індекси змінених клітинок, підсвічує їх у UI та надсилає Push у Telegram.

### 5.5. Прогноз запасу енергії (`core/forecast.py`)
Усі розрахунки — лише на даних читання, в інвертор нічого не записується.
- **Запас ходу до резерву:** доступна енергія `(SOC − резерв) × ємність` ділиться на навантаження дому — поточне та середнє за 30 хв; діапазон ±15 %. Потужність зарядок EV виключається, бо автозахист зупиняє їх при зникненні мережі.
- **«Вистачить до ранку?»** (до 07:00): потреба інтегрується за погодинним профілем дому за 7 днів; поки історії менше — за поточним навантаженням (це підписано в UI).
- **Заряд до 100 %:** за поточною потужністю, середньою за 30 хв і від мережі (струм заряду з TOU × напруга АКБ), час завершення та вартість за поточною тарифною зоною.
- **Готовність до кожного відключення** (сьогодні + завтра, через північ): вистачить / не вистачить і до якого SOC зарядити. **Нагадування в Telegram** за `outage_reminder_min` хвилин (без дублів, також після перезапуску).
- **Запас потужності:** `deye_max_power_w − load_w`.
- **Незалежність від мережі за добу** (Сонце / АКБ / Мережа, %) і **«Сонце в гривнях»** за день / 7 / 30 / 365 днів; **окупність станції** (`station_cost_uah`), термін — лише після 7 днів історії.

---

## 6. Довідник REST API та WebSocket

> **Авторизація:** запити з `127.0.0.1` і з прямої LAN (без проксі-заголовків, з довіреним `Host`) пропускаються локально. Зовнішні запити (через Cloudflare / reverse proxy) потребують cookie `energy_tg_session` або заголовка `X-Telegram-Init-Data`, крім публічних `/api/health` і `/api/auth/telegram`. Запити, що змінюють стан, з чужим `Origin` відхиляються (403). Для `/` і статики віддається `Cache-Control: no-cache, must-revalidate`.

| Метод | Шлях | Авторизація | Призначення |
|---|---|---|---|
| `GET` | `/` | Відкритий (HTML) | SPA-оболонка (`tg_bridge.js` блокує екран без Telegram ззовні) |
| `GET` | `/api/health` | Публічний | Healthcheck для тунелів і моніторингу |
| `POST` | `/api/auth/telegram` | Публічний (HMAC) | Перевірка `initData`, видача cookie `HttpOnly; Secure; SameSite=None` |
| `GET` | `/api/telegram/status` | Auth | Стан бота (`enabled`, `connected`, `username`, `webapp_url`, `allowed_count`) |
| `POST` | `/api/telegram/test-push` | Auth | Тестове Push-сповіщення всім ID з білого списку |
| `GET` | `/api/live` | Auth | Повний зріз `latest_state` (Deye, зарядки, погода, відключення, прогноз, тривоги) |
| `WS` | `/ws/live` | Auth (cookie / `?initData=`) | Живий потік JSON `latest_state` кожні 5 с |
| `GET` | `/api/forecast` | Auth | Запас ходу, «до ранку», заряд до 100 %, готовність до відключень, запас потужності |
| `GET` | `/api/economics` | Auth | Незалежність від мережі за добу, «Сонце в гривнях», окупність |
| `GET` | `/api/inverter/config` | Auth | Конфігурація Deye лише для читання (Work Mode, струми, 6 слотів TOU) |
| `GET` | `/api/weather` | Auth | Погодинний прогноз (24 год) і на 14 днів |
| `GET` | `/api/outages` | Auth | План сьогодні + завтра, факт Deye, змінені слоти, історія змін (`?refresh=true`) |
| `GET` | `/api/outages.csv` | Auth | Експорт журналу фактичних відключень (CSV) |
| `GET` | `/api/history` | Auth | Точки Deye за `1..168` годин (`?hours=6`) |
| `GET` | `/api/daily` | Auth | Добова агрегація за `1..90` днів (`?days=14`) |
| `GET` | `/api/grid/costs` | Auth | Імпорт з мережі (кВт·год) і вартість за тарифами День / Ніч + економія за місяць |
| `GET` | `/api/grid/quality` | Auth | Якість мережі за N днів (мін/макс/середня напруга, просідання/стрибки), «План vs Факт» |
| `GET` | `/api/archive/period` | Auth | Підсумок і картки днів за період (`?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD`, до 366 днів) |
| `GET` | `/api/archive/day/{day}` | Auth | «Паспорт дня»: День/Ніч грн, погодинний графік, відключення, сесії EV, погода |
| `GET` | `/api/history/summary` | Auth | Обсяг БД + зведена таблиця за днями (`?days=30`) |
| `GET` | `/api/history/export.csv` | Auth | Експорт зведеної історії в CSV |
| `GET` | `/api/ev/sessions` | Auth | Історія сесій заряджання (`?limit=50`, `?charger_id=ford\|bmw`) |
| `GET` | `/api/ev/sessions.csv` | Auth | Експорт сесій у CSV |
| `POST` | `/api/ev/control` | Auth | Реле `DPS 18` (`{"action": "on" \| "off"}`, з урахуванням черги 100% Deye) |
| `POST` | `/api/ev/current` | Auth | Струм `DPS 4` (жорсткий фільтр: **лише `10 / 13 / 16 / 20 А`**) |
| `POST` | `/api/ev/guard` | Auth | Перемикач автозахисту «Пріоритет АКБ Deye 100%» |
| `GET` | `/api/ev/timers` | Auth | Активні й завершені таймери |
| `POST` | `/api/ev/timers` | Auth | Створення таймера (`action: on/off`, `mode: after/at`, `minutes` / `time_hm` або `preset: night_tariff`) |
| `DELETE` | `/api/ev/timers/{timer_id}` | Auth | Скасування таймера |
| `GET` | `/api/alerts` | Auth | Активні тривоги + журнал подій (`?limit=50`) |
| `GET` | `/api/logs` | Auth | Останні рядки `logs/energy.log` (`?lines=100`) |
| `GET` | `/api/settings` | Auth | Усі налаштування (секрети маскуються `********`) |
| `POST` | `/api/settings` | Auth | Збереження налаштувань (валідація типів і діапазонів; `"********"` ігнорується) |
| `POST` | `/api/system/backup` | Auth | Ручний бекап `backups/energy_*.db.gz` без секретів (`?send_tg=true` — надіслати в Telegram) |

---

## 7. Схема бази даних SQLite (`data/energy.db` — 10 таблиць)

```mermaid
erDiagram
    deye_samples {
        INTEGER ts PK
        INTEGER pv_total_w
        INTEGER pv1_w
        INTEGER pv2_w
        INTEGER load_w
        INTEGER grid_w
        REAL grid_v
        INTEGER grid_online
        INTEGER bat_soc
        INTEGER bat_w
        REAL bat_v
        REAL daily_pv_kwh
        REAL daily_load_kwh
        REAL daily_grid_buy_kwh
    }
    ev_sessions {
        INTEGER id PK
        TEXT charger_id
        INTEGER started_at
        INTEGER ended_at
        TEXT status
        REAL kwh_total
        REAL peak_kw
        REAL avg_kw
        REAL cost_uah
        TEXT source
    }
    ev_samples {
        INTEGER id PK
        INTEGER ts
        TEXT charger_id
        INTEGER session_id FK
        INTEGER online
        REAL power_w
        REAL current_a
        REAL voltage_v
        REAL session_kwh
        REAL temp_c
    }
    ev_timers {
        INTEGER id PK
        TEXT charger_id
        TEXT action
        TEXT mode
        INTEGER trigger_at
        TEXT label
        TEXT status
        INTEGER attempts
        TEXT last_error
        INTEGER created_at
        INTEGER executed_at
    }
    grid_outages {
        INTEGER id PK
        INTEGER started_at
        INTEGER ended_at
        INTEGER duration_sec
        INTEGER start_soc
        INTEGER min_soc
        INTEGER end_soc
        REAL avg_load_w
        TEXT status
    }
    outage_schedules {
        TEXT date PK
        INTEGER group_id PK
        TEXT updated_label
        TEXT slots_json
        INTEGER fetched_at
    }
    outage_schedule_changes {
        INTEGER id PK
        INTEGER ts
        TEXT date
        INTEGER group_id
        TEXT change_type
        TEXT summary
        REAL old_off_hours
        REAL new_off_hours
        TEXT changed_indices_json
        TEXT old_slots_json
        TEXT new_slots_json
    }
    weather_samples {
        INTEGER ts PK
        REAL temp_c
        REAL feels_c
        INTEGER humidity
        INTEGER cloud_cover
        REAL wind_ms
        REAL pressure_hpa
        REAL solar_wm2
        TEXT desc
    }
    alerts_log {
        INTEGER id PK
        INTEGER ts
        TEXT level
        TEXT code
        TEXT title
        TEXT message
        INTEGER resolved_at
    }
    settings {
        TEXT key PK
        TEXT value
    }

    ev_sessions ||--o{ ev_samples : "session_id"
    outage_schedules ||--o{ outage_schedule_changes : "date + group_id"
```

---

## 8. Telegram Bot & Mini App (iOS / Android)

- **Бот (`bot/tg_bot.py`):**
  - Команди: `/start`, `/status`, `/ev` (вибір зарядки, УВІМК/ВИМК, струм, нічний тариф `23:00 → 07:00`), `/outages` (сьогодні + завтра + остання зміна), `/alerts`.
  - Мова — українська (кнопка меню **`⚡ Панель`**, тексти сповіщень, довідник Deye з кодами помилок `F13–F64`).
  - **Окремий цикл сповіщень:** доставка Push `< 1 с` при подіях «Світло відключили / включили» (з тривалістю та SOC), «Графік ЗМІНЕНО» / «Опубліковано графік на завтра», нагадування перед відключенням із прогнозом АКБ, низький заряд, перевантаження, події зарядок і таймерів.
  - **Тихі години** (`23:00–07:00` за замовчуванням) для некритичних сповіщень.
  - **Сімейний доступ:** кілька Telegram ID через кому в `TG_ALLOWED_USER_IDS`.
- **Адаптивність Mini App (`web/js/tg_bridge.js` + `web/css/style.css`):**
  - `telegram-web-app.js`: `ready()`, `expand()`, `disableVerticalSwipes()`, `BackButton`, `HapticFeedback`, `showConfirm()`, синхронізація теми.
  - `font-size: 16px` на полях вводу (без автозуму iOS), `env(safe-area-inset-*)`, `var(--tg-viewport-stable-height, 100dvh)`, сенсорні зони `≥ 44 px`, без горизонтальної прокрутки на `360 px` і `390 px`.

---

## 9. Можливі напрями розвитку

- Кілька об'єктів (`sites`) в одній панелі: окремі набори обладнання, графіків і погоди.
- Публікація стану в Home Assistant через MQTT (auto-discovery).
- Режим кіоску для планшета / ТВ з відкличним посиланням лише для читання.
- Власні правила сповіщень (умови за потужністю, SOC, часом доби).
- Заряджання EV надлишками сонця (з урахуванням режиму zero-export).

---

## 10. Експлуатація, тестування та інваріанти безпеки

### Автотести
```powershell
pip install -r requirements-dev.txt
python -m pyflakes src tests
python -m pytest -q
```
Тести не звертаються до обладнання й мережі: використовують тимчасову SQLite-базу. CI (GitHub Actions) запускає їх на Python 3.11 / 3.12 / 3.13.

### Автоперевірка живого сервера (`scripts\verify.ps1`)
Перевіряє 7 контурів за ~3 секунди:
1. `HTML 200 OK` (`/`)
2. CSS і JS (`/static/css/style.css`, `/static/js/app.js`)
3. Deye Live (`deye.online == true`, `grid_v > 0`)
4. Deye TOU (`read_only == true`, 6 слотів)
5. Погода (24 погодинні + 14 денних записів)
6. Відключення (48 планових + 48 фактичних слотів + поля завтра/змін)
7. SQLite + Logs API (`deye_samples > 0`, `logs/energy.log`)

### Непорушні інваріанти безпеки
1. **Deye — лише читання (`Modbus 0x03`).** Жодних команд запису в інвертор.
2. **Жодних секретів у відкритому вигляді:** `tuya_local_key`, `tg_bot_token` не віддаються в API/WS, не пишуться в логи й вирізаються з бекапів.
3. **Зовнішній периметр завжди закритий:** за будь-якого проксі-заголовка (`CF-Connecting-IP`, `X-Forwarded-For`, `X-Real-IP`) доступ — **лише** після перевірки HMAC-SHA256 Telegram `initData` і збігу `user.id` з білим списком. Порожній список = доступ заборонено всім.
4. **Резервне копіювання:** `data/energy.db` копіюється через SQLite Online Backup API без зупинки сервера.
