ARG BASE_IMAGE=nvidia/cuda:13.0.0-base-ubuntu24.04
FROM ${BASE_IMAGE}

LABEL org.opencontainers.image.title="FastAI GPU rental base image"
LABEL org.opencontainers.image.description="CUDA + PyTorch + OpenSSH + JupyterLab for single-host GPU rental"
LABEL org.opencontainers.image.source="https://github.com/"

ENV DEBIAN_FRONTEND=noninteractive \
    SHELL=/bin/bash \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    PATH=/opt/fastai-venv/bin:$PATH

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        python3 python3-venv python3-dev \
        openssh-server openssh-client sudo \
        ca-certificates curl wget git rsync unzip zip \
        vim nano less tmux screen htop procps psmisc lsof \
        build-essential cmake ninja-build pkg-config \
        jq net-tools iputils-ping dnsutils numactl \
        libgomp1 libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
        libjpeg-turbo8 libpng16-16 ffmpeg \
    ; \
    rm -rf /var/lib/apt/lists/*

ARG PIP_INDEX_URL=https://pypi.org/simple
RUN python3 -m venv /opt/fastai-venv \
    && /opt/fastai-venv/bin/pip install --no-cache-dir \
        --index-url "${PIP_INDEX_URL}" --upgrade pip

RUN /opt/fastai-venv/bin/pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" \
        torch torchvision torchaudio \
        jupyterlab ipywidgets nvitop tensorboard gpustat \
    && /opt/fastai-venv/bin/python -c "import torch; print('PyTorch', torch.__version__, 'CUDA build', torch.version.cuda)" \
    && /opt/fastai-venv/bin/jupyter lab --version

# Miniforge provides conda for new tenants. It is installed into /opt/miniforge3
# and deliberately NOT activated: /opt/fastai-venv stays first in PATH so the
# preinstalled `python`/`pip`/PyTorch behavior does not change. Users can run
# `conda create -p /workspace/conda/envs/<name>` for persistent environments.
ARG MINIFORGE_URL=https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Linux-x86_64.sh
RUN set -eux; \
    curl -fsSL --retry 3 --retry-delay 5 "$MINIFORGE_URL" -o /tmp/miniforge.sh; \
    bash /tmp/miniforge.sh -b -p /opt/miniforge3; \
    rm -f /tmp/miniforge.sh; \
    /opt/miniforge3/bin/conda clean -afy; \
    /opt/miniforge3/bin/conda --version

ENV PATH=/opt/fastai-venv/bin:/opt/miniforge3/bin:/usr/local/nvidia/bin:/usr/local/cuda/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# Keep the NVIDIA runtime-injected libraries visible even when the base is a
# plain Ubuntu image (the CUDA runtime bundled with the PyTorch wheel remains
# under the venv). Harmless when /usr/local/cuda is absent.
ENV LD_LIBRARY_PATH=/usr/local/nvidia/lib:/usr/local/nvidia/lib64:/usr/local/cuda/lib64

RUN printf '%s\n' \
        'export PATH="/opt/fastai-venv/bin:/opt/miniforge3/bin:$PATH"' \
        '. /opt/miniforge3/etc/profile.d/conda.sh' \
        > /etc/profile.d/conda.sh \
    && chmod 0644 /etc/profile.d/conda.sh

# Forward-compatibility packages can shadow the host-injected driver's
# userspace libraries. Keep only the host driver's libraries in the container.
RUN dpkg --purge cuda-compat-13-0 || true

RUN mkdir -p /var/run/sshd /workspace /run/secrets/fastai /var/log/fastai \
    && chmod 0777 /workspace \
    && if ! id -u dev >/dev/null 2>&1; then \
        useradd -m -s /bin/bash -G sudo dev; \
    fi \
    && echo 'dev ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/dev \
    && chmod 440 /etc/sudoers.d/dev

RUN printf '%s\n' \
        'PermitRootLogin yes' \
        'PasswordAuthentication yes' \
        'PubkeyAuthentication yes' \
        'UsePAM yes' \
        'UseDNS no' \
        'PrintMotd no' \
        'X11Forwarding yes' \
        'AllowTcpForwarding yes' \
        'ClientAliveInterval 60' \
        'ClientAliveCountMax 3' \
        'PidFile /var/run/sshd.pid' \
        >> /etc/ssh/sshd_config

COPY entrypoint.sh /usr/local/bin/fastai-entrypoint
RUN chmod 0755 /usr/local/bin/fastai-entrypoint

EXPOSE 22 8888
WORKDIR /workspace
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD pgrep -x sshd >/dev/null || exit 1

ENTRYPOINT ["/usr/local/bin/fastai-entrypoint"]
