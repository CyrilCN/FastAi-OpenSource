#!/usr/bin/env bash
# Per-instance startup for the FastAI rental base image.
# Secrets are bind-mounted read-only at /run/secrets/fastai by the panel.
set -euo pipefail

SECRET_DIR="${FASTAI_SECRET_DIR:-/run/secrets/fastai}"
PASSWORD_FILE="$SECRET_DIR/ssh_password"
TOKEN_FILE="$SECRET_DIR/jupyter_token"
KEYS_FILE="$SECRET_DIR/authorized_keys"

mkdir -p /var/run/sshd /var/log/fastai /workspace
chmod 0777 /workspace 2>/dev/null || true
touch /var/log/fastai/sshd.log /var/log/fastai/jupyter.log

if [[ -s "$PASSWORD_FILE" ]]; then
    SSH_PASSWORD="$(cat "$PASSWORD_FILE")"
    echo "root:${SSH_PASSWORD}" | chpasswd
    if id -u dev >/dev/null 2>&1; then
        echo "dev:${SSH_PASSWORD}" | chpasswd
    fi
    unset SSH_PASSWORD
fi

if [[ -s "$KEYS_FILE" ]]; then
    for home in /root /home/dev; do
        [[ -d "$home" ]] || continue
        mkdir -p "$home/.ssh"
        chmod 700 "$home/.ssh"
        cp "$KEYS_FILE" "$home/.ssh/authorized_keys"
        chmod 600 "$home/.ssh/authorized_keys"
        chown -R "$(stat -c '%u:%g' "$home")" "$home/.ssh" 2>/dev/null || true
    done
fi

/usr/sbin/sshd -D -e >> /var/log/fastai/sshd.log 2>&1 &

if [[ -s "$TOKEN_FILE" ]]; then
    JUPYTER_TOKEN="$(cat "$TOKEN_FILE")"
    if command -v jupyter >/dev/null 2>&1; then
        jupyter lab \
            --ip=0.0.0.0 \
            --port=8888 \
            --no-browser \
            --allow-root \
            --ServerApp.token="$JUPYTER_TOKEN" \
            --ServerApp.password='' \
            --ServerApp.allow_origin='*' \
            --ServerApp.root_dir=/workspace \
            --ServerApp.open_browser=False \
            >> /var/log/fastai/jupyter.log 2>&1 &
    else
        echo "[fastai] jupyter executable not found; Jupyter disabled" >> /var/log/fastai/jupyter.log
    fi
    unset JUPYTER_TOKEN
fi

# Allow `docker run image <command>` to bypass the service supervisor.
if [[ "$#" -gt 0 ]]; then
    exec "$@"
fi

# Keep PID 1 alive and stream both service logs to Docker's log collector.
exec tail -n +1 -F /var/log/fastai/sshd.log /var/log/fastai/jupyter.log
