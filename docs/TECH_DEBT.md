# Технічний борг і беклог покращень

## 1. Аудит доступів і дій користувачів (`access_audit`)
- **Статус:** заплановано.
- **Суть:** фіксувати в окремій таблиці `access_audit`:
  - входи в Telegram Mini App (`POST /api/auth/telegram` — `user.id`, IP, час);
  - команди та inline-дії в Telegram-боті;
  - дії керування (`POST /api/ev/control`, `/api/ev/current`, `/api/ev/timers`, `/api/settings`, `/api/system/backup`) з ініціатором (`tg:<user_id>` або `lan:<ip>`).
- **UI:** компактна таблиця останніх входів і дій у розділі **Події** або **Налаштування**.

## 2. Нейтральні ідентифікатори слотів зарядок
- **Статус:** заплановано.
- **Суть:** внутрішні ключі слотів `ford` / `bmw` (БД, API, CSS-класи, функції JS) — історичні. Відображувані назви вже беруться з налаштувань, але для чистоти коду варто перейти на `ev1` / `ev2` з міграцією наявних записів `charger_id`.

## 3. Постійний HTTPS-домен (Cloudflare Named Tunnel)
- **Статус:** інфраструктурна опція (підтримку в `scripts/android/start_energy.sh` уже реалізовано).
- **Суть:** задати `CF_TUNNEL_TOKEN` і `CF_TUNNEL_URL` у `.env`, щоб адреса Mini App не змінювалася після перезапуску `cloudflared`.

## 4. Телеметрія батареї телефона-сервера (`Termux:API`)
- **Статус:** опційно (`collectors/host_health.py` уже підтримує `termux-battery-status`).
- **Суть:** на новіших Android без root прямий доступ до `/sys/class/power_supply/battery/*` закритий SELinux. Для показу заряду й температури телефона-сервера встановіть APK `Termux:API` і `pkg install termux-api`.
