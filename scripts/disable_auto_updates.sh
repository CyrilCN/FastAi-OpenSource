#!/usr/bin/env bash
# Disable automatic Linux package upgrades and automatic service restarts.
#
# This prevents unattended-upgrades from upgrading libc/containerd or other
# base packages underneath a running GPU node / tenant Docker daemon without
# an explicit maintenance window. needrestart is switched to list-only mode.
#
#   sudo bash scripts/disable_auto_updates.sh
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run as root: sudo bash scripts/disable_auto_updates.sh" >&2
    exit 1
fi

BACKUP_DIR="/var/backups/fastai-apt"
install -d -m 0755 "$BACKUP_DIR"

backup_once() {
    local src="$1"
    local name
    name="$(basename "$src")"
    if [[ -f "$src" && ! -f "$BACKUP_DIR/$name.bak-fastai" ]]; then
        cp -a "$src" "$BACKUP_DIR/$name.bak-fastai"
    fi
}

backup_once /etc/apt/apt.conf.d/20auto-upgrades
backup_once /etc/apt/apt.conf.d/10periodic

install -d -m 0755 /etc/apt/apt.conf.d
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Download-Upgradeable-Packages "0";
APT::Periodic::Unattended-Upgrade "0";
APT::Periodic::AutocleanInterval "0";
EOF
cat > /etc/apt/apt.conf.d/10periodic <<'EOF'
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Download-Upgradeable-Packages "0";
APT::Periodic::Unattended-Upgrade "0";
APT::Periodic::AutocleanInterval "0";
EOF
chmod 0644 /etc/apt/apt.conf.d/20auto-upgrades /etc/apt/apt.conf.d/10periodic

# Stop and disable daily APT timers/services and unattended-upgrades when
# present. Missing units are expected on minimal images and are ignored.
for unit in \
    apt-daily.timer \
    apt-daily-upgrade.timer \
    apt-daily.service \
    apt-daily-upgrade.service \
    unattended-upgrades.service
do
    if command -v systemctl >/dev/null 2>&1; then
        systemctl disable --now "$unit" >/dev/null 2>&1 || true
    fi
done

# needrestart (installed by Ubuntu/Debian upgrades) would otherwise restart
# services after package updates. 'l' means list pending restarts only.
install -d -m 0755 /etc/needrestart/conf.d
cat > /etc/needrestart/conf.d/99-fastai-no-auto-restart.conf <<'EOF'
# Keep automatic package tools from restarting running services without an
# explicit maintenance window. List pending restarts instead.
$nrconf{restart} = 'l';
EOF
chmod 0644 /etc/needrestart/conf.d/99-fastai-no-auto-restart.conf

echo "Linux automatic APT updates disabled; needrestart set to list-only."
echo "Original APT configs (if any) backed up in $BACKUP_DIR/"
