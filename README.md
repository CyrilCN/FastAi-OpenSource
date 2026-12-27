# FastAI 分布式算力节点

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

开源的 GPU 算力节点端，面向私有控制端统一调度多个 GPU 节点的场景。节点端部署在每台 GPU 主机上，提供：

- **只读监控网页**：概览、实例监控、工作区、GPU 拓扑、系统状态
- **出租记录与收益**：按实例月费与租赁天数估算收益，展示进行中 / 已结束记录
- **GPU 用量统计**：按日期记录每个实例 GPU 用时、运行占比和 GPU 平均利用率，支持最近 24h / 3天 / 7天图表
- **只读默认模式**：网页端不提供主动创建、启停、删除实例的入口，实例与资源操作由私有控制端统一执行
- **节点 API**：`/api/node/*` 使用每节点独立的 `X-Node-Token` 鉴权，供控制端分发与管理实例
- **硬件自适应**：自动识别单/双路 CPU、物理核心/SMT 线程、任意数量 NVIDIA GPU
- **多存储池 + XFS 硬配额**：工作区磁盘格式化、挂载、配额与容量统计
- **通用 GPU 压测**：PyTorch FP16 Tensor Core GEMM，默认不自动启动（节点只读模式下网页不提供主动操作入口）
- **独立租户 Docker daemon**：避免影响宿主机已有容器

> 本仓库只包含开源的节点端。私有控制端（FastAI-Control）不包含在本仓库中，也不对外发布。

> 📘 **节点部署与使用手册（PDF）**：[docs/FastAi-Node-Guide.pdf](docs/FastAi-Node-Guide.pdf)
> 包含架构与隐私隔离、端口与防火墙、安装部署、基础镜像、控制端接入、实例分发、GPU 用量与占用卡时、运维注意事项、API 速查和项目地址。

---

## 1. 架构

```text
私有控制端 FastAI-Control（不包含在本仓库）
        │  HTTP + X-Node-Token
        ▼
FastAI 节点端（本仓库，每个 GPU 节点部署一份）
  ├── 只读监控网页（出租记录 / 收益 / 状态）
  ├── /api/node/* 机器接口
  └── 本机 Docker、GPU、XFS 配额
```

节点端默认 `FASTAI_READONLY_UI=1`：

- 管理员网页只保留监控、出租历史与收益查看，以及节点接入信息展示
- 写操作（创建实例、启停、删除、调整资源、重置凭据、删除工作区、压测开关、GPU 功耗等）在网页会话下会被后端拒绝（HTTP 403）
- 携带正确 `X-Node-Token`（或 `Authorization: Bearer <token>`）的 `/api/node/*` 请求可以执行实例生命周期操作
- 如需临时关闭只读网页模式（不推荐），可在 `.env` 设置 `FASTAI_READONLY_UI=0`

---

## 2. 系统要求

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Ubuntu 22.04 / 24.04（Debian 系，使用 apt 和 systemd） |
| GPU | NVIDIA GPU，已安装可用的 NVIDIA 驱动（`nvidia-smi` 正常） |
| Python | 3.11+（安装脚本会创建虚拟环境） |
| 容器 | Docker Engine + NVIDIA Container Toolkit |
| 工作区磁盘 | 独立数据盘，**将被格式化为 XFS 并启用 `prjquota`** |
| 权限 | 安装需要 root / sudo |
| 网络 | 控制端节点 API 默认监听面板端口 `8787`；建议只在局域网 / VPN 暴露 |

---

## 3. 快速开始

### 3.1 全新数据盘（会清空目标盘）

```bash
git clone https://github.com/CyrilCN/FastAi-OpenSource.git
cd FastAi-OpenSource
sudo bash scripts/install.sh --disk=/dev/nvme0n1 --format --build-base --user=$USER
```

> ⚠️ `--format` 会**永久擦除** `--disk` 指定的磁盘。请先确认设备名，安装时会再次要求输入 `ERASE`。

默认布局：

```text
/mnt/fastai-data                    工作区磁盘挂载点（XFS + prjquota）
/mnt/fastai-data/fastai             应用数据根目录
/mnt/fastai-data/fastai/docker      独立租户 Docker daemon 的 data-root
/mnt/fastai-data/fastai/workspaces  实例工作区
/mnt/fastai-data/fastai/secrets     实例 SSH/Jupyter 凭据
/mnt/fastai-data/fastai/backups     备份
/mnt/fastai-data/fastai/logs        日志
```

### 3.2 已有 XFS 工作区盘

```bash
sudo bash scripts/install.sh --mount=/mnt/fastai-data --no-format --build-base --user=$USER
```

### 3.3 自定义参数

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

### 3.4 节点接入信息

安装脚本会在 `.env` 自动生成：

```dotenv
FASTAI_NODE_ID=<hostname>
FASTAI_NODE_NAME=<hostname>
FASTAI_NODE_TOKEN=<random token>
FASTAI_READONLY_UI=1
```

如果使用旧 `.env` 没有配置 Token，节点首次启动会自动生成并保存到 `data/node_token.txt`（权限 `0600`）。

登录节点网页后，在 **设置 → 控制端接入信息** 可以查看：

- 节点 ID / 节点名称
- 节点 API 地址（例如 `http://192.168.1.20:8787`）
- 接入 Token（可复制；请像密码一样保管）

在私有控制端“接入节点”中填写该 IP、端口和 Token 即可开始统一下发实例。也可以直接读取节点服务器上的 `data/node_token.txt`。

### 3.5 关闭 Linux 自动更新（默认开启的安装步骤）

安装脚本默认会关闭 Linux 自动 APT 更新，避免 `unattended-upgrades` 在客户任务运行时升级 `libc6` / `containerd` 或触发服务重启：

- 将 `/etc/apt/apt.conf.d/20auto-upgrades` 与 `/etc/apt/apt.conf.d/10periodic` 置为 `0`
- 停止并禁用 `apt-daily.timer`、`apt-daily-upgrade.timer`、`apt-daily.service`、`apt-daily-upgrade.service`、`unattended-upgrades.service`
- 写入 `/etc/needrestart/conf.d/99-fastai-no-auto-restart.conf`，让 needrestart 只列出待重启服务而不自动重启
- 原配置会备份到 `/var/backups/fastai-apt/`

仍可手动执行 `apt-get update && apt-get upgrade`；需要维护窗口时再重启相关服务。如果确实需要保留系统自动更新，可在安装时加 `--keep-auto-updates`；也可以单独重新执行：

```bash
sudo bash scripts/disable_auto_updates.sh
```

### 3.6 基础镜像 fastai/base:latest

当前安装流程中，基础镜像是在**每个 GPU 节点本机**构建的，不是控制端构建，也不是所有节点共享：

- 正常主机初始化路径：`scripts/install.sh ... --build-base` 会把 `--build-base` 传给 `scripts/setup_host.sh`，Docker daemon 启动后在本机执行
  ```bash
  docker -H unix:///run/fastai-docker.sock build \
    -t fastai/base:latest \
    --build-arg BASE_IMAGE=nvidia/cuda:13.0.0-base-ubuntu24.04 \
    docker/base
  ```
- `--skip-host --build-base` 也会在本机使用独立 Docker socket 构建
- 基础镜像基于 `nvidia/cuda:13.0.0-base-ubuntu24.04`，会安装 PyTorch、JupyterLab、SSH、Miniforge 等，构建会下载较多依赖，每台节点独立耗时/占空间
- **不传 `--build-base` 时安装脚本不会自动构建基础镜像**，会在结束时提示缺少 `fastai/base:latest`；创建实例前需要自行构建或从镜像仓库拉取。推荐节点安装命令始终带上 `--build-base`
- 控制端只负责下发实例请求，不保存或分发基础镜像；每个节点必须本地存在所需镜像（实例默认 `fastai/base:latest`）
- 如果节点数量较多，后续可改为“构建一次并推送到私有镜像仓库，各节点拉取”，当前版本未内置镜像仓库配置

---

## 4. 硬件适配

### 4.1 不同 GPU 数量

- `app/gpu.py` 通过 NVML 动态发现 GPU 数量
- GPU 卡片、拓扑矩阵、进程监控、监控曲线按实际 GPU 数量渲染
- 控制端通过 `GET /api/node/info` 动态获取本节点 GPU 数量与分配状态

### 4.2 单路 / 双路 CPU 与不同核心数

`app/config.py` 自动检测：

- 物理核心数（`psutil.cpu_count(logical=False)`）
- 逻辑线程数（`psutil.cpu_count(logical=True)`）
- 每核线程数（逻辑 / 物理，例如 2 表示 SMT）
- CPU 路数（读取 `/sys/devices/system/cpu/cpu*/topology/physical_package_id`）

默认 CPU 预留核心数为 `min(4, max(1, cpu_total // 8))`，容量自动按 `(物理核数 - 预留) × 每核线程数` 计算。如需覆盖：

```dotenv
FASTAI_CPU_TOTAL=48
FASTAI_CPU_SOCKETS=2
FASTAI_CPU_THREADS_PER_CORE=2
FASTAI_CPU_RESERVE=4
FASTAI_MEM_RESERVE_GB=16
```

### 4.3 工作区磁盘与存储池

- 默认主池：挂载点由 `FASTAI_QUOTA_MOUNT` 决定，工作区根目录为 `FASTAI_DATA_ROOT/workspaces`
- 新实例自动放入剩余配额最多且足够的存储池；旧实例不迁移
- 多个存储池按池分别计算容量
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

修改后执行 `sudo systemctl restart fastai-panel`。

---

## 5. 只读监控与出租收益

节点网页包含以下页面：

| 页面 | 说明 |
| --- | --- |
| 概览 | 主机资源、GPU 状态、实例摘要 |
| 实例 | 实例状态、资源配额、到期时间等只读信息；可打开详情查看连接信息、日志与操作记录 |
| 出租记录 | 出租历史、月费、租赁天数、按天折算的估算收益 |
| GPU 用量 | 按日期/小时统计实例 GPU 用时、当天运行占比、实际占用占比与每个 GPU 平均利用率；支持最近 24h / 3天 / 7天 |
| 工作区 | 工作区状态与容量（只读，不能删除） |
| GPU 拓扑 | NVLink 互联、显存与进程 |
| 系统 | 主机、磁盘、Docker 与服务状态 |
| 设置 | 控制端接入信息、面板信息、管理员密码、运行参数 |

收益估算规则（节点端与控制端一致）：

```text
估算收益 = price_monthly / 30 天 × 租赁天数
```

- 进行中实例：计算至当前时间
- 已删除实例：计算至 `deleted_at`
- 当前月租总额：所有进行中实例 `price_monthly` 之和
- 相关接口：`GET /api/rentals`（管理员网页会话）、`GET /api/node/rentals`（控制端 Token）

节点端**不提供网页主动开实例功能**：网页与后端在只读模式下拒绝实例写操作，控制端通过节点 API 完成实例分发。

---

## 6. 节点 API（控制端使用）

所有节点 API 使用请求头：

```http
X-Node-Token: <FASTAI_NODE_TOKEN>
```

或：

```http
Authorization: Bearer <FASTAI_NODE_TOKEN>
```

接口列表：

```text
GET    /api/node/info                                      节点信息、GPU、容量、收益摘要
GET    /api/node/images                                    节点本地镜像列表（控制端创建实例下拉选择）
GET    /api/node/instances                                 实例列表与容量
POST   /api/node/instances                                 创建实例
GET    /api/node/instances/{instance_id}                   实例详情（含连接信息与事件）
PATCH  /api/node/instances/{instance_id}                   修改客户 / 备注 / 月费 / 到期时间
POST   /api/node/instances/{instance_id}/resize            调整 CPU / 内存 / 磁盘 / 共享内存 / GPU
POST   /api/node/instances/{instance_id}/start             启动实例
POST   /api/node/instances/{instance_id}/stop              停止实例
POST   /api/node/instances/{instance_id}/restart           重启实例
DELETE /api/node/instances/{instance_id}?keep_data=false   删除实例（可保留工作区）
POST   /api/node/instances/{instance_id}/reset-secret      重置 SSH / Jupyter 凭据
GET    /api/node/instances/{instance_id}/logs?tail=200     容器日志
GET    /api/node/workspaces                                工作区列表与容量状态
DELETE /api/node/workspaces?path=...                       删除已保留 / 孤立工作区（使用中或缺失目录会被拒绝）
GET    /api/node/workspaces/backups?backup_dir=...         备份目录中的 workspace 列表
POST   /api/node/workspaces/backup                         移动已保留 / 孤立 workspace 到备份目录（body: path, backup_dir）
GET    /api/node/rentals                                   出租历史与估算收益
GET    /api/node/usage?range=24h|3d|7d                     按日期/小时 GPU 用量与利用率统计
```

GPU 用量口径：

- 节点监控每 3 秒采样，按小时累计并每 30 秒写入 SQLite 用量表
- `GPU 用时 = 实例运行秒数 × 分配 GPU 数量 / 3600`（GPU·h）
- `GPU 平均利用率 = Σ(采样利用率% × 采样间隔) / 运行秒数`
- `实际占用 GPU 时 = Σ(采样利用率% / 100 × 采样间隔) / 3600`
- `当天运行占比 = 实例运行秒数 / 86400`
- `实际占用 / 当天容量 = 实际占用 GPU 时 / (当天 86400 秒 × 分配 GPU 数量)`
- 最近 24 小时按小时展示；最近 3 天 / 7 天按日期展示
- 支持自定义时间段查询（`start` / `end`，北京时间，最长 366 天）：48 小时内按小时展示，更长时间按日期展示
- 总 GPU 占用卡时 = 各物理 GPU 占用卡时之和；每张 GPU 单独显示占用卡时（`occupied_gpu_hours` / `busy_gpu_hours`）、平均利用率、最大利用率、分配卡时与实例占用卡时
- 节点所有 GPU 的历史平均利用率（最近 7 天）会从原有 30 秒 metrics 自动回填一次；按实例 GPU 用时从本版本启动后开始记录
- 分布式部署时节点只保存控制端下发的通用匿名序号（如 `N1-0020`）及技术规格；真实客户名称、联系方式、备注和实例名称只保存在控制端
- 工作区备份：控制端可对不在使用中的已保留 / 孤立 workspace 调用 `POST /api/node/workspaces/backup`，通过 root 配额助手 `fastai-quota backup/restore/remove-backup` 移动到节点绑定的备份目录并释放工作盘空间；备份目录必须与工作区磁盘位于不同文件系统，仅自动创建目录，无需格式化或 XFS 配额初始化（上级目录需已存在）。独立调用节点 API 时可通过 `backup_dir` 参数指定，或设置环境变量 `FASTAI_WORKSPACE_BACKUP_DIR` 作为默认值。`POST /api/node/instances` 支持 `reuse_instance_id` 复用已保留工作区，以及 `restore_backup_id` 在创建实例时把备份 workspace 移动回工作盘恢复（实例创建成功后才清理备份源）

示例：

```bash
curl -H "X-Node-Token: $FASTAI_NODE_TOKEN" \
  http://192.168.1.20:8787/api/node/info
```

创建实例请求体与实例创建模型一致（`name`、`customer_name`、`gpu_ids`、`cpu_cores`、`memory_gb`、`disk_gb`、`price_monthly`、`expires_at` 等）。节点端会按本机容量、存储池与端口范围进行校验和分配。

---

## 7. 配置项（.env）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `FASTAI_SECRET_KEY` | 安装脚本生成 | session 签名密钥，必须保密 |
| `FASTAI_ADMIN_USER` | `admin` | 节点网页管理员用户名 |
| `FASTAI_ADMIN_PASSWORD_HASH` | 空 | 可选密码哈希；留空首次启动生成密码文件 |
| `FASTAI_NODE_ID` | 主机名 | 节点唯一 ID，控制端据此识别节点 |
| `FASTAI_NODE_NAME` | 主机名 | 节点显示名称 |
| `FASTAI_NODE_TOKEN` | 自动生成 | 控制端访问节点 API 的 Token；留空时保存到 `data/node_token.txt` |
| `FASTAI_READONLY_UI` | `1` | 节点网页只读模式；`1` 为只读监控，`0` 允许网页写操作 |
| `FASTAI_QUOTA_MOUNT` | `/mnt/fastai-data` | 工作区磁盘挂载点 |
| `FASTAI_DATA_ROOT` | `/mnt/fastai-data/fastai` | 租户数据根目录 |
| `FASTAI_EXTRA_WORKSPACE_ROOTS` | 空 | 额外存储池 workspace 根目录，冒号分隔 |
| `FASTAI_DOCKER_SOCKET` | `unix:///run/fastai-docker.sock` | 租户独立 Docker daemon socket |
| `FASTAI_QUOTA_MODE` | `auto` | `auto` / `xfs` / `soft` |
| `FASTAI_ROOTFS_QUOTA_GB` | `50` | 容器可写层配额；0 禁用 |
| `FASTAI_PANEL_HOST` | `0.0.0.0` | 面板与节点 API 监听地址 |
| `FASTAI_PANEL_PORT` | `8787` | 面板与节点 API 端口 |
| `FASTAI_PUBLIC_HOST` | 安装时检测 | 生成 SSH/Jupyter 连接信息的对外地址 |
| `FASTAI_TLS` | `0` | 面板是否通过 HTTPS 访问 |
| `FASTAI_CPU_TOTAL` | 自动检测 | 覆盖物理核心数 |
| `FASTAI_CPU_SOCKETS` | 自动检测 | 覆盖 CPU 路数（展示/规划用） |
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
| `FASTAI_AUTO_STOP_EXPIRED` | `1` | 是否开启到期自动停止（默认开启） |

- 到期自动停止默认开启：节点内置监控约每 30 秒检查一次，只停止已到期且运行中的实例容器，并将状态更新为“已停止”，不会删除实例或 `/workspace` 数据；停止后 GPU 分配仍保留在该实例上，删除实例或调整资源后释放。
- 如需关闭，可将 `.env` 改为 `FASTAI_AUTO_STOP_EXPIRED=0` 并重启；若节点数据库已保存过设置项 `auto_stop_expired`，数据库值优先于 `.env`，需同步改为 `0`（或在可写节点网页设置中取消勾选后保存）。

修改 `.env` 后执行 `sudo systemctl restart fastai-panel`。

---

## 8. 页面 API 与管理员接口

网页管理员 session 可调用只读接口与本地设置接口；只读模式下除 `/api/settings`、`/api/settings/password` 外的写操作会被拒绝：

```text
GET    /api/overview
GET    /api/stream
GET    /api/instances
GET    /api/instances/{id}
GET    /api/instances/{id}/logs
GET    /api/workspaces
GET    /api/workspaces/retained
GET    /api/rentals
GET    /api/gpu/topology
GET    /api/system
GET    /api/system/logs
GET    /api/metrics/history
GET    /api/events
GET    /api/settings
POST   /api/settings
POST   /api/settings/password
GET    /api/node/connection        仅网页管理员：查看节点接入 Token
```

完整的实例写操作请由控制端携带 `X-Node-Token` 调用 `/api/node/*`。

---

## 9. 压力测试

压力测试实现为通用 PyTorch CUDA workload：

- 容器名：`fastai-stress-gpu<N>`
- 标签：`fastai.stress=1`、`fastai.gpu=N`
- 镜像：`FASTAI_STRESS_IMAGE`，默认 `fastai/base:latest`（需含 Python + PyTorch）
- 负载：FP16 Tensor Core 矩阵乘循环（`STRESS_MATRIX_SIZE` 默认 8192，小显存自动降为 4096）
- **不会自动启动**：主机或面板重启后不会拉起
- 节点只读模式下，网页不提供主动开启开关；仅在 `FASTAI_READONLY_UI=0` 时可用

---

## 10. 目录结构

```text
FastAi-OpenSource/
├── app/
│   ├── main.py              # FastAPI 路由、认证、节点 API、出租收益
│   ├── config.py            # .env / CPU/GPU 自动检测 / 节点 Token
│   ├── db.py                # SQLite schema 与数据访问
│   ├── auth.py              # 管理员密码、session、CSRF、登录限流
│   ├── docker_manager.py    # Docker 客户端、容器生命周期、统计
│   ├── gpu.py               # NVML 指标 + nvidia-smi topo -m 解析
│   ├── quota.py             # XFS 配额助手调用与软限制回退
│   ├── monitor.py           # 实时采样、30 秒历史、SSE 数据源
│   ├── idle.py              # 可选空闲 GPU 任务（默认禁用）
│   ├── stress.py            # 通用 PyTorch GPU 压力测试
│   ├── tasks.py             # 镜像拉取/构建后台任务
│   ├── models.py            # Pydantic 请求模型
│   ├── templates/           # Jinja2 页面
│   └── static/              # app.css / app.js / Chart.js
├── docker/base/             # 租户基础镜像（CUDA + PyTorch + SSH + Jupyter）
├── scripts/
│   ├── install.sh           # 一键安装入口（默认关闭系统自动更新）
│   ├── setup_host.sh        # 磁盘/配额/独立 Docker daemon 初始化
│   ├── disable_auto_updates.sh # 关闭 APT 自动更新与 needrestart 自动重启
│   ├── install_panel.sh     # 创建 venv、安装节点服务
│   ├── fastai-quota         # root XFS 配额助手
│   ├── fastai-gpu-power     # root GPU 功耗调节助手
│   ├── fastai-daemon.json   # 第二 Docker daemon 模板
│   ├── fastai-docker.service
│   └── fastai-panel.service
├── docs/
│   └── FastAi-Node-Guide.pdf   # 节点部署与使用手册（PDF）
├── tests/
├── .env.example
├── requirements.txt
├── pyproject.toml
├── LICENSE
└── Makefile
```

---

## 11. 安全与限制

- 节点网页与 API 默认面向局域网 / VPN 使用；公网访问请使用 HTTPS 反向代理与访问控制
- 节点 Token 等同于控制端管理凭据，请妥善保管；怀疑泄露时修改 `FASTAI_NODE_TOKEN` 并重启节点服务，然后在控制端重新接入该节点
- 容器内默认开启 root SSH 密码登录（每个实例随机生成），请自行评估租户安全边界
- CPU / 内存 / GPU / 共享内存调整会重建容器；只有 `/workspace` 持久
- 仅调整磁盘配额不会重启容器；配额低于当前已用量会被拒绝
- 节点网页只读模式不能替代网络隔离；请确保节点 API 端口只对控制端与可信网络开放

---

## License

[MIT](LICENSE) © 2026 CyrilCN
