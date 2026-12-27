#!/usr/bin/env bash
# One-shot installer for a fresh Ubuntu/Debian GPU host.
#
#   sudo bash scripts/install.sh --disk=/dev/nvme0n1 --format --build-base
#   sudo bash scripts/install.sh --mount=/mnt/fastai-data --no-format
#
# It installs OS/Docker/NVIDIA runtime prerequisites when missing, binds and
# initializes the workspace disk (XFS + prjquota), installs the root helpers
# and isolated tenant Docker daemon, creates .env, builds the Python venv and
# installs the FastAI panel systemd service.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PANEL_USER="${PANEL_USER:-${SUDO_USER:-}}"
MOUNT="${MOUNT:-/mnt/fastai-data}"
DATA_ROOT="${DATA_ROOT:-}"
DISK="${DISK:-}"
FORMAT="no"
BUILD_BASE="${BUILD_BASE:-no}"
BASE_IMAGE="${BASE_IMAGE:-nvidia/cuda:13.0.0-base-ubuntu24.04}"
PANEL_PORT="${PANEL_PORT:-}"
PUBLIC_HOST="${PUBLIC_HOST:-}"
ASSUME_YES="${ASSUME_YES:-no}"
SKIP_SYSTEM_DEPS="${SKIP_SYSTEM_DEPS:-no}"
SKIP_HOST="${SKIP_HOST:-no}"
KEEP_AUTO_UPDATES="${KEEP_AUTO_UPDATES:-no}"

usage() {
    cat <<EOF
Usage: sudo bash scripts/install.sh [options]

Options:
  --disk=/dev/nvmeXn1   Workspace data disk (with --format it will be erased).
  --format              Format the workspace disk as XFS + prjquota and mount it.
  --no-format           Use an already-mounted XFS workspace at --mount.
  --mount=/mnt/...      Workspace mount point (default: $MOUNT).
  --data-root=/path     App data root (default: \$MOUNT/fastai).
  --user=NAME           Panel OS user (default: sudo caller).
  --port=8787           Panel HTTP port.
  --public-host=HOST    Host/IP used in generated SSH/Jupyter connection strings.
  --build-base          Build fastai/base:latest on this node after host setup.
  --keep-auto-updates   Keep Linux automatic APT updates enabled (default: disabled).
  --yes                 Pass --yes to setup_host (skip ERASE prompt).
  --skip-system-deps    Do not apt-get install missing host dependencies.
  --skip-host           Only generate .env + install panel service (host already prepared).
  -h, --help            Show this help.
EOF
}

for arg in "$@"; do
    case "$arg" in
        --format) FORMAT="yes" ;;
        --no-format) FORMAT="no" ;;
        --build-base) BUILD_BASE="yes" ;;
        --keep-auto-updates) KEEP_AUTO_UPDATES="yes" ;;
        --yes) ASSUME_YES="yes" ;;
        --skip-system-deps) SKIP_SYSTEM_DEPS="yes" ;;
        --skip-host) SKIP_HOST="yes" ;;
        --disk=*) DISK="${arg#*=}" ;;
        --mount=*) MOUNT="${arg#*=}" ;;
        --data-root=*) DATA_ROOT="${arg#*=}" ;;
        --user=*) PANEL_USER="${arg#*=}" ;;
        --port=*) PANEL_PORT="${arg#*=}" ;;
        --public-host=*) PUBLIC_HOST="${arg#*=}" ;;
        --base-image=*) BASE_IMAGE="${arg#*=}" ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; usage >&2; exit 64 ;;
    esac
done

if [[ -z "$DATA_ROOT" ]]; then
    DATA_ROOT="$MOUNT/fastai"
fi

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run as root: sudo bash scripts/install.sh ..." >&2
    exit 1
fi

if [[ -z "$PANEL_USER" ]]; then
    PANEL_USER="$(logname 2>/dev/null || true)"
fi
if [[ -z "$PANEL_USER" || "$PANEL_USER" == "root" ]]; then
    echo "Please pass --user=<non-root-panel-user> (or run via sudo from that user)." >&2
    exit 1
fi
if ! id "$PANEL_USER" >/dev/null 2>&1; then
    echo "Panel user does not exist: $PANEL_USER" >&2
    exit 1
fi

install_os_deps() {
    local packages=()
    command -v python3 >/dev/null 2>&1 || packages+=(python3)
    [[ -x /usr/bin/python3 ]] || packages+=(python3)
    dpkg -s python3-venv >/dev/null 2>&1 || packages+=(python3-venv)
    dpkg -s python3-pip >/dev/null 2>&1 || packages+=(python3-pip)
    command -v curl >/dev/null 2>&1 || packages+=(curl)
    command -v openssl >/dev/null 2>&1 || packages+=(openssl)
    command -v xfs_quota >/dev/null 2>&1 || packages+=(xfsprogs)
    command -v parted >/dev/null 2>&1 || packages+=(parted)
    command -v lsblk >/dev/null 2>&1 || packages+=(util-linux)
    dpkg -s ca-certificates >/dev/null 2>&1 || packages+=(ca-certificates)
    dpkg -s gnupg >/dev/null 2>&1 || packages+=(gnupg)
    if ((${#packages[@]})); then
        echo "Installing OS packages: ${packages[*]}"
        apt-get update
        apt-get install -y "${packages[@]}"
    fi
}

install_docker_if_needed() {
    if ! command -v docker >/dev/null 2>&1; then
        echo "Installing Docker Engine (docker.io)..."
        apt-get install -y docker.io
    fi
    systemctl enable docker.service >/dev/null 2>&1 || true
    systemctl start docker.service
}

install_nvidia_runtime_if_needed() {
    if command -v nvidia-container-runtime >/dev/null 2>&1; then
        return
    fi
    echo "Installing NVIDIA Container Toolkit..."
    install -d -m 0755 /etc/apt/keyrings
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
        | gpg --dearmor --yes -o /etc/apt/keyrings/nvidia-container-toolkit.gpg
    curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
        | sed 's#deb https://#deb [signed-by=/etc/apt/keyrings/nvidia-container-toolkit.gpg] https://#g' \
        > /etc/apt/sources.list.d/nvidia-container-toolkit.list
    apt-get update
    apt-get install -y nvidia-container-toolkit
    if ! command -v nvidia-container-runtime >/dev/null 2>&1; then
        echo "ERROR: nvidia-container-runtime is still missing after toolkit install." >&2
        exit 2
    fi
}

if [[ "$SKIP_HOST" != "yes" ]]; then
    if ! command -v nvidia-smi >/dev/null 2>&1; then
        echo "ERROR: nvidia-smi not found. Install the NVIDIA driver first." >&2
        exit 2
    fi
    if [[ "$SKIP_SYSTEM_DEPS" != "yes" ]]; then
        install_os_deps
        install_docker_if_needed
        install_nvidia_runtime_if_needed
    fi
    setup_args=(
        --mount="$MOUNT"
        --data-root="$DATA_ROOT"
        --user="$PANEL_USER"
        --base-image="$BASE_IMAGE"
    )
    if [[ "$FORMAT" == "yes" ]]; then
        setup_args+=(--format)
    else
        setup_args+=(--no-format)
    fi
    if [[ -n "$DISK" ]]; then
        setup_args+=(--disk="$DISK")
    fi
    if [[ "$BUILD_BASE" == "yes" ]]; then
        setup_args+=(--build-base)
    fi
    if [[ "$KEEP_AUTO_UPDATES" == "yes" ]]; then
        setup_args+=(--keep-auto-updates)
    fi
    if [[ "$ASSUME_YES" == "yes" ]]; then
        setup_args+=(--yes)
    fi
    if [[ "$SKIP_SYSTEM_DEPS" == "yes" ]]; then
        setup_args+=(--skip-deps)
    fi
    FASTAI_EXTRA_WORKSPACE_ROOTS="${FASTAI_EXTRA_WORKSPACE_ROOTS:-}" \
        bash "$PROJECT_DIR/scripts/setup_host.sh" "${setup_args[@]}"
else
    if [[ "$KEEP_AUTO_UPDATES" == "yes" ]]; then
        echo "Keeping Linux automatic APT updates enabled (--keep-auto-updates)."
    else
        echo "Disabling Linux automatic APT updates to protect running nodes/containers..."
        bash "$PROJECT_DIR/scripts/disable_auto_updates.sh"
    fi
fi

if [[ -f "$PROJECT_DIR/.env" ]]; then
    if [[ -z "$PANEL_PORT" ]]; then
        PANEL_PORT="$(grep -E '^FASTAI_PANEL_PORT=' "$PROJECT_DIR/.env" | tail -1 | cut -d= -f2- | tr -d '"' | tr -d "'" || true)"
    fi
fi
PANEL_PORT="${PANEL_PORT:-8787}"

if [[ ! -f "$PROJECT_DIR/.env" ]]; then
    if [[ -z "$PUBLIC_HOST" ]]; then
        PUBLIC_HOST="$(hostname -I 2>/dev/null | awk '{print $1}')"
    fi
    [[ -n "$PUBLIC_HOST" ]] || PUBLIC_HOST="127.0.0.1"
    SECRET_KEY="$(openssl rand -base64 48 | tr -d '\n')"
    NODE_ID="${FASTAI_NODE_ID:-$(hostname)}"
    NODE_NAME="${FASTAI_NODE_NAME:-$(hostname)}"
    NODE_TOKEN="${FASTAI_NODE_TOKEN:-$(openssl rand -hex 32)}"
    umask 077
    cat > "$PROJECT_DIR/.env" <<EOF
# Generated by scripts/install.sh. Keep this file private.
FASTAI_SECRET_KEY=$SECRET_KEY
FASTAI_ADMIN_USER=admin
FASTAI_ADMIN_PASSWORD_HASH=

FASTAI_DATA_ROOT=$DATA_ROOT
FASTAI_DOCKER_SOCKET=unix:///run/fastai-docker.sock
FASTAI_QUOTA_HELPER=/usr/local/sbin/fastai-quota
FASTAI_QUOTA_MOUNT=$MOUNT
FASTAI_QUOTA_MODE=auto
FASTAI_ROOTFS_QUOTA_GB=50
FASTAI_DEFAULT_SHM_GB=16
FASTAI_EXTRA_WORKSPACE_ROOTS=${FASTAI_EXTRA_WORKSPACE_ROOTS:-}

# Distributed node identity used by the private control plane.
FASTAI_NODE_ID=$NODE_ID
FASTAI_NODE_NAME=$NODE_NAME
FASTAI_NODE_TOKEN=$NODE_TOKEN
FASTAI_READONLY_UI=1

FASTAI_PANEL_HOST=0.0.0.0
FASTAI_PANEL_PORT=$PANEL_PORT
FASTAI_PUBLIC_HOST=$PUBLIC_HOST
FASTAI_TLS=0
FASTAI_PANEL_TITLE=FastAI GPU Cloud
FASTAI_CURRENCY=¥
FASTAI_SESSION_HOURS=168

FASTAI_SSH_PORT_START=20000
FASTAI_SSH_PORT_END=24999
FASTAI_JUPYTER_PORT_START=25000
FASTAI_JUPYTER_PORT_END=29999

# CPU is auto-detected (single/dual socket, physical cores, SMT threads).
# Set these only if you want to override detection:
# FASTAI_CPU_TOTAL=
# FASTAI_CPU_SOCKETS=
# FASTAI_CPU_THREADS_PER_CORE=
# FASTAI_CPU_RESERVE=

FASTAI_MEM_RESERVE_GB=16
FASTAI_DISK_RESERVE_GB=120
FASTAI_MAX_INSTANCES=50
FASTAI_AUTO_STOP_EXPIRED=1

FASTAI_DEFAULT_IMAGE=fastai/base:latest
FASTAI_BASE_IMAGE_ARG=$BASE_IMAGE
FASTAI_STRESS_IMAGE=fastai/base:latest
FASTAI_STRESS_MATRIX_SIZE=8192
FASTAI_DEV_MODE=0
EOF
    chown "$PANEL_USER:$PANEL_USER" "$PROJECT_DIR/.env"
    chmod 0600 "$PROJECT_DIR/.env"
    echo "Created $PROJECT_DIR/.env"
else
    echo "Keeping existing $PROJECT_DIR/.env"
fi

if [[ "$BUILD_BASE" == "yes" && "$SKIP_HOST" == "yes" ]]; then
    echo "Building $BASE_IMAGE -> fastai/base:latest on this node ..."
    docker -H unix:///run/fastai-docker.sock build \
        -t fastai/base:latest \
        --build-arg "BASE_IMAGE=$BASE_IMAGE" \
        "$PROJECT_DIR/docker/base"
fi

PANEL_PORT="$PANEL_PORT" PANEL_USER="$PANEL_USER" \
    bash "$PROJECT_DIR/scripts/install_panel.sh"

if command -v docker >/dev/null 2>&1 \
    && ! docker -H unix:///run/fastai-docker.sock image inspect fastai/base:latest >/dev/null 2>&1; then
    echo
    echo "NOTE: base image fastai/base:latest is not present on this node."
    echo "      Run install with --build-base, or build/pull an image before creating instances."
fi
