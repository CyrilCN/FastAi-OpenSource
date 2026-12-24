# FastAI GPU Cloud

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

单机、轻量、可自托管的 GPU 租赁管理面板。面向个人/小团队出租整卡 GPU 的场景，提供：

- 实例生命周期管理（创建、启动、停止、重启、删除）
- **自动适配不同 GPU 数量**：GPU 卡片、拓扑、进程、监控全部根据 NVML/host 动态发现
- **自动适配不同 CPU 配置**：自动识别单路/双路 CPU、物理核心数、每核线程数（SMT）
- GPU / CPU / 内存 / 磁盘配额、NVLink 拓扑、实时监控
- **多工作区存储池**：XFS project quota 硬配额，新实例自动选择空间充足的存储池
- **工作区管理页**：查看所有工作区状态（使用中/已保留/孤立/目录缺失），支持安全删除
- 客户备注、分钟级到期时间、自动停止（可选）
- 独立租户 Docker daemon，避免影响宿主机已有容器
- **压力测试页**：手动 iOS 风格开关逐卡/一键开启，通用 PyTorch CUDA 压测，显示负载和温度曲线

> 定位：单管理员管理台，不是面向客户的注册/计费门户。请仅用于自有或获授权的硬件。

---

## 1. 系统要求

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Ubuntu 22.04 / 24.04（Debian 系，使用 apt 和 systemd） |
| GPU | NVIDIA GPU，已安装可用的 NVIDIA 驱动（`nvidia-smi` 正常） |
| Python | 3.11+（安装脚本会创建虚拟环境） |
| 容器 | Docker Engine + NVIDIA Container Toolkit |
| 工作区磁盘 | 独立数据盘，**将被格式化为 XFS 并启用 `prjquota`** |
| 权限 | 安装需要 root / sudo |
| 可选 | 公网 HTTPS 可在前面自行加 Caddy / Nginx |

安装脚本会尽量自动安装 `python3-venv`、`xfsprogs`、`parted`、Docker Engine 和 NVIDIA Container Toolkit；如果系统网络无法访问 NVIDIA apt 源，脚本会提示需要手动安装的包。

---

## 2. 快速开始

### 2.1 全新数据盘（会清空目标盘）

```bash
git clone <your-repo-url> FastAi-OpenSource
cd FastAi-OpenSource
sudo bash scripts/install.sh --disk=/dev/nvme0n1 --format --build-base --user=$USER
```

> ⚠️ `--format` 会**永久擦除** `--disk` 指定的磁盘。请先确认设备名，安装时会再次要求输入 `ERASE`。
>
> 如果省略 `--disk`，脚本只在检测到**恰好一块未挂载数据盘**时自动选择；检测到多块时会要求显式指定。

默认布局：

```text
/mnt/fastai-data                  工作区磁盘挂载点（XFS + prjquota）
/mnt/fastai-data/fastai           应用数据根目录
/mnt/fastai-data/fastai/docker    独立租户 Docker daemon 的 data-root
/mnt/fastai-data/fastai/workspaces  实例工作区
/mnt/fastai-data/fastai/secrets   实例 SSH/Jupyter 凭据
/mnt/fastai-data/fastai/backups   备份
/mnt/fastai-data/fastai/logs      日志
```

安装脚本会：

1. 检查/安装系统依赖、Docker Engine、NVIDIA Container Toolkit
2. 格式化目标盘为 GPT + XFS，写入 `/etc/fstab`（`prjquota,noatime,nofail`）并挂载
3. 创建 `fastai` 系统组/用户、目录和权限
4. 生成 `/etc/fastai/quota.conf`，安装 `/usr/local/sbin/fastai-quota` 和 sudoers 白名单
5. 安装 `/usr/local/sbin/fastai-gpu-power`
6. 生成 `/etc/docker/fastai-daemon.json` 和 `fastai-docker.service`（独立 socket `/run/fastai-docker.sock`）
7. 生成 `.env`（随机 `FASTAI_SECRET_KEY`、自动检测的公网/局域网地址）
8. 创建 `.venv` 并安装 Python 依赖，安装并启动 `fastai-panel.service`
9. 如果传入 `--build-base`，构建默认租户镜像 `fastai/base:latest`

### 2.2 使用已有 XFS 磁盘

如果数据盘已经格式化、挂载并启用 `prjquota`：

```bash
sudo bash scripts/install.sh --mount=/mnt/fastai-data --no-format --build-base --user=$USER
```

### 2.3 自定义挂载点 / 数据目录 / 面板用户

```bash
sudo bash scripts/install.sh \
  --disk=/dev/nvme1n1 --format \
  --mount=/mnt/workspace \
  --data-root=/mnt/workspace/fastai \
  --user=ubuntu \
  --port=8787 \
  --public-host=192.168.1.20 \
  --build-base
```

也可以分步执行：

```bash
sudo bash scripts/setup_host.sh --disk=/dev/nvme0n1 --format --mount=/mnt/fastai-data --data-root=/mnt/fastai-data/fastai --user=$USER
sudo bash scripts/install.sh --skip-host --mount=/mnt/fastai-data --data-root=/mnt/fastai-data/fastai --user=$USER
```

### 2.4 访问面板

安装完成后终端会打印访问地址和初始管理员密码文件：

```text
Panel URL: http://<host-ip>:8787
Initial password file: <项目目录>/data/initial_admin_password.txt
```

首次登录后请在「设置 → 管理员密码」修改密码。

---

## 3. 适配不同硬件

### 3.1 不同 GPU 数量

面板没有写死 GPU 数量：

- `app/gpu.py` 通过 NVML `nvmlDeviceGetCount()` 动态发现 GPU
- GPU 分配页、拓扑矩阵、进程列表、监控曲线、GPU 功耗调节全部按实际 GPU 数量渲染
- 压力测试页按实际 GPU 数量生成卡片与开关
- 新 GPU 出现时会自动创建空闲任务配置行（默认禁用）

### 3.2 单路 / 双路 CPU 与不同核心数

`app/config.py` 自动检测：

- 物理核心数（`psutil.cpu_count(logical=False)`）
- 逻辑线程数（`psutil.cpu_count(logical=True)`）
- 每核线程数（逻辑/物理，例如 2 表示 SMT）
- CPU 路数（读取 `/sys/devices/system/cpu/cpu*/topology/physical_package_id`）

默认 CPU 预留核心数为 `min(4, max(1, cpu_total // 8))`，容量自动按 `(物理核数 - 预留) × 每核线程数` 计算。无需手动填写 CPU 参数；如需覆盖，可在 `.env` 设置：

```dotenv
FASTAI_CPU_TOTAL=48
FASTAI_CPU_SOCKETS=2
FASTAI_CPU_THREADS_PER_CORE=2
FASTAI_CPU_RESERVE=4
FASTAI_MEM_RESERVE_GB=16
```

### 3.3 工作区磁盘与存储池

- 默认主池：挂载点由 `FASTAI_QUOTA_MOUNT` 决定，工作区根目录为 `FASTAI_DATA_ROOT/workspaces`
- 新实例会自动放入**剩余配额足够且最多**的存储池；旧实例不迁移
- 多个存储池时，面板按池分别计算容量，不会把多块盘空间错误地虚加到单池
- 保留 workspace 复用按原路径与原 project ID 工作，跨池也会校验

**添加额外工作区盘（可选）**：先手动用 XFS + `prjquota` 格式化并挂载到目标目录，创建对应 `fastai/workspaces` 目录，然后更新：

```dotenv
# .env
FASTAI_EXTRA_WORKSPACE_ROOTS=/mnt/workspace/extra/fastai/workspaces
```

```ini
# /etc/fastai/quota.conf
EXTRA_WORKSPACE_ROOTS=/mnt/workspace/extra/fastai/workspaces
```

重启面板：`sudo systemctl restart fastai-panel`。

`/etc/fastai/quota.conf` 是 root 配额助手唯一认可的路径白名单，修改后无需重启助手。

---

## 4. 压力测试页面

左侧导航 **“压力测试”** 是独立页面：

- 每张 GPU 一个 iOS 风格开关，可单独开启/关闭
- 顶部 **“全部 GPU”** 总开关：一键开启所有可启动 GPU，或全部关闭
- 被运行中租户占用、被外部进程占用、正在运行空闲任务的 GPU 会自动禁用开关并显示原因
- 每卡实时显示温度、GPU 利用率、功耗
- 页面下方显示 **GPU 温度曲线** 和 **GPU 负载曲线**，可选 15 分钟 / 30 分钟 / 1 小时 / 3 小时

压测容器使用**通用 PyTorch CUDA workload**，无需任何外部脚本：

- 容器名：`fastai-stress-gpu<N>`
- 标签：`fastai.stress=1`、`fastai.gpu=N`
- 镜像：`FASTAI_STRESS_IMAGE`，默认 `fastai/base:latest`（需含 Python + PyTorch）
- 负载：FP16 Tensor Core 矩阵乘循环（`STRESS_MATRIX_SIZE` 默认 8192，小于 16GB 显存的卡自动使用 4096）
- **不会自动启动**：面板或主机重启后不会拉起；容器异常退出自动停止
- 租户创建、启动、重启或调整 GPU 前，会自动停止该卡压力测试容器
- 关闭开关会停止并移除对应容器

相关 API：

```text
GET    /api/stress                    当前 GPU 压测状态与指标
POST   /api/stress/{gpu}/start        开启单卡压测
POST   /api/stress/{gpu}/stop         关闭单卡压测
POST   /api/stress/start-all          开启全部可启动 GPU
POST   /api/stress/stop-all           关闭全部压力测试
```

---

## 5. 目录结构

```text
FastAi-OpenSource/
├── app/
│   ├── main.py              # FastAPI 路由、认证、生命周期
│   ├── config.py            # .env / CPU/GPU 自动检测
│   ├── db.py                # SQLite schema 与数据访问
│   ├── auth.py              # 管理员密码、session、CSRF、登录限流
│   ├── docker_manager.py    # Docker 客户端、容器生命周期、统计
│   ├── gpu.py               # NVML 指标 + nvidia-smi topo -m 解析
│   ├── quota.py             # XFS 配额助手调用与软限制回退
│   ├── monitor.py           # 实时采样、30 秒历史、SSE 数据源
│   ├── idle.py              # 可选空闲 GPU 任务（默认禁用）
│   ├── stress.py            # 通用 PyTorch GPU 压力测试（手动、不自动启动）
│   ├── tasks.py             # 镜像拉取/构建后台任务
│   ├── models.py            # Pydantic 请求模型
│   ├── templates/           # Jinja2 页面
│   └── static/              # app.css / app.js / Chart.js
├── docker/base/
│   ├── Dockerfile           # 租户基础镜像（CUDA + PyTorch + SSH + Jupyter + conda）
│   ├── Dockerfile.pytorch
│   └── entrypoint.sh        # 注入 SSH 密码、Jupyter token
├── scripts/
│   ├── install.sh           # 一键安装入口
│   ├── setup_host.sh        # 格式化/挂载工作区盘、配额助手、独立 Docker daemon
│   ├── install_panel.sh     # 创建 venv、安装面板 systemd 服务
│   ├── fastai-quota         # root XFS 配额助手
│   ├── fastai-gpu-power     # root GPU 功耗调节助手
│   ├── fastai-daemon.json   # 第二 Docker daemon 模板
│   ├── fastai-docker.service
│   └── fastai-panel.service
├── tests/
├── .env.example
├── requirements.txt
├── pyproject.toml
└── Makefile
```

---

## 6. 配置项（.env）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `FASTAI_SECRET_KEY` | 安装脚本生成 | session 签名密钥，必须保密 |
| `FASTAI_ADMIN_USER` | `admin` | 管理员用户名 |
| `FASTAI_ADMIN_PASSWORD_HASH` | 空 | 可选 bcrypt 哈希；留空首次自动生成密码文件 |
| `FASTAI_QUOTA_MOUNT` | `/mnt/fastai-data` | 工作区磁盘挂载点 |
| `FASTAI_DATA_ROOT` | `/mnt/fastai-data/fastai` | 租户数据根目录 |
| `FASTAI_EXTRA_WORKSPACE_ROOTS` | 空 | 额外存储池 workspace 根目录，冒号分隔 |
| `FASTAI_DOCKER_SOCKET` | `unix:///run/fastai-docker.sock` | 租户独立 Docker daemon socket |
| `FASTAI_QUOTA_MODE` | `auto` | `auto` / `xfs` / `soft` |
| `FASTAI_ROOTFS_QUOTA_GB` | `50` | 容器可写层配额；0 禁用 |
| `FASTAI_PANEL_HOST` | `0.0.0.0` | 面板监听地址 |
| `FASTAI_PANEL_PORT` | `8787` | 面板端口 |
| `FASTAI_PUBLIC_HOST` | 安装时检测 | 生成 SSH/Jupyter 连接信息的对外地址 |
| `FASTAI_TLS` | `0` | 面板是否通过 HTTPS 访问 |
| `FASTAI_CPU_TOTAL` | 自动检测 | 覆盖物理核心数 |
| `FASTAI_CPU_SOCKETS` | 自动检测 | 覆盖 CPU 路数（仅展示/规划用） |
| `FASTAI_CPU_THREADS_PER_CORE` | 自动检测 | 覆盖每核线程数 |
| `FASTAI_CPU_RESERVE` | `min(4, max(1, cores//8))` | 系统预留物理核心数 |
| `FASTAI_MEM_RESERVE_GB` | `16` | 系统预留内存 |
| `FASTAI_DISK_RESERVE_GB` | `120` | 每个存储池预留磁盘空间 |
| `FASTAI_SSH_PORT_START/END` | `20000/24999` | 租户 SSH 端口段 |
| `FASTAI_JUPYTER_PORT_START/END` | `25000/29999` | 租户 Jupyter 端口段 |
| `FASTAI_DEFAULT_IMAGE` | `fastai/base:latest` | 创建实例默认镜像 |
| `FASTAI_BASE_IMAGE_ARG` | `nvidia/cuda:13.0.0-base-ubuntu24.04` | 构建基础镜像的 CUDA base |
| `FASTAI_STRESS_IMAGE` | `fastai/base:latest` | 压力测试镜像（需含 Python + PyTorch） |
| `FASTAI_STRESS_MATRIX_SIZE` | `8192` | 压测矩阵维度 |
| `FASTAI_AUTO_STOP_EXPIRED` | `0` | 是否开启到期自动停止 |

修改 `.env` 后执行 `sudo systemctl restart fastai-panel`。

---

## 7. API 摘要

所有 `/api/*` 需要管理员 session；写操作需要 `X-CSRF-Token`。

```text
GET    /api/overview
GET    /api/stream
GET    /api/instances
POST   /api/instances
GET    /api/instances/{id}
PATCH  /api/instances/{id}
POST   /api/instances/{id}/resize
POST   /api/instances/{id}/start
POST   /api/instances/{id}/stop
POST   /api/instances/{id}/restart
DELETE /api/instances/{id}?keep_data=0|1
POST   /api/instances/{id}/reset-secret
GET    /api/instances/{id}/logs
GET    /api/workspaces
GET    /api/workspaces/retained
DELETE /api/workspaces?path=...
GET    /api/gpu/topology
POST   /api/gpu/{index}/power
GET    /api/stress
POST   /api/stress/{gpu}/start
POST   /api/stress/{gpu}/stop
POST   /api/stress/start-all
POST   /api/stress/stop-all
GET    /api/idle
PUT    /api/idle/{gpu_index}
POST   /api/idle/{gpu_index}/start
POST   /api/idle/{gpu_index}/stop
GET    /api/idle/{gpu_index}/logs
GET    /api/images
POST   /api/images/pull
POST   /api/system/build-base
GET    /api/system
GET    /api/system/logs
POST   /api/system/backup
GET    /api/metrics/history
GET    /api/events
GET    /api/settings
POST   /api/settings
POST   /api/settings/password
```

---

## 8. 常用运维命令

```bash
systemctl status fastai-panel fastai-docker
journalctl -u fastai-panel -f
journalctl -u fastai-docker -f
sudo systemctl restart fastai-panel
docker -H unix:///run/fastai-docker.sock ps
```

构建默认基础镜像：

```bash
docker -H unix:///run/fastai-docker.sock build \
  -t fastai/base:latest \
  --build-arg BASE_IMAGE=nvidia/cuda:13.0.0-base-ubuntu24.04 \
  docker/base
```

国内网络可在构建时覆盖镜像源：

```bash
--build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
--build-arg MINIFORGE_URL=https://mirrors.tuna.tsinghua.edu.cn/github-release/conda-forge/miniforge/LatestRelease/Miniforge3-Linux-x86_64.sh
```

---

## 9. 安全与限制

- 面板默认面向局域网 / VPN 使用；公网访问请在前面加 HTTPS 反向代理和访问控制
- 容器内默认开启 root SSH 密码登录（密码每个实例随机生成），请自行评估租户安全边界
- CPU / 内存 / GPU / 共享内存调整会重建容器；只有 `/workspace` 持久
- 仅调整磁盘配额不会重启容器；配额低于当前已用量会被拒绝
- 删除实例时默认删除 `/workspace`，勾选保留后可在新建实例时复用或在“工作区”页管理
- 压力测试会让 GPU 满载并显著发热，请确认供电、散热和租户安排后再开启
- 多机调度、MIG/单卡切分、客户自助注册/计费不在此项目范围内

---

## 10. 开发与测试

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest -q
```

本地开发服务器（不挂载真实数据盘、使用软配额）：

```bash
make dev
```

## 许可证

本项目基于 [MIT License](LICENSE) 开源发布。

```text
Copyright (c) 2026 CyrilCN
```
