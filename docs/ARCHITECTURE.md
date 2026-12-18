# Home Energy Dashboard — Полная техническая документация и архитектура (v2.7.6)

**Версия:** `2.7.6 (Мульти-EV Ford + BMW, защита 24 А, графики Обленерго, погода Сегодня/Завтра)`  
**Дата актуализации:** `2026-12-18`  
**Язык интерфейса приложения:** **Украинский (`uk`)** (веб-панель, Mini App, уведомления и Telegram-бот); техническая документация в `docs/` — на русском.  
**Расположение (мастер-репозиторий):** `energy-dashboard`  
**Боевой сервер 24/7 (Android Termux):** `http://<HOST_IP>:8090` (SSH `:8022`, `tmux` сессия `energy`: `api` + `tunnel`)  
**Telegram Bot / Mini App:** `@your_energy_bot` (HTTPS через `cloudflared`, резервный целевой хостинг — внешний **VPS**)

---

## 1. Паспорт системы и состав оборудования

Автономная система мониторинга, учёта, аналитики и управления домашней энергетикой в стиле **ReUI Monochrome Ops (Dark/Light)** + **Deye Cloud Isometric Power Flow**, работающая 24/7 автономно на Android (Android, Termux) без облачной зависимости для Deye и «Зарядки Ford», с защищённым выходом в **Telegram Bot + Telegram Mini App (iOS / Android)** и архитектурным заделом под масштабирование на **несколько объектов (точек), видеонаблюдение (CCTV) и Wi-Fi роутеры**.

| Компонент | Модель / Источник | Адрес / Идентификатор | Режим работы |
|---|---|---|---|
| **Сервер 24/7** | **Android + Termux** (любой Android ARM64) | `<HOST_IP>:8090` · SSH `:8022` · `Termux:Boot` | `tmux` (`api` = `uvicorn` + `tunnel` = `cloudflared`), Python 3.12+ |
| **Инвертор** | **Deye SUN-6K-SG05LP1-EU** (6 кВт AC / 7.8 кВт PV, 1 фаза, 48 В) | `192.168.0.122:8899` · Логгер Solarman V5 | **Строго Read-Only** (`Modbus 0x03` через Solarman V5) |
| **Зарядки EV (Ford + BMW)** | **2× Tuya Smart EV Charger (`qccdz`)** · FW `2.0.0` (лимит ввода **24 А**) | `192.168.0.131:6668` (Ford) / `192.168.0.142:6668` (BMW) · Protocol `v3.5` | Локальный `tinytuya` + `_push_worker` (`DPS 6` V/A/W), ВКЛ/ВЫКЛ (`DPS 18`), ток **строго `10 / 13 / 16 / 20 А`** (`DPS 4`), взаимная блокировка, автозащита **100% АКБ Deye** |
| **Роутер LAN** | **TP-Link Archer A6** (AC1200) | `192.168.0.1` | Подсеть `192.168.0.0/24` (базовая точка `site_id = 1`) |
| **Погода** | **Open-Meteo API** (без ключа) | Черновцы (`48.2915, 25.9403`, `Europe/Kyiv`) | HTTP GET, кэш 10 мин + «Сегодня» / «Завтра (дата+1)» + запись в SQLite |
| **Графики отключений** | **АТ «Чернівціобленерго»** | `https://oblenergo.cv.ua/shutdowns/` + `?next` · **Группа 2** | Парсер «Сегодня + Завтра» (48 слотов), кэш **120 с**, `Schedule Diff Engine` |
| **Telegram Bot & Mini App** | `@your_energy_bot` | Bot API long-polling + мгновенный Push (`< 1 с`) + HTTPS Mini App | HMAC-SHA256 `initData` + `HttpOnly` cookie + белый список `ALLOWED_TG_USER_IDS` |
| **Хранилище** | **SQLite (WAL mode)** | `data/energy.db` | **10 таблиц**, единый переносимый файл + архив `/api/archive/*` |
| **Логи и Бэкапы** | `logs/energy.log` + `backups/` + `_backups/` | `logs/energy.log` (2 МБ × 3, маскировка токена) · `backups/energy_*.db.gz` | Ежедневный SQLite Online Backup (`.db.gz`, 7 копий + TG) · сжатие сэмплов >30д (120 с) |

---

## 2. Детальный граф текущей архитектуры (v2.7.6)

```mermaid
flowchart TB
    subgraph HW["Локальное оборудование (LAN 192.168.0.0/24) и внешние источники"]
        DEYE["Deye SUN-6K-SG05LP1-EU\n192.168.0.122:8899\nSolarman V5 · Modbus 0x03 RO"]
        FORD["Зарядки EV: Ford + BMW (Tuya v3.5)\n.131:6668 & .142:6668\nDPS 18 (Реле) · DPS 4 (10/13/16/20А) · DPS 6"]
        METEO["Open-Meteo API\nЧерновцы 48.29N 25.94E\n24ч Сегодня/Завтра + 14 дней"]
        OBL["oblenergo.cv.ua/shutdowns/ + ?next\nОсновной источник (Группа 2 · 48 слотов)"]
    end

    subgraph COLLECTORS["Слой коллекторов, автозащиты и движков (Android Termux / asyncio)"]
        LOOP["Async Poll Loop (5 сек)\n+ EV Auto-Guard 24А (100% Deye) + Single-EV Lock"]
        DC["collectors/deye.py\n1 TCP-сокет · Live 5с · PV 20с · TOU 120с"]
        EC["collectors/ev_tuya.py\n2× EvCollector (Ford/BMW) · DPS 6 PUSH\nHard Guard: amps in (10,13,16,20)"]
        WC["collectors/weather.py\nКэш 10 мин · Сегодня + Завтра · Радиация"]
        OC["collectors/outages.py\nКэш 120 с · Diff Engine · План vs Факт Deye"]
        AE["core/alerts.py\nAlertEngine (Свет ВКЛ/ВЫКЛ, SOC, перегруз)"]
        TM["EV Timer Executor\nПроверка 5с · Отложенный старт до 100% АКБ"]
    end

    subgraph DB["SQLite WAL: data/energy.db (10 таблиц)"]
        T_DEYE["deye_samples (10с)"]
        T_EV["ev_sessions + ev_samples + ev_timers\n(charger_id: ford / bmw)"]
        T_OUT["grid_outages + outage_schedules\n+ outage_schedule_changes"]
        T_W["weather_samples (10м)"]
        T_SYS["alerts_log + settings"]
    end

    subgraph API_LAYER["FastAPI Backend + Security (:8090)"]
        AUTH["core/tg_auth.py + No-Cache MW\nHMAC-SHA256 + Cookie + LAN Bypass\nCache-Control: no-cache для JS/CSS"]
        REST["main.py\n31 REST API (вкл. /api/ev/guard, /api/archive/*)\nМаскировка секретов ********"]
        WS["WebSocket /ws/live\nPush latest_state каждые 5с"]
        LOG["core/logging_setup.py\nlogs/energy.log (2MB x 3)"]
    end

    subgraph TG_LAYER["Telegram Bot & HTTPS Tunnel"]
        BOT["bot/tg_bot.py\nPolling + /status /ev (Ford/BMW) /outages"]
        PUSH["Instant Push Loop\nasyncio.Queue (< 1 сек)"]
        TUN["HTTPS Tunnel (tmux: tunnel)\ncloudflared Quick/Named"]
    end

    subgraph CLIENTS["Клиенты (Desktop + Telegram Mini App iOS/Android)"]
        WEB_LOCAL["Браузер LAN\nhttp://<HOST_IP>:8090"]
        TG_APP["Telegram Mini App (ReUI + Deye Cloud UI)\npower_flow.js (SVG Изометрия, houseOnlyW)\n+ app.js + tg_bridge.js + #history"]
        TG_CHAT["Telegram Bot Chat\nКоманды + Inline-кнопки + Push"]
    end

    DEYE -->|Modbus 0x03 Read-Only| DC
    FORD <-->|TCP 6668 · Local Key| EC
    METEO -->|HTTPS JSON| WC
    OBL -->|HTTPS HTML| OC

    LOOP --> DC & EC & WC & OC & TM
    DC & EC --> AE
    LOOP -->|EV Auto-Guard: пауза <100% / автозапуск 100%| EC
    TM -->|set_power / queue| EC
    DC --> T_DEYE
    EC --> T_EV
    TM <--> T_EV
    WC --> T_W
    OC --> T_OUT
    AE --> T_SYS
    OC -->|Diff: изменен / завтра| PUSH
    AE -->|Свет ВКЛ/ВЫКЛ, SOC, перегрузка| PUSH
    TM -->|Таймер / Auto-Guard| PUSH

    T_DEYE & T_EV & T_OUT & T_W & T_SYS <--> REST
    LOOP -->|latest_state| REST & WS
    AUTH --> REST & WS
    DC & EC & OC & BOT -.-> LOG

    BOT <--> REST & EC
    PUSH -->|Telegram Bot API| TG_CHAT
    BOT <-->|Telegram Bot API| TG_CHAT
    WEB_LOCAL <-->|LAN Direct| AUTH
    TG_APP <-->|HTTPS + WSS + initData| TUN
    TUN <--> AUTH
```

---

## 3. Диаграммы последовательности (Sequence)

### 3.1. Цикл опроса, детектор изменений графика и мгновенный Push

```mermaid
sequenceDiagram
    participant Loop as _poll_loop (5с)
    participant Deye as Deye :8899 (RO)
    participant Ford as Зарядка Ford :6668
    participant Obl as oblenergo.cv.ua
    participant Alerts as AlertEngine / Diff
    participant DB as SQLite (10 табл.)
    participant Push as TG Push Queue (<1с)
    participant Clients as Mini App / Браузер

    loop Каждые 5 секунд
        Loop->>Deye: Modbus 0x03 (1 сокет: Live 5с / PV 20с / TOU 120с)
        Loop->>Ford: tinytuya _push_worker (DPS 6 PUSH V/A/W + status)
        opt Кэш 5 мин истёк
            Loop->>Obl: GET /shutdowns/ + /shutdowns/?next (Сегодня + Завтра)
            Obl-->>Alerts: Сравнение 48 слотов с SQLite
            opt График изменён или появилось «Завтра»
                Alerts->>DB: INSERT outage_schedule_changes + alerts_log
                Alerts->>Push: enqueue("outage", diff_summary)
                Push-->>Clients: Telegram Push (< 1 сек)
            end
        end
        Loop->>Alerts: evaluate(deye, ev, settings)
        opt Свет отключили / включили / SOC < 20%
            Alerts->>DB: INSERT alerts_log
            Alerts->>Push: enqueue("outage" / "battery", message)
            Push-->>Clients: Telegram Push (< 1 сек)
        end
        Loop->>DB: Проверка ev_timers (due) → set_power(DPS 18)
        Loop->>DB: Запись deye_samples (10с), weather (10м)
        Loop->>Clients: WebSocket /ws/live push JSON latest_state
    end
```

### 3.2. Поток безопасности и авторизации Telegram Mini App

```mermaid
sequenceDiagram
    participant User as Пользователь (iOS / Android)
    participant TG as Telegram WebApp SDK
    participant Proxy as HTTPS Tunnel / Caddy
    participant Auth as core/tg_auth.py
    participant API as FastAPI + WS /ws/live

    User->>TG: Нажимает кнопку «⚡ Дашборд»
    TG->>Proxy: GET / (HTML + tg_bridge.js)
    TG->>Proxy: POST /api/auth/telegram { initData }
    Proxy->>Auth: X-Forwarded-For + initData
    Auth->>Auth: HMAC-SHA256("WebAppData", TG_BOT_TOKEN)
    Auth->>Auth: Проверка auth_date (< 24ч) и user.id в ALLOWED_TG_USER_IDS
    alt Подпись валидна и ID в белом списке
        Auth-->>TG: 200 OK + Set-Cookie: energy_tg_session (HttpOnly; Secure; SameSite=None)
        TG->>API: GET /api/live + WSS /ws/live?initData=...
        API-->>TG: 200 OK + живая телеметрия
    else Чужой ID / поддельная подпись / обычный браузер из интернета
        Auth-->>TG: 401 Unauthorized (WS close 4401) + заглушка tg-auth-gate
    end
```

---

## 4. Полная карта файлов проекта

```text
energy-dashboard/
├── .env / .env.example                      # Локальные переменные окружения и шаблон
├── .gitignore                               # Исключения Git (.venv, data/*.db, logs/, bin/)
├── README.md                                # Краткий паспорт и быстрый старт
├── requirements.txt                         # Зависимости Python
├── bin\
│   └── cloudflared.exe                      # Локальный бинарник Cloudflare Tunnel (без прав админа)
├── scripts\
│   ├── run.bat                              # Запуск сервера в 1 клик (Windows)
│   └── verify.ps1                           # 7-пунктовая автопроверка приёмки
├── docs\
│   ├── ARCHITECTURE.md                      # Этот файл (полная документация v2.0 + v3.0)
│   └── TELEGRAM_DEPLOY.md                   # Инструкция подключения бота и HTTPS-туннеля
├── src\energy_dashboard\
│   ├── main.py                              # FastAPI, Auth Middleware, Poll Loop, 25 REST + 1 WS
│   ├── bot\
│   │   └── tg_bot.py                        # TelegramBotWorker (polling + inline EV + instant Push)
│   ├── core\
│   │   ├── config.py                        # Пути, HOST/PORT, DEFAULT_SETTINGS (28 параметров)
│   │   ├── db.py                            # SQLite WAL, 10 таблиц, миграции, запросы, CRUD
│   │   ├── alerts.py                        # AlertEngine (Свет ВКЛ/ВЫКЛ, SOC, перегрузка, Ford, сервер)
│   │   ├── tg_auth.py                       # HMAC-SHA256 initData, session cookie, LAN bypass
│   │   └── logging_setup.py                 # RotatingFileHandler (2 МБ × 3) + _SanitizingFormatter
│   └── collectors\
│       ├── deye.py                          # Deye Solarman V5 (строго Read-Only Modbus 0x03)
│       ├── ev_tuya.py                       # Зарядка Ford (tinytuya v3.5, DPS 4/6/18, сессии)
│       ├── outages.py                       # Обленерго (Сегодня + Завтра + Diff Engine + Факт)
│       ├── weather.py                       # Open-Meteo (Черновцы, 24ч + 14д + радиация)
│       └── host_health.py                   # Мониторинг сервера 24/7 (диск, БД, аптайм, АКБ Termux)
├── web\
│   ├── index.html                           # SPA-оболочка (10 экранов ReUI Monochrome Ops)
│   ├── css\style.css                        # Dark/Light темы, кольца, iOS/Android Mini App CSS
│   ├── js\
│   │   ├── tg_bridge.js                     # Telegram WebApp SDK, BackButton, Haptics, Auth Gate
│   │   ├── power_flow.js                    # Живая SVG-схема потоков энергии Deye + Ford (Sunsynk стиль)
│   │   ├── app.js                           # Hash-роутер, WebSocket, Chart.js, EV/Timers/Outages
│   │   └── deye_manual.js                   # Справочник и ТО Deye с поиском и фото-лайтбоксом
│   └── assets\img\
│       ├── bot_avatar.jpg                   # Аватар для Telegram-бота
│       ├── deye_spec.jpg                    # Шильдик Deye SUN-6K-SG05LP1-EU
│       ├── deye_bottom.jpg                  # Нижняя панель подключения Deye
│       └── eti_panel.jpg                    # Электрощиток ETI
├── data\energy.db                           # База данных SQLite WAL (10 таблиц)
├── logs\energy.log                          # Журнал работы приложения
└── backups\                                 # Снапшоты для отката
```

---

## 5. Интеграции с оборудованием и внешними источниками

### 5.1. Deye SUN-6K-SG05LP1-EU (`collectors/deye.py`)
- **Протокол:** Solarman V5 поверх TCP (`192.168.0.122:8899`), функция **строго `0x03` (Read Holding Registers)**. Функции записи (`0x06`, `0x10`) отсутствуют в коде на уровне архитектуры.
- **Бережный опрос (Socket Reuse & Backoff — защита от зависания стика Solarman):**
  - Вместо открытия нескольких отдельных TCP-соединений подряд используется **1 переиспользуемый TCP-сокет на цикл** (`_read_on_socket`) с межфреймовой паузой **`0.15 с`** — это снижает нагрузку на слабый TCP-стек Wi-Fi логгера в 3–5 раз.
  - **Тайминги опроса:**
    - Каждые **5 сек:** оперативная мощность (`pv_w`, `load_w`, `grid_w`, `grid_v`, `bat_soc`, `bat_w`, `bat_v`, `bat_a`).
    - Каждые **20 сек:** PV1/PV2 напряжение/ток/мощность, суточная генерация/потребление, температуры AC/DC/батареи.
    - Каждые **120 сек:** `Work Mode`, лимиты заряда/разряда, 6 слотов расписания `Time of Use (TOU)`.
  - **Мягкий Backoff:** после 2 подряд таймаутов пауза между попытками увеличивается до **`10 с`**, после 4+ таймаутов — до **`15 с`**, чтобы не переполнять буфер сокетов логгера во время реконнекта Wi-Fi.
  - **Grace Period (`30 с`, `stale: True`):** при 1–2 случайных потерях пакета UI удерживает последние валидные показания (без «мигания» прочерками и ложных алертов); переход в `online: False` происходит только при реальном отсутствии связи > 30 сек.
- **Ограничения железа:**
  - Логгер Solarman стабильно держит **1 TCP-соединение** одновременно — внешние скрипты должны обращаться к `/api/live`, а не напрямую к `:8899`.
  - **Детализация солнечных панелей:** Deye физически измеряет **2 независимых стринга (`PV1` и `PV2`)**. Поштучный мониторинг каждой отдельной панели на крыше возможен только при установке аппаратных оптимизаторов (например, *Tigo TS4-A-O + TAP/CCA*, *SolarEdge*) или микроинверторов (*Hoymiles / Enphase*).

### 5.2. Рекомендации по сети (роутер)

Чтобы Wi-Fi стик Solarman и зарядки Tuya не «отваливались» и не меняли адреса после отключений света, рекомендуется:

| Параметр роутера | Рекомендация | Зачем |
|---|---|---|
| **Smart Connect / Band steering** | Выключить, разделить сети 2.4 ГГц и 5 ГГц | IoT-модули работают только в 2.4 ГГц и зависают при перебросе между диапазонами |
| **Канал 2.4 ГГц** | Фиксированный (1 / 6 / 11) вместо «Авто» | Модуль Solarman зависает при автосмене канала |
| **Ширина канала 2.4 ГГц** | `20 МГц` | Максимальная стабильность и дальность для IoT |
| **Защита** | `WPA2-PSK / AES` | Совместимость со старыми IoT-чипами |
| **DHCP-резервации** | Закрепить IP за MAC инвертора и каждой зарядки | Адреса в `.env` не «уплывают» после перезагрузки роутера |
| **Внешний доступ** | Без проброса портов: только исходящий туннель (`cloudflared`) | Работает и за CGNAT, сервер не торчит в интернет |

### 5.3. Зарядка Ford — Tuya Local v3.5 (`collectors/ev_tuya.py`)
Локальный протокол `tinytuya` (`v3.5`, `192.168.0.131:6668`), работает без облака Smart Life.

#### Особенность прошивки `qccdz` v3.5 FW `2.0.0` и живой телеметрии (`_push_worker`)
- Обычный запрос `status()` **не возвращает** `DPS 6` (`phase_a`) и во время активной зарядки оставляет `DPS 9` (`power_total`) и `DPS 25` (`charge_energy_once`) равными `0`.
- Живые показания напряжения, тока и мощности приходят **только асинхронными PUSH-кадрами `DPS 6`** по постоянному TCP-соединению.
- **Решение в `collectors/ev_tuya.py`:** выделенный фоновый daemon-поток `_push_worker` удерживает постоянный сокет (`socketPersistent(True)`) с периодическим `heartbeat()` и читает входящие кадры через `receive()`. Конкурирующие TCP-пробы (`_probe_tcp`) отключены при активном постоянном сокете, чтобы станция не сбрасывала соединение.
- **Формат `DPS 6` (`phase_a`):** 8 байт big-endian в Base64:
  - байты `[0:2] / 10` → Напряжение (`В`),
  - байты `[2:5] / 1000` → Ток (`А`),
  - байты `[5:8]` → Активная мощность (`Вт`).
  - *Пример:* `B+4ASKgADr8=` → `203.0 В`, `18.6 А`, `3775 Вт` (`3.78 кВт`).
- **Учёт кВт·ч, стоимости и восстановление сессий:** энергия текущей сессии интегрируется из живой мощности `DPS 6` (`dt × power_w / 3600000`) с раздельным тарифом **День `4.32 грн/кВт·ч`** и **Ночь `2.16 грн/кВт·ч` (`23:00–07:00`)**. При перезапуске сервера открытая сессия в `ev_sessions` (`status = 'active'`) автоматически восстанавливает накопленные `kwh_total`, `cost_uah` и `peak_kw`.
- **Интерфейс управления (`#ev`, Variant 1 — «Tesla / Apple Control Card»):** единая кнопка питания ВКЛ/ВЫКЛ, слайдер тока `6–32 А` с кнопками `−/+` и 5 быстрыми чипами (`8 / 13 / 16 / 24 / 32 А`), живая шкала бюджета мощности **Deye 6 кВт (`Дім + Ford`)** с предупреждением перегрузки, и 3-вкладочный блок таймеров (`🌙 Ніч 23–07`, `⏳ Через час`, `🕐 Розклад` Старт/Стоп).

| DPS | Имя Tuya | Тип | Назначение и масштаб | Доступ |
|---:|---|---|---|---|
| `1` | `forward_energy_total` | int | Общий счётчик энергии (`val / 100` → кВт·ч) | Read |
| `3` | `work_state` | enum | `charger_free`, `charger_insert`, `charger_wait`, `charger_charging`, `charger_pause`, `charger_end`, `charger_fault` | Read |
| `4` | `charge_cur_set` | int | Лимит силы тока зарядки (`6–32 А`) | **Read / Write** |
| `6` | `phase_a` | raw (Base64) | 8-байтный PUSH-кадр при активной зарядке (V / A / W — декодер `_decode_phase_a`) | Read (PUSH) |
| `9` | `power_total` | int | Текущая активная мощность (Вт; в FW 2.0.0 может быть `0`, приоритет у `DPS 6`) | Read |
| `10` | `fault` | bitmap | Код ошибки (`0` = норма) | Read |
| `14` | `work_mode` | enum | Режим работы (`charge_now`) | Read |
| `18` | `switch` | bool | **Реле ВКЛ / ВЫКЛ зарядки** (используется кнопками и таймерами) | **Read / Write** |
| `23` | `system_version` | str | Версия прошивки (`2.0.0`) | Read |
| `24` | `temp_current` | int | Температура корпуса (°C) | Read |
| `25` | `charge_energy_once` | int | Энергия сессии (`val / 100` → кВт·ч; fallback к интегрированию из `DPS 6`) | Read |
| `27` | `online_state` | enum | Статус подключения (`online`) | Read |

### 5.4. Графики отключений Обленерго (`collectors/outages.py`)
- **Источники:**
  - Сегодня: `https://oblenergo.cv.ua/shutdowns/` (Группа 2 по умолчанию, выбор групп 1–12 в UI).
  - Завтра: `https://oblenergo.cv.ua/shutdowns/?next` — автоматически дозагружается, как только на главной странице появляется ссылка `<a href="/shutdowns/?next">DD.MM.YYYY</a>`.
- **Период опроса:** каждые **5 минут** (`cache_sec = 300`).
- **Парсинг «Сегодня + Завтра»:** поддерживает отдельный эндпоинт `/shutdowns/?next`, а также резервные форматы (96 слотов в `#inf{g}`, два блока `#inf{g}` и переход даты страницы на завтра с сохранением сегодняшнего графика из SQLite).
- **Schedule Diff Engine:** сравнивает новые 48 слотов с предыдущей версией в `outage_schedules`. При первой публикации завтрашнего дня (`published`) или изменении любого слота (`updated`) вычисляет diff интервалов (`+ откл: ...; − снято: ...`), сохраняет индексы изменённых ячеек в `outage_schedule_changes`, подсвечивает их янтарной рамкой `.os-cell.changed` в UI и шлёт Push в Telegram.

---

## 6. Справочник REST API и WebSocket (29 маршрутов)

> **Авторизация:** запросы с `127.0.0.1` / прямой LAN (`192.168.0.x` без proxy-заголовков) пропускаются локально. Все внешние запросы (через Cloudflare / Caddy / Reverse Proxy) требуют валидный cookie `energy_tg_session` или заголовок `X-Telegram-Init-Data`, кроме публичных `/api/health` и `/api/auth/telegram`. Для `/`, `/static/js/*`, `/static/css/*` отдаётся `Cache-Control: no-cache, must-revalidate`.

| Метод | Путь | Авторизация | Назначение |
|---|---|---|---|
| `GET` | `/` | Открыт (HTML) | SPA-оболочка (`tg_bridge.js` блокирует экран без Telegram снаружи) |
| `GET` | `/api/health` | Публичный | Healthcheck для туннелей, Caddy и мониторинга |
| `POST` | `/api/auth/telegram` | Публичный (HMAC) | Валидация `initData`, выдача `HttpOnly; Secure; SameSite=None` cookie |
| `GET` | `/api/telegram/status` | Auth | Статус бота (`enabled`, `connected`, `username`, `webapp_url`, `allowed_count`) |
| `POST` | `/api/telegram/test-push` | Auth | Отправка тестового Push-уведомления всем ID из белого списка |
| `GET` | `/api/live` | Auth | Полный срез `latest_state` (Deye, Зарядка Ford, Погода, Отключения, Алерты) |
| `WS` | `/ws/live` | Auth (Cookie / `?initData=`) | Живой поток JSON `latest_state` каждые 5 сек |
| `GET` | `/api/inverter/config` | Auth | Read-Only конфигурация Deye (Work Mode, токи, 6 слотов TOU) |
| `GET` | `/api/weather` | Auth | Почасовой прогноз (24ч) и прогноз на 14 дней (Черновцы) |
| `GET` | `/api/outages` | Auth | План сегодня + **завтра**, факт Deye, `today_changed_indices`, `schedule_changes` (`?refresh=true`) |
| `GET` | `/api/outages.csv` | Auth | Экспорт журнала фактических отключений (CSV) |
| `GET` | `/api/history` | Auth | Почасовые точки Deye за `1..168` часов (`?hours=6`) |
| `GET` | `/api/daily` | Auth | Суточная агрегация за `1..90` дней (`?days=14`) |
| `GET` | `/api/grid/costs` | Auth | Учёт импорта с города (кВт·ч) и стоимости (грн) по тарифам День (`07–23`) / Ночь (`23–07`) + экономия за месяц (`?days=30`) |
| `GET` | `/api/grid/quality` | Auth | Качество сети за N дней (мин/макс/среднее В, просадки/скачки) и сравнение «План vs Факт» отключений |
| `GET` | `/api/archive/period` | Auth | Сводка и карточки дней за произвольный период (`?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD`) |
| `GET` | `/api/archive/day/{day}` | Auth | Полный «Паспорт дня» (`YYYY-MM-DD`): День/Ночь грн, почасовой график `00–24`, отключения План/Факт, сессии Ford, погода |
| `GET` | `/api/history/summary` | Auth | Статистика объёма БД + сводная таблица по дням (`?days=30`) |
| `GET` | `/api/history/export.csv` | Auth | Экспорт сводной истории (Deye + Зарядка Ford + Погода) в CSV |
| `GET` | `/api/ev/sessions` | Auth | История сессий «Зарядка Ford» (`?limit=50`) |
| `GET` | `/api/ev/sessions.csv` | Auth | Экспорт сессий «Зарядка Ford» в CSV |
| `POST` | `/api/ev/control` | Auth | Управление реле `DPS 18` (`{"action": "on" \| "off"}`, с учётом очереди 100% Deye) |
| `POST` | `/api/ev/current` | Auth | Установка силы тока `DPS 4` (жёсткий фильтр: **только `10 / 13 / 16 / 20 А`**) |
| `POST` | `/api/ev/guard` | Auth | Переключение автозащиты `ev_wait_deye_100` (приоритет 100% АКБ Deye / 24 А) |
| `GET` | `/api/ev/timers` | Auth | Список активных (`pending`) и завершённых таймеров «Зарядка Ford» |
| `POST` | `/api/ev/timers` | Auth | Создание таймера (`action: on/off`, `mode: after/at`, `minutes`/`time_hm` или `preset: night_tariff`) |
| `DELETE` | `/api/ev/timers/{timer_id}` | Auth | Отмена активного таймера |
| `GET` | `/api/alerts` | Auth | Активные тревоги + журнал событий (`?limit=50`) |
| `GET` | `/api/logs` | Auth | Последние строки `logs/energy.log` (`?lines=100`) |
| `GET` | `/api/settings` | Auth | Все настройки (секреты `tuya_local_key` и `tg_bot_token` маскируются `********`) |
| `POST` | `/api/settings` | Auth | Сохранение настроек в SQLite (игнорирует `"********"` для защиты секретов) |
| `POST` | `/api/system/backup` | Auth | Ручной SQLite Online Backup в `backups/energy_*.db.gz` (`?send_tg=true` — отправка в Telegram) |

---

## 7. Схема базы данных SQLite (`data/energy.db` — 10 таблиц)

```mermaid
erDiagram
    deye_samples {
        INTEGER ts PK
        INTEGER pv_w
        INTEGER pv1_w
        INTEGER pv2_w
        INTEGER load_w
        INTEGER grid_w
        REAL grid_v
        INTEGER grid_online
        INTEGER bat_soc
        INTEGER bat_w
        REAL bat_v
        REAL pv_day_kwh
        REAL load_day_kwh
        REAL grid_buy_day_kwh
    }
    ev_sessions {
        INTEGER id PK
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
  - Команды: `/start`, `/status`, `/ev` (управление «Зарядка Ford»: ВКЛ/ВЫКЛ, `8–32 А`, ночной тариф `23:00 → 07:00`), `/outages` (сегодня + завтра + последнее изменение), `/alerts`.
  - **Язык интерфейса:** 100% украинский (`lang="uk"`, `uk-UA` даты, кнопка меню **`⚡ Панель`**, тексты алертов `Світло відключили!` / `Світло включили!`, справочник Deye и коды ошибок `F13–F64`).
  - **Выделенный `_notification_loop()`:** мгновенная доставка Push (`< 1 сек`) при событиях:
    - `🔴 Світло відключили!` / `🟢 Світло включили!` (с точным временем отсутствия света и `SOC%`);
    - `⚠️ Графік ЗМІНЕНО` / `🆕 Опубліковано графік на завтра`;
    - низкий заряд АКБ, перегрузка дома, события и таймеры «Зарядка Ford».
  - **Семейный доступ:** добавление нескольких `Telegram ID` через запятую в `ALLOWED_TG_USER_IDS`.
- **Адаптивность Mini App (`web/js/tg_bridge.js` + `web/css/style.css`):**
  - Подключён `telegram-web-app.js`: `ready()`, `expand()`, `disableVerticalSwipes()`, `BackButton`, `HapticFeedback`, `showConfirm()`, синхронизация темы Dark/Light.
  - **iOS / Android полировка:** `font-size: 16px !important` на полях ввода (блокирует iOS Safari auto-zoom), `env(safe-area-inset-top/bottom)`, `var(--tg-viewport-stable-height, 100dvh)`, `overscroll-behavior-y: none`, тач-зоны `≥ 42px`, `-webkit-overflow-scrolling: touch` для таблиц, `0px` горизонтального скролла на `360px` (Android) и `390px` (iOS).

---

## 9. Возможные направления развития

- Несколько объектов (`sites`) в одной панели: отдельные наборы оборудования, графиков отключений и погоды на каждую точку.
- Хостинг на VPS за reverse-proxy с Auto-HTTPS и доступом к домашней сети через WireGuard.
- Подсистема видеонаблюдения (RTSP/ONVIF → WebRTC по запросу) и мониторинг роутеров.
- Все внешние экраны — под той же авторизацией Telegram `initData` + белый список.

---

## 10. Эксплуатация, тестирование и инварианты безопасности

### Автопроверка (`scripts\verify.ps1`)
Проверяет 7 контуров за ~3 секунды:
1. `HTML 200 OK` (`/`)
2. `CSS & JS Assets` (`/static/css/style.css`, `/static/js/app.js`)
3. `Deye Live (RO)` (`deye.online == true`, `grid_v > 0`)
4. `Deye TOU (6 slots)` (`read_only == true`, 6 слотов)
5. `Weather (24h + 14d)` (24 почасовых + 14 дневных записей)
6. `Outages (Grp 2)` (48 плановых + 48 фактических слотов + поля завтра/diff)
7. `SQLite + Logs API` (`deye_samples > 0`, `logs/energy.log`)

### Ненарушаемые инварианты безопасности
1. **Deye SUN-6K — строго Read-Only (`Modbus 0x03`).** Никаких команд записи в инвертор.
2. **Никаких секретов в открытом виде:** `tuya_local_key`, `tg_bot_token` и будущие пароли камер/роутеров никогда не отдаются в API/WS и не пишутся в логи.
3. **Внешний периметр всегда закрыт:** при любом прокси-заголовке (`CF-Connecting-IP`, `X-Forwarded-For`, `X-Real-IP`) доступ разрешается **только** после HMAC-SHA256 проверки Telegram `initData` и совпадения `user.id` с белым списком `ALLOWED_TG_USER_IDS`.
4. **Резервное копирование:** единый файл `data/energy.db` легко копируется через SQLite Online Backup API (или `sqlite3 .backup`) без остановки сервера.
