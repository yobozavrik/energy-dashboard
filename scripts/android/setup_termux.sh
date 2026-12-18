#!/data/data/com.termux/files/usr/bin/bash
# Home Energy Dashboard — Turnkey Termux Setup (Android / Android ARM64)
set -euo pipefail

APP_DIR="$HOME/energy-dashboard"
echo "=== [1/5] Updating Termux packages ==="
pkg update -y
pkg upgrade -y

echo "=== [2/5] Installing Python, prebuilt cryptography/pydantic-core, sqlite, tmux, cloudflared ==="
pkg install -y python python-pip python-cryptography sqlite tmux curl openssh tur-repo
pkg update -y
# Prefer prebuilt python-pydantic-core from Termux/TUR; fallback to rust+maturin if unavailable
if ! pkg install -y python-pydantic-core 2>/dev/null; then
    pkg install -y rust clang binutils maturin
fi
# Try native Termux cloudflared package first, fallback to GitHub arm64 binary
if ! pkg install -y cloudflared 2>/dev/null; then
    echo "Installing cloudflared-linux-arm64 from GitHub..."
    mkdir -p "$APP_DIR/bin"
    curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64" -o "$APP_DIR/bin/cloudflared"
    chmod +x "$APP_DIR/bin/cloudflared"
fi

echo "=== [3/5] Creating Python venv (--system-site-packages for prebuilt native wheels) ==="
mkdir -p "$APP_DIR/logs" "$APP_DIR/data" "$APP_DIR/backups"
cd "$APP_DIR"
python -m venv --system-site-packages .venv
source .venv/bin/activate
pip install --upgrade pip
pip install "fastapi>=0.115.0" "uvicorn>=0.30.0" "websockets>=12.0" "python-dotenv>=1.0.0" "requests>=2.31.0" "tinytuya>=1.15.0"

echo "=== [4/5] Installing Termux:Boot auto-start script ==="
mkdir -p "$HOME/.termux/boot"
cp -f "$APP_DIR/scripts/android/start_energy.sh" "$HOME/.termux/boot/start-energy-dashboard.sh"
chmod +x "$HOME/.termux/boot/start-energy-dashboard.sh" "$APP_DIR/scripts/android/start_energy.sh"

echo "=== [5/5] Verifying imports ==="
python -c "import fastapi, uvicorn, websockets, tinytuya, requests, cryptography; print('ALL IMPORTS OK')"
echo "=== Setup complete! Run: bash ~/energy-dashboard/scripts/android/start_energy.sh ==="
