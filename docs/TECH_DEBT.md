# Технический долг и бэклог улучшений (Home Energy Dashboard)

## 1. Аудит доступов и действий пользователей (`access_audit`)
- **Статус:** запланировано (`2026-12-05`)
- **Суть:** фиксировать в отдельной таблице `access_audit` в `data/energy.db`:
  - входы в Telegram Mini App (`POST /api/auth/telegram` — `user.id`, `username`, `first_name`, IP, timestamp);
  - команды и inline-действия в Telegram-боте (`tg_bot.py`);
  - действия управления (`POST /api/ev/control`, `POST /api/ev/current`, `POST /api/ev/timers`, `POST /api/settings`, `POST /api/system/backup`) с указанием инициатора (`tg:<user_id>` или `lan:<ip>`).
- **UI:** компактная таблица последних входов/действий в разделе **Події (`#alerts`)** или **Налаштування (`#settings`)**.

## 2. Постоянный HTTPS-домен Cloudflare Named Tunnel (`CF_TUNNEL_TOKEN`)
- **Статус:** инфраструктурная опция (поддержка в `scripts/android/start_energy.sh` уже реализована)
- **Суть:** прописать `CF_TUNNEL_TOKEN` и `CF_TUNNEL_URL` в `.env` на Android-сервере, чтобы исключить смену `*.trycloudflare.com` URL и `Error 1033` при перезапусках `cloudflared`.

## 3. Фото автомобилей в разделе `#ev` (Ford Mach-E + BMW)
- **Статус:** макеты подготовлены, ожидает выбора варианта (Вариант 1 / 2 / 3) и фото BMW.

## 4. Телеметрия АКБ телефона-сервера (`Termux:API`)
- **Статус:** опционально (`collectors/host_health.py` уже поддерживает `termux-battery-status`)
- **Суть:** на Android 16 без Root прямой доступ к `/sys/class/power_supply/battery/*` закрыт SELinux (`Permission denied`). Для отображения заряда и температуры самого Android-сервер достаточно установить APK `Termux:API` + `pkg install termux-api`.
