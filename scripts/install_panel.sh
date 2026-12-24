#!/usr/bin/env bash
# Create/update the Python virtualenv and install/restart the FastAI panel as
# a systemd service.
#
#   sudo bash scripts/install_panel.sh
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PANEL_USER="${PANEL_USER:-${SUDO_USER:-}}"
PANEL_PORT="${PANEL_PORT:-}"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run as root: sudo bash scripts/install_panel.sh" >&2
    exit 1
fi
if [[ -z "$PANEL_USER" ]]; then
    PANEL_USER="$(logname 2>/dev/null || true)"
fi
if [[ -z "$PANEL_USER" || "$PANEL_USER" == "root" ]]; then
    echo "Please pass PANEL_USER=<non-root-panel-user> (or run via sudo from that user)." >&2
    exit 1
fi
if ! id "$PANEL_USER" >/dev/null 2>&1; then
    echo "Panel user does not exist: $PANEL_USER" >&2
    exit 1
fi

if [[ ! -f "$PROJECT_DIR/.env" ]]; then
    echo "ERROR: $PROJECT_DIR/.env is missing." >&2
    echo "Run the one-shot installer first: sudo bash scripts/install.sh ..." >&2
    echo "or copy .env.example to .env and fill in FASTAI_SECRET_KEY / paths." >&2
    exit 2
fi

# Read the panel port from .env when the caller did not override it.
if [[ -z "$PANEL_PORT" ]]; then
    env_port="$(grep -E '^FASTAI_PANEL_PORT=' "$PROJECT_DIR/.env" | tail -1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
    PANEL_PORT="${env_port:-8787}"
fi

if [[ ! -x "$PROJECT_DIR/.venv/bin/uvicorn" ]]; then
    echo "Creating Python virtual environment in $PROJECT_DIR/.venv ..."
    if sudo -u "$PANEL_USER" -H bash -lc "command -v uv" >/dev/null 2>&1; then
        sudo -u "$PANEL_USER" -H bash -lc "cd '$PROJECT_DIR' && uv venv .venv && uv pip install --python .venv/bin/python -r requirements.txt"
    else
        sudo -u "$PANEL_USER" -H bash -lc "cd '$PROJECT_DIR' && python3 -m venv .venv && .venv/bin/pip install --upgrade pip && .venv/bin/pip install -r requirements.txt"
    fi
fi

install -d -o "$PANEL_USER" -g "$PANEL_USER" -m 0700 "$PROJECT_DIR/data"

sed \
    -e "s|__PROJECT_DIR__|$PROJECT_DIR|g" \
    -e "s|__PANEL_USER__|$PANEL_USER|g" \
    -e "s|__PANEL_PORT__|$PANEL_PORT|g" \
    "$PROJECT_DIR/scripts/fastai-panel.service" \
    > /etc/systemd/system/fastai-panel.service
chmod 0644 /etc/systemd/system/fastai-panel.service

systemctl daemon-reload
systemctl enable fastai-panel
systemctl restart fastai-panel
sleep 2

if systemctl is-active --quiet fastai-panel; then
    echo "FastAI panel is running."
else
    echo "Panel failed to start. Inspect logs:"
    echo "  journalctl -u fastai-panel -n 100 --no-pager"
    exit 3
fi

echo
echo "Panel URL:   http://$(hostname -I | awk '{print $1}'):$PANEL_PORT"
if [[ -f "$PROJECT_DIR/data/initial_admin_password.txt" ]]; then
    echo "Initial password file: $PROJECT_DIR/data/initial_admin_password.txt"
else
    echo "Admin password: use the password you set (initial password file is absent)"
fi
echo
echo "Useful commands:"
echo "  systemctl status fastai-panel"
echo "  journalctl -u fastai-panel -f"
echo "  systemctl restart fastai-panel"
