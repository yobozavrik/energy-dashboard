# Home Energy Dashboard (`v2.8.1`)

Автономна система локального моніторингу, аналітики та керування домашньою енергетикою: **інвертор Deye + одна-дві зарядки EV (Tuya) + Telegram-бот і Mini App**. Інтерфейс — українською, у стилі **ReUI Monochrome Ops (Dark/Light)** з ізометричною схемою потоків енергії.

Працює 24/7 у локальній мережі (на **Android Termux**, Windows або Linux) без залежності від хмар Deye і Tuya, із захищеним віддаленим доступом через **Telegram Mini App** і **Cloudflare Tunnel**.

![Головний екран](docs/screenshots/overview.png)

<details>
<summary><b>Більше скриншотів</b> (демо-дані)</summary>

**Телефон (Telegram Mini App)**
![Мобільна версія](docs/screenshots/mobile.png)

**Зарядка EV** — керування, струм, таймери, історія сесій
![Зарядка EV](docs/screenshots/ev.png)

**Сонце PV** — стрінги, генерація, виробіток по днях
![Сонце PV](docs/screenshots/solar.png)

**Відключення світла** — графік Обленерго проти факту Deye
![Відключення](docs/screenshots/outages.png)

**Архів та історія**
![Історія](docs/screenshots/history.png)

**Налаштування**
![Налаштування](docs/screenshots/settings.png)

</details>

---

## Можливості

- **Інвертор Deye SUN-6K-SG05LP1-EU (Solarman V5, лише читання `Modbus 0x03`):**
  - Ізометрична схема потоків енергії: PV1/PV2, АКБ, мережа, навантаження дому (без подвійного обліку потужності EV).
  - Добові підсумки, 6 слотів TOU, стан BMS, інтерактивна інструкція з обслуговування з фото й кодами помилок.
- **Прогноз запасу та аналітика (`core/forecast.py`):**
  - Запас ходу до резерву (зараз / середнє за 30 хв, діапазон ±15 %), «Вистачить до ранку?» за профілем споживання за 7 днів, час заряду до 100 % (зараз / від мережі) з вартістю.
  - Готовність до кожного відключення за графіком (вистачить або до якого SOC зарядити) і **нагадування в Telegram** перед відключенням.
  - «Що ще можна ввімкнути» (запас потужності), частка споживання без мережі, «Сонце в гривнях» і окупність станції.
- **Зарядки EV (1–2 шт., Tuya Local v3.5)** — [інструкція з підключення](docs/EV_CHARGERS.md):
  - Жива телеметрія (напруга, струм, потужність) і керування реле.
  - **Захист ввідного автомата 24 А:** лише безпечні пресети струму **`10 / 13 / 16 / 20 А`** в UI, боті й бекенді.
  - **Взаємне блокування:** дві зарядки одночасно не запускаються (UI, API, бот, таймери, автозапуск).
  - **Автозахист «Пріоритет АКБ Deye 100%»:** при зникненні мережі або заряді АКБ < 100 % зарядка ставиться на паузу й автоматично запускається при стабільних 100 %.
  - Таймери (нічний тариф, «через N хв», розклад), облік сесій за двозонним тарифом, експорт CSV.
- **Графіки відключень і якість мережі (`oblenergo.cv.ua`):**
  - Парсер планових відключень (сьогодні + завтра, оновлення кожні 120 с) і детектор змін графіка.
  - Порівняння **«План Обленерго vs Факт Deye»** і статистика якості мережі за 30 днів.
- **Погода (Open-Meteo):** погодинний прогноз на сьогодні й завтра, прогноз на 14 днів, сонячна радіація. Місто й координати — у `.env`.
- **Архів та історія:** картки днів за період, «Паспорт дня» з погодинним графіком, економія «EV проти бензину».
- **Telegram Bot & Mini App:**
  - Авторизація зовнішніх запитів через **HMAC-SHA256 `initData`** + `HttpOnly` cookie + білий список `TG_ALLOWED_USER_IDS`.
  - Команди `/start`, `/status`, `/ev`, `/outages`, `/alerts`; миттєві Push-сповіщення (`< 1 с`), тихі години для некритичних подій.
- **Робота 24/7 і обслуговування БД:**
  - Скрипти для **Android Termux + Termux:Boot** (`tmux`: `api` + `tunnel`, Cloudflare Named / Quick Tunnel).
  - Автоматичне стиснення старих семплів і щоденний бекап `.db.gz` (без секретів) з відправкою в Telegram.

---

## Швидкий старт

### Windows
1. Скопіюйте `.env.example` у `.env` і заповніть параметри обладнання: `DEYE_IP`, `DEYE_LOGGER_SN`, IP і ключі зарядок ([як їх отримати](docs/EV_CHARGERS.md)), група відключень, місто для погоди. Усе це можна змінити й пізніше в розділі **Налаштування**.
2. Встановіть залежності:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
3. Запустіть сервер: `scripts\run.bat` і відкрийте `http://127.0.0.1:8090`.
4. Перевірка живого сервера (7 пунктів):
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\verify.ps1
   ```

### Linux / Android Termux (24/7)
```bash
bash scripts/android/setup_termux.sh
bash scripts/android/start_energy.sh
```
Налаштування бота, сімейного доступу й HTTPS-тунелю — у [docs/TELEGRAM_DEPLOY.md](docs/TELEGRAM_DEPLOY.md).

### Тести
```powershell
pip install -r requirements-dev.txt
python -m pyflakes src tests
python -m pytest -q
```
Тести не звертаються до обладнання й мережі, використовують тимчасову SQLite-базу.

---

## Налаштування (`.env`)

| Змінна | Призначення |
|---|---|
| `DEYE_IP`, `DEYE_PORT`, `DEYE_LOGGER_SN` | Адреса й серійний номер Wi-Fi логера Solarman (номер логера, не інвертора) |
| `DEYE_MAX_POWER_W`, `DEYE_BATTERY_CAPACITY_KWH` | Ліміт потужності інвертора й ємність АКБ |
| `EV_NAME`, `EV_IP`, `TUYA_DEVICE_ID`, `TUYA_LOCAL_KEY`, `TUYA_VERSION`, `TUYA_SWITCH_DPS` | Зарядка 1 — див. [EV_CHARGERS.md](docs/EV_CHARGERS.md) |
| `EV2_ENABLED`, `EV2_NAME`, `EV2_IP`, `EV2_TUYA_*` | Зарядка 2 (опційно) |
| `TARIFF_DAY_UAH`, `TARIFF_NIGHT_UAH` | Тарифи день / ніч (23:00–07:00) |
| `BATTERY_RESERVE_SOC`, `STATION_COST_UAH`, `OUTAGE_REMINDER_MIN` | Резерв АКБ для прогнозу, вартість станції для окупності, за скільки хвилин нагадувати про відключення |
| `OUTAGE_GROUP` | Ваша група відключень Чернівціобленерго (1–12) |
| `WEATHER_LAT`, `WEATHER_LON`, `WEATHER_CITY` | Координати й назва міста для погоди |
| `TG_BOT_TOKEN`, `TG_ALLOWED_USER_IDS`, `TG_WEBAPP_URL` | Telegram-бот, білий список, адреса Mini App |
| `CF_TUNNEL_TOKEN`, `CF_TUNNEL_URL` | Постійний Cloudflare Named Tunnel (опційно) |
| `EXTRA_ALLOWED_HOSTS` | Додаткові імена хостів для доступу з LAN, через кому |

Файл `.env` і база `data/energy.db` не потрапляють у репозиторій (`.gitignore`).

---

## Структура проєкту

```text
energy-dashboard/
├── README.md                     # Огляд, скриншоти, швидкий старт
├── .env.example                  # Шаблон конфігурації
├── requirements*.txt             # Залежності Python (+ dev, lock)
├── scripts/                      # run.bat, verify.ps1, android/ (Termux)
├── docs/                         # Документація та скриншоти
├── tests/                        # pytest: авторизація, налаштування, API, прогноз
├── .github/workflows/ci.yml      # CI: pyflakes + pytest
├── src/energy_dashboard/
│   ├── main.py                   # FastAPI, middleware, цикл опитування, REST + WebSocket
│   ├── bot/tg_bot.py             # Telegram-бот
│   ├── core/                     # config, db, forecast, alerts, tg_auth, logging_setup
│   └── collectors/               # deye, ev_tuya, outages, weather, host_health
└── web/                          # index.html, css/, js/ (app, power_flow, tg_bridge, deye_manual), assets/
```

Повна карта файлів, схеми та API — у [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

---

## Безпека

- **Доступ із локальної мережі (LAN) відкритий без авторизації** — усі пристрої у вашій Wi-Fi мережі можуть керувати зарядками й налаштуваннями. Не запускайте сервер у гостьових або недовірених мережах.
- Захист від атак через браузер: запити, що змінюють стан, із чужим `Origin` відхиляються (CSRF), WebSocket перевіряє `Origin`, а довіра LAN діє лише для IP-адрес, `localhost`, `*.local` / `*.lan` / `*.home.arpa` і хостів з `EXTRA_ALLOWED_HOSTS` (захист від DNS rebinding).
- **Зовнішній доступ** (через тунель) — лише через Telegram Mini App: підпис `initData` (HMAC-SHA256) + **обов'язковий** білий список `TG_ALLOWED_USER_IDS`. Поки список порожній, вхід ззовні заборонено всім.
- Секрети (`TUYA_LOCAL_KEY`, `TG_BOT_TOKEN`) зберігаються лише в `.env` і локальній `data/energy.db`, в API маскуються `********` і вирізаються з бекапів (зокрема тих, що надсилаються в Telegram).
- Зв'язок з інвертором Deye — **лише читання** (`Modbus 0x03`). Зарядками EV система **керує** (увімк/вимк, струм): перевірте пресети струму під ваш ввідний автомат.
- Знайшли вразливість — повідомте приватно через GitHub Security Advisories, а не в публічному issue.

## Застереження

Проєкт створено під конкретну домашню конфігурацію (Deye SUN-6K-SG05LP1-EU, зарядки Tuya `qccdz`, графіки АТ «Чернівціобленерго»). Він не пов'язаний з Deye, Tuya, Solarman чи обленерго. Використовуєте на власний ризик: неправильні налаштування струму зарядки можуть перевантажити ввідний автомат.

## Документація

- **[docs/EV_CHARGERS.md](docs/EV_CHARGERS.md)** — підключення зарядок Tuya: Device ID, Local Key, перевірка, типові проблеми.
- **[docs/TELEGRAM_DEPLOY.md](docs/TELEGRAM_DEPLOY.md)** — Telegram-бот, сімейний доступ, публікація HTTPS.
- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — технічна документація, Mermaid-схеми, модель БД, карта Tuya DPS, довідник API.
- **[docs/ACCEPTANCE_CRITERIA.md](docs/ACCEPTANCE_CRITERIA.md)** — чек-лист приймання інтерфейсу, автоматики й безпеки.
- **[docs/AUDIT_AND_EDGE_CASES.md](docs/AUDIT_AND_EDGE_CASES.md)** — 30 нештатних ситуацій в експлуатації.
- **[docs/TECH_DEBT.md](docs/TECH_DEBT.md)** — технічний борг і план доробок.
- **[docs/CHANGELOG.md](docs/CHANGELOG.md)** — журнал змін.

## Ліцензія

[MIT](LICENSE)
