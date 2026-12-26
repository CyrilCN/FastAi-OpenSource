#!/usr/bin/env bash
# FastAI host preparation: bind/format the workspace disk, enable XFS project
# quotas, install the quota helpers, and start the isolated tenant Docker
# daemon. Run as root on a fresh machine.
#
#   sudo bash scripts/setup_host.sh --disk=/dev/nvme0n1 --format --build-base
#   sudo bash scripts/setup_host.sh --mount=/mnt/fastai-data --no-format
#
# WARNING: --format ERASES the target disk.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MOUNT="${MOUNT:-/mnt/fastai-data}"
DATA_ROOT="${DATA_ROOT:-}"
DISK="${DISK:-}"
PANEL_USER="${PANEL_USER:-${SUDO_USER:-}}"
FORMAT="no"
BUILD_BASE="${BUILD_BASE:-no}"
BASE_IMAGE="${BASE_IMAGE:-nvidia/cuda:13.0.0-base-ubuntu24.04}"
ASSUME_YES="${ASSUME_YES:-no}"
SKIP_DEPS="${SKIP_DEPS:-no}"
KEEP_AUTO_UPDATES="${KEEP_AUTO_UPDATES:-no}"
EXTRA_WORKSPACE_ROOTS="${FASTAI_EXTRA_WORKSPACE_ROOTS:-}"

usage() {
    cat <<EOF
Usage: sudo bash scripts/setup_host.sh [options]

Options:
  --format              Erase DISK, create GPT + XFS partition, mount it and
                        add a prjquota entry to /etc/fstab.
  --no-format           Do not touch DISK; require MOUNT to already be XFS
                        with prjquota enabled.
  --disk=/dev/nvmeXn1   Target workspace disk. If omitted with --format and
                        exactly one unmounted data disk is found, it is used.
  --mount=/mnt/...      Workspace mount point (default: $MOUNT).
  --data-root=/path     App data root, usually \$MOUNT/fastai (default: \$MOUNT/fastai).
  --user=NAME           OS user that runs the panel (default: sudo caller).
  --build-base          Build fastai/base:latest on this node after the daemon starts.
  --base-image=IMAGE    Base image for docker/base build.
  --keep-auto-updates   Keep Linux automatic APT updates enabled (default: disabled).
  --yes                 Skip the interactive ERASE confirmation.
  --skip-deps           Do not apt-get install xfsprogs/parted.
  -h, --help            Show this help.

Environment:
  DISK, MOUNT, DATA_ROOT, PANEL_USER, BUILD_BASE, BASE_IMAGE, KEEP_AUTO_UPDATES,
  FASTAI_EXTRA_WORKSPACE_ROOTS (colon separated extra workspace roots)
EOF
}

for arg in "$@"; do
    case "$arg" in
        --format) FORMAT="yes" ;;
        --no-format) FORMAT="no" ;;
        --build-base) BUILD_BASE="yes" ;;
        --keep-auto-updates) KEEP_AUTO_UPDATES="yes" ;;
        --yes) ASSUME_YES="yes" ;;
        --skip-deps) SKIP_DEPS="yes" ;;
        --disk=*) DISK="${arg#*=}" ;;
        --mount=*) MOUNT="${arg#*=}" ;;
        --data-root=*) DATA_ROOT="${arg#*=}" ;;
        --user=*) PANEL_USER="${arg#*=}" ;;
        --base-image=*) BASE_IMAGE="${arg#*=}" ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; usage >&2; exit 64 ;;
    esac
done

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run as root: sudo bash scripts/setup_host.sh ..." >&2
    exit 1
fi

if [[ -z "$DATA_ROOT" ]]; then
    DATA_ROOT="$MOUNT/fastai"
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

if [[ -z "$MOUNT" || "$MOUNT" == "/" || "$MOUNT" != /* ]]; then
    echo "Mount point must be an absolute path other than /: $MOUNT" >&2
    exit 1
fi
if [[ "$DATA_ROOT" != /* || "$DATA_ROOT" == "$MOUNT" ]]; then
    echo "DATA_ROOT must be an absolute path below (or separate from) MOUNT: $DATA_ROOT" >&2
    exit 1
fi

if [[ "$SKIP_DEPS" != "yes" ]]; then
    missing=()
    command -v mkfs.xfs >/dev/null 2>&1 || missing+=(xfsprogs)
    command -v parted >/dev/null 2>&1 || missing+=(parted)
    if ((${#missing[@]})); then
        echo "Installing required packages: ${missing[*]}"
        apt-get update
        apt-get install -y "${missing[@]}"
    fi
fi

part_name() {
    if [[ "$1" =~ [0-9]$ ]]; then
        echo "${1}p1"
    else
        echo "${1}1"
    fi
}

detect_unmounted_data_disk() {
    local candidates=() name mountpoints root_src root_disk
    root_src="$(findmnt -no SOURCE / 2>/dev/null || true)"
    root_disk="$(lsblk -no PKNAME "$root_src" 2>/dev/null | head -1 || true)"
    while read -r name type; do
        [[ "$type" == "disk" ]] || continue
        [[ -n "$root_disk" && "$name" == "$root_disk" ]] && continue
        if lsblk -nr -o MOUNTPOINT "/dev/$name" 2>/dev/null | awk 'NF{found=1} END{exit !found}'; then
            continue
        fi
        candidates+=("/dev/$name")
    done < <(lsblk -dn -o NAME,TYPE)
    if ((${#candidates[@]} == 1)); then
        DISK="${candidates[0]}"
    elif ((${#candidates[@]} > 1)); then
        echo "Multiple unmounted disks found; pass --disk= explicitly:" >&2
        printf '  %s\n' "${candidates[@]}" >&2
        exit 2
    else
        echo "No unmounted data disk found; pass --disk=/dev/..." >&2
        exit 2
    fi
}

if [[ "$FORMAT" == "yes" ]]; then
    if [[ -z "$DISK" ]]; then
        detect_unmounted_data_disk
    fi
    if [[ ! -b "$DISK" ]]; then
        echo "Not a block device: $DISK" >&2
        exit 2
    fi
    echo "============================================================"
    echo " WARNING: this will permanently erase $DISK"
    echo "============================================================"
    lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS,MODEL "$DISK" || true
    echo
    if [[ "$ASSUME_YES" != "yes" ]]; then
        read -r -p "Type ERASE (uppercase) to continue: " answer
        if [[ "$answer" != "ERASE" ]]; then
            echo "Aborted."
            exit 1
        fi
    fi
    while read -r mp; do
        [[ -n "$mp" ]] && umount "$mp" || true
    done < <(lsblk -ln -o MOUNTPOINT "$DISK" | awk 'NF')
    wipefs -a "$DISK"
    parted -s "$DISK" mklabel gpt
    parted -s "$DISK" mkpart fastai xfs 1MiB 100%
    partprobe "$DISK" || true
    udevadm settle || true
    sleep 2
    PART="$(part_name "$DISK")"
    if [[ ! -b "$PART" ]]; then
        echo "Partition not found: $PART" >&2
        exit 2
    fi
    mkfs.xfs -f -m reflink=1,crc=1 -L fastai-workspace "$PART"
    UUID="$(blkid -s UUID -o value "$PART")"
    if [[ -z "$UUID" ]]; then
        echo "Could not read filesystem UUID for $PART" >&2
        exit 2
    fi
    mkdir -p "$MOUNT"
    if ! grep -q "UUID=$UUID" /etc/fstab; then
        echo "UUID=$UUID $MOUNT xfs defaults,prjquota,noatime,nofail 0 2" >> /etc/fstab
    fi
    if ! mountpoint -q "$MOUNT"; then
        mount "$MOUNT"
    fi
else
    if ! mountpoint -q "$MOUNT"; then
        echo "ERROR: $MOUNT is not mounted." >&2
        echo "For a new/empty data disk, run with --disk=/dev/... --format." >&2
        exit 2
    fi
fi

FSTYPE="$(findmnt -no FSTYPE "$MOUNT" || true)"
if [[ "$FSTYPE" != "xfs" ]]; then
    echo "ERROR: $MOUNT must be XFS (found: ${FSTYPE:-unknown})." >&2
    exit 3
fi
OPTS="$(findmnt -no OPTIONS "$MOUNT")"
if [[ "$OPTS" != *prjquota* ]]; then
    echo "Enabling prjquota on $MOUNT..."
    mount -o remount,prjquota "$MOUNT" || true
    OPTS="$(findmnt -no OPTIONS "$MOUNT")"
fi
if [[ "$OPTS" != *prjquota* ]]; then
    echo "ERROR: XFS project quotas are not enabled on $MOUNT." >&2
    echo "Add prjquota to the mount options in /etc/fstab, remount or reboot." >&2
    exit 4
fi

if [[ "$KEEP_AUTO_UPDATES" == "yes" ]]; then
    echo "Keeping Linux automatic APT updates enabled (--keep-auto-updates)."
else
    echo "Disabling Linux automatic APT updates to protect running nodes/containers..."
    bash "$PROJECT_DIR/scripts/disable_auto_updates.sh"
fi

getent group fastai >/dev/null || groupadd --system fastai
getent group docker >/dev/null || groupadd --system docker
if ! id fastai >/dev/null 2>&1; then
    useradd --system --gid fastai --home-dir "$DATA_ROOT" --shell /usr/sbin/nologin fastai
fi
usermod -aG fastai "$PANEL_USER"
usermod -aG docker "$PANEL_USER" || true

install -d -o fastai -g fastai -m 2775 \
    "$DATA_ROOT" \
    "$DATA_ROOT/workspaces" \
    "$DATA_ROOT/secrets" \
    "$DATA_ROOT/backups" \
    "$DATA_ROOT/logs"
install -d -o root -g root -m 0711 "$DATA_ROOT/docker"

install -d -m 0755 /etc/fastai
cat > /etc/fastai/quota.conf <<EOF
MOUNT=$MOUNT
WORKSPACE_BASE=$DATA_ROOT/workspaces
EXTRA_WORKSPACE_ROOTS=$EXTRA_WORKSPACE_ROOTS
EOF
chmod 0644 /etc/fastai/quota.conf

install -m 0755 "$PROJECT_DIR/scripts/fastai-quota" /usr/local/sbin/fastai-quota
cat > /etc/sudoers.d/fastai-quota <<'EOF'
%fastai ALL=(root) NOPASSWD: /usr/local/sbin/fastai-quota
EOF
chmod 0440 /etc/sudoers.d/fastai-quota
visudo -cf /etc/sudoers.d/fastai-quota >/dev/null

install -m 0755 "$PROJECT_DIR/scripts/fastai-gpu-power" /usr/local/sbin/fastai-gpu-power
cat > /etc/sudoers.d/fastai-gpu-power <<'EOF'
%fastai ALL=(root) NOPASSWD: /usr/local/sbin/fastai-gpu-power
EOF
chmod 0440 /etc/sudoers.d/fastai-gpu-power
visudo -cf /etc/sudoers.d/fastai-gpu-power >/dev/null

install -d -m 0755 /etc/docker
sed "s|__DATA_ROOT__|$DATA_ROOT|g" \
    "$PROJECT_DIR/scripts/fastai-daemon.json" > /etc/docker/fastai-daemon.json
sed "s|__MOUNT__|$MOUNT|g" \
    "$PROJECT_DIR/scripts/fastai-docker.service" > /etc/systemd/system/fastai-docker.service
chmod 0644 /etc/docker/fastai-daemon.json /etc/systemd/system/fastai-docker.service
systemctl daemon-reload
systemctl enable docker.service >/dev/null 2>&1 || true
systemctl enable fastai-docker
systemctl restart fastai-docker

for _ in $(seq 1 30); do
    if docker -H unix:///run/fastai-docker.sock info >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
if ! docker -H unix:///run/fastai-docker.sock info >/dev/null 2>&1; then
    echo "ERROR: fastai-docker did not start. Inspect:" >&2
    echo "  journalctl -u fastai-docker -n 100 --no-pager" >&2
    exit 5
fi

ROOT_DIR="$(docker -H unix:///run/fastai-docker.sock info --format '{{.DockerRootDir}}')"
STORAGE="$(docker -H unix:///run/fastai-docker.sock info --format '{{.Driver}}')"
GPU_COUNT="$(nvidia-smi --query-gpu=index --format=csv,noheader 2>/dev/null | wc -l || echo 0)"
CPU_INFO="$(lscpu 2>/dev/null | awk -F: '/^CPU\(s\):|^Core\(s\) per socket:|^Socket\(s\):|^Thread\(s\) per core:/{gsub(/^[ \t]+/,"",$2); printf "%s ", $2}' || true)"
echo
echo "============================================================"
echo " FastAI host preparation complete"
echo "============================================================"
echo " Panel user:       $PANEL_USER"
echo " Workspace mount:  $MOUNT ($OPTS)"
echo " Data root:        $DATA_ROOT"
echo " Docker root dir:  $ROOT_DIR"
echo " Storage driver:   $STORAGE"
echo " Docker socket:    unix:///run/fastai-docker.sock"
echo " Detected GPUs:    $GPU_COUNT"
echo " CPU topology:     ${CPU_INFO:-auto}"
if [[ "$KEEP_AUTO_UPDATES" == "yes" ]]; then
    echo " Auto updates:     kept enabled (--keep-auto-updates)"
else
    echo " Auto updates:     disabled (apt timers off, needrestart list-only)"
fi
if [[ "$BUILD_BASE" != "yes" ]]; then
    echo " Base image:       fastai/base:latest NOT built (pass --build-base or build/pull manually)"
fi
echo
echo " Next: sudo bash $PROJECT_DIR/scripts/install_panel.sh"
echo "============================================================"

if [[ "$BUILD_BASE" == "yes" ]]; then
    echo "Building $BASE_IMAGE -> fastai/base:latest ..."
    docker -H unix:///run/fastai-docker.sock build \
        -t fastai/base:latest \
        --build-arg "BASE_IMAGE=$BASE_IMAGE" \
        "$PROJECT_DIR/docker/base"
fi
