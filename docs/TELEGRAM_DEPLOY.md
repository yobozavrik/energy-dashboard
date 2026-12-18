# Telegram Bot + Mini App: підключення, сімейний доступ і HTTPS

## 1. Підключення бота
1. Створіть бота в `@BotFather` (`/newbot`). За бажанням встановіть аватар через `/setuserpic` → `web/assets/img/bot_avatar.jpg`.
2. Відкрийте `http://127.0.0.1:8090/#settings` → блок **Telegram Bot & Mini App**:
   - вставте **Telegram Bot Token** → **Зберегти зміни**. Бот запуститься автоматично, без перезапуску сервера.
3. Напишіть боту `/start` — він відповість вашим числовим **Telegram ID**.
4. Вставте цей ID у **Telegram Allowed User IDs** → **Зберегти зміни** і перевірте кнопкою **«Надіслати тест Push»**.

> Поки список **Telegram Allowed User IDs** порожній, доступ до Mini App ззовні заборонено **всім**. Це навмисно: інакше будь-який користувач Telegram, який знайде бота, отримав би доступ до керування.

### Сімейний доступ
1. Надішліть людині посилання на вашого бота й попросіть натиснути **Start** (`/start`).
2. Бот відповість їй повідомленням з її числовим `Telegram ID`.
3. Додайте цей ID **через кому** в **Telegram Allowed User IDs** (наприклад: `123456789,987654321`) і збережіть.
4. Усі зі списку отримають доступ до Mini App, команд `/status`, `/ev`, `/outages`, `/alerts` і Push-сповіщень (світло зникло / з'явилося, зміни графіка Обленерго, нагадування перед відключенням, події зарядок).

---

## 2. Публікація HTTPS для Telegram Mini App

Telegram відкриває Mini App лише за адресою **HTTPS**. Проброс портів на роутері не потрібен — достатньо вихідного тунелю.

### Варіант А — швидка перевірка (Cloudflare Quick Tunnel)
```powershell
cloudflared tunnel --url http://127.0.0.1:8090 --no-autoupdate
```
Отриману адресу `https://<назва>.trycloudflare.com` вставте в **#settings → Mini App HTTPS URL** → **Зберегти зміни**. Кнопка меню **`⚡ Панель`** у боті оновиться автоматично.

Недолік: адреса Quick Tunnel змінюється після кожного перезапуску `cloudflared`.

### Варіант Б — постійна адреса (Cloudflare Named Tunnel)
1. У панелі Cloudflare Zero Trust створіть тунель і отримайте токен.
2. Додайте в `.env` сервера:
   ```env
   CF_TUNNEL_TOKEN=<токен тунелю>
   CF_TUNNEL_URL=https://energy.example.com
   ```
3. На Android скрипт `scripts/android/start_energy.sh` сам запустить тунель у вікні `tmux` `tunnel`.
4. Вкажіть `https://energy.example.com` у **Mini App HTTPS URL**.

### Варіант В — VPS + WireGuard + Caddy
1. Створіть DNS-запис `A`: `energy.example.com` → `<VPS_IP>`.
2. Перенесіть проєкт і `data/energy.db` на VPS, запустіть сервіс `systemd` на `127.0.0.1:8090`.
3. Підключіть домашню мережу до VPS через WireGuard, щоб сервер бачив інвертор і зарядки за їхніми LAN-адресами.
4. Додайте в `/etc/caddy/Caddyfile`:
   ```caddy
   energy.example.com {
       reverse_proxy 127.0.0.1:8090
   }
   ```
   і виконайте `systemctl reload caddy` — сертифікат Let's Encrypt випуститься автоматично.
5. Вкажіть `https://energy.example.com` у **Mini App HTTPS URL**.

---

## 3. Безпека
- Удома (`127.0.0.1` і пряма LAN) панель відкривається без Telegram. Не запускайте сервер у гостьових або недовірених мережах.
- Будь-який зовнішній запит (через Cloudflare / Caddy) без дійсного підпису **Telegram `initData` (HMAC-SHA256)** і збігу `user.id` з білим списком отримує `401 Unauthorized` (WebSocket закривається з кодом `4401`).
- Запити, що змінюють стан, із чужим `Origin` відхиляються (захист від CSRF), а довіра LAN діє лише для IP-адрес, `localhost`, `*.local` / `*.lan` / `*.home.arpa` та хостів з `EXTRA_ALLOWED_HOSTS` (захист від DNS rebinding).
- **Deye** залишається **лише для читання** (`Modbus 0x03`).
