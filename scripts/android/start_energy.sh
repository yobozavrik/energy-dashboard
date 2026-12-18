#!/data/data/com.termux/files/usr/bin/bash
# Home Energy Dashboard — 24/7 Launcher + Auto-Restart + Auto-Sync Telegram WebApp URL
set -u

APP_DIR="$HOME/energy-dashboard"
LOG_DIR="$APP_DIR/logs"
mkdir -p "$LOG_DIR"

# Keep wrapper logs bounded (<512KB) so Termux flash never fills up
trim_log() {
    local f="$1"
    if [ -f "$f" ] && [ "$(wc -c < "$f" 2>/dev/null || echo 0)" -gt 524288 ]; then
        tail -n 1500 "$f" > "${f}.tmp" && mv "${f}.tmp" "$f"
    fi
}
trim_log "$LOG_DIR/termux_api.log"
trim_log "$LOG_DIR/termux_tunnel.log"

# Hold CPU wake lock so Android doesn't sleep the server
if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock
fi

# Ensure OpenSSH daemon is running on port 8022 for remote management over Wi-Fi
if command -v sshd >/dev/null 2>&1; then
    sshd 2>/dev/null || true
fi

# Give Wi-Fi a few seconds after device boot
sleep 5

CF_BIN="$(command -v cloudflared || echo "$APP_DIR/bin/cloudflared")"

# Load optional permanent Cloudflare Named Tunnel settings from .env
CF_TUNNEL_TOKEN=""
CF_TUNNEL_URL=""
if [ -f "$APP_DIR/.env" ]; then
    CF_TUNNEL_TOKEN="$(grep -E '^CF_TUNNEL_TOKEN=' "$APP_DIR/.env" | tail -n1 | cut -d= -f2- | tr -d '\r\"'\'' ')"
    CF_TUNNEL_URL="$(grep -E '^CF_TUNNEL_URL=' "$APP_DIR/.env" | tail -n1 | cut -d= -f2- | tr -d '\r\"'\'' ')"
fi

# Kill old tmux session if restarting
tmux kill-session -t energy 2>/dev/null || true

# Window 0: FastAPI / Uvicorn with auto-restart loop
tmux new-session -d -s energy -n api "
cd '$APP_DIR'
export PYTHONPATH='$APP_DIR/src'
while true; do
    echo \"[\$(date '+%F %T')] Starting uvicorn...\" >> '$LOG_DIR/termux_api.log'
    '$APP_DIR/.venv/bin/python' -m uvicorn energy_dashboard.main:app --host 0.0.0.0 --port 8090 >> '$LOG_DIR/termux_api.log' 2>&1
    echo \"[\$(date '+%F %T')] uvicorn exited, restarting in 5s...\" >> '$LOG_DIR/termux_api.log'
    sleep 5
done
"

# Window 1: Cloudflare Named Tunnel (permanent URL, no Error 1033) or Quick Tunnel fallback
if [ -x "$CF_BIN" ]; then
    if [ -n "$CF_TUNNEL_TOKEN" ]; then
        if [ -n "$CF_TUNNEL_URL" ]; then
            sqlite3 "$APP_DIR/data/energy.db" "INSERT INTO settings(key,value) VALUES('tg_webapp_url','$CF_TUNNEL_URL') ON CONFLICT(key) DO UPDATE SET value=excluded.value;" 2>/dev/null || true
        fi
        tmux new-window -t energy -n tunnel "
cd '$APP_DIR'
while true; do
    echo \"[\$(date '+%F %T')] Starting permanent Cloudflare Named Tunnel ($CF_TUNNEL_URL)...\" >> '$LOG_DIR/termux_tunnel.log'
    '$CF_BIN' tunnel --no-autoupdate --protocol http2 run --token '$CF_TUNNEL_TOKEN' >> '$LOG_DIR/termux_tunnel.log' 2>&1
    echo \"[\$(date '+%F %T')] Named tunnel exited, restarting in 5s...\" >> '$LOG_DIR/termux_tunnel.log'
    sleep 5
done
"
    else
        tmux new-window -t energy -n tunnel "
cd '$APP_DIR'
while true; do
    echo \"[\$(date '+%F %T')] Starting cloudflared Quick Tunnel...\" >> '$LOG_DIR/termux_tunnel.log'
    '$CF_BIN' tunnel --url http://127.0.0.1:8090 --no-autoupdate 2>&1 | tee -a '$LOG_DIR/termux_tunnel.log' | while IFS= read -r line; do
        url=\$(echo \"\$line\" | grep -oE 'https://[a-z0-9-]+\\.trycloudflare\\.com' | head -n1)
        if [ -n \"\$url\" ]; then
            echo \"[\$(date '+%F %T')] Detected tunnel URL: \$url\" >> '$LOG_DIR/termux_tunnel.log'
            sqlite3 '$APP_DIR/data/energy.db' \"INSERT INTO settings(key,value) VALUES('tg_webapp_url','\$url') ON CONFLICT(key) DO UPDATE SET value=excluded.value;\" 2>/dev/null || true
        fi
    done
    sleep 5
done
"
    fi
fi

echo "Home Energy Dashboard started in tmux session 'energy' (attach with: tmux attach -t energy)"
