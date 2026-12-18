# Home Energy Dashboard (`v2.7.6`)

Автономная система локального мониторинга, аналитики и управления домашней энергетикой (**Deye SUN-6K + две зарядки EV Ford / BMW + Telegram Bot & Mini App**) в стиле **ReUI Monochrome Ops (Dark/Light)** и **Deye Cloud Isometric Power Flow**.

Работает 24/7 полностью автономно в локальной сети (на **Android Termux**, Windows или Linux) без зависимости от облака Deye/Tuya, с защищённым удалённым доступом через **Telegram Mini App** и **Cloudflare Tunnel**.

---

## Возможности системы

- **Инвертор Deye SUN-6K-SG05LP1-EU (Solarman V5, строго Read-Only `Modbus 0x03`):**
  - Изометрическая схема потоков мощности (**Power Flow**): PV1/PV2, АКБ, городская сеть, нагрузка дома (честный расчёт `houseOnlyW = max(0, load_w - (ford_w + bmw_w))` без двойного счёта EV).
  - Суточные итоги (`перегляд за день`), профили **6 слотов TOU**, статус BMS и интерактивная инструкция обслуживания (с фото щитка/инвертора и таймером разряда конденсаторов).
- **Мульти-EV зарядка (Ford + BMW, Tuya Local v3.5):**
  - Живая PUSH-телеметрия (`DPS 6`: напряжение, ток, мощность) и управление реле (`DPS 18`).
  - **Защита вводного автомата 24 А:** фиксированные безопасные пресеты тока **`10 / 13 / 16 / 20 А`** (`DPS 4`) на уровне UI, бота и бэкенда.
  - **Взаимная блокировка:** одновременный запуск Ford и BMW заблокирован во всех точках (UI, API, Telegram-бот, таймеры, автозапуск).
  - **Автозащита «🛡 Пріоритет АКБ Deye 100%»:** при пропадании сети или заряде АКБ < 100% зарядка автоматически ставится на паузу с очередью ожидания и автозапуском при стабильных 100%.
  - 3-режимные таймеры, учёт сессий по двухзонному тарифу (день `4.32` / ночь `2.16 грн/кВт·ч`), экспорт CSV.
- **Графики отключений и качество сети (`oblenergo.cv.ua`):**
  - Парсер плановых отключений (сегодня + завтра, обновление каждые `120 с`) + детектор изменений графика.
  - Прямое сравнение **«План Обленерго vs Факт Deye»** и статистика качества сети за 30 дней (мин/макс/среднее напряжение, просадки и скачки).
- **Погода (Open-Meteo):**
  - Почасовой прогноз на **Сегодня** и **Завтра (`дата + 1`)**, прогноз на 14 дней и солнечная радиация (Вт/м²).
- **Архив и История (`#history`):**
  - Карточки дней за период с раздельной статистикой `Ford` / `BMW`, детальный «Паспорт дня» с почасовым графиком и расчёт экономии «EV vs бензин».
- **Telegram Bot & Mini App:**
  - Авторизация внешних запросов через **HMAC-SHA256 `initData`** + `HttpOnly` cookie + белый список `TG_ALLOWED_USER_IDS` (в локальной LAN доступ открыт напрямую).
  - Команды `/start`, `/status` (вкл. здоровье сервера 24/7), `/ev` (переключатель Ford/BMW), `/outages`, `/alerts`.
  - **Тихие часы (`23:00–07:00`)** для некритичных уведомлений, маскировка токена во всех логах (`bot***`) и мгновенные Push-уведомления (`< 1 с`).
- **Автономность 24/7 и обслуживание БД:**
  - Готовые скрипты для **Android Termux + Termux:Boot** (`tmux` окна `api` + `tunnel`, поддержка Cloudflare Named Tunnel и Quick Tunnel).
  - Автоматическое сжатие старых сэмплов (>30 дней) в 120-сек бакеты и ежедневный онлайн-бэкап `.db.gz` с отправкой в Telegram (`POST /api/system/backup`).

---

## Быстрый старт

### Windows (локальный запуск и проверка)
1. Скопируйте `.env.example` в `.env` и заполните параметры оборудования (IP, `DEYE_LOGGER_SN`, ключи Tuya, токен Telegram-бота).
2. Установите зависимости:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
3. Запустите сервер: `scripts\run.bat` (откроет `http://127.0.0.1:8090`).
4. Запустите 7-пунктовую проверку работоспособности:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\verify.ps1
   ```

### Тесты и статическая проверка
```powershell
pip install -r requirements-dev.txt
python -m pyflakes src tests
python -m pytest -q
```
Тесты не обращаются к оборудованию и сети: используют временную SQLite-базу.

### Android Termux (24/7 хостинг)
```bash
bash scripts/android/setup_termux.sh
bash scripts/android/start_energy.sh
```
Подробная инструкция по настройке бота, семейного доступа и HTTPS-туннеля — в [docs/TELEGRAM_DEPLOY.md](docs/TELEGRAM_DEPLOY.md).

---

## Структура проекта

```text
energy-dashboard/
├── README.md                              # Обзор возможностей и быстрый старт
├── LICENSE                                # Лицензия MIT
├── .env.example                           # Шаблон конфигурации
├── .gitignore                             # Исключения Git (.env, БД, логи, бэкапы, graphify-out)
├── requirements.txt                       # Зависимости Python
├── requirements.lock.txt                  # Зафиксированные версии пакетов
├── scripts/
│   ├── run.bat                            # Запуск сервера на Windows в 1 клик
│   ├── verify.ps1                         # 7-пунктовая проверка приёмки API
│   └── android/
│       ├── setup_termux.sh                # Развёртывание окружения на Android Termux
│       └── start_energy.sh                # 24/7 запуск api + cloudflared в tmux
├── docs/
│   ├── ARCHITECTURE.md                    # Архитектура, Mermaid-графы, схема БД, API и план v3.0
│   ├── CHANGELOG.md                       # Журнал всех изменений и релизов
│   ├── TELEGRAM_DEPLOY.md                 # Настройка бота, семейного доступа и HTTPS (Tunnel / VPS)
│   ├── ACCEPTANCE_CRITERIA.md             # Критерии приёмки UI (360px+), автоматики и безопасности
│   ├── AUDIT_AND_EDGE_CASES.md            # Аудит эксплуатации и матрица 30 нештатных ситуаций
│   └── TECH_DEBT.md                       # Бэклог и запланированные улучшения
├── tests/                                 # pytest: авторизация, валидация настроек, API
├── .github/workflows/ci.yml               # CI: pyflakes + pytest
├── src/energy_dashboard/
│   ├── main.py                            # FastAPI, Auth Middleware, Poll Loop, 31 REST + 1 WS
│   ├── bot/tg_bot.py                      # Telegram-бот (polling + inline Ford/BMW + Push + бекап)
│   ├── core/                              # config.py, db.py, alerts.py, tg_auth.py, logging_setup.py
│   └── collectors/                        # deye.py, ev_tuya.py, outages.py, weather.py, host_health.py
├── web/
│   ├── index.html                         # SPA-оболочка (10 экранов)
│   ├── css/style.css                      # ReUI Dark/Light + Mobile-First (360px+)
│   ├── js/tg_bridge.js                    # Telegram WebApp SDK, BackButton, Haptics, Auth Gate
│   ├── js/power_flow.js                   # Изометрический Power Flow (Deye Cloud стиль, houseOnlyW)
│   ├── js/app.js                          # Роутер, WebSocket, Chart.js, EV Ford/BMW, Графики, Історія
│   ├── js/deye_manual.js                  # Инструкция Deye с поиском и фото
│   └── assets/img/                        # Фото инвертора, щитка ETI и аватар бота
├── data/                                  # SQLite WAL (energy.db — не коммитится)
├── logs/                                  # Ротируемые логи (не коммитятся)
└── backups/                               # Снапшоты БД (не коммитятся)
```

---

## Безопасность

- **Доступ из локальной сети (LAN) открыт без авторизации** — все устройства в вашей Wi-Fi сети могут управлять зарядками и настройками. Не запускайте сервер в недоверенных/гостевых сетях.
- Защита от атак из браузера: запросы, меняющие состояние, с чужим `Origin` отклоняются (CSRF), WebSocket проверяет `Origin`, а доверие LAN действует только для IP-адресов, `localhost`, `*.local` / `*.lan` / `*.home.arpa` и хостов из `EXTRA_ALLOWED_HOSTS` (защита от DNS rebinding).
- **Внешний доступ** (через туннель) — только через Telegram Mini App: подпись `initData` (HMAC-SHA256) + **обязательный** белый список `TG_ALLOWED_USER_IDS`. Пока список пуст, внешний вход запрещён всем.
- Секреты (`TUYA_LOCAL_KEY`, `TG_BOT_TOKEN`) хранятся только в `.env` и в локальной `data/energy.db`, в API маскируются `********`, из бэкапов (в т.ч. отправляемых в Telegram) вырезаются.
- Связь с инвертором Deye — строго только чтение (`Modbus 0x03`). Зарядками EV система **управляет** (вкл/выкл, ток): проверьте пресеты тока под ваш вводной автомат.
- Нашли уязвимость — сообщите приватно через GitHub Security Advisories, а не в публичном issue.

## Дисклеймер

Проект создан под конкретную домашнюю конфигурацию (Deye SUN-6K-SG05LP1-EU, две зарядки Tuya `qccdz`, графики АТ «Чернівціобленерго»). Названия «Ford»/«BMW» — просто подписи двух зарядок. Проект не связан с Deye, Tuya, Solarman или облэнерго. Используете на свой риск: неверные настройки тока зарядки могут перегрузить вводной автомат.

## Документация

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — полная техническая документация, Mermaid-схемы, ER-модель 10 таблиц SQLite, карта Tuya DPS, справочник API и направления развития.
- **[docs/CHANGELOG.md](docs/CHANGELOG.md)** — журнал всех релизов и исправлений.
- **[docs/TELEGRAM_DEPLOY.md](docs/TELEGRAM_DEPLOY.md)** — подключение Telegram-бота, семейный доступ и публикация HTTPS.
- **[docs/ACCEPTANCE_CRITERIA.md](docs/ACCEPTANCE_CRITERIA.md)** — чек-лист приёмки интерфейса, автоматики и безопасности.
- **[docs/AUDIT_AND_EDGE_CASES.md](docs/AUDIT_AND_EDGE_CASES.md)** — разбор 30 нештатных ситуаций в эксплуатации.
- **[docs/TECH_DEBT.md](docs/TECH_DEBT.md)** — технический долг и план доработок.
