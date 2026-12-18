# Telegram Bot + Mini App: подключение, семейный доступ и перенос на VPS

## 1. Подключение бота (`@your_energy_bot`)
1. Создайте бота в `@BotFather` (`/newbot`), при желании установите аватар через `/setuserpic` → `web\assets\img\bot_avatar.jpg`.
2. Откройте `http://127.0.0.1:8090/#settings` → блок **Telegram Bot & Mini App**:
   - Вставьте **Telegram Bot Token** → нажмите **Сохранить изменения**.
3. Напишите боту `/start` — он ответит вашим числовым **Telegram ID**.
4. Вставьте этот ID в **Telegram Allowed User IDs** → нажмите **Сохранить изменения** и проверьте кнопкой **«Отправить тест Push»**.

### Семейный доступ (добавить жену / близких)
1. Перешлите человеку ссылку на вашего бота (например, `@your_energy_bot`) и попросите нажать **Start** (`/start`).
2. Бот ответит сообщением с его числовым `Telegram ID`.
3. Добавьте этот ID **через запятую** в **Telegram Allowed User IDs** (например: `123456789,987654321`) и сохраните.
4. Все участники списка получат доступ к Mini App, командам `/status`, `/ev`, `/outages`, `/alerts` и мгновенным Push-уведомлениям (свет отключили/включили, график Обленерго изменён/выложено завтра, события «Зарядка EV»).

---

## 2. Публикация HTTPS для Telegram Mini App

### Вариант А — Локальная отладка (Cloudflare Quick Tunnel, 0 правок на VPS)
Используется для быстрой работы и тестирования новых функций на домашнем ПК:
```powershell
& ".\bin\cloudflared.exe" tunnel --url http://127.0.0.1:8090 --no-autoupdate
```
Выданный адрес `https://<name>.trycloudflare.com` вставьте в **#settings → Mini App HTTPS URL** → **Сохранить изменения**. Кнопка меню **`⚡ Дашборд`** обновится в боте автоматически.

### Вариант Б — Постоянный 24/7 режим на VPS (WireGuard `wg0` + Caddy) или Cloudflare Named Tunnel
1. Создайте DNS `A`-запись: `energy.example.com` → `<VPS_IP>`.
2. Перенесите проект + `data/energy.db` в `/opt/energy-dashboard` на VPS и поднимите `systemd`-юнит `energy-dashboard.service` на `127.0.0.1:8090`.
3. Подключите домашний шлюз (мини-ПК / Raspberry Pi / роутер с WireGuard) как пир `10.77.0.2/32` к `wg0` на VPS (для 24/7 доступа к Deye `192.168.0.122:8899` и зарядкам EV `192.168.0.131:6668` / `192.168.0.142:6668`).
4. Добавьте в `/etc/caddy/Caddyfile` на VPS:
   ```caddy
   energy.example.com {
       reverse_proxy 127.0.0.1:8090
   }
   ```
   и выполните `systemctl reload caddy` — сертификат Let's Encrypt выпустится автоматически.
5. Укажите `https://energy.example.com` в **Mini App HTTPS URL**.

---

## 3. Безопасность
- Локально дома (`127.0.0.1` и прямая LAN `192.168.0.x`) дашборд открывается без Telegram.
- Любой внешний запрос (через Cloudflare / Caddy) без валидной криптоподписи **Telegram `initData` (HMAC-SHA256)** и совпадения `user.id` с `ALLOWED_TG_USER_IDS` получает `401 Unauthorized` (WebSocket закрывается кодом `4401`).
- **Deye SUN-6K** остаётся строго **Read-Only** (`Modbus 0x03`).
