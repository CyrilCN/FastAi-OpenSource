/* FastAI GPU Cloud — admin panel
 * Plain ES2020, no build step. All server data arrives through /api/*.
 */
(() => {
  'use strict';

  const GIB = 1024 ** 3;
  const MIB = 1024 ** 2;

  const state = {
    csrf: '',
    version: '',
    overview: null,
    view: 'dashboard',
    renderedView: null,
    charts: {},
    history: null,
    detail: null,
    detailId: null,
    detailTab: 'overview',
    modalOpen: false,
    stream: null,
    pollTimer: null,
    lastMessage: 0,
    instanceQuery: '',
    instanceStatus: 'all',
    workspaces: null,
    workspaceFilter: 'all',
    stress: null,
    stressHistory: null,
    rentals: null,
    usage: null,
    usageRange: '24h',
    usageStart: '',
    usageEnd: '',
    nodeConnection: null,
    readOnly: false,
    stressRange: 30,
    stressTimer: null,
    stressBusy: false,
    images: null,
    retainedWorkspaces: [],
    system: null,
    settings: null,
    logUnit: 'fastai-panel',
    taskPoll: null,
    currentTask: null,
  };

  const STATUS_META = {
    running: ['运行中', 'pill-success'],
    stopped: ['已停止', 'pill-muted'],
    created: ['已创建', 'pill-info'],
    paused: ['已暂停', 'pill-warning'],
    restarting: ['重启中', 'pill-warning'],
    creating: ['创建中', 'pill-info'],
    stopping: ['停止中', 'pill-warning'],
    missing: ['容器丢失', 'pill-danger'],
    error: ['错误', 'pill-danger'],
    deleted: ['已删除', 'pill-muted'],
    unknown: ['未知', 'pill-muted'],
  };

  const VIEW_META = {
    dashboard: ['概览', 'GPU、实例与主机资源实时状态'],
    instances: ['实例', '创建、启停、资源限制与客户备注'],
    workspaces: ['工作区', '所有用户工作区状态、容量与删除管理'],
    gpu: ['GPU 拓扑', 'NVLink 互联、显存与进程分配'],
    stress: ['压力测试', '手动开关 GPU 满载压测，查看负载与温度曲线'],
    usage: ['GPU 用量', '按日期统计实例 GPU 用时、运行占比与 GPU 平均利用率'],
    rentals: ['出租记录', '出租历史与按天折算的估算收益'],
    images: ['镜像', '拉取镜像，构建带 SSH / Jupyter 的租户基础镜像'],
    system: ['系统', '主机、磁盘、Docker 与服务运行状态'],
    settings: ['设置', '面板信息、连接地址与管理员密码'],
  };

  const ICONS = {
    plus: '<path d="M12 5v14M5 12h14"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
    play: '<path d="m8 5 11 7-11 7V5Z"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    restart: '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/>',
    trash: '<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 14h10l1-14"/><path d="M9 7V4h6v3"/>',
    eye: '<path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/>',
    eyeOff: '<path d="m3 3 18 18"/><path d="M10.6 10.6a2 2 0 0 0 2.8 2.8"/><path d="M9.9 5.2A10.5 10.5 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.2"/><path d="M6.6 6.6C3.6 8.7 2 12 2 12s3.5 7 10 7a10.8 10.8 0 0 0 4.2-.8"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 9-9M17 3l4 4M15 5l4 4"/>',
    terminal: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m7 9 3 3-3 3M13 15h4"/>',
    server: '<rect x="3" y="4" width="18" height="6" rx="2"/><rect x="3" y="14" width="18" height="6" rx="2"/><path d="M7 7h.01M7 17h.01"/>',
    gpu: '<rect x="7" y="7" width="10" height="10" rx="2"/><path d="M9 3v4M15 3v4M9 17v4M15 17v4M3 9h4M3 15h4M17 9h4M17 15h4"/>',
    cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>',
    memory: '<path d="M4 7h16v10H4z"/><path d="M8 7V4M12 7V4M16 7V4M8 17v3M12 17v3M16 17v3"/>',
    disk: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-6 8-6s8 2 8 6"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    link: '<path d="M10 13a5 5 0 0 0 7.1 0l2-2a5 5 0 0 0-7.1-7.1l-1.2 1.2"/><path d="M14 11a5 5 0 0 0-7.1 0l-2 2a5 5 0 0 0 7.1 7.1l1.2-1.2"/>',
    warning: '<path d="M12 3 2 21h20L12 3Z"/><path d="M12 9v5M12 17h.01"/>',
    check: '<path d="m5 13 4 4L19 7"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
    chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    layers: '<path d="M12 3 3 7.5 12 12l9-4.5L12 3Z"/><path d="m3 12 9 4.5 9-4.5"/><path d="m3 16.5 9 4.5 9-4.5"/>',
    activity: '<path d="M3 12h4l2.5-7 5 14 2.5-7H21"/>',
    settings: '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2"/><circle cx="15" cy="12" r="2"/><circle cx="8" cy="18" r="2"/>',
    shield: '<path d="M12 3 5 6v6c0 5 3.5 8 7 9 3.5-1 7-4 7-9V6l-7-3Z"/><path d="m9 12 2 2 4-4"/>',
    database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    box: '<path d="m21 8-9-5-9 5 9 5 9-5Z"/><path d="M3 8v8l9 5 9-5V8"/><path d="M12 13v8"/>',
    wifi: '<path d="M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19h.01"/>',
    download: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M4 21h16"/>',
    upload: '<path d="M12 21V9"/><path d="m7 14 5-5 5 5"/><path d="M4 3h16"/>',
    zap: '<path d="m13 2-9 12h7l-1 8 9-12h-7l1-8Z"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    dot: '<circle cx="12" cy="12" r="3"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  };

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  function icon(name, className = '') {
    const paths = ICONS[name] || ICONS.dot;
    return `<svg class="${className}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    }[char]));
  }

  function escapeAttr(value) {
    return escapeHtml(value).replace(/`/g, '&#96;');
  }

  function fmtBytes(bytes, digits = 1) {
    const value = Number(bytes);
    if (!Number.isFinite(value)) return '—';
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let number = Math.abs(value);
    let index = 0;
    while (number >= 1024 && index < units.length - 1) {
      number /= 1024;
      index += 1;
    }
    return `${number.toFixed(index === 0 ? 0 : digits)} ${units[index]}`;
  }

  function fmtMB(mb, digits = 1) {
    const value = Number(mb);
    if (!Number.isFinite(value)) return '—';
    return fmtBytes(value * MIB, digits);
  }

  function fmtGB(bytes, digits = 1) {
    const value = Number(bytes);
    if (!Number.isFinite(value)) return '—';
    return `${(value / GIB).toFixed(digits)} GB`;
  }

  function fmtPct(value, digits = 0) {
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    return `${number.toFixed(digits)}%`;
  }

  function fmtNum(value, digits = 0) {
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    return number.toFixed(digits);
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function percent(value, max) {
    const numerator = Number(value) || 0;
    const denominator = Number(max) || 0;
    if (denominator <= 0) return 0;
    return clamp((numerator / denominator) * 100, 0, 100);
  }

  // Docker reports CPU percentages where 100% == one logical CPU/thread.
  // Normalize against the instance's allocated threads so a 16-core
  // (32-thread) instance shows 0-100% of its own CPU quota.
  function cpuUsagePct(instance) {
    const raw = Number(instance?.stats?.cpu_percent) || 0;
    const perCore = Number(state.overview?.meta?.cpu_threads_per_core || 2);
    const threads =
      Number(instance?.cpu_threads) ||
      Number(instance?.cpu_cores || 0) * perCore;
    if (!threads) return clamp(raw, 0, 100);
    return clamp(raw / threads, 0, 100);
  }

  function relativeTime(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    const seconds = Math.floor((Date.now() - date.getTime()) / 1000);
    if (seconds < 45) return '刚刚';
    if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
    return `${Math.floor(seconds / 86400)} 天前`;
  }

  function formatDate(value) {
    if (!value) return '—';
    const raw = String(value).slice(0, 10);
    return raw || '—';
  }

  function formatDateTime(value) {
    if (!value) return '—';
    const raw = String(value);
    if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) return `${raw} 23:59`;
    return raw.replace('T', ' ').slice(0, 16);
  }

  function toDateTimeInput(value) {
    if (!value) return '';
    const raw = String(value);
    if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) return `${raw}T23:59`;
    return raw.replace(' ', 'T').slice(0, 16);
  }

  function localDateTimeInput(date) {
    const pad = (n) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function formatUptime(seconds) {
    const value = Number(seconds) || 0;
    const days = Math.floor(value / 86400);
    const hours = Math.floor((value % 86400) / 3600);
    const minutes = Math.floor((value % 3600) / 60);
    if (days) return `${days} 天 ${hours} 小时`;
    if (hours) return `${hours} 小时 ${minutes} 分钟`;
    return `${minutes} 分钟`;
  }

  function expiryPill(days, expired = false) {
    if (expired || (days !== null && days !== undefined && days < 0)) return '<span class="pill pill-danger"><span class="dot"></span>已到期</span>';
    if (days === null || days === undefined) return '<span class="pill pill-muted">未设置</span>';
    if (days <= 3) return `<span class="pill pill-warning"><span class="dot"></span>剩 ${days} 天</span>`;
    return `<span class="pill pill-muted">剩 ${days} 天</span>`;
  }

  function statusPill(status) {
    const meta = STATUS_META[status] || [status || '未知', 'pill-muted'];
    return `<span class="pill ${meta[1]}"><span class="dot"></span>${escapeHtml(meta[0])}</span>`;
  }

  function healthPill(health) {
    if (health === 'healthy') return '<span class="pill pill-success"><span class="dot"></span>健康</span>';
    if (health === 'unhealthy') return '<span class="pill pill-danger"><span class="dot"></span>不健康</span>';
    if (health === 'starting') return '<span class="pill pill-warning"><span class="dot"></span>启动中</span>';
    return '<span class="pill pill-muted">—</span>';
  }

  function progressBar(value, max, variant = '') {
    const pct = percent(value, max);
    return `<div class="progress ${variant}"><span style="width:${pct.toFixed(1)}%"></span></div>`;
  }

  function gpuChips(instance) {
    const ids = (instance.gpu_ids || []).map(Number);
    if (!ids.length) return '<span class="gpu-chip plain">CPU only</span>';
    let html = ids.map((id) => `<span class="gpu-chip">GPU${id}</span>`).join('');
    const links = instance.gpu_links || [];
    const nv = links.filter((link) => link.nvlink);
    if (ids.length === 1) return html;
    if (nv.length) {
      html += `<span class="link-chip">NV${Math.max(...nv.map((link) => link.nvlinks))}</span>`;
    } else {
      html += '<span class="link-chip warn">PCIe</span>';
    }
    return html;
  }

  function gpuLinkSummary(ids) {
    if (!ids.length) return '<div class="link-summary">未选择 GPU，将创建 CPU-only 实例。</div>';
    if (ids.length === 1) return `<div class="link-summary">单卡实例：GPU${ids[0]}，无跨卡互联。</div>`;
    const topology = state.overview?.topology || {};
    const links = topology.links || [];
    const rows = [];
    let hasNv = false;
    for (let i = 0; i < ids.length; i += 1) {
      for (let j = i + 1; j < ids.length; j += 1) {
        const a = Math.min(ids[i], ids[j]);
        const b = Math.max(ids[i], ids[j]);
        const link = links.find((item) => item.a === a && item.b === b);
        const type = link ? link.type : '?';
        if (link && link.nvlink) hasNv = true;
        rows.push(
          `<div class="link-line">${link && link.nvlink
            ? `<span class="link-chip">NVLink x${link.nvlinks}</span>`
            : `<span class="link-chip pcie">PCIe</span>`} GPU${a} ↔ GPU${b} <span class="muted">${escapeHtml(link ? link.label : type)}</span></div>`,
        );
      }
    }
    if (!hasNv) {
      rows.push('<div class="link-line text-warning">所选 GPU 之间没有 NVLink，跨卡通信会走 PCIe / NUMA，训练性能可能受影响。</div>');
    }
    return `<div class="link-summary">${rows.join('')}</div>`;
  }

  async function api(path, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const headers = { Accept: 'application/json', ...(options.headers || {}) };
    let body = options.body;
    if (body && !(body instanceof FormData) && typeof body !== 'string') {
      body = JSON.stringify(body);
    }
    if (body && !(body instanceof FormData)) headers['Content-Type'] = 'application/json';
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) headers['X-CSRF-Token'] = state.csrf;
    const response = await fetch(path, {
      ...options,
      method,
      headers,
      body,
      credentials: 'same-origin',
    });
    const text = await response.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text || `HTTP ${response.status}` };
    }
    if (!response.ok) {
      if (response.status === 401) {
        window.location.href = '/login';
      }
      let detail = data?.detail ?? `HTTP ${response.status}`;
      if (Array.isArray(detail)) {
        detail = detail.map((item) => item.msg || JSON.stringify(item)).join('；');
      }
      throw new Error(String(detail));
    }
    return data;
  }

  function toast(message, type = 'info', timeout = 4200) {
    const root = $('#toast-root');
    if (!root) return;
    const element = document.createElement('div');
    element.className = `toast ${type}`;
    element.innerHTML = `<span class="toast-dot"></span><div>${escapeHtml(message)}</div>`;
    root.appendChild(element);
    window.setTimeout(() => {
      element.classList.add('is-leaving');
      window.setTimeout(() => element.remove(), 220);
    }, timeout);
  }

  function setLive(ok) {
    const badge = $('#live-badge');
    const text = $('#live-text');
    if (!badge || !text) return;
    badge.classList.toggle('is-offline', !ok);
    text.textContent = ok ? '实时' : '连接中断';
  }

  function updateSidebarStatus() {
    const overview = state.overview;
    if (!overview) return;
    const docker = overview.docker || {};
    const dot = $('#sidebar-docker-dot');
    const label = $('#sidebar-docker');
    if (dot) {
      dot.className = `status-dot ${docker.ok ? 'ok' : 'bad'}`;
    }
    if (label) {
      label.textContent = docker.ok ? 'Docker 已连接' : 'Docker 不可用';
    }
    const host = $('#sidebar-host');
    if (host && overview.host?.hostname) {
      host.textContent = overview.host.hostname;
    }
  }

  function copyText(text) {
    const value = String(text ?? '');
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(value).then(
        () => toast('已复制到剪贴板', 'success', 1800),
        () => fallbackCopy(value),
      );
    } else {
      fallbackCopy(value);
    }
  }

  function fallbackCopy(value) {
    try {
      const area = document.createElement('textarea');
      area.value = value;
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.focus();
      area.select();
      document.execCommand('copy');
      area.remove();
      toast('已复制到剪贴板', 'success', 1800);
    } catch {
      toast('复制失败，请手动选择文本', 'error');
    }
  }

  function parseEnv(text) {
    const result = {};
    String(text || '').split('\n').forEach((line) => {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith('#')) return;
      const index = trimmed.indexOf('=');
      if (index <= 0) return;
      const key = trimmed.slice(0, index).trim();
      const value = trimmed.slice(index + 1).trim();
      if (key) result[key] = value;
    });
    return result;
  }

  function selectedGpuIds() {
    return $$('#gpu-options input[name="gpu"]:checked').map((input) => Number(input.value)).sort((a, b) => a - b);
  }

  function updateGpuSelection() {
    $$('#gpu-options .gpu-option').forEach((option) => {
      const input = $('input', option);
      option.classList.toggle('is-selected', Boolean(input?.checked));
    });
    const summary = $('#gpu-link-summary');
    if (summary) summary.outerHTML = gpuLinkSummary(selectedGpuIds()).replace('class="link-summary"', 'id="gpu-link-summary" class="link-summary"');
  }

  // ------------------------------------------------------------------
  // Render: shared pieces
  // ------------------------------------------------------------------
  function applyReadOnlyMeta(data) {
    const readOnly = Boolean(data?.meta?.read_only_ui);
    state.readOnly = readOnly;
    document.body.classList.toggle('node-readonly', readOnly);
    const createButton = $('#create-btn');
    if (createButton) createButton.hidden = readOnly;
  }

  function renderAlerts(alerts) {
    if (!alerts || !alerts.length) return '';
    return alerts.map((alert) => `
      <div class="alert alert-${alert.level === 'critical' ? 'danger' : 'warning'}">
        <span class="alert-dot"></span>
        <div class="alert-body">
          <strong>${escapeHtml(alert.title)}</strong>
          <div class="alert-detail">${escapeHtml(alert.detail)}</div>
        </div>
      </div>
    `).join('');
  }

  function renderEvents(events) {
    if (!events || !events.length) {
      return '<div class="empty-state"><div class="empty-icon">' + icon('clock') + '</div><p>暂无事件记录</p></div>';
    }
    const iconMap = {
      '创建实例': 'plus',
      '启动实例': 'play',
      '停止实例': 'stop',
      '重启实例': 'restart',
      '删除实例': 'trash',
      '编辑实例': 'settings',
      '重置密码': 'key',
      '登录成功': 'shield',
      '登录失败': 'warning',
      '退出登录': 'arrow',
      '状态变更': 'activity',
      '到期自动停止': 'clock',
      '创建备份': 'download',
      '修改设置': 'settings',
      '修改管理员密码': 'key',
    };
    return `<div class="event-list">${events.map((event) => `
      <div class="event-item">
        <span class="event-icon">${icon(iconMap[event.action] || 'activity')}</span>
        <div class="event-body">
          <strong>${escapeHtml(event.action)}</strong>
          <span>${escapeHtml(event.detail || '')}</span>
        </div>
        <span class="event-time">${escapeHtml(relativeTime(event.created_at))}</span>
      </div>
    `).join('')}</div>`;
  }

  function topologyPositions(count) {
    if (count <= 1) return [[280, 155]];
    if (count === 2) return [[160, 155], [400, 155]];
    if (count === 3) return [[150, 90], [410, 90], [280, 240]];
    if (count === 4) return [[150, 90], [410, 90], [150, 230], [410, 230]];
    const cols = Math.ceil(Math.sqrt(count));
    const rows = Math.ceil(count / cols);
    const result = [];
    for (let index = 0; index < count; index += 1) {
      const col = index % cols;
      const row = Math.floor(index / cols);
      result.push([100 + col * (360 / Math.max(1, cols - 1)), 70 + row * (200 / Math.max(1, rows - 1))]);
    }
    return result;
  }

  function topologySvg(gpus, topology) {
    const gpuList = gpus || [];
    if (!gpuList.length) {
      return '<div class="empty-state"><p>未检测到 GPU</p></div>';
    }
    const positions = topologyPositions(gpuList.length);
    const positionById = {};
    gpuList.forEach((gpu, index) => {
      positionById[gpu.index] = positions[index] || [280, 155];
    });
    const links = topology?.links || [];
    const edgeMarkup = links.map((link) => {
      const from = positionById[link.a];
      const to = positionById[link.b];
      if (!from || !to || link.type === 'X') return '';
      const midX = (from[0] + to[0]) / 2;
      const midY = (from[1] + to[1]) / 2;
      const cls = link.nvlink ? 'nvlink' : 'pcie';
      const label = link.nvlink ? `NV${link.nvlinks}` : link.type;
      return `
        <line class="topo-link ${cls}" x1="${from[0]}" y1="${from[1]}" x2="${to[0]}" y2="${to[1]}"></line>
        <text class="topo-link-label ${cls}" x="${midX}" y="${midY - 5}">${escapeHtml(label)}</text>
      `;
    }).join('');
    const nodeMarkup = gpuList.map((gpu) => {
      const [x, y] = positionById[gpu.index];
      const used = (gpu.allocations || []).length > 0;
      const external = (gpu.external_processes || []).length > 0;
      const cls = external ? 'is-external' : used ? 'is-used' : '';
      const memory = gpu.memory_total_mb ? `${Math.round(gpu.memory_total_mb / 1024)}G` : '';
      const title = [
        gpu.name || `GPU${gpu.index}`,
        used ? `实例: ${(gpu.allocations || []).map((item) => item.name).join(', ')}` : '空闲',
        external ? '有外部进程' : '',
      ].filter(Boolean).join(' | ');
      return `
        <g class="topo-node ${cls}">
          <title>${escapeHtml(title)}</title>
          <circle cx="${x}" cy="${y}" r="38"></circle>
          <text x="${x}" y="${y - 2}">GPU${gpu.index}</text>
          <text class="sub" x="${x}" y="${y + 14}">${escapeHtml(memory)}</text>
        </g>
      `;
    }).join('');
    return `
      <svg class="topology-svg" viewBox="0 0 560 320" role="img" aria-label="GPU NVLink topology">
        ${edgeMarkup}
        ${nodeMarkup}
      </svg>
    `;
  }

  function topologyLegend() {
    return `
      <div class="legend">
        <span class="legend-item"><i class="legend-line nvlink"></i>NVLink</span>
        <span class="legend-item"><i class="legend-line pcie"></i>PCIe / NUMA</span>
        <span class="legend-item"><span class="status-dot ok"></span>已分配</span>
        <span class="legend-item"><span class="status-dot warn"></span>外部占用</span>
      </div>
    `;
  }

  function topologyMatrix(topology) {
    const matrix = topology?.matrix || [];
    if (!matrix.length) return '<div class="empty-state"><p>没有可用的 NVLink 拓扑信息</p></div>';
    const count = matrix.length;
    let html = '<table class="topo-matrix"><thead><tr><th></th>';
    for (let index = 0; index < count; index += 1) html += `<th>GPU${index}</th>`;
    html += '</tr></thead><tbody>';
    for (let row = 0; row < count; row += 1) {
      html += `<tr><th>GPU${row}</th>`;
      for (let col = 0; col < count; col += 1) {
        const raw = matrix[row]?.[col] || '?';
        const cls = row === col ? 'self' : raw.startsWith('NV') ? 'nvlink' : 'pcie';
        html += `<td class="${cls}">${escapeHtml(raw)}</td>`;
      }
      html += '</tr>';
    }
    html += '</tbody></table>';
    return html;
  }

  function gpuStatus(gpu) {
    if ((gpu.external_processes || []).length) return '<span class="pill pill-warning"><span class="dot"></span>外部占用</span>';
    const allocations = gpu.allocations || [];
    const active = allocations.some((item) =>
      ['running', 'restarting', 'starting', 'creating', 'paused'].includes(String(item.status || '')),
    );
    if (active) return '<span class="pill pill-purple"><span class="dot"></span>已分配</span>';
    if ((gpu.stress_processes || []).length) return '<span class="pill pill-info"><span class="dot"></span>压力测试</span>';
    if ((gpu.idle_processes || []).length) return '<span class="pill pill-info"><span class="dot"></span>空闲任务</span>';
    if (allocations.length) return '<span class="pill pill-muted"><span class="dot"></span>实例已停止</span>';
    return '<span class="pill pill-success"><span class="dot"></span>空闲</span>';
  }

  function idleStatusPill(status) {
    const meta = {
      running: ['运行中', 'pill-success'],
      starting: ['启动中', 'pill-info'],
      stopped: ['已停止', 'pill-muted'],
      disabled: ['未启用', 'pill-muted'],
      reserved: ['GPU 已租用', 'pill-purple'],
      blocked: ['被外部进程阻止', 'pill-warning'],
      error: ['错误', 'pill-danger'],
    }[status] || [status || '未知', 'pill-muted'];
    return `<span class="pill ${meta[1]}"><span class="dot"></span>${escapeHtml(meta[0])}</span>`;
  }

  function gpuNvlinkChips(gpuIndex) {
    const links = (state.overview?.topology?.links || []).filter(
      (link) => link.nvlink && (link.a === gpuIndex || link.b === gpuIndex),
    );
    if (!links.length) return '<span class="pill pill-muted">无 NVLink</span>';
    return links
      .map((link) => `<span class="link-chip">NV${link.nvlinks} ↔ GPU${link.a === gpuIndex ? link.b : link.a}</span>`)
      .join(' ');
  }

  function renderGpuCards(gpus) {
    if (!gpus || !gpus.length) {
      return '<div class="empty-state"><div class="empty-icon">' + icon('gpu') + '</div><h3>未检测到 GPU</h3><p>检查 NVIDIA 驱动与 NVML 状态。</p></div>';
    }
    return gpus.map((gpu) => {
      const memPct = percent(gpu.memory_used_mb, gpu.memory_total_mb);
      const util = Number(gpu.util) || 0;
      const allocations = gpu.allocations || [];
      const external = gpu.external_processes || [];
      const classes = ['gpu-card'];
      if (allocations.length) classes.push('is-busy');
      if (external.length) classes.push('is-external');
      return `
        <article class="${classes.join(' ')}">
          <div class="gpu-card-head">
            <div>
              <div class="gpu-index"><span class="dot"></span>GPU ${gpu.index}</div>
              <div class="gpu-name">${escapeHtml(gpu.name || 'NVIDIA GPU')}</div>
              <div class="gpu-meta">${escapeHtml(gpu.pci_bus || '')} · ${gpu.memory_total_mb ? Math.round(gpu.memory_total_mb / 1024) : '?'}GB</div>
            </div>
            ${gpuStatus(gpu)}
          </div>
          <div class="gpu-util-row">
            <div class="gpu-util">${fmtPct(util)}<span> 利用率</span></div>
            <div class="small muted">${fmtPct(memPct)} 显存</div>
          </div>
          <div class="progress violet"><span style="width:${memPct.toFixed(1)}%"></span></div>
          <div class="gpu-stat-line"><span>显存</span><strong>${fmtMB(gpu.memory_used_mb)} / ${fmtMB(gpu.memory_total_mb)}</strong></div>
          <div class="gpu-stat-line"><span>温度 / 功耗</span><strong>${gpu.temp ?? '—'}°C / ${gpu.power_w ?? '—'}W</strong></div>
          <div class="gpu-stat-line"><span>风扇 / 上限</span><strong>${gpu.fan == null ? 'N/A' : gpu.fan + '%'} / ${gpu.power_limit_w ?? '—'}W</strong></div>
          <div class="gpu-chips-row">
            ${gpuNvlinkChips(gpu.index)}
          </div>
          <div class="gpu-alloc">
            ${allocations.length
              ? `实例：${allocations.map((item) => `<strong>${escapeHtml(item.name)}</strong>`).join('、')}`
              : '<span class="text-success">空闲，可分配</span>'}
            ${external.length ? `<div class="external">外部进程：${external.map((proc) => `PID ${proc.pid}`).join('、')}</div>` : ''}
            ${(gpu.stress_processes || []).length ? '<div class="external">GPU 压测运行中</div>' : ''}
            ${gpu.power_min_w ? `<div style="margin-top:8px"><button class="btn btn-sm" data-action="edit-power" data-id="${gpu.index}">${icon('zap')}功耗 ${gpu.power_limit_w ?? '—'}W</button></div>` : ''}
          </div>
        </article>
      `;
    }).join('');
  }

  function kpiCard({ label, value, sub, iconName, color, background, progress, variant = '' }) {
    return `
      <article class="kpi" style="--kpi-glow:${background};--kpi-bg:${background};--kpi-color:${color}">
        <div class="kpi-top">
          <span class="kpi-label">${escapeHtml(label)}</span>
          <span class="kpi-icon">${icon(iconName)}</span>
        </div>
        <div class="kpi-value">${value}</div>
        <div class="kpi-sub"><span>${sub}</span><span>${progress.label || ''}</span></div>
        <div class="kpi-progress">${progressBar(progress.value, progress.max, variant)}</div>
      </article>
    `;
  }

  function kpiGrid(overview) {
    const cap = overview.capacity || {};
    const nowCap = overview.capacity_now || {};
    const gpuTotal = cap.gpu_total || 0;
    const gpuUsed = cap.gpu_used || 0;
    const dataDisk = (overview.host?.disks || []).find((disk) => disk.path === overview.meta?.data_root);
    const diskTotal = dataDisk ? dataDisk.total / GIB : 0;
    const diskCapacity = Number(
      nowCap.disk_workspace_capacity_gb ?? Math.max(0, diskTotal - (cap.disk_reserve_gb || 0)),
    );
    const diskAllocated = Number(nowCap.disk_allocated_gb ?? cap.disk_allocated_gb ?? 0);
    const pools = nowCap.pools || [];
    const poolSummary = pools
      .map((pool) => `${pool.name} 剩 ${Math.round(Number(pool.remaining_gb || 0))} GB`)
      .join(' · ');
    const diskSub = poolSummary || `数据盘剩余 ${dataDisk ? fmtBytes(dataDisk.free) : '未挂载'}`;
    return [
      kpiCard({
        label: 'GPU 使用',
        value: `${gpuUsed}<small> / ${gpuTotal} 张</small>`,
        sub: `空闲 ${Math.max(0, gpuTotal - gpuUsed)} 张 · ${overview.topology?.nvlink_pairs?.length || 0} 组 NVLink`,
        iconName: 'gpu',
        color: 'var(--violet)',
        background: 'var(--violet-soft)',
        progress: { value: gpuUsed, max: gpuTotal, label: gpuTotal ? `${fmtPct(percent(gpuUsed, gpuTotal))}` : '—' },
      }),
      kpiCard({
        label: 'CPU 分配',
        value: `${fmtNum(cap.cpu_allocated, 0)}<small> / ${fmtNum(cap.cpu_capacity, 0)} 核</small>`,
        sub: `${overview.meta?.cpu_sockets ? `${overview.meta.cpu_sockets} 路 · ` : ''}物理核心 · 共 ${cap.cpu_threads_total || 0} 线程 · 预留 ${cap.cpu_reserve || 0} 核`,
        iconName: 'cpu',
        color: 'var(--accent)',
        background: 'var(--accent-soft)',
        progress: { value: cap.cpu_allocated, max: cap.cpu_capacity, label: fmtPct(percent(cap.cpu_allocated, cap.cpu_capacity)) },
      }),
      kpiCard({
        label: '内存分配',
        value: `${cap.mem_allocated_gb || 0}<small> / ${cap.mem_capacity_gb || 0} GB</small>`,
        sub: `系统预留 ${cap.mem_reserve_gb || 0} GB`,
        iconName: 'memory',
        color: '#60a5fa',
        background: 'var(--blue-soft)',
        progress: { value: cap.mem_allocated_gb, max: cap.mem_capacity_gb, label: fmtPct(percent(cap.mem_allocated_gb, cap.mem_capacity_gb)) },
      }),
      kpiCard({
        label: '存储配额',
        value: `${diskAllocated}<small> / ${Math.round(diskCapacity)} GB</small>`,
        sub: diskSub,
        iconName: 'disk',
        color: '#34d399',
        background: 'var(--success-soft)',
        progress: { value: diskAllocated, max: diskCapacity, label: fmtPct(percent(diskAllocated, diskCapacity)) },
        variant: 'success',
      }),
    ].join('');
  }

  function instanceRow(item, compact = false) {
    const actions = [];
    actions.push(`<button class="icon-btn subtle" data-action="view-instance" data-id="${item.id}" title="查看详情">${icon('eye')}</button>`);
    if (item.status === 'running') {
      actions.push(`<button class="icon-btn subtle" data-action="stop-instance" data-id="${item.id}" title="停止">${icon('stop')}</button>`);
      actions.push(`<button class="icon-btn subtle" data-action="restart-instance" data-id="${item.id}" title="重启">${icon('restart')}</button>`);
    } else if (item.status !== 'missing' && item.status !== 'creating') {
      actions.push(`<button class="icon-btn subtle" data-action="start-instance" data-id="${item.id}" title="启动">${icon('play')}</button>`);
      actions.push(`<button class="icon-btn subtle" data-action="restart-instance" data-id="${item.id}" title="重启">${icon('restart')}</button>`);
    }
    actions.push(`<button class="icon-btn subtle danger" data-action="delete-instance" data-id="${item.id}" title="删除">${icon('trash')}</button>`);
    const diskUsed = item.disk?.used_bytes || 0;
    const diskLimit = (item.disk_gb || 0) * GIB;
    const diskPct = item.disk?.used_pct ?? percent(diskUsed, diskLimit);
    const cpuPhysical = Number(item.cpu_physical ?? item.cpu_cores ?? 0);
    const cpuThreads = Number(item.cpu_threads || item.cpu_cores || 0);
    const cpuLabel = item.cpu_legacy
      ? `${fmtNum(cpuThreads, 0)} 线程（兼容模式）`
      : `${fmtNum(cpuPhysical, 0)} 核 / ${fmtNum(cpuThreads, 0)} 线程`;
    return `
      <tr>
        <td>
          <div class="cell-main">
            <button class="linklike" data-action="view-instance" data-id="${item.id}">${escapeHtml(item.name)}</button>
            <span>${escapeHtml(item.customer_name || '')}${item.customer_contact ? ' · ' + escapeHtml(item.customer_contact) : ''}</span>
          </div>
        </td>
        <td>${statusPill(item.status)}${item.status_detail ? `<div class="tiny muted mt-4">${escapeHtml(item.status_detail)}</div>` : ''}</td>
        <td><div class="gpu-chips">${gpuChips(item)}</div></td>
        <td>
          <div class="cell-main">
            <strong>${cpuLabel} · ${item.memory_gb} GB</strong>
            <span>${fmtPct(cpuUsagePct(item))} CPU 配额 · ${fmtGB(item.stats?.mem_used || 0)} 已用${item.cpu_legacy ? ' · 兼容模式' : ''}</span>
          </div>
        </td>
        <td>
          <div class="cell-main">
            <strong>${fmtGB(diskUsed)} / ${item.disk_gb} GB</strong>
            <div style="width:110px;margin-top:3px">${progressBar(diskUsed, diskLimit, diskPct > 90 ? 'danger' : 'success')}</div>
          </div>
        </td>
        <td>
          <div class="cell-main">
            <span>SSH <span class="inline-code">${item.ssh_port}</span></span>
            <span>Jupyter <span class="inline-code">${item.jupyter_port}</span></span>
          </div>
        </td>
        <td><button type="button" class="linklike" data-action="edit-expiry" data-id="${item.id}" title="点击调整到期时间">${escapeHtml(formatDateTime(item.expires_at))} ${expiryPill(item.days_left, item.expired)}</button></td>
        <td class="actions"><div class="table-actions">${actions.join('')}</div></td>
      </tr>
    `;
  }

  function emptyRow(colspan, title, detail, action = 'create') {
    return `<tr><td colspan="${colspan}"><div class="table-empty"><div class="empty-icon">${icon('server')}</div><h3>${escapeHtml(title)}</h3><p>${escapeHtml(detail)}</p><div class="mt-12"><button class="btn btn-primary btn-sm" data-action="${action}">${icon('plus')}新建实例</button></div></div></td></tr>`;
  }

  // ------------------------------------------------------------------
  // Views
  // ------------------------------------------------------------------
  function renderDashboard() {
    const overview = state.overview;
    const root = $('#view-root');
    if (!overview) return;
    root.innerHTML = `
      <div id="kpi-grid" class="kpi-grid">${kpiGrid(overview)}</div>
      <div id="alerts" class="mt-16">${renderAlerts(overview.alerts)}</div>

      <section class="card section-gap">
        <div class="card-header">
          <div>
            <h2>GPU 实时状态</h2>
            <p>GPU 型号 · NVLink 拓扑与租户分配</p>
          </div>
          <div class="card-actions">
            <span class="pill pill-purple">${overview.topology?.nvlink_pairs?.length || 0} 组 NVLink</span>
            <button class="btn btn-sm" data-view="gpu">查看拓扑 ${icon('arrow')}</button>
          </div>
        </div>
        <div class="card-body">
          <div class="gpu-grid" id="gpu-grid">${renderGpuCards(overview.gpus)}</div>
        </div>
      </section>

      <div class="chart-grid section-gap">
        <section class="card chart-card">
          <div class="card-header">
            <div><h2>GPU 利用率趋势</h2><p>最近 1 小时</p></div>
            <span class="pill pill-muted">每 30 秒采样</span>
          </div>
          <div class="card-body">
            <div class="chart-box"><canvas id="chart-gpu"></canvas></div>
            <div id="chart-gpu-empty" class="chart-empty hidden">暂无历史数据，稍后自动生成</div>
            <div class="chart-legend" id="chart-gpu-legend"></div>
          </div>
        </section>
        <section class="card chart-card">
          <div class="card-header">
            <div><h2>主机 CPU / 内存</h2><p>最近 1 小时</p></div>
            <span class="pill pill-muted">${overview.host?.cpu_count || 0} 线程</span>
          </div>
          <div class="card-body">
            <div class="chart-box"><canvas id="chart-host"></canvas></div>
            <div id="chart-host-empty" class="chart-empty hidden">暂无历史数据，稍后自动生成</div>
            <div class="chart-legend">
              <span><i style="background:#22d3ee"></i>CPU</span>
              <span><i style="background:#a78bfa"></i>内存</span>
            </div>
          </div>
        </section>
      </div>

      <div class="grid-2 section-gap">
        <section class="card">
          <div class="card-header">
            <div><h2>NVLink 拓扑</h2><p>同一颜色链路代表 NVLink 直连</p></div>
            <span class="pill ${overview.topology?.available ? 'pill-success' : 'pill-warning'}">${overview.topology?.available ? '拓扑正常' : '拓扑不可用'}</span>
          </div>
          <div class="card-body">
            <div id="topology-mini">${topologySvg(overview.gpus, overview.topology)}${topologyLegend()}</div>
          </div>
        </section>
        <section class="card">
          <div class="card-header">
            <div><h2>最近事件</h2><p>实例操作与登录审计</p></div>
            <button class="icon-btn subtle" data-action="refresh" title="刷新">${icon('refresh')}</button>
          </div>
          <div class="card-body" id="events">${renderEvents(overview.events)}</div>
        </section>
      </div>

      <section class="card section-gap">
        <div class="card-header">
          <div><h2>最近实例</h2><p>按创建时间排序</p></div>
          <div class="card-actions">
            <button class="btn btn-sm" data-view="instances">查看全部 ${icon('arrow')}</button>
          </div>
        </div>
        <div class="table-wrap">
          <table class="data">
            <thead><tr><th>实例 / 客户</th><th>状态</th><th>GPU / 互联</th><th>CPU / 内存</th><th>磁盘</th><th>端口</th><th>到期</th><th class="right">操作</th></tr></thead>
            <tbody id="recent-instances">${(overview.instances || []).slice(0, 6).map((item) => instanceRow(item, true)).join('') || emptyRow(8, '还没有实例', '创建第一个 GPU 容器，开始记录客户与资源。')}</tbody>
          </table>
        </div>
      </section>
    `;
    state.renderedView = 'dashboard';
    updateDashboard();
    initCharts();
    loadHistory();
  }

  function updateDashboard() {
    const overview = state.overview;
    if (!overview) return;
    const kpi = $('#kpi-grid');
    if (kpi) kpi.innerHTML = kpiGrid(overview);
    const alerts = $('#alerts');
    if (alerts) alerts.innerHTML = renderAlerts(overview.alerts);
    const gpuGrid = $('#gpu-grid');
    if (gpuGrid) gpuGrid.innerHTML = renderGpuCards(overview.gpus);
    const topology = $('#topology-mini');
    if (topology) topology.innerHTML = topologySvg(overview.gpus, overview.topology) + topologyLegend();
    const events = $('#events');
    if (events) events.innerHTML = renderEvents(overview.events);
    const recent = $('#recent-instances');
    if (recent) {
      recent.innerHTML = (overview.instances || []).slice(0, 6).map((item) => instanceRow(item, true)).join('') || emptyRow(8, '还没有实例', '创建第一个 GPU 容器，开始记录客户与资源。');
    }
    updateSidebarStatus();
    updateCharts();
  }

  function renderInstances() {
    const root = $('#view-root');
    const count = (state.overview?.instances || []).length;
    root.innerHTML = `
      <section class="card">
        <div class="card-header">
          <div><h2>全部实例</h2><p>共 <span id="instance-count">${count}</span> 个实例 · 资源与客户信息集中管理</p></div>
          <div class="card-actions">
            <button class="btn btn-primary btn-sm" data-action="create">${icon('plus')}新建实例</button>
          </div>
        </div>
        <div class="card-body">
          <div class="flex-between gap-12 mb-16" style="flex-wrap:wrap">
            <div class="flex gap-8" style="flex:1;min-width:220px">
              <span class="icon-btn" style="pointer-events:none">${icon('search')}</span>
              <input class="input" id="instance-search" placeholder="搜索实例、客户、备注…" value="${escapeAttr(state.instanceQuery)}" style="max-width:360px">
            </div>
            <select class="input" id="instance-status-filter" style="max-width:170px">
              ${['all', 'running', 'stopped', 'missing', 'expired'].map((value) => `<option value="${value}"${state.instanceStatus === value ? ' selected' : ''}>${({ all: '全部状态', running: '运行中', stopped: '已停止', missing: '容器丢失', expired: '已到期' })[value]}</option>`).join('')}
            </select>
          </div>
          <div class="table-wrap">
            <table class="data">
              <thead><tr><th>实例 / 客户</th><th>状态</th><th>GPU / 互联</th><th>CPU / 内存</th><th>磁盘</th><th>端口</th><th>到期</th><th class="right">操作</th></tr></thead>
              <tbody id="instances-tbody"></tbody>
            </table>
          </div>
        </div>
      </section>
    `;
    state.renderedView = 'instances';
    const search = $('#instance-search');
    if (search) {
      search.addEventListener('input', () => {
        state.instanceQuery = search.value;
        updateInstancesTable();
      });
    }
    const filter = $('#instance-status-filter');
    if (filter) {
      filter.addEventListener('change', () => {
        state.instanceStatus = filter.value;
        updateInstancesTable();
      });
    }
    updateInstancesTable();
    updateSidebarStatus();
  }

  function updateInstancesTable() {
    const body = $('#instances-tbody');
    if (!body) return;
    const query = state.instanceQuery.trim().toLowerCase();
    let instances = state.overview?.instances || [];
    if (query) {
      instances = instances.filter((item) => [item.name, item.customer_name, item.customer_contact, item.notes, item.image]
        .filter(Boolean).join(' ').toLowerCase().includes(query));
    }
    if (state.instanceStatus === 'expired') {
      instances = instances.filter((item) => item.expired);
    } else if (state.instanceStatus !== 'all') {
      instances = instances.filter((item) => item.status === state.instanceStatus);
    }
    const count = $('#instance-count');
    if (count) count.textContent = String((state.overview?.instances || []).length);
    body.innerHTML = instances.length
      ? instances.map((item) => instanceRow(item)).join('')
      : emptyRow(8, query || state.instanceStatus !== 'all' ? '没有匹配的实例' : '还没有实例', query || state.instanceStatus !== 'all' ? '换个关键词或状态筛选试试。' : '创建第一个 GPU 容器，开始记录客户与资源。');
  }

  function workspaceStatusHtml(item) {
    const activeLabels = {
      running: '运行中', stopped: '已停止', creating: '创建中', restarting: '重启中',
      stopping: '停止中', missing: '容器丢失', error: '错误', created: '已创建', paused: '已暂停',
    };
    if (item.status === 'active') {
      const st = item.instance_status || '';
      const label = st ? `使用中 · ${activeLabels[st] || st}` : '使用中';
      const pill = st === 'running' ? 'pill-success' : (st === 'error' || st === 'missing') ? 'pill-danger' : 'pill-purple';
      return `<span class="pill ${pill}"><span class="dot"></span>${escapeHtml(label)}</span>${item.is_reused ? '<div class="tiny muted mt-4">复用已有工作区</div>' : ''}`;
    }
    if (item.status === 'retained') {
      return `<span class="pill pill-warning"><span class="dot"></span>已保留 · 可复用</span>${item.claimed ? '<div class="tiny muted mt-4">存在旧认领记录，删除时会一并清理</div>' : ''}`;
    }
    if (item.status === 'orphan') {
      return '<span class="pill pill-muted"><span class="dot"></span>孤立未登记</span>';
    }
    return '<span class="pill pill-danger"><span class="dot"></span>目录缺失</span>';
  }

  function renderWorkspacesSummary() {
    const summaryEl = $('#workspace-summary');
    if (!summaryEl) return;
    const summary = state.workspaces?.summary || {};
    summaryEl.innerHTML = `
      <span class="pill pill-muted">全部 ${Number(summary.total || 0)}</span>
      <span class="pill pill-purple"><span class="dot"></span>使用中 ${Number(summary.active || 0)}</span>
      <span class="pill pill-warning"><span class="dot"></span>已保留 ${Number(summary.retained || 0)}</span>
      <span class="pill pill-muted"><span class="dot"></span>孤立 ${Number(summary.orphan || 0)}</span>
      <span class="pill pill-danger"><span class="dot"></span>目录缺失 ${Number(summary.missing || 0)}</span>
      <span class="pill pill-muted">占用合计 ${fmtGB(summary.used_bytes || 0)}</span>
    `;
  }

  function renderWorkspacesTable() {
    const container = $('#workspaces-container');
    if (!container) return;
    renderWorkspacesSummary();
    const data = state.workspaces || { workspaces: [] };
    const filter = state.workspaceFilter || 'all';
    const items = (data.workspaces || []).filter((item) => filter === 'all' || item.status === filter);
    if (!items.length) {
      container.innerHTML = `<div class="table-empty"><div class="empty-icon">${icon('database')}</div><strong>${filter === 'all' ? '当前没有工作区目录' : '没有匹配该状态的工作区'}</strong></div>`;
      return;
    }
    const rows = items.map((item) => {
      const usedGb = Number(item.used_gb || 0);
      const quotaGb = Number(item.disk_gb || 0);
      const customer = escapeHtml(item.customer_name || '—');
      const instanceName = escapeHtml(item.instance_name || '—');
      const instanceHtml = item.status === 'active' && item.instance_id
        ? `<button type="button" class="linklike" data-action="view-instance" data-id="${escapeAttr(item.instance_id)}">${instanceName}</button>`
        : instanceName;
      const timeLine = item.status === 'active'
        ? `创建于 ${escapeHtml(formatDate(item.created_at))}`
        : item.deleted_at
          ? `删除于 ${escapeHtml(formatDate(item.deleted_at))}`
          : `创建于 ${escapeHtml(formatDate(item.created_at))}`;
      const deleteButton = item.can_delete
        ? `<button class="btn btn-sm btn-danger" data-action="delete-workspace" data-path="${escapeAttr(item.path)}">${icon('trash')}删除</button>`
        : `<button class="btn btn-sm btn-danger" disabled title="${escapeAttr(item.delete_block_reason || '当前不可删除')}">${icon('trash')}删除</button>`;
      const viewButton = item.status === 'active' && item.instance_id
        ? `<button class="btn btn-sm" data-action="view-instance" data-id="${escapeAttr(item.instance_id)}">查看实例</button>`
        : '';
      const blockNote = !item.can_delete && item.delete_block_reason
        ? `<div class="tiny muted mt-4">${escapeHtml(item.delete_block_reason)}</div>`
        : '';
      const claimedNote = item.claimed && item.claimed_by && item.status !== 'active'
        ? `<div class="tiny muted mt-4">旧认领实例：${escapeHtml(item.claimed_by)}</div>`
        : '';
      return `
        <tr>
          <td>
            <div class="cell-main">
              <strong>${escapeHtml(item.name || '—')}</strong>
              <span class="tiny muted mono" style="word-break:break-all">${escapeHtml(item.path || '')}</span>
            </div>
          </td>
          <td>${workspaceStatusHtml(item)}${blockNote}${claimedNote}</td>
          <td>${escapeHtml(item.storage_pool_name || '—')}</td>
          <td>
            <div class="cell-main">
              <strong>${usedGb.toFixed(2)} GB${quotaGb ? ` / ${quotaGb} GB` : ''}</strong>
              ${quotaGb ? `<div style="width:120px;margin-top:3px">${progressBar(item.used_bytes || 0, quotaGb * GIB, 'success')}</div>` : ''}
            </div>
          </td>
          <td>
            <div class="cell-main">
              <strong>${customer}</strong>
              <span class="tiny muted">实例：${instanceHtml}</span>
              <span class="tiny muted">${timeLine}</span>
            </div>
          </td>
          <td class="actions">
            <div class="table-actions">
              ${viewButton}
              ${deleteButton}
            </div>
          </td>
        </tr>
      `;
    }).join('');
    container.innerHTML = `
      <div class="table-wrap">
        <table class="data">
          <thead>
            <tr>
              <th>工作区</th>
              <th>状态</th>
              <th>存储池</th>
              <th>实际占用 / 配额</th>
              <th>客户 / 实例 / 时间</th>
              <th class="right">操作</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `;
  }

  function renderWorkspaces() {
    const root = $('#view-root');
    if (!root) return;
    const filter = state.workspaceFilter || 'all';
    root.innerHTML = `
      <section class="card">
        <div class="card-header">
          <div><h2>工作区管理</h2><p>所有客户工作区目录（使用中 / 已保留 / 孤立 / 目录缺失），可删除已保留或孤立工作区</p></div>
          <div class="card-actions">
            <select id="workspace-filter" class="input" style="max-width:180px">
              ${[
                ['all', '全部状态'], ['active', '使用中'], ['retained', '已保留'], ['orphan', '孤立未登记'], ['missing', '目录缺失'],
              ].map(([value, label]) => `<option value="${value}"${filter === value ? ' selected' : ''}>${label}</option>`).join('')}
            </select>
            <button class="btn btn-sm" data-action="refresh-workspaces">${icon('refresh')}刷新</button>
          </div>
        </div>
        <div class="card-body">
          <div id="workspace-summary" class="tag-list mb-16"></div>
          <div id="workspaces-container"><div class="loading-state"><span class="spinner"></span><span>正在读取工作区…</span></div></div>
        </div>
      </section>
    `;
    state.renderedView = 'workspaces';
    state.workspaces = null;
    renderWorkspacesSummary();
    loadWorkspaces(true);
  }

  async function loadWorkspaces(force = false) {
    const container = $('#workspaces-container');
    if (!container) return;
    if (!state.workspaces || force) {
      container.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在读取工作区…</span></div>';
      try {
        state.workspaces = await api('/api/workspaces');
      } catch (error) {
        state.workspaces = null;
        container.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>读取工作区失败</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
        return;
      }
    }
    renderWorkspacesTable();
  }

  function openWorkspaceDeleteModal(path) {
    const item = (state.workspaces?.workspaces || []).find((entry) => entry.path === path);
    if (!item) {
      toast('未找到工作区', 'error');
      return;
    }
    if (!item.can_delete) {
      toast(item.delete_block_reason || '该工作区当前不可删除', 'warning');
      return;
    }
    openModal(`
      ${modalHeader('删除工作区', item.name || path)}
      <div class="modal-body">
        <div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>将永久删除该工作区目录和其中所有数据</strong><div class="alert-detail">此操作不可恢复；如果它是保留工作区，删除后也无法再被新实例复用。</div></div></div>
        <dl class="kv-list mt-16">
          <dt>路径</dt><dd class="mono" style="word-break:break-all">${escapeHtml(item.path)}</dd>
          <dt>客户 / 实例</dt><dd>${escapeHtml(item.customer_name || '—')} / ${escapeHtml(item.instance_name || '—')}</dd>
          <dt>状态</dt><dd>${workspaceStatusHtml(item)}</dd>
          <dt>实际占用</dt><dd>${Number(item.used_gb || 0).toFixed(2)} GB</dd>
          <dt>原配额</dt><dd>${item.disk_gb ? `${item.disk_gb} GB` : '—'}</dd>
        </dl>
        <label class="checkbox mt-16"><input type="checkbox" id="workspace-delete-confirm"><span>我确认永久删除该工作区，无法恢复</span></label>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button class="btn btn-danger" data-action="confirm-delete-workspace" data-path="${escapeAttr(item.path)}">${icon('trash')}确认删除</button>
      </div>
    `, { size: 'modal-sm' });
  }

  async function confirmDeleteWorkspace(button) {
    const path = button?.dataset.path || '';
    const checkbox = $('#workspace-delete-confirm');
    if (!path || !checkbox || !checkbox.checked) {
      toast('请先勾选确认永久删除', 'warning');
      return;
    }
    if (button) button.disabled = true;
    try {
      await api(`/api/workspaces?path=${encodeURIComponent(path)}`, { method: 'DELETE' });
      toast('工作区已删除', 'success');
      closeModal();
      state.workspaces = null;
      await loadWorkspaces(true);
      await refreshOverview(true);
    } catch (error) {
      toast(error.message, 'error', 6000);
      if (button) button.disabled = false;
    }
  }

  function renderGpu() {
    const root = $('#view-root');
    const overview = state.overview;
    const driver = overview?.driver || {};
    root.innerHTML = `
      <div class="flex-between gap-12 mb-16" style="flex-wrap:wrap">
        <div class="flex gap-8">
          <span class="pill pill-purple">${overview?.gpus?.length || 0} 张 GPU</span>
          <span class="pill pill-muted">驱动 ${escapeHtml(driver.driver_version || '—')}</span>
          <span class="pill pill-muted">CUDA ${escapeHtml(driver.cuda_version || '—')}</span>
        </div>
        <div class="flex gap-8">
          <button class="btn btn-sm" data-view="dashboard">${icon('chart')}返回概览</button>
          <button class="icon-btn" data-action="refresh" title="刷新">${icon('refresh')}</button>
        </div>
      </div>
      <div id="gpu-dynamic"></div>
    `;
    state.renderedView = 'gpu';
    updateGpuPage();
    updateSidebarStatus();
  }

  function updateGpuPage() {
    const container = $('#gpu-dynamic');
    if (!container || !state.overview) return;
    const overview = state.overview;
    const topology = overview.topology || {};
    const gpus = overview.gpus || [];
    const allocations = gpus.reduce((acc, gpu) => {
      acc[gpu.index] = gpu;
      return acc;
    }, {});
    const pairs = topology.nvlink_pairs || [];
    const processes = [];
    gpus.forEach((gpu) => {
      (gpu.processes || []).forEach((proc) => {
        processes.push({ ...proc, gpu: gpu.index });
      });
    });
    const pairRows = pairs.map((link) => {
      const a = allocations[link.a];
      const b = allocations[link.b];
      return `<span class="pill pill-success"><span class="dot"></span>GPU${link.a} ↔ GPU${link.b} · ${escapeHtml(link.label)}</span>`;
    }).join('') || '<span class="pill pill-warning">未检测到 NVLink 配对</span>';
    const idleRows = (state.overview?.idle || []).map((item) => {
      const assigned = item.assigned_by || [];
      const reserved = item.reserved
        ? `<span class="pill pill-purple">${(item.reserved_by || []).map((ref) => escapeHtml(ref.name)).join('、')}</span>`
        : assigned.length
          ? `<span class="pill pill-muted" title="GPU 仍分配给停止的实例，但不能创建新实例">${assigned.map((ref) => escapeHtml(ref.name)).join('、')} 已停止</span>`
          : '<span class="pill pill-success"><span class="dot"></span>空闲</span>';
      const command = item.command
        ? `<div class="mono truncate" style="max-width:280px">${escapeHtml(item.command)}</div>`
        : '<span class="muted">未配置</span>';
      const image = item.image
        ? `<div class="tiny muted mono truncate" style="max-width:280px">${escapeHtml(item.image)}</div>`
        : '';
      const error = item.last_error
        ? `<div class="tiny text-danger mt-4">${escapeHtml(item.last_error)}</div>`
        : '';
      return `
        <tr>
          <td><strong>GPU${item.gpu_index}</strong><div class="tiny muted">${escapeHtml(item.gpu_name || '')}</div></td>
          <td>${reserved}</td>
          <td>${idleStatusPill(item.status)}${error}</td>
          <td>${image}${command}</td>
          <td>
            <div class="table-actions">
              <button class="btn btn-sm" data-action="config-idle" data-id="${item.gpu_index}">${icon('settings')}配置</button>
              <button class="btn btn-sm" data-action="toggle-idle" data-id="${item.gpu_index}">${item.enabled ? '停用' : '启用'}</button>
              <button class="btn btn-sm" data-action="idle-logs" data-id="${item.gpu_index}">${icon('terminal')}日志</button>
            </div>
          </td>
        </tr>
      `;
    }).join('') || '<tr><td colspan="5"><div class="table-empty">还没有配置空闲任务</div></td></tr>';
    container.innerHTML = `
      <div class="grid-2">
        <section class="card">
          <div class="card-header">
            <div><h2>NVLink 拓扑图</h2><p>绿色实线为 NVLink，虚线为 PCIe / NUMA</p></div>
            <span class="pill ${topology.available ? 'pill-success' : 'pill-warning'}">${topology.available ? 'NVML / topo 正常' : '拓扑不可用'}</span>
          </div>
          <div class="card-body">
            ${topologySvg(gpus, topology)}
            ${topologyLegend()}
            <div class="tag-list mt-12">${pairRows}</div>
          </div>
        </section>
        <section class="card">
          <div class="card-header">
            <div><h2>互联矩阵</h2><p>nvidia-smi topo -m</p></div>
            <span class="pill pill-muted">NV8 = 8 条 NVLink</span>
          </div>
          <div class="card-body">${topologyMatrix(topology)}</div>
        </section>
      </div>

      <section class="card section-gap">
        <div class="card-header"><div><h2>GPU 分配</h2><p>显存、利用率与租户映射</p></div></div>
        <div class="table-wrap">
          <table class="data">
            <thead><tr><th>GPU / NVLink</th><th>状态</th><th>租户实例</th><th>显存</th><th>利用率</th><th>温度 / 功耗</th><th>外部进程</th></tr></thead>
            <tbody>
              ${gpus.map((gpu) => `
                <tr>
                  <td><strong>GPU${gpu.index}</strong><div class="tiny muted">${escapeHtml(gpu.pci_bus || '')}</div><div class="gpu-chips-row" style="margin-top:5px">${gpuNvlinkChips(gpu.index)}</div></td>
                  <td>${gpuStatus(gpu)}</td>
                  <td>${(gpu.allocations || []).length ? (gpu.allocations || []).map((item) => `<span class="pill pill-purple">${escapeHtml(item.name)}</span>`).join(' ') : '<span class="muted">—</span>'}</td>
                  <td><div class="cell-main"><strong>${fmtMB(gpu.memory_used_mb)} / ${fmtMB(gpu.memory_total_mb)}</strong><div style="width:120px;margin-top:3px">${progressBar(gpu.memory_used_mb, gpu.memory_total_mb, 'violet')}</div></div></td>
                  <td>${fmtPct(gpu.util)}</td>
                  <td>
                    ${gpu.temp ?? '—'}°C / ${gpu.power_w ?? '—'}W
                    <div class="tiny muted">上限 ${gpu.power_limit_w ?? '—'}W${gpu.power_min_w ? `（${gpu.power_min_w}-${gpu.power_max_w}W）` : ''}</div>
                    ${gpu.power_min_w ? `<button class="btn btn-sm" data-action="edit-power" data-id="${gpu.index}" style="margin-top:4px">${icon('zap')}调节</button>` : ''}
                  </td>
                  <td>${(gpu.external_processes || []).length ? (gpu.external_processes || []).map((proc) => `<span class="pill pill-warning">PID ${proc.pid}</span>`).join(' ') : '<span class="muted">—</span>'}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      </section>

      <section class="card section-gap">
        <div class="card-header"><div><h2>GPU 进程</h2><p>容器内计算进程与外部占用</p></div></div>
        <div class="table-wrap">
          <table class="data">
            <thead><tr><th>GPU</th><th>PID</th><th>进程</th><th>显存</th><th>归属</th></tr></thead>
            <tbody>
              ${processes.length ? processes.map((proc) => `
                <tr>
                  <td><span class="gpu-chip">GPU${proc.gpu}</span></td>
                  <td class="mono">${proc.pid}</td>
                  <td>${escapeHtml(proc.name || '—')}</td>
                  <td>${fmtMB(proc.used_mb)}</td>
                  <td>${proc.external ? '<span class="pill pill-warning"><span class="dot"></span>外部进程</span>' : proc.stress_gpu != null ? `<span class="pill pill-info"><span class="dot"></span>压力测试 GPU${proc.stress_gpu}</span>` : proc.idle_gpu != null ? `<span class="pill pill-info"><span class="dot"></span>空闲任务 GPU${proc.idle_gpu}</span>` : `<span class="pill pill-success">${escapeHtml(proc.instance_name || proc.instance_id || '租户容器')}</span>`}</td>
                </tr>
              `).join('') : '<tr><td colspan="5"><div class="table-empty">当前没有 GPU 计算进程</div></td></tr>'}
            </tbody>
          </table>
        </div>
      </section>

      <section class="card section-gap">
        <div class="card-header">
          <div><h2>空闲 GPU 任务（可选）</h2><p>默认全部禁用；只有管理员显式启用的 GPU 在没有运行中的租户时会自动运行，租户操作前会自动停止</p></div>
          <div class="flex" style="gap:8px">
            <button class="icon-btn" data-action="refresh" title="刷新">${icon('refresh')}</button>
          </div>
        </div>
        <div class="card-body">
          <div class="alert alert-info mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>通用空闲任务</strong><div class="alert-detail">每个 GPU 可单独填写镜像、启动命令和环境变量；镜像需先在“镜像”页面准备。该功能默认关闭，仅作为可选扩展。</div></div></div>
          <div class="table-wrap">
            <table class="data">
              <thead><tr><th>GPU</th><th>租用状态</th><th>空闲任务</th><th>镜像 / 命令</th><th class="right">操作</th></tr></thead>
              <tbody id="idle-tbody">${idleRows}</tbody>
            </table>
          </div>
        </div>
      </section>
    `;
  }

  // ------------------------------------------------------------------
  // Manual GPU stress test page
  // ------------------------------------------------------------------
  const STRESS_COLORS = ['#22d3ee', '#a78bfa', '#34d399', '#fbbf24', '#60a5fa', '#fb7185', '#e879f9', '#f97316'];

  function stressStatusHtml(item) {
    const meta = {
      running: ['压测运行中', 'pill-success'],
      stopped: ['已关闭', 'pill-muted'],
      reserved: ['租户占用', 'pill-purple'],
      idle: ['空闲任务运行中', 'pill-info'],
      blocked: ['外部进程占用', 'pill-warning'],
      error: ['启动失败', 'pill-danger'],
    }[item.status] || [item.status || '未知', 'pill-muted'];
    return `<span class="pill ${meta[1]}"><span class="dot"></span>${escapeHtml(meta[0])}</span>`;
  }

  function renderStressCards() {
    const grid = $('#stress-grid');
    if (!grid) return;
    const gpus = state.stress?.gpus || [];
    const master = $('#stress-master-toggle');
    const allRunning = gpus.length > 0 && gpus.every((item) => item.running);
    if (master) {
      master.checked = allRunning;
      master.disabled = gpus.length === 0;
      master.closest('label')?.classList.toggle('is-running', allRunning);
    }
    const count = $('#stress-running-count');
    if (count) {
      const running = gpus.filter((item) => item.running).length;
      const eligible = gpus.filter((item) => !item.running && item.can_start).length;
      count.textContent = `运行中 ${running} / ${gpus.length} · 可开启 ${eligible}`;
    }
    if (!gpus.length) {
      grid.innerHTML = '<div class="empty-state"><div class="empty-icon">' + icon('gpu') + '</div><h3>未检测到 GPU</h3><p>检查 NVIDIA 驱动与 NVML 状态。</p></div>';
      return;
    }
    grid.innerHTML = gpus.map((item) => {
      const index = Number(item.gpu_index);
      const disabled = !item.running && !item.can_start;
      const temp = item.temp == null ? '—' : `${item.temp}°C`;
      const util = item.util == null ? '—' : `${item.util}%`;
      const power = item.power_w == null ? '—' : `${Math.round(Number(item.power_w))}W`;
      let note = '';
      if (item.running) {
        note = `${escapeHtml(item.workload || 'PyTorch FP16 GEMM')} · ${escapeHtml(item.container_name || '')}`;
      } else if (item.status === 'reserved') {
        const tenant = (item.tenant || []).map((ref) => ref.name || ref.id).join('、') || '—';
        note = `租户占用：${escapeHtml(tenant)}`;
      } else if (item.status === 'idle') {
        note = '空闲任务运行中，请先在 GPU 拓扑页停止空闲任务';
      } else if (item.status === 'blocked') {
        const pids = (item.external_processes || []).slice(0, 4).map((proc) => `PID ${proc.pid}`).join('、');
        note = `外部进程占用：${escapeHtml(pids || '—')}`;
      } else if (item.error) {
        note = `<span class="stress-error">${escapeHtml(item.error)}</span>`;
      } else {
        note = `${escapeHtml(item.workload || 'PyTorch FP16 GEMM')} · ${escapeHtml(item.image || '')}`;
      }
      const classes = ['stress-card'];
      if (item.running) classes.push('is-running');
      if (disabled) classes.push('is-blocked');
      return `
        <article class="${classes.join(' ')}">
          <div class="stress-card-head">
            <div>
              <div class="gpu-index"><span class="dot"></span>GPU ${index}</div>
              <div class="gpu-name">${escapeHtml(item.gpu_name || 'NVIDIA GPU')}</div>
              <div class="gpu-meta">${escapeHtml(item.pci_bus || '')}</div>
            </div>
            <div class="stress-card-actions">
              <label class="ios-switch ${item.running ? 'is-running' : ''}" title="${escapeAttr(disabled ? (item.blocked_reason || item.error || '当前不可开启') : `GPU${index} 压力测试开关`)}">
                <input type="checkbox" data-stress-toggle="${index}" ${item.running ? 'checked' : ''} ${disabled ? 'disabled' : ''} aria-label="GPU${index} 压力测试开关">
                <span class="ios-slider"></span>
              </label>
              ${stressStatusHtml(item)}
            </div>
          </div>
          <div class="stress-metrics">
            <div class="stress-metric"><span>温度</span><strong>${temp}</strong></div>
            <div class="stress-metric"><span>负载</span><strong>${util}</strong></div>
            <div class="stress-metric"><span>功耗</span><strong>${power}</strong></div>
          </div>
          <div class="stress-note">${note}</div>
        </article>
      `;
    }).join('');
  }

  function stressChartOptions(kind) {
    const isTemp = kind === 'temp';
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#101724',
          borderColor: '#26344a',
          borderWidth: 1,
          titleColor: '#e8eefb',
          bodyColor: '#c1ccdf',
          padding: 10,
        },
      },
      scales: {
        x: {
          grid: { color: 'rgba(148,163,184,.07)' },
          ticks: { maxTicksLimit: 8, font: { size: 10 } },
        },
        y: isTemp
          ? {
              suggestedMin: 20,
              suggestedMax: 100,
              grid: { color: 'rgba(148,163,184,.08)' },
              ticks: { maxTicksLimit: 6, font: { size: 10 }, callback: (value) => `${value}°C` },
            }
          : {
              min: 0,
              max: 100,
              grid: { color: 'rgba(148,163,184,.08)' },
              ticks: { maxTicksLimit: 5, font: { size: 10 }, callback: (value) => `${value}%` },
            },
      },
    };
  }

  function initStressCharts() {
    if (state.charts.stressTemp || state.charts.stressUtil) return;
    if (!window.Chart) return;
    const ChartLib = window.Chart;
    ChartLib.defaults.color = '#8494ad';
    ChartLib.defaults.borderColor = 'rgba(148,163,184,.12)';
    ChartLib.defaults.font.family = getComputedStyle(document.body).fontFamily;
    const tempCanvas = $('#chart-stress-temp');
    const utilCanvas = $('#chart-stress-util');
    if (!tempCanvas || !utilCanvas) return;
    state.charts.stressTemp = new ChartLib(tempCanvas, {
      type: 'line',
      data: { labels: [], datasets: [] },
      options: stressChartOptions('temp'),
    });
    state.charts.stressUtil = new ChartLib(utilCanvas, {
      type: 'line',
      data: { labels: [], datasets: [] },
      options: stressChartOptions('util'),
    });
  }

  function updateStressCharts() {
    const history = state.stressHistory;
    if (!history || !state.charts.stressTemp || !state.charts.stressUtil) return;
    const gpuHistory = history.gpus || {};
    const gpuKeys = Object.keys(gpuHistory).sort((a, b) => Number(a) - Number(b));
    const timestamps = Array.from(
      new Set(
        gpuKeys.flatMap((key) => (gpuHistory[key] || []).map((row) => Number(row.ts)).filter(Number.isFinite)),
      ),
    ).sort((a, b) => a - b);
    const labels = timestamps.map((ts) => new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }));
    const buildDatasets = (field) => gpuKeys.map((key, index) => {
      const rows = gpuHistory[key] || [];
      const byTs = new Map(rows.map((row) => [Number(row.ts), row]));
      const color = STRESS_COLORS[Number(key) % STRESS_COLORS.length] || STRESS_COLORS[index % STRESS_COLORS.length];
      return {
        label: `GPU${key}`,
        data: timestamps.map((ts) => {
          const row = byTs.get(ts);
          if (!row || row[field] == null) return null;
          return Number(row[field]);
        }),
        borderColor: color,
        backgroundColor: 'transparent',
        borderWidth: 2,
        pointRadius: 0,
        tension: 0.3,
        spanGaps: true,
      };
    });
    const tempDatasets = buildDatasets('temp');
    const utilDatasets = buildDatasets('util');
    state.charts.stressTemp.data.labels = labels;
    state.charts.stressTemp.data.datasets = tempDatasets;
    state.charts.stressTemp.update('none');
    state.charts.stressUtil.data.labels = labels;
    state.charts.stressUtil.data.datasets = utilDatasets;
    state.charts.stressUtil.update('none');
    const legendHtml = tempDatasets.map((dataset) => `<span><i style="background:${dataset.borderColor}"></i>${escapeHtml(dataset.label)}</span>`).join('');
    const tempLegend = $('#stress-temp-legend');
    const utilLegend = $('#stress-util-legend');
    if (tempLegend) tempLegend.innerHTML = legendHtml;
    if (utilLegend) utilLegend.innerHTML = legendHtml;
    const empty = labels.length === 0;
    ['#stress-temp-empty', '#stress-util-empty'].forEach((selector) => {
      const element = $(selector);
      if (element) element.classList.toggle('hidden', !empty);
    });
    ['#chart-stress-temp', '#chart-stress-util'].forEach((selector) => {
      const box = $(selector)?.closest('.chart-box');
      if (box) box.classList.toggle('hidden', empty);
    });
  }

  async function loadStressPage(showLoading = false) {
    if (state.view !== 'stress') return;
    const grid = $('#stress-grid');
    if (!grid) return;
    if (showLoading) {
      grid.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在读取压力测试状态…</span></div>';
    }
    try {
      const range = Number(state.stressRange) || 30;
      const [stress, history] = await Promise.all([
        api('/api/stress'),
        api(`/api/metrics/history?minutes=${range}`),
      ]);
      if (state.view !== 'stress') return;
      state.stress = stress;
      state.stressHistory = history;
      renderStressCards();
      updateStressCharts();
    } catch (error) {
      if (state.view !== 'stress') return;
      if (showLoading || !state.stress) {
        grid.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>读取压力测试状态失败</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
      }
    }
  }

  function renderStress() {
    const root = $('#view-root');
    if (!root) return;
    const range = Number(state.stressRange) || 30;
    root.innerHTML = `
      <div class="flex-between gap-12 mb-16" style="flex-wrap:wrap">
        <div class="flex gap-8" style="flex-wrap:wrap">
          <span class="pill pill-muted">GPU 满载压测 · 手动</span>
          <span class="pill pill-muted" id="stress-running-count">运行中 0 / 0</span>
        </div>
        <div class="flex gap-10" style="flex-wrap:wrap">
          <label class="ios-switch stress-master" title="未全部运行时点击开启所有可启动 GPU；全部运行中时点击关闭全部">
            <input type="checkbox" id="stress-master-toggle">
            <span class="ios-slider"></span>
            <span>全部 GPU</span>
          </label>
          <select id="stress-range" class="input" style="width:auto;padding:6px 10px" title="曲线时间范围">
            ${[[15, '最近 15 分钟'], [30, '最近 30 分钟'], [60, '最近 1 小时'], [180, '最近 3 小时']]
              .map(([value, label]) => `<option value="${value}"${range === value ? ' selected' : ''}>${label}</option>`)
              .join('')}
          </select>
          <button class="btn btn-sm" data-action="refresh-stress">${icon('refresh')}刷新</button>
        </div>
      </div>
      <div class="alert alert-warning mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>这是手动 GPU 满载压测，不会自动开机</strong><div class="alert-detail">开关只控制 <code>fastai-stress-gpuN</code> 容器（PyTorch FP16 Tensor Core GEMM 循环），不修改空闲任务配置；面板或主机重启不会自动拉起。租户创建、启动、重启或调整 GPU 前会自动停止对应卡的压测容器。请在确认供电、散热和租户安排后再开启。</div></div></div>
      <div id="stress-grid" class="stress-grid mb-16"><div class="loading-state"><span class="spinner"></span><span>正在读取压力测试状态…</span></div></div>
      <div class="chart-grid">
        <section class="card chart-card">
          <div class="card-header"><div><h2>GPU 温度曲线</h2><p>单位 °C · 最近 ${range} 分钟</p></div></div>
          <div class="card-body">
            <div class="chart-box"><canvas id="chart-stress-temp"></canvas></div>
            <div id="stress-temp-empty" class="chart-empty hidden">暂无温度历史数据，采集后自动生成</div>
            <div class="chart-legend" id="stress-temp-legend"></div>
          </div>
        </section>
        <section class="card chart-card">
          <div class="card-header"><div><h2>GPU 负载曲线</h2><p>GPU 利用率 % · 最近 ${range} 分钟</p></div></div>
          <div class="card-body">
            <div class="chart-box"><canvas id="chart-stress-util"></canvas></div>
            <div id="stress-util-empty" class="chart-empty hidden">暂无负载历史数据，采集后自动生成</div>
            <div class="chart-legend" id="stress-util-legend"></div>
          </div>
        </section>
      </div>
    `;
    state.renderedView = 'stress';
    state.stress = null;
    state.stressHistory = null;
    initStressCharts();
    loadStressPage(true);
    if (state.stressTimer) window.clearInterval(state.stressTimer);
    state.stressTimer = window.setInterval(() => {
      if (state.view === 'stress' && !state.modalOpen && !state.stressBusy) loadStressPage(false);
    }, 5000);
  }

  function setStressControlsDisabled(disabled) {
    $$('#view-root [data-stress-toggle], #view-root #stress-master-toggle, #view-root [data-action="refresh-stress"]')
      .forEach((control) => { control.disabled = disabled; });
  }

  async function toggleStressGpu(index, turnOn) {
    if (state.stressBusy) return;
    state.stressBusy = true;
    setStressControlsDisabled(true);
    try {
      await api(`/api/stress/${index}/${turnOn ? 'start' : 'stop'}`, { method: 'POST' });
      toast(turnOn ? `GPU${index} 压力测试已开启` : `GPU${index} 压力测试已关闭`, 'success');
      await loadStressPage(false);
      refreshOverview(true).catch(() => {});
    } catch (error) {
      toast(error.message, 'error', 6000);
      await loadStressPage(false);
    } finally {
      state.stressBusy = false;
    }
  }

  async function toggleStressAll(turnOn) {
    if (state.stressBusy) return;
    state.stressBusy = true;
    setStressControlsDisabled(true);
    try {
      const data = await api(`/api/stress/${turnOn ? 'start-all' : 'stop-all'}`, { method: 'POST' });
      const errors = data.errors || [];
      const started = data.started || [];
      if (turnOn) {
        if (errors.length) {
          const text = errors.slice(0, 3).join('；') + (errors.length > 3 ? `；等 ${errors.length} 项` : '');
          toast(`已开启 ${started.length} 张 GPU；${text}`, 'warning', 9000);
        } else {
          toast(started.length ? `已开启全部 ${started.length} 张 GPU 压力测试` : '没有可开启的 GPU', started.length ? 'success' : 'warning', 6000);
        }
      } else {
        toast(errors.length ? `已关闭全部；${errors.slice(0, 2).join('；')}` : '已关闭全部 GPU 压测', errors.length ? 'warning' : 'success', 7000);
      }
      await loadStressPage(false);
      refreshOverview(true).catch(() => {});
    } catch (error) {
      toast(error.message, 'error', 6000);
      await loadStressPage(false);
    } finally {
      state.stressBusy = false;
    }
  }

  async function renderImages(force = false) {
    const root = $('#view-root');
    if (!state.images || force) {
      root.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在读取镜像列表…</span></div>';
      try {
        state.images = await api('/api/images');
      } catch (error) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法读取镜像</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
        return;
      }
    }
    const data = state.images;
    const images = data.images || [];
    state.renderedView = 'images';
    root.innerHTML = `
      <section class="card">
        <div class="card-header">
          <div><h2>租户基础镜像</h2><p>内置 OpenSSH、JupyterLab、常用编译工具与 PyTorch</p></div>
          <div class="card-actions">
            <button class="btn btn-sm" data-action="pull-image">${icon('download')}拉取镜像</button>
            <button class="btn btn-primary btn-sm" data-action="build-base">${icon('layers')}构建基础镜像</button>
          </div>
        </div>
        <div class="card-body">
          <div class="alert ${data.base_image_ready ? 'alert-info' : 'alert-warning'}">
            <span class="alert-dot"></span>
            <div class="alert-body">
              <strong>默认镜像：${escapeHtml(data.base_image)}</strong>
              <div class="alert-detail">${data.base_image_ready ? '已就绪。创建实例时会挂载 /workspace 与只读密钥目录，并暴露 SSH 22 / Jupyter 8888。' : '尚未构建。请点击“构建基础镜像”，完成后再创建实例。'}</div>
            </div>
          </div>
        </div>
      </section>

      <section class="card section-gap">
        <div class="card-header">
          <div><h2>本地镜像</h2><p>共 ${images.length} 个标签</p></div>
          <button class="icon-btn" data-action="refresh-images" title="刷新">${icon('refresh')}</button>
        </div>
        <div class="table-wrap">
          <table class="data">
            <thead><tr><th>镜像标签</th><th>大小</th><th>创建时间</th><th>状态</th><th class="right">操作</th></tr></thead>
            <tbody>
              ${images.length ? images.map((image) => `
                <tr>
                  <td><div class="cell-main"><strong class="mono">${escapeHtml(image.tag)}</strong><span>${escapeHtml(image.id)}</span></div></td>
                  <td>${fmtBytes(image.size)}</td>
                  <td>${escapeHtml((image.created || '').slice(0, 19).replace('T', ' '))}</td>
                  <td>${image.tag === data.base_image ? '<span class="pill pill-success"><span class="dot"></span>默认</span>' : '<span class="pill pill-muted">可用</span>'}</td>
                  <td class="actions">
                    <div class="table-actions">
                      <button class="btn btn-sm" data-action="use-image" data-image="${escapeAttr(image.tag)}" ${image.tag === data.base_image ? 'disabled' : ''}>设为默认</button>
                    </div>
                  </td>
                </tr>
              `).join('') : '<tr><td colspan="5"><div class="table-empty">还没有镜像，先拉取或构建一个。</div></td></tr>'}
            </tbody>
          </table>
        </div>
      </section>
    `;
  }

  async function renderSystem(force = false) {
    const root = $('#view-root');
    if (!state.system || force) {
      root.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在读取系统状态…</span></div>';
      try {
        state.system = await api('/api/system');
      } catch (error) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法读取系统状态</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
        return;
      }
    }
    const data = state.system;
    const docker = data.docker || {};
    const gpu = data.gpu || {};
    const quota = data.quota || {};
    const services = data.services || {};
    const disks = data.disks || [];
    state.renderedView = 'system';
    root.innerHTML = `
      <div class="status-grid">
        <div class="status-card">
          <div class="status-top"><span class="status-name">租户数据盘</span><span class="status-dot ${data.data_root_ready ? 'ok' : 'bad'}"></span></div>
          <div class="status-value">${data.data_root_ready ? '已挂载' : '未挂载'}</div>
          <div class="status-sub mono">${escapeHtml(data.data_root)}</div>
        </div>
        <div class="status-card">
          <div class="status-top"><span class="status-name">Docker 专用 daemon</span><span class="status-dot ${docker.ok ? 'ok' : 'bad'}"></span></div>
          <div class="status-value">${docker.ok ? '已连接' : '不可用'}</div>
          <div class="status-sub mono">${escapeHtml(docker.socket || '')}</div>
        </div>
        <div class="status-card">
          <div class="status-top"><span class="status-name">磁盘硬配额</span><span class="status-dot ${quota.hard ? 'ok' : 'warn'}"></span></div>
          <div class="status-value">${quota.hard ? 'XFS 项目配额' : '软限制'}</div>
          <div class="status-sub">${escapeHtml(quota.error || (quota.hard ? 'prjquota 已启用' : '仅统计用量'))}</div>
        </div>
        <div class="status-card">
          <div class="status-top"><span class="status-name">NVIDIA 驱动</span><span class="status-dot ${gpu.available ? 'ok' : 'bad'}"></span></div>
          <div class="status-value">${escapeHtml(gpu.driver_version || '—')}</div>
          <div class="status-sub">CUDA ${escapeHtml(gpu.cuda_version || '—')} · NVML ${escapeHtml(gpu.nvml_version || '—')}</div>
        </div>
      </div>

      <div class="grid-2 section-gap">
        <section class="card">
          <div class="card-header"><div><h2>主机信息</h2><p>单机 GPU 节点</p></div><span class="pill pill-muted">v${escapeHtml(data.version)}</span></div>
          <div class="card-body">
            <dl class="kv-list">
              <dt>主机名</dt><dd>${escapeHtml(data.host.hostname)}</dd>
              <dt>内核</dt><dd class="mono">${escapeHtml(data.host.kernel)}</dd>
              <dt>运行时间</dt><dd>${formatUptime(data.host.uptime)}</dd>
              <dt>CPU</dt><dd>${data.host.cpu_physical ?? data.host.cpu_count ?? '—'} 核 / ${data.host.cpu_count ?? '—'} 线程${data.host.cpu_sockets ? ` · ${data.host.cpu_sockets} 路` : ''}</dd>
              <dt>内存</dt><dd>${fmtBytes(data.host.mem_total)}</dd>
              <dt>面板数据库</dt><dd class="mono">${escapeHtml(data.db_path)}</dd>
            </dl>
          </div>
        </section>
        <section class="card">
          <div class="card-header"><div><h2>Docker</h2><p>租户实例使用独立 daemon</p></div><span class="pill ${docker.ok ? 'pill-success' : 'pill-danger'}">${docker.ok ? '正常' : '异常'}</span></div>
          <div class="card-body">
            <dl class="kv-list">
              <dt>版本</dt><dd>${escapeHtml(docker.version || '—')} / API ${escapeHtml(docker.api_version || '—')}</dd>
              <dt>Root Dir</dt><dd class="mono">${escapeHtml(docker.root_dir || '—')}</dd>
              <dt>存储驱动</dt><dd>${escapeHtml(docker.storage_driver || '—')}</dd>
              <dt>NVIDIA runtime</dt><dd>${docker.nvidia_runtime ? '<span class="text-success">已配置</span>' : '<span class="text-danger">未配置</span>'}</dd>
              <dt>容器 / 镜像</dt><dd>${docker.running ?? 0} 运行 / ${docker.containers ?? 0} 总计 · ${docker.images ?? 0} 镜像</dd>
              <dt>Socket</dt><dd class="mono">${escapeHtml(docker.socket || '')}</dd>
            </dl>
          </div>
        </section>
      </div>

      <section class="card section-gap">
        <div class="card-header"><div><h2>磁盘与挂载</h2><p>租户数据盘需要 xfs + prjquota</p></div></div>
        <div class="card-body">
          <div class="mount-list">
            ${disks.map((disk) => {
              const options = data.mount_options?.[disk.path] || '';
              return `
                <div class="mount-item">
                  <div class="mount-top"><strong>${escapeHtml(disk.label)}</strong><code>${escapeHtml(disk.path)}</code></div>
                  <div class="meter-row mt-8">${progressBar(disk.used, disk.total, disk.percent > 90 ? 'danger' : 'success')}<span class="meter-value">${fmtPct(disk.percent)}</span></div>
                  <div class="mount-meta"><span>${fmtBytes(disk.used)} / ${fmtBytes(disk.total)} · 剩余 ${fmtBytes(disk.free)}</span><span>${disk.mounted ? '已挂载' : '未挂载'}</span></div>
                  ${options ? `<div class="tiny muted mt-4 mono">${escapeHtml(options)}</div>` : ''}
                </div>
              `;
            }).join('')}
          </div>
        </div>
      </section>

      <div class="grid-2 section-gap">
        <section class="card">
          <div class="card-header"><div><h2>服务状态</h2><p>systemd 单元</p></div></div>
          <div class="card-body">
            <div class="mount-list">
              ${Object.entries(services).map(([unit, status]) => `
                <div class="mount-item">
                  <div class="mount-top">
                    <strong class="mono">${escapeHtml(unit)}</strong>
                    <span class="pill ${status === 'active' ? 'pill-success' : status === 'inactive' ? 'pill-muted' : 'pill-warning'}">${escapeHtml(status)}</span>
                  </div>
                </div>
              `).join('')}
            </div>
          </div>
        </section>
        <section class="card">
          <div class="card-header"><div><h2>维护操作</h2><p>备份与诊断</p></div></div>
          <div class="card-body">
            <div class="flex gap-8" style="flex-wrap:wrap">
              <button class="btn" data-action="backup">${icon('download')}备份面板数据</button>
              <button class="btn" data-action="download-diagnostics">${icon('activity')}下载诊断 JSON</button>
              <button class="btn" data-action="build-base">${icon('layers')}构建基础镜像</button>
            </div>
            <p class="hint mt-12">备份包含 SQLite 数据库、.env、密钥目录与 Dockerfile，不包含 /workspace 中的大文件。</p>
          </div>
        </section>
      </div>

      <section class="card section-gap">
        <div class="card-header">
          <div><h2>服务日志</h2><p>journalctl 最近日志</p></div>
          <div class="card-actions">
            <select class="input" id="log-unit" style="width:170px">
              ${['fastai-panel', 'fastai-docker', 'docker', 'containerd'].map((unit) => `<option value="${unit}"${unit === state.logUnit ? ' selected' : ''}>${unit}</option>`).join('')}
            </select>
            <button class="icon-btn" data-action="refresh-logs" title="刷新日志">${icon('refresh')}</button>
          </div>
        </div>
        <div class="card-body">
          <pre class="log-viewer" id="system-logs">加载中…</pre>
        </div>
      </section>
    `;
    loadSystemLogs(state.logUnit);
    updateSidebarStatus();
  }

  const USAGE_RANGES = [['24h', '最近24小时'], ['3d', '最近3天'], ['7d', '最近7天']];

  function usageBeijingInput(date) {
    const parts = {};
    new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hour12: false,
    }).formatToParts(date).forEach((part) => { parts[part.type] = part.value; });
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
  }

  function fmtUsageHours(seconds) {
    const value = Number(seconds || 0) / 3600;
    if (!Number.isFinite(value)) return '0.00 h';
    return `${value.toFixed(2)} h`;
  }

  function usageRangeButtons(active) {
    return USAGE_RANGES.map(([key, label]) =>
      `<button type="button" class="btn btn-sm ${key === active ? 'btn-primary' : ''}" data-action="usage-range" data-range="${key}">${label}</button>`
    ).join('');
  }

  function usageRecordGpuText(record) {
    const parts = (record.gpus || []).map((gpu) =>
      `GPU${gpu.gpu_index}: ${fmtNum(gpu.avg_util_pct, 1)}% · ${fmtNum(gpu.gpu_hours, 2)}h`
    );
    return parts.length ? parts.join('；') : 'CPU-only';
  }

  async function renderUsage(force = false) {
    const root = $('#view-root');
    if (!root) return;
    state.renderedView = 'usage';
    if (!state.usageStart || !state.usageEnd) {
      const now = new Date();
      state.usageEnd = usageBeijingInput(now);
      state.usageStart = usageBeijingInput(new Date(now.getTime() - 24 * 3600 * 1000));
    }
    if (!state.usage || force) {
      root.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在统计 GPU 用量…</span></div>';
      const query = state.usageRange === 'custom'
        ? `start=${encodeURIComponent(state.usageStart)}&end=${encodeURIComponent(state.usageEnd)}`
        : `range=${encodeURIComponent(state.usageRange)}`;
      try {
        state.usage = await api(`/api/usage?${query}`);
      } catch (error) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法读取 GPU 用量统计</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
        return;
      }
      if (state.view !== 'usage') return;
    }
    const data = state.usage || {};
    const summary = data.summary || {};
    const records = data.records || [];
    const series = data.series || [];
    const gpuList = data.gpus || [];
    destroyCharts();
    root.innerHTML = `
      <section class="card">
        <div class="card-header">
          <div>
            <h2>GPU 用量统计</h2>
            <p>按日期记录每个实例的 GPU 用时与 GPU 平均利用率；${data.series_granularity === 'hour' ? '最近 24 小时按小时展示' : '最近 3/7 天按日期展示'} · 时区 Asia/Shanghai</p>
          </div>
          <div class="card-actions" style="flex-wrap:wrap;justify-content:flex-end">
            <div class="flex gap-6" style="flex-wrap:wrap">${usageRangeButtons(state.usageRange)}</div>
            <div class="flex gap-6" style="flex-wrap:wrap;align-items:center">
              <input type="datetime-local" class="input" id="usage-start" value="${escapeAttr(state.usageStart)}" step="60" style="width:190px" title="自定义开始时间（北京时间）">
              <span class="muted small">至</span>
              <input type="datetime-local" class="input" id="usage-end" value="${escapeAttr(state.usageEnd)}" step="60" style="width:190px" title="自定义结束时间（北京时间）">
              <button class="btn btn-sm ${state.usageRange === 'custom' ? 'btn-primary' : ''}" data-action="usage-custom-range" type="button">${icon('clock')}查询时间段</button>
            </div>
            <button class="btn btn-sm" data-action="refresh-usage" type="button">${icon('refresh')}刷新</button>
          </div>
        </div>
        <div class="card-body">
          <div class="kpi-grid">
            <div class="kpi">
              <div class="kpi-top"><span class="kpi-label">总 GPU 占用卡时</span><span class="kpi-icon" style="color:var(--violet);background:var(--violet-soft)">${icon('gpu')}</span></div>
              <div class="kpi-value">${fmtNum(summary.occupied_gpu_hours, 2)}<small> GPU·h</small></div>
              <div class="kpi-sub"><span>分配 GPU 用时 ${fmtNum(summary.gpu_hours, 2)} GPU·h</span><span>${summary.gpu_count || 0} 张 GPU</span></div>
            </div>
            <div class="kpi">
              <div class="kpi-top"><span class="kpi-label">实例运行时长</span><span class="kpi-icon" style="color:var(--accent);background:var(--accent-soft)">${icon('clock')}</span></div>
              <div class="kpi-value">${fmtNum(summary.running_hours, 2)}<small> h</small></div>
              <div class="kpi-sub"><span>活跃实例 ${summary.active_instances || 0} 个</span><span>记录 ${summary.records_count || 0} 条</span></div>
            </div>
            <div class="kpi">
              <div class="kpi-top"><span class="kpi-label">GPU 平均利用率（运行实例）</span><span class="kpi-icon" style="color:var(--success);background:var(--success-soft)">${icon('activity')}</span></div>
              <div class="kpi-value">${fmtPct(summary.avg_gpu_util_pct || 0)}</div>
              <div class="kpi-sub"><span>按实例运行时的 GPU 利用率加权</span></div>
            </div>
            <div class="kpi">
              <div class="kpi-top"><span class="kpi-label">全节点 GPU 平均利用率</span><span class="kpi-icon" style="color:var(--warning);background:var(--warning-soft)">${icon('chart')}</span></div>
              <div class="kpi-value">${fmtPct(summary.overall_gpu_util_pct || 0)}</div>
              <div class="kpi-sub"><span>容量占用 ${fmtPct(summary.occupied_capacity_pct || 0)}</span><span>区间 ${fmtNum(data.range_hours, 0)}h</span></div>
            </div>
          </div>
        </div>
      </section>

      <div class="chart-grid section-gap">
        <section class="card chart-card">
          <div class="card-header"><div><h2>GPU 用时与实际占用</h2><p>GPU 分配用时 vs 按利用率折算的实际占用 GPU 时</p></div><span class="pill pill-muted">${data.series_granularity === 'hour' ? '按小时' : '按日期'}</span></div>
          <div class="card-body">
            <div class="chart-box"><canvas id="usage-bars"></canvas></div>
            <div class="chart-legend"><span><i style="background:#22d3ee"></i>GPU 用时 (GPU·h)</span><span><i style="background:#a78bfa"></i>实际占用 (GPU·h)</span></div>
          </div>
        </section>
        <section class="card chart-card">
          <div class="card-header"><div><h2>GPU 利用率趋势</h2><p>运行实例平均利用率与全节点 GPU 平均利用率</p></div><span class="pill pill-muted">${data.range_hours || 24}h</span></div>
          <div class="card-body">
            <div class="chart-box"><canvas id="usage-util"></canvas></div>
            <div class="chart-legend"><span><i style="background:#22d3ee"></i>运行实例平均</span><span><i style="background:#a78bfa"></i>全节点平均</span></div>
          </div>
        </section>
      </div>

      <div class="chart-grid section-gap">
        <section class="card chart-card">
          <div class="card-header"><div><h2>每个 GPU 平均利用率</h2><p>区间内各物理 GPU 平均利用率与运行实例期间平均利用率</p></div><span class="pill pill-muted">${gpuList.length} 张</span></div>
          <div class="card-body">
            <div class="chart-box"><canvas id="usage-gpu"></canvas></div>
            <div class="chart-legend"><span><i style="background:#22d3ee"></i>全时段平均</span><span><i style="background:#34d399"></i>运行实例期间平均</span></div>
          </div>
        </section>
        <section class="card chart-card">
          <div class="card-header"><div><h2>每张 GPU 占用卡时</h2><p>按利用率折算的实际占用 GPU 卡时（GPU·h）</p></div><span class="pill pill-muted">${fmtNum(summary.occupied_gpu_hours, 2)} GPU·h</span></div>
          <div class="card-body">
            <div class="chart-box"><canvas id="usage-gpu-hours"></canvas></div>
            <div class="chart-legend"><span><i style="background:#a78bfa"></i>占用卡时 (GPU·h)</span></div>
          </div>
        </section>
      </div>

      <section class="card chart-card section-gap">
        <div class="card-header"><div><h2>各实例 GPU 用时</h2><p>按日期 / 小时拆分每个实例的 GPU·h</p></div><span class="pill pill-muted">堆叠图</span></div>
        <div class="card-body">
          <div class="chart-box" style="height:240px"><canvas id="usage-instances"></canvas></div>
          ${series.some((item) => Object.keys(item.instances || {}).length) ? '' : '<div class="chart-empty">区间内暂无运行中的实例 GPU 用时数据</div>'}
        </div>
      </section>

      <section class="card section-gap">
        <div class="card-header">
          <div><h2>每张 GPU 占用卡时明细</h2><p>占用卡时 = Σ(采样利用率% / 100 × 采样间隔) / 3600；同时显示平均利用率与运行实例分配卡时</p></div>
          <span class="pill pill-muted">${gpuList.length} 张</span>
        </div>
        <div class="card-body">
          <div class="table-wrap">
            <table class="data">
              <thead><tr><th>GPU</th><th>占用卡时（GPU·h）</th><th>全时段平均利用率</th><th>最大利用率</th><th>分配卡时（实例运行）</th><th>实例分配期间平均利用率</th><th>实例占用卡时</th></tr></thead>
              <tbody>
                ${gpuList.length ? gpuList.map((gpu) => `
                  <tr>
                    <td><strong>${escapeHtml(gpu.label || ('GPU' + gpu.gpu_index))}</strong></td>
                    <td><strong>${fmtNum(gpu.occupied_gpu_hours ?? gpu.busy_gpu_hours, 2)} GPU·h</strong></td>
                    <td>${fmtPct(gpu.avg_util_pct || 0, 2)}</td>
                    <td>${fmtPct(gpu.max_util_pct || 0, 1)}</td>
                    <td>${fmtNum(gpu.assigned_gpu_hours || 0, 2)} GPU·h</td>
                    <td>${fmtPct(gpu.assigned_avg_util_pct || 0, 2)}</td>
                    <td>${fmtNum(gpu.assigned_busy_gpu_hours || 0, 2)} GPU·h</td>
                  </tr>
                `).join('') : '<tr><td colspan="7"><div class="table-empty">暂无 GPU 统计</div></td></tr>'}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section class="card section-gap">
        <div class="card-header">
          <div><h2>按日期 / 实例明细</h2><p>运行占比 = 实例运行秒数 / 当天 86400 秒；实际占用占比 = 实际占用 GPU 时 / 当天 GPU 容量</p></div>
          <span class="pill pill-muted">${records.length} 条</span>
        </div>
        <div class="card-body">
          <div class="table-wrap">
            <table class="data">
              <thead><tr><th>日期</th><th>实例 / 客户</th><th>GPU 明细（利用率 / 用时）</th><th>运行时长</th><th>当天运行占比</th><th>GPU 用时</th><th>GPU 平均利用率</th><th>实际占用 GPU 时</th><th>实际占用 / 当天容量</th></tr></thead>
              <tbody>
                ${records.length ? records.map((record) => `
                  <tr>
                    <td>${escapeHtml(record.date)}</td>
                    <td><div class="cell-main"><button class="linklike" data-action="view-instance" data-id="${escapeAttr(record.instance_id)}">${escapeHtml(record.instance_name || record.instance_id)}</button><span>${escapeHtml(record.customer_name || '')}</span></div></td>
                    <td><div class="small">${escapeHtml(usageRecordGpuText(record))}</div></td>
                    <td>${fmtUsageHours(record.running_seconds)}</td>
                    <td>${fmtPct(record.runtime_share_pct || 0, 1)}</td>
                    <td>${fmtNum(record.gpu_hours, 2)} GPU·h</td>
                    <td>${fmtPct(record.avg_gpu_util_pct || 0, 1)}</td>
                    <td>${fmtNum(record.busy_gpu_hours, 2)} GPU·h</td>
                    <td>${fmtPct(record.occupied_share_pct || 0, 1)}</td>
                  </tr>
                `).join('') : '<tr><td colspan="9"><div class="table-empty"><div class="empty-icon">' + icon('gpu') + '</div><h3>区间内暂无实例运行用量</h3><p>实例运行时，节点会按小时累计 GPU 用时、运行占比和利用率。</p></div></td></tr>'}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    `;
    state.renderedView = 'usage';
    initUsageCharts(data);
    updateSidebarStatus();
  }

  function initUsageCharts(data) {
    if (!window.Chart) return;
    const series = data.series || [];
    const gpuList = data.gpus || [];
    const labels = series.map((item) => data.series_granularity === 'hour' ? `${String(item.date || '').slice(5)} ${item.label}` : item.label);
    const baseOptions = {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      plugins: {
        legend: { display: true, position: 'bottom', labels: { boxWidth: 10, boxHeight: 10, font: { size: 10 } } },
        tooltip: { backgroundColor: '#101724', borderColor: '#26344a', borderWidth: 1, titleColor: '#e8eefb', bodyColor: '#c1ccdf', padding: 10 },
      },
      scales: {
        x: { grid: { color: 'rgba(148,163,184,.07)' }, ticks: { maxTicksLimit: 12, font: { size: 10 } } },
        y: { beginAtZero: true, grid: { color: 'rgba(148,163,184,.08)' }, ticks: { font: { size: 10 } } },
      },
    };
    const colors = ['#22d3ee', '#a78bfa', '#34d399', '#fbbf24', '#60a5fa', '#fb7185', '#e879f9', '#f97316', '#2dd4bf', '#facc15', '#818cf8', '#f472b6'];
    const barsCanvas = $('#usage-bars');
    if (barsCanvas) {
      state.charts.usageBars = new Chart(barsCanvas, {
        type: 'bar',
        data: {
          labels,
          datasets: [
            { label: 'GPU 用时 (GPU·h)', data: series.map((s) => Number(s.gpu_hours || 0)), backgroundColor: 'rgba(34,211,238,.58)', borderRadius: 4 },
            { label: '实际占用 (GPU·h)', data: series.map((s) => Number(s.occupied_gpu_hours ?? s.busy_gpu_hours ?? 0)), backgroundColor: 'rgba(167,139,250,.65)', borderRadius: 4 },
          ],
        },
        options: { ...baseOptions, scales: { x: baseOptions.scales.x, y: { ...baseOptions.scales.y, ticks: { callback: (v) => `${v}h`, font: { size: 10 } } } } },
      });
    }
    const utilCanvas = $('#usage-util');
    if (utilCanvas) {
      state.charts.usageUtil = new Chart(utilCanvas, {
        type: 'line',
        data: {
          labels,
          datasets: [
            { label: '运行实例平均利用率 %', data: series.map((s) => Number(s.avg_gpu_util_pct || 0)), borderColor: '#22d3ee', backgroundColor: 'transparent', borderWidth: 2, pointRadius: 2, tension: 0.3, spanGaps: true },
            { label: '全节点平均利用率 %', data: series.map((s) => Number(s.overall_gpu_util_pct || 0)), borderColor: '#a78bfa', backgroundColor: 'transparent', borderWidth: 2, pointRadius: 2, tension: 0.3, spanGaps: true },
          ],
        },
        options: { ...baseOptions, scales: { x: baseOptions.scales.x, y: { ...baseOptions.scales.y, min: 0, max: 100, ticks: { callback: (v) => `${v}%`, font: { size: 10 } } } } },
      });
    }
    const gpuCanvas = $('#usage-gpu');
    if (gpuCanvas) {
      state.charts.usageGpu = new Chart(gpuCanvas, {
        type: 'bar',
        data: {
          labels: gpuList.map((gpu) => gpu.label || `GPU${gpu.gpu_index}`),
          datasets: [
            { label: '全时段平均 %', data: gpuList.map((gpu) => Number(gpu.avg_util_pct || 0)), backgroundColor: 'rgba(34,211,238,.6)', borderRadius: 4 },
            { label: '运行实例期间平均 %', data: gpuList.map((gpu) => Number(gpu.assigned_avg_util_pct || 0)), backgroundColor: 'rgba(52,211,153,.6)', borderRadius: 4 },
          ],
        },
        options: { ...baseOptions, scales: { x: baseOptions.scales.x, y: { ...baseOptions.scales.y, min: 0, max: 100, ticks: { callback: (v) => `${v}%`, font: { size: 10 } } } } },
      });
    }
    const gpuHoursCanvas = $('#usage-gpu-hours');
    if (gpuHoursCanvas) {
      state.charts.usageGpuHours = new Chart(gpuHoursCanvas, {
        type: 'bar',
        data: {
          labels: gpuList.map((gpu) => gpu.label || `GPU${gpu.gpu_index}`),
          datasets: [
            { label: '占用卡时 (GPU·h)', data: gpuList.map((gpu) => Number(gpu.occupied_gpu_hours ?? gpu.busy_gpu_hours ?? 0)), backgroundColor: 'rgba(167,139,250,.65)', borderRadius: 4 },
          ],
        },
        options: { ...baseOptions, plugins: { ...baseOptions.plugins, legend: { display: true, position: 'bottom' } }, scales: { x: baseOptions.scales.x, y: { ...baseOptions.scales.y, ticks: { callback: (v) => `${v}h`, font: { size: 10 } } } } },
      });
    }
    const instancesCanvas = $('#usage-instances');
    if (instancesCanvas) {
      const instanceMap = new Map();
      series.forEach((item) => {
        Object.entries(item.instances || {}).forEach(([id, info]) => {
          const entry = instanceMap.get(id) || { label: info.name || id, total: 0 };
          entry.label = info.name || id;
          entry.total += Number(info.gpu_hours || 0);
          instanceMap.set(id, entry);
        });
      });
      const sorted = Array.from(instanceMap.entries()).sort((a, b) => b[1].total - a[1].total).slice(0, 12);
      state.charts.usageInstances = new Chart(instancesCanvas, {
        type: 'bar',
        data: {
          labels,
          datasets: sorted.map(([id, info], index) => ({
            label: info.label,
            data: series.map((item) => Number(((item.instances || {})[id] || {}).gpu_hours || 0)),
            backgroundColor: colors[index % colors.length],
            stack: 'instances',
            borderRadius: 3,
          })),
        },
        options: {
          ...baseOptions,
          plugins: { ...baseOptions.plugins, legend: { display: sorted.length > 0, position: 'bottom', labels: { boxWidth: 10, boxHeight: 10, font: { size: 10 } } } },
          scales: {
            x: { ...baseOptions.scales.x, stacked: true },
            y: { ...baseOptions.scales.y, stacked: true, ticks: { callback: (v) => `${v}h`, font: { size: 10 } } },
          },
        },
      });
    }
  }

  async function renderRentals(force = false) {
    const root = $('#view-root');
    if (!root) return;
    if (!state.rentals || force) {
      state.renderedView = 'rentals';
      root.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在统计出租记录与收益…</span></div>';
      try {
        state.rentals = await api('/api/rentals');
      } catch (error) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法读取出租记录</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
        return;
      }
      if (state.view !== 'rentals') return;
    }
    state.renderedView = 'rentals';
    const data = state.rentals || {};
    const summary = data.summary || {};
    const records = data.records || [];
    const currency = summary.currency || state.overview?.meta?.currency || '¥';
    const money = (value) => `${currency}${Number(value || 0).toFixed(2)}`;
    const statusLabel = (record) => {
      if (record.rental_state === 'active') return `<span class="pill pill-success"><span class="dot"></span>出租中</span>`;
      return `<span class="pill pill-muted"><span class="dot"></span>已结束</span>`;
    };
    root.innerHTML = `
      <div class="kpi-grid">
        <div class="kpi">
          <div class="kpi-top"><span class="kpi-label">累计估算收益</span><span class="kpi-icon" style="color:var(--success);background:var(--success-soft)">${icon('chart')}</span></div>
          <div class="kpi-value">${money(summary.total_estimated_revenue)}</div>
          <div class="kpi-sub"><span>全部出租记录 · 按 30 天折算</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-top"><span class="kpi-label">当前月租总额</span><span class="kpi-icon" style="color:var(--accent);background:var(--accent-soft)">${icon('server')}</span></div>
          <div class="kpi-value">${money(summary.active_monthly_revenue)}</div>
          <div class="kpi-sub"><span>${summary.active_rentals || 0} 个进行中实例</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-top"><span class="kpi-label">进行中折算收益</span><span class="kpi-icon" style="color:var(--violet);background:var(--violet-soft)">${icon('clock')}</span></div>
          <div class="kpi-value">${money(summary.active_estimated_revenue)}</div>
          <div class="kpi-sub"><span>计算至 ${escapeHtml(formatDateTime(summary.as_of))}</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-top"><span class="kpi-label">已结束收益</span><span class="kpi-icon" style="color:var(--warning);background:var(--warning-soft)">${icon('check')}</span></div>
          <div class="kpi-value">${money(summary.completed_revenue)}</div>
          <div class="kpi-sub"><span>${summary.completed_rentals || 0} 条已结束记录</span></div>
        </div>
      </div>
      <section class="card section-gap">
        <div class="card-header">
          <div><h2>出租历史记录</h2><p>${escapeHtml(summary.revenue_method || '按 price_monthly / 30 天 × 租赁天数估算')}</p></div>
          <div class="card-actions"><button class="btn btn-sm" data-action="refresh-rentals">${icon('refresh')}刷新</button></div>
        </div>
        <div class="card-body">
          <div class="table-wrap">
            <table class="data">
              <thead><tr><th>实例 / 客户</th><th>状态</th><th>GPU</th><th>月费</th><th>开始时间</th><th>结束 / 状态</th><th>租赁天数</th><th class="right">估算收益</th></tr></thead>
              <tbody>
                ${records.length ? records.map((record) => `
                  <tr>
                    <td><div class="cell-main"><strong>${escapeHtml(record.name)}</strong><span>${escapeHtml(record.customer_name || '')}${record.customer_contact ? ' · ' + escapeHtml(record.customer_contact) : ''}</span></div></td>
                    <td>${statusLabel(record)}</td>
                    <td><div class="gpu-chips">${record.gpu_label ? `<span class="link-chip">${escapeHtml(record.gpu_label)}</span>` : '<span class="muted">无 GPU</span>'}</div></td>
                    <td>${record.price_monthly ? money(record.price_monthly) : '—'}</td>
                    <td>${escapeHtml(formatDateTime(record.created_at))}</td>
                    <td>${record.deleted_at ? escapeHtml(formatDateTime(record.deleted_at)) : (record.expires_at ? `到期 ${escapeHtml(formatDateTime(record.expires_at))}` : '进行中')}</td>
                    <td>${fmtNum(record.rental_days, 1)} 天</td>
                    <td class="right"><strong>${money(record.estimated_revenue)}</strong></td>
                  </tr>
                `).join('') : '<tr><td colspan="8"><div class="table-empty"><div class="empty-icon">' + icon('chart') + '</div><h3>暂无出租记录</h3><p>创建实例并填写月费后，这里会显示出租历史与估算收益。</p></div></td></tr>'}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    `;
    updateSidebarStatus();
  }

  async function renderSettings(force = false) {
    const root = $('#view-root');
    if (!state.settings || !state.nodeConnection || force) {
      root.innerHTML = '<div class="loading-state"><span class="spinner"></span><span>正在读取设置…</span></div>';
      try {
        const results = await Promise.all([
          api('/api/settings'),
          api('/api/node/connection').catch(() => null),
        ]);
        state.settings = results[0];
        state.nodeConnection = results[1];
      } catch (error) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法读取设置</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div>`;
        return;
      }
    }
    const data = state.settings;
    const editable = data.editable || {};
    const settings = data.settings || {};
    const nodeConnection = state.nodeConnection || {};
    state.renderedView = 'settings';
    root.innerHTML = `
      ${nodeConnection.node_token ? `
      <div class="settings-section">
        <section class="card node-connection-card">
          <div class="card-header"><div><h2>控制端接入信息</h2><p>在控制端添加节点时填写此节点地址与 Token；节点网页仅保留只读监控。</p></div><span class="pill pill-purple">节点模式</span></div>
          <div class="card-body">
            <dl class="kv-list">
              <dt>节点 ID</dt><dd class="mono">${escapeHtml(nodeConnection.node_id || '')}</dd>
              <dt>节点名称</dt><dd>${escapeHtml(nodeConnection.node_name || '')}</dd>
              <dt>节点 API 地址</dt><dd class="mono">${escapeHtml(nodeConnection.api_url || '')}</dd>
              <dt>接入 Token</dt><dd><span class="inline-code mono">${escapeHtml(nodeConnection.node_token || '')}</span> <button class="btn btn-sm" data-copy="${escapeAttr(nodeConnection.node_token || '')}">${icon('copy')}复制 Token</button></dd>
            </dl>
            <p class="hint mt-12">${escapeHtml(nodeConnection.message || '')} 节点 API 监听在面板端口，请只通过局域网 / VPN 暴露，并在控制端妥善保管 Token。</p>
          </div>
        </section>
      </div>` : ''}

      <div class="settings-section">
        <section class="card">
          <div class="card-header"><div><h2>面板设置</h2><p>修改后立即生效</p></div><span class="pill pill-muted">节点本地</span></div>
          <div class="card-body">
            <form data-form="settings">
              <div class="form-grid">
                <label class="field"><span>面板名称</span><input name="panel_title" value="${escapeAttr(editable.panel_title || '')}" maxlength="80"></label>
                <label class="field"><span>对外连接地址</span><input name="public_host" value="${escapeAttr(editable.public_host || '')}" maxlength="200" placeholder="域名或公网 IP"><span class="hint">用于生成 SSH / Jupyter 连接信息，不改变实际监听地址。</span></label>
                <label class="field"><span>默认镜像</span><input name="default_image" value="${escapeAttr(editable.default_image || '')}" maxlength="300"></label>
                <label class="field"><span>货币符号</span><input name="currency" value="${escapeAttr(editable.currency || '')}" maxlength="8"></label>
                <label class="checkbox span-2"><input type="checkbox" name="auto_stop_expired" ${editable.auto_stop_expired ? 'checked' : ''}><span>到期后自动停止实例（约每 30 秒检查一次，默认开启）</span></label>
              </div>
              <div class="flex gap-8 mt-16"><button type="submit" class="btn btn-primary">${icon('check')}保存设置</button></div>
            </form>
          </div>
        </section>
      </div>

      <div class="settings-section">
        <section class="card">
          <div class="card-header"><div><h2>管理员密码</h2><p>建议使用 16 位以上随机密码</p></div></div>
          <div class="card-body">
            <form data-form="password">
              <div class="form-grid">
                <label class="field"><span>当前密码</span><input type="password" name="current_password" autocomplete="current-password" required></label>
                <div></div>
                <label class="field"><span>新密码</span><input type="password" name="new_password" autocomplete="new-password" minlength="8" required></label>
                <label class="field"><span>确认新密码</span><input type="password" name="confirm_password" autocomplete="new-password" minlength="8" required></label>
              </div>
              <div class="flex gap-8 mt-16"><button type="submit" class="btn">${icon('key')}修改密码</button></div>
            </form>
          </div>
        </section>
      </div>

      <div class="settings-section">
        <section class="card">
          <div class="card-header"><div><h2>运行参数</h2><p>来自 .env 与数据库，只读</p></div></div>
          <div class="card-body">
            <dl class="kv-list">
              <dt>管理员</dt><dd>${escapeHtml(data.admin_username)}</dd>
              <dt>数据根目录</dt><dd class="mono">${escapeHtml(settings.data_root || '')}</dd>
              <dt>Docker Socket</dt><dd class="mono">${escapeHtml(settings.docker_socket || '')}</dd>
              <dt>SSH 端口段</dt><dd>${settings.ssh_port_start} - ${settings.ssh_port_end}</dd>
              <dt>Jupyter 端口段</dt><dd>${settings.jupyter_port_start} - ${settings.jupyter_port_end}</dd>
              <dt>CPU / 内存容量</dt><dd>${settings.cpu_capacity} 核（${settings.cpu_threads_capacity || settings.cpu_capacity * 2} 线程） / ${settings.mem_capacity_gb} GB</dd>
              <dt>版本</dt><dd>v${escapeHtml(data.settings?.version || state.version)}</dd>
            </dl>
          </div>
        </section>
      </div>

      <div class="settings-section">
        <section class="card danger-zone">
          <div class="card-header"><div><h2>安全提示</h2><p>租户容器以 root 运行，Docker 不是强隔离边界</p></div></div>
          <div class="card-body">
            <p class="hint">建议只向可信客户出租；不要把 Docker Socket 暴露给容器；管理面板建议放在 VPN / Tailscale 或 HTTPS 反向代理之后；定期备份数据库与密钥目录。</p>
          </div>
        </section>
      </div>
    `;
    updateSidebarStatus();
  }

  // ------------------------------------------------------------------
  // Charts
  // ------------------------------------------------------------------
  function initCharts() {
    destroyCharts();
    if (!window.Chart) return;
    Chart.defaults.color = '#8494ad';
    Chart.defaults.borderColor = 'rgba(148,163,184,.12)';
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    const gpuCanvas = $('#chart-gpu');
    const hostCanvas = $('#chart-host');
    if (!gpuCanvas || !hostCanvas) return;
    const baseOptions = {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#101724',
          borderColor: '#26344a',
          borderWidth: 1,
          titleColor: '#e8eefb',
          bodyColor: '#c1ccdf',
          padding: 10,
        },
      },
      scales: {
        x: {
          grid: { color: 'rgba(148,163,184,.07)' },
          ticks: { maxTicksLimit: 6, font: { size: 10 } },
        },
        y: {
          min: 0,
          max: 100,
          grid: { color: 'rgba(148,163,184,.08)' },
          ticks: { maxTicksLimit: 5, font: { size: 10 }, callback: (value) => `${value}%` },
        },
      },
    };
    state.charts.gpu = new Chart(gpuCanvas, {
      type: 'line',
      data: { labels: [], datasets: [] },
      options: { ...baseOptions },
    });
    state.charts.host = new Chart(hostCanvas, {
      type: 'line',
      data: { labels: [], datasets: [] },
      options: { ...baseOptions },
    });
  }

  function destroyCharts() {
    Object.values(state.charts).forEach((chart) => {
      try { chart.destroy(); } catch { /* ignore */ }
    });
    state.charts = {};
  }

  async function loadHistory() {
    try {
      state.history = await api('/api/metrics/history?minutes=60');
      updateCharts();
    } catch {
      /* history is optional */
    }
  }

  function updateCharts() {
    const history = state.history;
    if (!history || !state.charts.gpu || !state.charts.host) return;
    const hostRows = history.host || [];
    const labels = hostRows.map((row) => new Date(row.ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }));
    const hostCpu = hostRows.map((row) => Number(row.cpu) || 0);
    const hostMem = hostRows.map((row) => Number(row.mem) || 0);
    const colors = ['#22d3ee', '#a78bfa', '#34d399', '#fbbf24', '#60a5fa', '#fb7185', '#e879f9', '#f97316'];
    const gpuKeys = Object.keys(history.gpus || {}).sort((a, b) => Number(a) - Number(b));
    const gpuDatasets = gpuKeys.map((key, index) => {
      const rows = history.gpus[key] || [];
      const byTs = new Map(rows.map((row) => [row.ts, Number(row.util) || 0]));
      return {
        label: `GPU${key}`,
        data: hostRows.map((row) => byTs.get(row.ts) ?? null),
        borderColor: colors[index % colors.length],
        backgroundColor: 'transparent',
        borderWidth: 2,
        pointRadius: 0,
        tension: 0.3,
        spanGaps: true,
      };
    });
    state.charts.gpu.data.labels = labels;
    state.charts.gpu.data.datasets = gpuDatasets;
    state.charts.gpu.update('none');
    state.charts.host.data.labels = labels;
    state.charts.host.data.datasets = [
      { label: 'CPU', data: hostCpu, borderColor: '#22d3ee', backgroundColor: 'transparent', borderWidth: 2, pointRadius: 0, tension: 0.3 },
      { label: '内存', data: hostMem, borderColor: '#a78bfa', backgroundColor: 'transparent', borderWidth: 2, pointRadius: 0, tension: 0.3 },
    ];
    state.charts.host.update('none');
    const legend = $('#chart-gpu-legend');
    if (legend) {
      legend.innerHTML = gpuDatasets.map((dataset) => `<span><i style="background:${dataset.borderColor}"></i>${dataset.label}</span>`).join('');
    }
    const gpuEmpty = $('#chart-gpu-empty');
    const hostEmpty = $('#chart-host-empty');
    if (gpuEmpty) gpuEmpty.classList.toggle('hidden', labels.length > 0);
    if (hostEmpty) hostEmpty.classList.toggle('hidden', labels.length > 0);
    const gpuBox = $('.chart-box', $('#chart-gpu')?.closest('.card'));
    const hostBox = $('.chart-box', $('#chart-host')?.closest('.card'));
    if (gpuBox) gpuBox.classList.toggle('hidden', labels.length === 0);
    if (hostBox) hostBox.classList.toggle('hidden', labels.length === 0);
  }

  // ------------------------------------------------------------------
  // Modals
  // ------------------------------------------------------------------
  function openModal(html, options = {}) {
    const root = $('#modal-root');
    root.innerHTML = `<div class="modal-backdrop" data-modal-backdrop><div class="modal ${options.size || ''}" role="dialog" aria-modal="true">${html}</div></div>`;
    document.body.classList.add('modal-open');
    state.modalOpen = true;
    const focusable = $('#modal-root input:not([type=hidden]), #modal-root textarea, #modal-root select, #modal-root button');
    if (focusable) window.setTimeout(() => focusable.focus(), 60);
  }

  function closeModal() {
    if (state.taskPoll) {
      window.clearInterval(state.taskPoll);
      state.taskPoll = null;
    }
    const root = $('#modal-root');
    root.innerHTML = '';
    document.body.classList.remove('modal-open');
    state.modalOpen = false;
    state.currentTask = null;
  }

  function modalHeader(title, subtitle, extra = '') {
    return `
      <div class="modal-header">
        <div><h2>${escapeHtml(title)}</h2>${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}</div>
        <div class="flex gap-8">${extra}<button class="icon-btn subtle modal-close" data-close-modal title="关闭">${icon('x')}</button></div>
      </div>
    `;
  }

  async function openCreateModal() {
    try {
      if (!state.overview) await refreshOverview();
    } catch (error) {
      toast(error.message, 'error');
      return;
    }
    let images = [];
    try {
      const data = await api('/api/images');
      state.images = data;
      images = data.images || [];
    } catch {
      /* image list is optional */
    }
    const overview = state.overview;
    const meta = overview.meta || {};
    const cap = overview.capacity || {};
    const now = overview.capacity_now || {};
    const remainingCpu = Math.max(0, (now.cpu_capacity || cap.cpu_capacity || 0) - (now.cpu_allocated || 0));
    const remainingMem = Math.max(0, (now.mem_capacity_gb || cap.mem_capacity_gb || 0) - (now.mem_allocated_gb || 0));
    const remainingDisk = Math.max(0, (now.disk_workspace_capacity_gb || 0) - (now.disk_allocated_gb || 0));
    const poolSummary = (now.pools || [])
      .map((pool) => `${pool.name} 剩 ${Math.round(Number(pool.remaining_gb || 0))} GB`)
      .join('、');
    const maxPoolRemaining = (now.pools || []).reduce(
      (max, pool) => Math.max(max, Number(pool.remaining_gb || 0)),
      0,
    );
    const allocatableDisk = maxPoolRemaining > 0 ? maxPoolRemaining : remainingDisk;
    const defaultCpu = Math.max(1, Math.min(16, remainingCpu || 1));
    const defaultMem = Math.max(1, Math.min(64, remainingMem || 1));
    const defaultDisk = Math.max(1, Math.min(100, Math.round(allocatableDisk || 1)));
    const defaultImage = meta.default_image || 'fastai/base:latest';
    const threadsPerCore = Number(meta.cpu_threads_per_core || cap.cpu_threads_per_core || 2);
    const threadsTotal = Number(meta.cpu_threads_total || cap.cpu_threads_total || 0);
    const imageTags = Array.from(new Set([defaultImage, ...images.map((image) => image.tag)])).filter(Boolean);
    let retained = [];
    try {
      const data = await api('/api/workspaces/retained');
      retained = data.workspaces || [];
    } catch {
      /* retained workspace list is optional */
    }
    state.retainedWorkspaces = retained;
    const retainedOptions = retained.map((workspace) => `
      <option value="${escapeAttr(workspace.instance_id)}"
              data-used-gb="${escapeAttr(workspace.used_gb)}"
              data-disk-gb="${escapeAttr(workspace.disk_gb)}">
        ${escapeHtml(workspace.name)} / ${escapeHtml(workspace.customer_name || '—')}
        · 已用 ${Number(workspace.used_gb || 0).toFixed(2)} GB
        / 配额 ${workspace.disk_gb} GB
        · 删除于 ${escapeHtml(formatDate(workspace.deleted_at))}
      </option>
    `).join('');
    const gpus = overview.gpus || [];
    const defaultExpiry = localDateTimeInput(new Date(Date.now() + 30 * 86400000));
    const gpuOptions = gpus.length ? gpus.map((gpu) => {
      const allocated = (gpu.allocations || []).length > 0;
      const external = (gpu.external_processes || []).length > 0;
      const stress = (gpu.stress_processes || []).length > 0;
      const idle = (gpu.idle_processes || []).length > 0;
      const disabled = allocated || external;
      const reason = external
        ? '外部进程占用'
        : allocated
          ? `已被 ${(gpu.allocations || [])[0]?.name || '实例'} 占用`
          : stress || idle
            ? '压力测试/空闲任务运行中（租用后自动停止）'
            : '空闲';
      return `
        <label class="gpu-option ${disabled ? 'is-disabled' : ''}" data-gpu-option>
          <input type="checkbox" name="gpu" value="${gpu.index}" ${disabled ? 'disabled' : ''}>
          <div class="gpu-option-top">
            <span class="gpu-option-title"><span class="dot"></span>GPU${gpu.index}</span>
            <span class="check">${icon('check')}</span>
          </div>
          <div class="gpu-option-meta">${escapeHtml(reason)} · ${fmtPct(gpu.util)} · ${fmtMB(gpu.memory_used_mb)}/${fmtMB(gpu.memory_total_mb)}</div>
          <div class="gpu-option-meta">${gpuNvlinkChips(gpu.index)}</div>
        </label>
      `;
    }).join('') : '<div class="alert alert-warning"><span class="alert-dot"></span><div class="alert-body"><strong>未检测到 GPU</strong><div class="alert-detail">仍可创建 CPU-only 实例，或检查 NVIDIA 驱动。</div></div></div>';

    openModal(`
      ${modalHeader('新建 GPU 实例', '选择客户、GPU 与资源配额')}
      <div class="modal-body">
        <form data-form="create-instance" id="create-form">
          <div class="form-section">
            <div class="form-section-title"><span class="step">1</span>客户与实例</div>
            <div class="form-grid">
              <label class="field"><span>实例名称 *</span><input id="create-name" name="name" maxlength="40" placeholder="例如 alice-a100" required></label>
              <label class="field"><span>客户名称 *</span><input id="create-customer" name="customer_name" maxlength="80" placeholder="例如 Alice / 某实验室" required></label>
              <label class="field"><span>联系方式</span><input id="create-contact" name="customer_contact" maxlength="200" placeholder="微信 / 邮箱 / 手机"></label>
              <label class="field"><span>镜像 *</span><select id="create-image" name="image">${imageTags.map((tag) => `<option value="${escapeAttr(tag)}"${tag === defaultImage ? ' selected' : ''}>${escapeHtml(tag)}</option>`).join('')}</select><span class="hint">默认基础镜像包含 SSH + JupyterLab。</span></label>
              <label class="field span-2"><span>工作区来源</span><select id="create-workspace-source" name="reuse_instance_id"><option value="">新建 workspace（空目录）</option>${retainedOptions}</select><span class="hint" id="create-workspace-hint">选择保留的 workspace 会直接挂载原目录，不复制；请确认是同一客户的数据，旧密码和 Token 不会保留。</span></label>
              <label class="field span-2"><span>备注</span><textarea id="create-notes" name="notes" maxlength="5000" placeholder="记录用途、付款方式、特殊要求…"></textarea></label>
            </div>
          </div>

          <div class="form-section">
            <div class="form-section-title"><span class="step">2</span>GPU 与 NVLink</div>
            <div class="form-grid">
              <div class="span-2">
                <div class="flex-between mb-8">
                  <span class="field-label">选择 GPU（可多选）</span>
                  <button type="button" class="btn btn-sm" data-action="recommend-gpu">${icon('zap')}选择 NVLink 配对</button>
                </div>
                <div class="gpu-select-grid" id="gpu-options">${gpuOptions}</div>
                <div id="gpu-link-summary">${gpuLinkSummary([])}</div>
                <div class="hint mt-8">当前空闲：${gpus.filter((gpu) => !(gpu.allocations || []).length && !(gpu.external_processes || []).length).map((gpu) => `GPU${gpu.index}`).join('、') || '无'}</div>
              </div>
            </div>
          </div>

          <div class="form-section">
            <div class="form-section-title"><span class="step">3</span>资源配额</div>
            <div class="form-grid">
              <label class="field"><span>CPU 物理核数 *</span><input type="number" id="create-cpu" name="cpu_cores" min="1" step="1" value="${defaultCpu}" max="${Math.max(1, remainingCpu)}" required><span class="hint">剩余 ${remainingCpu} 核 · 1 核 = ${threadsPerCore} 线程（共 ${threadsTotal} 线程，系统预留 ${cap.cpu_reserve || 0} 核）</span></label>
              <label class="field"><span>内存 GB *</span><input type="number" id="create-memory" name="memory_gb" min="1" step="1" value="${defaultMem}" max="${Math.max(1, remainingMem)}" required><span class="hint">剩余 ${remainingMem} GB（已预留系统 ${cap.mem_reserve_gb || 0} GB）</span></label>
              <label class="field"><span>磁盘配额 GB *</span><input type="number" id="create-disk" name="disk_gb" min="1" step="1" value="${defaultDisk}" max="${Math.max(1, Math.round(allocatableDisk))}" required><span class="hint">单个存储池最多可分配 ${Math.round(allocatableDisk)} GB（合计剩余 ${Math.round(remainingDisk)} GB；${escapeHtml(poolSummary || '自动选择')}），自动放入空间充足的池；硬配额作用于 /workspace</span></label>
              <label class="field"><span>共享内存 GB</span><input type="number" id="create-shm" name="shm_gb" min="1" step="1" value="${Math.min(16, defaultMem)}"><span class="hint">PyTorch DataLoader 建议 8-32 GB</span></label>
            </div>
          </div>

          <div class="form-section">
            <div class="form-section-title"><span class="step">4</span>连接与计费</div>
            <div class="form-grid">
              <label class="field"><span>SSH 端口</span><input type="number" id="create-ssh-port" name="ssh_port" min="${meta.ssh_port_start || 20000}" max="${meta.ssh_port_end || 24999}" placeholder="自动分配"></label>
              <label class="field"><span>Jupyter 端口</span><input type="number" id="create-jupyter-port" name="jupyter_port" min="${meta.jupyter_port_start || 25000}" max="${meta.jupyter_port_end || 29999}" placeholder="自动分配"></label>
              <label class="field"><span>SSH / Jupyter 密码</span><input type="text" id="create-password" name="password" minlength="6" maxlength="128" placeholder="留空自动生成强密码"><span class="hint">创建后可在详情中查看或重置。</span></label>
              <label class="field"><span>到期时间（北京时间）</span><input type="datetime-local" id="create-expires" name="expires_at" value="${defaultExpiry}" step="60"></label>
              <label class="field"><span>月费（${escapeHtml(meta.currency || '¥')}）</span><input type="number" id="create-price" name="price_monthly" min="0" step="1" placeholder="可选，仅用于记录"></label>
              <label class="field"><span>SSH 公钥（可选）</span><input id="create-keys" name="authorized_keys" placeholder="ssh-ed25519 AAAA..."><span class="hint">填写后同时启用公钥登录。</span></label>
            </div>
          </div>

          <details class="mt-16">
            <summary class="hint" style="cursor:pointer">高级选项：环境变量</summary>
            <label class="field mt-8"><span>每行一个 KEY=VALUE</span><textarea id="create-extra-env" placeholder="HF_ENDPOINT=https://hf-mirror.com&#10;WANDB_MODE=offline"></textarea></label>
          </details>
          <div id="create-error" class="form-error-box hidden"></div>
        </form>
      </div>
      <div class="modal-footer">
        <button type="button" class="btn" data-close-modal>取消</button>
        <button type="submit" form="create-form" class="btn btn-primary" id="create-submit">${icon('plus')}创建实例</button>
      </div>
    `, { size: 'modal-lg' });
    updateGpuSelection();
    applyRetainedWorkspaceSelection();
  }

  function applyRetainedWorkspaceSelection() {
    const select = $('#create-workspace-source');
    const disk = $('#create-disk');
    const hint = $('#create-workspace-hint');
    if (!select || !disk) return;
    const option = select.selectedOptions[0];
    if (!select.value || !option) {
      disk.min = '1';
      if (hint) {
        hint.textContent =
          '选择保留的 workspace 会直接挂载原目录，不复制；请确认是同一客户的数据，旧密码和 Token 不会保留。';
      }
      return;
    }
    const used = Number(option.dataset.usedGb || 0);
    const oldDisk = Number(option.dataset.diskGb || 0);
    const min = Math.max(1, Math.ceil(used));
    const max = Number(disk.max || 0);
    let target = Math.max(min, Math.ceil(oldDisk || min));
    if (max && target > max) target = max;
    disk.min = String(min);
    disk.value = String(Math.max(min, target));
    if (hint) {
      hint.textContent =
        `直接复用原目录，不复制；请确认是同一客户的数据。已用 ${used.toFixed(2)} GB，` +
        `新配额至少 ${min} GB；旧密码和 Token 不会保留。`;
    }
  }

  async function submitCreate(form) {
    const errorBox = $('#create-error');
    const submit = $('#create-submit');
    const showError = (message) => {
      if (!errorBox) return;
      errorBox.textContent = message;
      errorBox.classList.remove('hidden');
    };
    if (errorBox) errorBox.classList.add('hidden');
    const body = {
      name: ($('#create-name')?.value || '').trim(),
      customer_name: ($('#create-customer')?.value || '').trim(),
      customer_contact: ($('#create-contact')?.value || '').trim(),
      image: ($('#create-image')?.value || '').trim(),
      gpu_ids: selectedGpuIds(),
      cpu_cores: Number($('#create-cpu')?.value || 0),
      memory_gb: Number($('#create-memory')?.value || 0),
      disk_gb: Number($('#create-disk')?.value || 0),
      shm_gb: Number($('#create-shm')?.value || 0) || null,
      ssh_port: $('#create-ssh-port')?.value ? Number($('#create-ssh-port').value) : null,
      jupyter_port: $('#create-jupyter-port')?.value ? Number($('#create-jupyter-port').value) : null,
      password: ($('#create-password')?.value || '').trim() || null,
      notes: ($('#create-notes')?.value || '').trim(),
      price_monthly: $('#create-price')?.value ? Number($('#create-price').value) : null,
      expires_at: $('#create-expires')?.value || null,
      authorized_keys: ($('#create-keys')?.value || '').trim(),
      extra_env: parseEnv($('#create-extra-env')?.value || ''),
      reuse_instance_id: $('#create-workspace-source')?.value || null,
    };
    if (!body.name || !body.customer_name) {
      showError('实例名称和客户名称不能为空');
      return;
    }
    if (!body.cpu_cores || !body.memory_gb || !body.disk_gb) {
      showError('CPU、内存和磁盘必须大于 0');
      return;
    }
    if (body.reuse_instance_id) {
      const option = $('#create-workspace-source')?.selectedOptions?.[0];
      const used = Number(option?.dataset.usedGb || 0);
      if (body.disk_gb < used) {
        showError(`保留的 workspace 已使用 ${used.toFixed(2)} GB，磁盘配额不能低于该值`);
        return;
      }
    }
    submit.disabled = true;
    submit.innerHTML = '<span class="spinner"></span> 创建中…';
    try {
      const data = await api('/api/instances', { method: 'POST', body });
      closeModal();
      toast('实例创建成功', 'success');
      await refreshOverview(true);
      if (data.warnings?.length) toast(data.warnings.join('；'), 'warning', 6000);
      openCreatedModal(data.instance);
    } catch (error) {
      showError(error.message);
      toast(error.message, 'error', 6000);
    } finally {
      submit.disabled = false;
      submit.innerHTML = `${icon('plus')}创建实例`;
    }
  }

  function connectionText(instance) {
    const conn = instance.connection || {};
    const secrets = instance.secrets || {};
    return [
      `实例：${instance.name || ''}`,
      `客户：${instance.customer_name || ''}`,
      `GPU：${instance.gpu_label || 'CPU only'}`,
      `到期时间：${instance.expires_at ? formatDateTime(instance.expires_at) + '（北京时间）' : '未设置'}`,
      `SSH root：${conn.ssh_command || ''}`,
      `SSH dev：${conn.dev_ssh_command || ''}`,
      `密码：${secrets.ssh_password || ''}`,
      `Jupyter：${conn.jupyter_url || ''}`,
      `Jupyter Token：${secrets.jupyter_token || ''}`,
      '',
      '--------------------',
      '【简易用户手册 / 注意事项】',
      '1. 数据持久化：只有 /workspace 会长期保留。代码、模型、数据集、Notebook 请放在 /workspace。',
      '2. /root、/tmp、/opt、/usr、/home/dev 等容器内目录不持久；实例重建或调整 CPU/内存/GPU/共享内存后会丢失。',
      '3. JupyterLab 默认根目录是 /workspace；SSH 登录后建议先 cd /workspace。',
      '4. 不要随意修改 LINUX 或 NVIDIA 内核驱动，错误安装可能导致容器崩溃。',
      '5. SSH 密码和 Jupyter Token 是敏感信息，请勿转发给无关人员。',
      '6. 长时间任务建议使用 tmux/screen，并定期保存 checkpoint；管理员调整 CPU/内存/GPU/共享内存时容器会重建，运行中的进程会中断。',
      '7. 磁盘配额超过上限会写入失败；HuggingFace / Torch / pip 缓存已指向 /workspace/.cache，请定期清理。',
      '8. /dev/shm 用于 PyTorch DataLoader 等共享内存；默认 16GB。如出现 Bus error 或 DataLoader worker killed，请联系管理员调整。',
      '9. GPU、功耗上限和宿主机状态由管理员维护；不要尝试 nvidia-smi -pl 或重启宿主机。GPU 异常时请联系管理员。',
      '10. 到期、续费、备份、迁移等请提前联系管理员。',
    ].join('\n');
  }

  function openPowerModal(index) {
    const gpu = (state.overview?.gpus || []).find(
      (item) => Number(item.index) === Number(index),
    );
    if (!gpu) {
      toast('GPU 不存在', 'error');
      return;
    }
    const min = Number(gpu.power_min_w || 0);
    const max = Number(gpu.power_max_w || 0);
    const current = Number(gpu.power_limit_w || 0);
    const low = min > 0 ? min : 50;
    const high = max > 0 ? max : 1000;
    const value = current > 0 ? current : low;
    openModal(`
      ${modalHeader(`调节 GPU${gpu.index} 功耗上限`, gpu.name || '')}
      <div class="modal-body">
        <div class="alert alert-warning mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>这是物理 GPU 级别设置</strong><div class="alert-detail">会立即影响这张卡和正在使用它的实例；宿主重启或驱动重载后可能恢复默认值。</div></div></div>
        <form data-form="gpu-power" data-id="${gpu.index}">
          <label class="field"><span>功耗上限（W）</span><input type="number" name="watts" min="${low}" max="${high}" step="1" value="${value}" required><span class="hint">允许范围：${min > 0 ? `${min}-${max}` : `${low}-${high}`} W，当前 ${current || '—'} W</span></label>
          <input class="range" type="range" min="${low}" max="${high}" step="1" value="${value}" data-power-range>
        </form>
        <div id="power-error" class="form-error-box hidden"></div>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button class="btn btn-primary" data-action="confirm-power" data-id="${gpu.index}">${icon('zap')}应用</button>
      </div>
    `, { size: 'modal-sm' });
    const number = $('#modal-root input[name="watts"]');
    const range = $('#modal-root [data-power-range]');
    if (number && range) {
      range.addEventListener('input', () => { number.value = range.value; });
      number.addEventListener('input', () => { range.value = number.value; });
    }
  }

  async function submitPower(index) {
    const gpu = (state.overview?.gpus || []).find(
      (item) => Number(item.index) === Number(index),
    );
    const input = $('#modal-root input[name="watts"]');
    const errorBox = $('#power-error');
    const watts = Number(input?.value);
    const min = Number(gpu?.power_min_w || 0);
    const max = Number(gpu?.power_max_w || 0);
    const showError = (message) => {
      if (!errorBox) return;
      errorBox.textContent = message;
      errorBox.classList.remove('hidden');
    };
    if (!Number.isFinite(watts) || (min > 0 && watts < min) || (max > 0 && watts > max)) {
      showError(`请输入 ${min || ''}-${max || ''} W 之间的功耗`);
      return;
    }
    const button = $('#modal-root [data-action="confirm-power"]');
    if (button) button.disabled = true;
    try {
      await api(`/api/gpu/${index}/power`, {
        method: 'POST',
        body: { watts },
      });
      toast(`GPU${index} 功耗上限已设为 ${watts}W`, 'success');
      closeModal();
      await refreshOverview(true);
    } catch (error) {
      showError(error.message);
      toast(error.message, 'error');
    } finally {
      if (button) button.disabled = false;
    }
  }

  function openIdleModal(index) {
    const item = (state.overview?.idle || []).find(
      (gpu) => Number(gpu.gpu_index) === Number(index),
    );
    if (!item) {
      toast('GPU 不存在', 'error');
      return;
    }
    const envText = Object.entries(item.env || {})
      .map(([key, value]) => `${key}=${value}`)
      .join('\n');
    openModal(`
      ${modalHeader(`空闲任务 GPU${item.gpu_index}`, item.gpu_name || '')}
      <div class="modal-body">
        <div class="alert alert-info mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>自动调度</strong><div class="alert-detail">默认关闭；启用后，当 GPU 没有运行中的租户容器时自动启动任务（实例停止后任务会继续运行），租户创建、启动、重启或调整到这张 GPU 时会先自动停止。镜像和命令由管理员自行提供。</div></div></div>
        <form id="idle-config-form" data-form="idle-config" data-id="${item.gpu_index}">
          <label class="checkbox mb-12"><input type="checkbox" name="enabled" ${item.enabled ? 'checked' : ''}><span>启用这张 GPU 的空闲任务</span></label>
          <label class="field"><span>镜像</span><input name="image" value="${escapeAttr(item.image || '')}" placeholder="例如 your-registry/batch-job:latest" maxlength="300"><span class="hint">镜像必须先在“镜像”页面拉取；容器会用 nvidia runtime 只挂载这张 GPU。</span></label>
          <label class="field mt-12"><span>启动命令（容器内 /bin/sh -c 执行）</span><textarea name="command" maxlength="10000" placeholder="/opt/job/run.sh --input /workspace/input">${escapeHtml(item.command || '')}</textarea></label>
          <label class="field mt-12"><span>环境变量（每行 KEY=VALUE）</span><textarea name="env" placeholder="WALLET=...&#10;POOL=...">${escapeHtml(envText)}</textarea></label>
        </form>
        <div id="idle-error" class="form-error-box hidden"></div>
        <p class="hint mt-12">这是管理员功能。请自行确认任务镜像、命令和资源使用影响；面板只负责在空闲 GPU 上启停容器。</p>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button type="submit" form="idle-config-form" class="btn btn-primary">${icon('check')}保存</button>
      </div>
    `, { size: 'modal-sm' });
  }

  async function submitIdle(form) {
    const id = form.dataset.id;
    const enabled = Boolean(form.elements.enabled?.checked);
    const image = (form.elements.image?.value || '').trim();
    const command = (form.elements.command?.value || '').trim();
    const env = parseEnv(form.elements.env?.value || '');
    const errorBox = $('#idle-error');
    const showError = (message) => {
      if (!errorBox) return;
      errorBox.textContent = message;
      errorBox.classList.remove('hidden');
    };
    if (enabled && (!image || !command)) {
      showError('启用空闲任务时必须填写镜像和启动命令');
      return;
    }
    const button = $('#modal-root button[form="idle-config-form"]');
    if (button) button.disabled = true;
    try {
      await api(`/api/idle/${id}`, {
        method: 'PUT',
        body: { enabled, image, command, env },
      });
      toast(enabled ? '空闲任务已保存，GPU 空闲时会自动启动' : '空闲任务已停用', 'success');
      closeModal();
      await refreshOverview(true);
    } catch (error) {
      showError(error.message);
      toast(error.message, 'error', 6000);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function toggleIdle(index) {
    const item = (state.overview?.idle || []).find(
      (gpu) => Number(gpu.gpu_index) === Number(index),
    );
    if (!item) return;
    if (!item.enabled && (!item.image || !item.command)) {
      toast('请先配置任务镜像和启动命令', 'warning');
      openIdleModal(index);
      return;
    }
    try {
      await api(`/api/idle/${index}`, {
        method: 'PUT',
        body: {
          enabled: !item.enabled,
          image: item.image || '',
          command: item.command || '',
          env: item.env || {},
        },
      });
      toast(item.enabled ? '空闲任务已停用' : '空闲任务已启用', 'success');
      await refreshOverview(true);
    } catch (error) {
      toast(error.message, 'error', 6000);
    }
  }

  async function loadIdleLogs(index) {
    const pre = $('#idle-logs');
    if (!pre) return;
    pre.textContent = '加载中…';
    try {
      const data = await api(`/api/idle/${index}/logs?tail=300`);
      pre.textContent = data.logs || '（无日志）';
    } catch (error) {
      pre.textContent = `读取日志失败：${error.message}`;
    }
  }

  function openIdleLogs(index) {
    const item = (state.overview?.idle || []).find(
      (gpu) => Number(gpu.gpu_index) === Number(index),
    );
    openModal(`
      ${modalHeader(`空闲任务日志 GPU${index}`, item?.gpu_name || '')}
      <div class="modal-body">
        <pre class="log-viewer" id="idle-logs">加载中…</pre>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>关闭</button>
        <button class="btn" data-action="refresh-idle-logs" data-id="${index}">${icon('refresh')}刷新</button>
      </div>
    `, { size: 'modal-lg' });
    loadIdleLogs(index);
  }

  function selectedResizeGpuIds() {
    return $$('#resize-gpu-options input[name="gpu"]:checked')
      .map((input) => Number(input.value))
      .sort((a, b) => a - b);
  }

  function updateResizeGpuSelection() {
    $$('#resize-gpu-options .gpu-option').forEach((option) => {
      const input = $('input', option);
      option.classList.toggle('is-selected', Boolean(input?.checked));
    });
    const summary = $('#resize-gpu-link-summary');
    if (summary) {
      summary.outerHTML = gpuLinkSummary(selectedResizeGpuIds()).replace(
        'class="link-summary"',
        'id="resize-gpu-link-summary" class="link-summary"',
      );
    }
  }

  function recommendResizeGpuPair() {
    const instance = state.detail?.instance;
    if (!instance) return;
    const current = new Set((instance.gpu_ids || []).map(Number));
    const gpus = state.overview?.gpus || [];
    const available = gpus
      .filter((gpu) => {
        const index = Number(gpu.index);
        const others = (gpu.allocations || []).filter(
          (item) => item.id !== instance.id,
        );
        const external =
          (gpu.external_processes || []).length > 0 && !current.has(index);
        return others.length === 0 && !external;
      })
      .map((gpu) => Number(gpu.index));
    const pair = (state.overview?.topology?.nvlink_pairs || []).find(
      (link) => available.includes(link.a) && available.includes(link.b),
    );
    $$('#resize-gpu-options input[name="gpu"]').forEach((input) => {
      input.checked = false;
    });
    if (pair) {
      const a = $(`#resize-gpu-options input[name="gpu"][value="${pair.a}"]`);
      const b = $(`#resize-gpu-options input[name="gpu"][value="${pair.b}"]`);
      if (a) a.checked = true;
      if (b) b.checked = true;
      updateResizeGpuSelection();
      toast(`已选择 GPU${pair.a} + GPU${pair.b}（${pair.label}）`, 'success');
      return;
    }
    if (available.length >= 2) {
      available.slice(0, 2).forEach((index) => {
        const input = $(`#resize-gpu-options input[name="gpu"][value="${index}"]`);
        if (input) input.checked = true;
      });
      updateResizeGpuSelection();
      toast('没有可用的 NVLink 配对，已选择两张空闲 GPU', 'warning');
      return;
    }
    toast('当前没有足够的空闲 GPU', 'warning');
  }

  function openExpiryModal(id) {
    const instance =
      state.detail?.instance?.id === id
        ? state.detail.instance
        : (state.overview?.instances || []).find((item) => item.id === id);
    if (!instance) {
      toast('未找到实例', 'error');
      return;
    }
    const current = toDateTimeInput(instance.expires_at);
    openModal(`
      ${modalHeader('调整到期时间', `${instance.name} · 精确到分钟（北京时间）`)}
      <div class="modal-body">
        <form id="expiry-form" data-form="edit-expiry" data-id="${instance.id}">
          <label class="field"><span>到期时间（Asia/Shanghai）</span>
            <input type="datetime-local" id="expiry-input" name="expires_at" value="${escapeAttr(current)}" step="60">
            <span class="hint">留空表示不限期。修改到期时间不会重启容器；若启用了到期自动停止，将在到期后约 30 秒内停止实例。</span>
          </label>
          <div class="flex gap-8 mt-12" style="flex-wrap:wrap">
            <button type="button" class="btn btn-sm" data-action="expiry-add" data-minutes="60">+1 小时</button>
            <button type="button" class="btn btn-sm" data-action="expiry-add" data-minutes="1440">+1 天</button>
            <button type="button" class="btn btn-sm" data-action="expiry-add" data-minutes="10080">+7 天</button>
            <button type="button" class="btn btn-sm" data-action="expiry-add" data-minutes="43200">+30 天</button>
            <button type="button" class="btn btn-sm" data-action="expiry-clear">清空（不限期）</button>
          </div>
        </form>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button class="btn btn-primary" type="submit" form="expiry-form">${icon('check')}保存</button>
      </div>
    `);
    const input = $('#expiry-input');
    if (input) window.setTimeout(() => input.focus(), 80);
  }

  function adjustExpiry(minutes) {
    const input = $('#expiry-input');
    if (!input) return;
    let base = input.value ? new Date(input.value) : new Date();
    if (Number.isNaN(base.getTime())) base = new Date();
    input.value = localDateTimeInput(new Date(base.getTime() + Number(minutes) * 60000));
  }

  function clearExpiryInput() {
    const input = $('#expiry-input');
    if (input) input.value = '';
  }

  async function submitExpiry(form) {
    const value = form.elements.expires_at.value || null;
    try {
      await api(`/api/instances/${form.dataset.id}`, {
        method: 'PATCH',
        body: { expires_at: value },
      });
      toast('到期时间已更新', 'success');
      closeModal();
      await refreshOverview(true);
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  function openResizeModal(id) {
    const instance = state.detail?.instance;
    if (!instance || instance.id !== id) {
      openDetail(id);
      return;
    }
    const cap = state.overview?.capacity || {};
    const now = state.overview?.capacity_now || cap;
    const threadsPerCore = Number(
      state.overview?.meta?.cpu_threads_per_core || cap.cpu_threads_per_core || 2,
    );
    const currentCpu = Number(instance.cpu_physical ?? instance.cpu_cores ?? 1);
    const currentGpuIds = (instance.gpu_ids || []).map(Number);
    const allocatedCpu = Number(now.cpu_allocated ?? cap.cpu_allocated ?? 0);
    const allocatedMem = Number(now.mem_allocated_gb ?? cap.mem_allocated_gb ?? 0);
    const allocatedDisk = Number(now.disk_allocated_gb ?? cap.disk_allocated_gb ?? 0);
    const remainingCpu = Math.max(
      1,
      Number(now.cpu_capacity ?? cap.cpu_capacity ?? 0) -
        Math.max(0, allocatedCpu - currentCpu),
    );
    const remainingMem = Math.max(
      1,
      Number(now.mem_capacity_gb ?? cap.mem_capacity_gb ?? 0) -
        Math.max(0, allocatedMem - Number(instance.memory_gb)),
    );
    const pools = now.pools || cap.pools || [];
    const instancePool = pools.find((pool) => pool.id === instance.storage_pool);
    const remainingDisk = instancePool
      ? Math.max(
          1,
          Number(instancePool.capacity_gb || 0) -
            Math.max(
              0,
              Number(instancePool.allocated_gb || 0) - Number(instance.disk_gb),
            ),
        )
      : Math.max(
          1,
          Number(now.disk_workspace_capacity_gb ?? 0) -
            Math.max(0, allocatedDisk - Number(instance.disk_gb)),
        );
    const diskPoolNote = instancePool ? ` · 存储池 ${instancePool.name}` : '';
    const usedDisk = Number(instance.disk?.used_bytes || 0) / GIB;
    const gpus = state.overview?.gpus || [];
    const gpuOptions = gpus.length
      ? gpus
          .map((gpu) => {
            const index = Number(gpu.index);
            const isCurrent = currentGpuIds.includes(index);
            const others = (gpu.allocations || []).filter(
              (item) => item.id !== instance.id,
            );
            const external = (gpu.external_processes || []).length > 0;
            const stress = (gpu.stress_processes || []).length > 0;
            const idle = (gpu.idle_processes || []).length > 0;
            const disabled = others.length > 0 || (external && !isCurrent);
            const reason = others.length
              ? `已被 ${others[0]?.name || '其他实例'} 占用`
              : external && !isCurrent
                ? '外部进程占用'
                : isCurrent
                  ? '当前实例'
                  : stress || idle
                    ? '压力测试/空闲任务运行中（调整后自动停止）'
                    : '空闲';
            return `
              <label class="gpu-option ${disabled ? 'is-disabled' : ''}" data-gpu-option>
                <input type="checkbox" name="gpu" value="${gpu.index}" ${isCurrent ? 'checked' : ''} ${disabled ? 'disabled' : ''}>
                <div class="gpu-option-top">
                  <span class="gpu-option-title"><span class="dot"></span>GPU${gpu.index}</span>
                  <span class="check">${icon('check')}</span>
                </div>
                <div class="gpu-option-meta">${escapeHtml(reason)} · ${fmtPct(gpu.util)} · ${fmtMB(gpu.memory_used_mb)}/${fmtMB(gpu.memory_total_mb)}</div>
              </label>
            `;
          })
          .join('')
      : '<div class="alert alert-warning"><span class="alert-dot"></span><div class="alert-body"><strong>未检测到 GPU</strong></div></div>';
    const legacyNote = instance.cpu_legacy
      ? `<div class="alert alert-warning mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>当前是兼容 CPU 模型</strong><div class="alert-detail">${fmtNum(instance.cpu_threads, 0)} 线程，约 ${fmtNum(currentCpu, 0)} 核。应用后会转换为标准模型：1 核 = ${threadsPerCore} 线程。</div></div></div>`
      : '';
    openModal(`
      ${modalHeader('调整实例资源', `${instance.name} · ${instance.customer_name}`)}
      <div class="modal-body">
        <div class="alert alert-warning mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>CPU / 内存 / GPU / 共享内存变更会重建容器</strong><div class="alert-detail">运行中的进程会中断。只有 <strong>/workspace</strong>、SSH/Jupyter 密码、端口和数据盘会保留；<strong>/root、/tmp、/opt、/usr 等容器内数据会随重建丢失</strong>。只修改磁盘配额不会重启容器，也不会动 /workspace 文件。</div></div></div>
        ${legacyNote}
        <form id="resize-form" data-form="resize-instance" data-id="${instance.id}">
          <div class="form-section">
            <div class="form-section-title"><span class="step">1</span>资源配额</div>
            <div class="form-grid">
              <label class="field"><span>CPU 物理核数 *</span><input type="number" id="resize-cpu" name="cpu_cores" min="1" step="1" value="${currentCpu}" max="${Math.max(1, remainingCpu)}" required><span class="hint">可分配 ${remainingCpu} 核 · 1 核 = ${threadsPerCore} 线程</span></label>
              <label class="field"><span>内存 GB *</span><input type="number" id="resize-memory" name="memory_gb" min="1" step="1" value="${instance.memory_gb}" max="${Math.max(1, remainingMem)}" required><span class="hint">可分配 ${remainingMem} GB；内存变更需要重建</span></label>
              <label class="field"><span>磁盘配额 GB *</span><input type="number" id="resize-disk" name="disk_gb" min="1" step="1" value="${instance.disk_gb}" max="${Math.max(1, Math.round(remainingDisk))}" required><span class="hint">当前已用 ${usedDisk.toFixed(1)} GB${diskPoolNote}；只改磁盘不重启</span></label>
              <label class="field"><span>共享内存 GB</span><input type="number" id="resize-shm" name="shm_gb" min="1" step="1" value="${instance.shm_gb}" required><span class="hint">共享内存变更需要重建；建议 8–32GB</span></label>
            </div>
          </div>
          <div class="form-section">
            <div class="form-section-title"><span class="step">2</span>GPU 与 NVLink</div>
            <div class="flex-between mb-8">
              <span class="field-label">选择 GPU（可多选）</span>
              <button type="button" class="btn btn-sm" data-action="recommend-resize-gpu">${icon('zap')}选择 NVLink 配对</button>
            </div>
            <div class="gpu-select-grid" id="resize-gpu-options">${gpuOptions}</div>
            <div id="resize-gpu-link-summary">${gpuLinkSummary(currentGpuIds)}</div>
          </div>
          <label class="checkbox mt-12"><input type="checkbox" id="resize-confirm"><span>如果本次会重建容器，我确认只有 /workspace 数据会保留，/root、/tmp、/opt、/usr 等容器内数据可能丢失。</span></label>
          <div id="resize-error" class="form-error-box hidden"></div>
        </form>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button type="submit" form="resize-form" class="btn btn-primary">${icon('check')}应用资源</button>
      </div>
    `, { size: 'modal-lg' });
    updateResizeGpuSelection();
  }

  async function submitResize(form) {
    const id = form.dataset.id;
    const cpu = Number($('#resize-cpu')?.value);
    const memory = Number($('#resize-memory')?.value);
    const disk = Number($('#resize-disk')?.value);
    const shm = Number($('#resize-shm')?.value);
    const gpuIds = selectedResizeGpuIds();
    const errorBox = $('#resize-error');
    const showError = (message) => {
      if (!errorBox) return;
      errorBox.textContent = message;
      errorBox.classList.remove('hidden');
    };
    if (!cpu || !memory || !disk || !shm) {
      showError('CPU、内存、磁盘和共享内存都必须大于 0');
      return;
    }
    if (shm > memory) {
      showError('共享内存不能大于内存上限');
      return;
    }
    const instance = state.detail?.instance;
    const currentCpu = Number(instance?.cpu_physical ?? instance?.cpu_cores ?? 0);
    const currentGpus = (instance?.gpu_ids || []).map(Number).sort((a, b) => a - b);
    const needsRestart =
      !instance ||
      Math.abs(cpu - currentCpu) > 1e-6 ||
      memory !== Number(instance.memory_gb) ||
      shm !== Number(instance.shm_gb) ||
      JSON.stringify(gpuIds) !== JSON.stringify(currentGpus);
    if (needsRestart && !$('#resize-confirm')?.checked) {
      showError('本次调整需要重建容器，请先勾选确认：只有 /workspace 数据会保留');
      return;
    }
    const button = $('#modal-root button[form="resize-form"]');
    if (button) button.disabled = true;
    try {
      const data = await api(`/api/instances/${id}/resize`, {
        method: 'POST',
        body: {
          cpu_cores: cpu,
          memory_gb: memory,
          disk_gb: disk,
          shm_gb: shm,
          gpu_ids: gpuIds,
        },
      });
      toast(
        data.restarted
          ? '资源已更新，容器已重建'
          : '磁盘配额已更新，容器未重启',
        'success',
        5000,
      );
      closeModal();
      await refreshOverview(true);
      await openDetail(id);
    } catch (error) {
      showError(error.message);
      toast(error.message, 'error', 6000);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function openCreatedModal(instance) {
    const conn = instance.connection || {};
    const secrets = instance.secrets || {};
    openModal(`
      ${modalHeader('实例已创建', `${instance.name} · ${instance.customer_name}`)}
      <div class="modal-body">
        <div class="alert alert-info mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>容器正在启动</strong><div class="alert-detail">首次启动约需 10-30 秒，SSH / Jupyter 可能稍后可用。若使用自定义镜像，请确认镜像内包含 sshd 与 JupyterLab。</div></div></div>
        <div class="flex-between mb-12">
          <span class="field-label">连接信息</span>
          <button class="btn btn-sm btn-primary" data-copy="${escapeAttr(connectionText(instance))}" title="复制全部连接信息">${icon('copy')}复制全部连接信息</button>
        </div>
        <div class="connection-box">
          <div class="connection-line"><span class="label">GPU</span><code>${escapeHtml(instance.gpu_label || 'CPU only')}</code></div>
          <div class="connection-line"><span class="label">SSH</span><code>${escapeHtml(conn.ssh_command || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(conn.ssh_command || '')}" title="复制">${icon('copy')}</button></div>
          <div class="connection-line"><span class="label">密码</span><code class="secret-value">${escapeHtml(secrets.ssh_password || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(secrets.ssh_password || '')}" title="复制">${icon('copy')}</button></div>
          <div class="connection-line"><span class="label">Jupyter</span><code>${escapeHtml(conn.jupyter_url || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(conn.jupyter_url || '')}" title="复制">${icon('copy')}</button></div>
          <div class="connection-line"><span class="label">Token</span><code class="secret-value">${escapeHtml(secrets.jupyter_token || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(secrets.jupyter_token || '')}" title="复制">${icon('copy')}</button></div>
        </div>
        <p class="hint mt-12">这些凭据也可以在实例详情中重新查看或重置。请通过安全渠道发送给客户。</p>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>完成</button>
        <button class="btn btn-primary" data-action="view-instance" data-id="${instance.id}">${icon('eye')}打开详情</button>
      </div>
    `);
  }

  function openDetail(id) {
    const item = (state.overview?.instances || []).find((instance) => instance.id === id);
    state.detail = null;
    state.detailId = id;
    state.detailTab = 'overview';
    // Paint the modal immediately; the detail API now uses the monitor cache
    // instead of blocking on Docker's ~1s one-shot stats call.
    openModal(`
      ${modalHeader(item ? item.name : '实例详情', item ? `${item.customer_name} · 正在读取详情…` : '正在读取实例详情…')}
      <div class="modal-body" data-detail-loading="${id}">
        <div class="loading-state"><span class="spinner"></span><span>正在读取实例详情…</span></div>
      </div>
    `, { size: 'modal-lg' });
    api(`/api/instances/${id}`)
      .then((data) => {
        state.detail = data;
        if ($(`[data-detail-loading="${id}"]`)) {
          renderDetailModal();
        }
      })
      .catch((error) => {
        if ($(`[data-detail-loading="${id}"]`)) {
          closeModal();
        }
        toast(error.message, 'error');
      });
  }

  function detailStats(instance) {
    const stats = instance.stats || {};
    const disk = instance.disk || {};
    const memLimit = stats.mem_limit || (instance.memory_gb || 0) * GIB;
    return `
      <div class="detail-stats">
        <div class="detail-stat"><div class="label">CPU（占配额）</div><div class="value" data-detail-live="cpu">${fmtPct(cpuUsagePct(instance))}</div></div>
        <div class="detail-stat"><div class="label">内存</div><div class="value" data-detail-live="mem">${fmtGB(stats.mem_used || 0)} <small>/ ${fmtGB(memLimit)}</small></div></div>
        <div class="detail-stat"><div class="label">磁盘</div><div class="value" data-detail-live="disk">${fmtGB(disk.used_bytes || 0)} <small>/ ${instance.disk_gb} GB</small></div></div>
        <div class="detail-stat"><div class="label">到期（点击编辑）</div><div class="value"><button type="button" class="linklike" data-action="edit-expiry" data-id="${instance.id}" title="点击调整到期时间">${escapeHtml(formatDateTime(instance.expires_at))}</button></div></div>
      </div>
    `;
  }

  function renderDetailModal() {
    const data = state.detail;
    if (!data) return;
    const instance = data.instance;
    const events = data.events || [];
    const isRunning = instance.status === 'running';
    const actions = [
      isRunning
        ? `<button class="btn btn-sm btn-warning" data-action="stop-instance" data-id="${instance.id}">${icon('stop')}停止</button>`
        : `<button class="btn btn-sm btn-success" data-action="start-instance" data-id="${instance.id}" ${instance.status === 'missing' || instance.status === 'creating' ? 'disabled' : ''}>${icon('play')}启动</button>`,
      `<button class="btn btn-sm" data-action="restart-instance" data-id="${instance.id}" ${instance.status === 'missing' ? 'disabled' : ''}>${icon('restart')}重启</button>`,
      `<button class="btn btn-sm" data-action="resize" data-id="${instance.id}">${icon('settings')}调整资源</button>`,
      `<button class="btn btn-sm" data-action="reset-secret" data-id="${instance.id}">${icon('key')}重置密码</button>`,
      `<button class="btn btn-sm btn-danger" data-action="delete-instance" data-id="${instance.id}">${icon('trash')}删除</button>`,
    ].join('');
    openModal(`
      ${modalHeader('实例详情', `${instance.image} · 创建于 ${formatDate(instance.created_at)}`, `<span class="pill ${instance.status === 'running' ? 'pill-success' : instance.status === 'missing' ? 'pill-danger' : 'pill-muted'}"><span class="dot"></span>${escapeHtml((STATUS_META[instance.status] || [instance.status])[0])}</span>`)}
      <div class="modal-body">
        <div class="detail-hero">
          <div class="detail-title">
            <h2>${escapeHtml(instance.name)}</h2>
            <div class="sub">
              <span>${escapeHtml(instance.customer_name)}</span>
              ${instance.customer_contact ? `<span>· ${escapeHtml(instance.customer_contact)}</span>` : ''}
              <span>· ${escapeHtml(instance.gpu_label || 'CPU only')}</span>
              ${instance.cpu_legacy ? '<span class="pill pill-warning"><span class="dot"></span>CPU 兼容模式</span>' : ''}
              ${instance.expires_at ? `<button type="button" class="linklike" data-action="edit-expiry" data-id="${instance.id}" title="点击调整到期时间">${expiryPill(instance.days_left, instance.expired)}</button>` : expiryPill(null)}
            </div>
          </div>
          <div class="detail-actions">${actions}</div>
        </div>
        ${detailStats(instance)}
        <div class="tabs">
          ${[
            ['overview', '概览'],
            ['connection', '连接信息'],
            ['notes', '客户备注'],
            ['logs', '容器日志'],
            ['events', '操作记录'],
          ].map(([key, label]) => `<button class="tab ${state.detailTab === key ? 'is-active' : ''}" data-detail-tab="${key}">${label}</button>`).join('')}
        </div>
        <div id="detail-tab-panel">${detailTabHtml(state.detailTab, instance, events)}</div>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>关闭</button>
        <button class="btn btn-primary" data-action="view-instance" data-id="${instance.id}">${icon('refresh')}刷新详情</button>
      </div>
    `, { size: 'modal-lg' });
    if (state.detailTab === 'logs') loadDetailLogs(instance.id);
  }

  function detailTabHtml(tab, instance, events) {
    if (tab === 'overview') {
      const stats = instance.stats || {};
      const disk = instance.disk || {};
      const gpus = (instance.gpu_ids || []).map((gpuId) => {
        const gpu = (state.overview?.gpus || []).find((item) => item.index === Number(gpuId));
        return { id: Number(gpuId), gpu };
      });
      const links = instance.gpu_links || [];
      return `
        <div class="grid-2">
          <div>
            <div class="flex-between mb-8"><span class="field-label">CPU（占配额）</span><span class="small muted">${instance.cpu_legacy ? `${fmtNum(instance.cpu_threads, 0)} 线程（兼容模式，约 ${fmtNum(instance.cpu_physical, 0)} 核）` : `${fmtNum(instance.cpu_physical, 0)} 核 / ${fmtNum(instance.cpu_threads, 0)} 线程`}</span></div>
            ${progressBar(cpuUsagePct(instance), 100)}
            <div class="flex-between mb-8 mt-16"><span class="field-label">内存</span><span class="small muted">${fmtGB(stats.mem_used || 0)} / ${instance.memory_gb} GB</span></div>
            ${progressBar(stats.mem_used || 0, (stats.mem_limit || instance.memory_gb * GIB), 'violet')}
            <div class="flex-between mb-8 mt-16"><span class="field-label">工作区磁盘</span><span class="small muted">${fmtGB(disk.used_bytes || 0)} / ${instance.disk_gb} GB</span></div>
            ${progressBar(disk.used_bytes || 0, instance.disk_gb * GIB, 'success')}
            <div class="tiny muted mt-4">${disk.hard ? 'XFS 项目硬配额' : '软配额 / 仅统计'} · ${escapeHtml(disk.source || '')}</div>

            <div class="divider"></div>
            <div class="field-label mb-8">GPU 分配</div>
            ${gpus.length ? gpus.map(({ id, gpu }) => `
              <div class="mount-item mb-8">
                <div class="mount-top"><strong>GPU${id}</strong><span class="gpu-chip">${gpu ? fmtPct(gpu.util) : '—'}</span></div>
                <div class="mount-meta"><span>${gpu ? `${fmtMB(gpu.memory_used_mb)} / ${fmtMB(gpu.memory_total_mb)}` : 'GPU 状态不可用'}</span><span>${gpu ? `${gpu.temp}°C / ${gpu.power_w}W` : ''}</span></div>
              </div>
            `).join('') : '<span class="muted small">CPU-only 实例</span>'}
            <div class="gpu-chips-row mt-8">${links.map((link) => `<span class="link-chip ${link.nvlink ? '' : 'pcie'}">${link.nvlink ? `NVLink x${link.nvlinks}` : 'PCIe'} GPU${link.a} ↔ GPU${link.b}</span>`).join('') || '<span class="pill pill-muted">无跨卡互联</span>'}</div>
          </div>
          <div>
            <dl class="kv-list">
              <dt>容器 ID</dt><dd class="mono">${escapeHtml((instance.container_id || '').slice(0, 20) || '—')}</dd>
              <dt>容器名称</dt><dd class="mono">${escapeHtml(instance.container_name || '—')}</dd>
              <dt>镜像</dt><dd class="mono">${escapeHtml(instance.image || '—')}</dd>
              <dt>CPU 配额</dt><dd>${instance.cpu_legacy ? `${fmtNum(instance.cpu_threads, 0)} 线程（兼容模式，约 ${fmtNum(instance.cpu_physical, 0)} 核）` : `${fmtNum(instance.cpu_physical, 0)} 核 / ${fmtNum(instance.cpu_threads, 0)} 线程`}</dd>
              <dt>状态</dt><dd>${statusPill(instance.status)} ${healthPill(instance.health)}</dd>
              <dt>工作区</dt><dd class="mono">${escapeHtml(instance.workspace_path || '—')}</dd>
              <dt>SSH 端口</dt><dd>${instance.ssh_port}</dd>
              <dt>Jupyter 端口</dt><dd>${instance.jupyter_port}</dd>
              <dt>共享内存</dt><dd>${instance.shm_gb} GB</dd>
              <dt>月费</dt><dd>${instance.price_monthly == null ? '—' : `${escapeHtml(state.overview?.meta?.currency || '¥')}${instance.price_monthly}`}</dd>
              <dt>到期时间</dt><dd><button type="button" class="linklike" data-action="edit-expiry" data-id="${instance.id}" title="点击调整到期时间">${escapeHtml(formatDateTime(instance.expires_at))}（北京时间）</button></dd>
              <dt>创建时间</dt><dd>${escapeHtml(instance.created_at || '')}</dd>
              <dt>重启次数</dt><dd>${instance.restart_count ?? 0}</dd>
            </dl>
            ${instance.notes ? `<div class="divider"></div><div class="field-label mb-8">备注</div><p class="small soft" style="white-space:pre-wrap">${escapeHtml(instance.notes)}</p>` : ''}
          </div>
        </div>
      `;
    }
    if (tab === 'connection') {
      const conn = instance.connection || {};
      const secrets = instance.secrets || {};
      return `
        <div class="alert alert-info mb-16"><span class="alert-dot"></span><div class="alert-body"><strong>连接地址使用设置中的对外地址</strong><div class="alert-detail">${escapeHtml(conn.host || '')} · 如客户无法连接，请检查路由器端口转发与防火墙。</div></div></div>
        <div class="flex-between mb-12">
          <span class="field-label">连接信息</span>
          <button class="btn btn-sm btn-primary" data-copy="${escapeAttr(connectionText(instance))}" title="复制全部连接信息">${icon('copy')}复制全部连接信息</button>
        </div>
        <div class="connection-box">
          <div class="connection-line"><span class="label">SSH root</span><code>${escapeHtml(conn.ssh_command || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(conn.ssh_command || '')}" title="复制">${icon('copy')}</button></div>
          <div class="connection-line"><span class="label">SSH dev</span><code>${escapeHtml(conn.dev_ssh_command || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(conn.dev_ssh_command || '')}" title="复制">${icon('copy')}</button></div>
          <div class="connection-line"><span class="label">密码</span><span class="secret-row"><code class="secret-value" data-secret="password">${escapeHtml(secrets.ssh_password || '')}</code><button class="icon-btn subtle" data-toggle-secret="password" title="隐藏/显示">${icon('eye')}</button><button class="icon-btn subtle" data-copy="${escapeAttr(secrets.ssh_password || '')}" title="复制">${icon('copy')}</button></span></div>
          <div class="connection-line"><span class="label">Jupyter</span><code>${escapeHtml(conn.jupyter_url || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(conn.jupyter_url || '')}" title="复制">${icon('copy')}</button></div>
          <div class="connection-line"><span class="label">Token</span><span class="secret-row"><code class="secret-value" data-secret="token">${escapeHtml(secrets.jupyter_token || '')}</code><button class="icon-btn subtle" data-toggle-secret="token" title="隐藏/显示">${icon('eye')}</button><button class="icon-btn subtle" data-copy="${escapeAttr(secrets.jupyter_token || '')}" title="复制">${icon('copy')}</button></span></div>
        </div>
        <div class="divider"></div>
        <div class="flex-between">
          <div><strong class="fs-12">重置凭据</strong><p class="hint">会生成新的 SSH 密码和 Jupyter token，并重启运行中的容器。</p></div>
          <button class="btn btn-warning btn-sm" data-action="reset-secret" data-id="${instance.id}">${icon('key')}重置</button>
        </div>
        <div class="divider"></div>
        <div class="field-label mb-8">SSH 公钥</div>
        <p class="hint">如需为客户增加公钥，可在服务器上的 <span class="inline-code">${escapeHtml((state.overview?.meta?.data_root || '/mnt/fastai-data/fastai') + '/secrets')}</span> 下对应实例目录中写入 <span class="inline-code">authorized_keys</span>，然后重置凭据或重启容器。面板默认不在详情中展示私钥。</p>
      `;
    }
    if (tab === 'notes') {
      if (state.readOnly) {
        return `
          <dl class="kv-list">
            <dt>客户名称</dt><dd>${escapeHtml(instance.customer_name || '—')}</dd>
            <dt>联系方式</dt><dd>${escapeHtml(instance.customer_contact || '—')}</dd>
            <dt>月费</dt><dd>${instance.price_monthly == null ? '—' : `${escapeHtml(state.overview?.meta?.currency || '¥')}${instance.price_monthly}`}</dd>
            <dt>到期时间</dt><dd>${escapeHtml(formatDateTime(instance.expires_at))}（北京时间）</dd>
            <dt>备注</dt><dd style="white-space:pre-wrap">${escapeHtml(instance.notes || '—')}</dd>
          </dl>
          <p class="hint mt-12">节点端为只读监控模式；客户、到期时间与资源调整请由控制端统一修改。</p>
        `;
      }
      return `
        <form data-form="edit-instance" data-id="${instance.id}">
          <div class="form-grid">
            <label class="field"><span>客户名称</span><input name="customer_name" value="${escapeAttr(instance.customer_name || '')}" maxlength="80" required></label>
            <label class="field"><span>联系方式</span><input name="customer_contact" value="${escapeAttr(instance.customer_contact || '')}" maxlength="200"></label>
            <label class="field"><span>月费</span><input type="number" name="price_monthly" value="${instance.price_monthly == null ? '' : escapeAttr(instance.price_monthly)}" min="0" step="1"></label>
            <label class="field"><span>到期时间（北京时间）</span><input type="datetime-local" name="expires_at" value="${escapeAttr(toDateTimeInput(instance.expires_at))}" step="60"></label>
            <label class="field span-2"><span>备注</span><textarea name="notes" maxlength="5000" placeholder="记录用途、付款情况、特殊要求…">${escapeHtml(instance.notes || '')}</textarea></label>
          </div>
          <div class="flex gap-8 mt-16"><button type="submit" class="btn btn-primary">${icon('check')}保存备注</button></div>
        </form>
        <p class="hint mt-12">CPU / 内存 / GPU / 共享内存可在详情顶部“调整资源”中修改；会重建容器并保留 /workspace、密码和端口。仅调整磁盘配额不会重启容器。</p>
      `;
    }
    if (tab === 'logs') {
      return `
        <div class="flex-between mb-8"><span class="field-label">最近 300 行日志</span><button class="btn btn-sm" data-action="refresh-detail-logs" data-id="${instance.id}">${icon('refresh')}刷新</button></div>
        <pre class="log-viewer" id="detail-logs">加载中…</pre>
      `;
    }
    return `<div class="event-list">${events.length ? events.map((event) => `
      <div class="event-item">
        <span class="event-icon">${icon('activity')}</span>
        <div class="event-body"><strong>${escapeHtml(event.action)}</strong><span>${escapeHtml(event.detail || '')}</span></div>
        <span class="event-time">${escapeHtml(relativeTime(event.created_at))}</span>
      </div>
    `).join('') : '<div class="empty-state">暂无操作记录</div>'}</div>`;
  }

  function updateDetailPanel() {
    if (!state.detail) return;
    $$('#modal-root [data-detail-tab]').forEach((tab) => {
      tab.classList.toggle('is-active', tab.dataset.detailTab === state.detailTab);
    });
    const panel = $('#detail-tab-panel');
    if (panel) {
      panel.innerHTML = detailTabHtml(state.detailTab, state.detail.instance, state.detail.events || []);
      if (state.detailTab === 'logs') loadDetailLogs(state.detail.instance.id);
    }
  }

  async function loadDetailLogs(id) {
    const pre = $('#detail-logs');
    if (!pre) return;
    pre.textContent = '加载中…';
    try {
      const data = await api(`/api/instances/${id}/logs?tail=300`);
      pre.textContent = data.logs || '（无日志）';
    } catch (error) {
      pre.textContent = `读取日志失败：${error.message}`;
    }
  }

  function updateDetailLive() {
    if (!state.detail || !state.overview) return;
    const item = (state.overview.instances || []).find((instance) => instance.id === state.detailId);
    if (!item) return;
    const stats = item.stats || {};
    const disk = item.disk || {};
    const cpu = $('#modal-root [data-detail-live="cpu"]');
    const mem = $('#modal-root [data-detail-live="mem"]');
    const diskEl = $('#modal-root [data-detail-live="disk"]');
    if (cpu) cpu.textContent = fmtPct(cpuUsagePct(item));
    if (mem) mem.innerHTML = `${fmtGB(stats.mem_used || 0)} <small>/ ${fmtGB(stats.mem_limit || (item.memory_gb || 0) * GIB)}</small>`;
    if (diskEl) diskEl.innerHTML = `${fmtGB(disk.used_bytes || 0)} <small>/ ${item.disk_gb} GB</small>`;
  }

  async function refreshDetail() {
    if (!state.detailId) return;
    const tab = state.detailTab;
    await openDetail(state.detailId);
    if (tab !== 'overview') {
      state.detailTab = tab;
      updateDetailPanel();
    }
  }

  async function instanceAction(action, id, button) {
    if (button) button.disabled = true;
    try {
      await api(`/api/instances/${id}/${action}`, { method: 'POST' });
      toast(`已${({ start: '启动', stop: '停止', restart: '重启' })[action] || action}`, 'success');
      await refreshOverview(true);
      if (state.detailId === id && state.modalOpen) await refreshDetail();
    } catch (error) {
      toast(error.message, 'error', 6000);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function openDeleteModal(id) {
    const item = (state.overview?.instances || []).find((instance) => instance.id === id) || state.detail?.instance;
    if (!item) return;
    openModal(`
      ${modalHeader('删除实例', '此操作会停止并移除容器')}
      <div class="modal-body">
        <div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>确认删除 ${escapeHtml(item.name)}？</strong><div class="alert-detail">客户 ${escapeHtml(item.customer_name)} · GPU ${escapeHtml(item.gpu_label || 'CPU only')}。删除后 SSH / Jupyter 立即失效。</div></div></div>
        <form data-form="delete-instance" data-id="${id}" class="mt-16">
          <label class="checkbox"><input type="checkbox" name="keep_data"><span>保留工作区数据（仍占用磁盘，且不再计入面板配额统计；新建实例时可在“工作区来源”中直接复用）</span></label>
        </form>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button class="btn btn-danger" data-action="confirm-delete" data-id="${id}">${icon('trash')}确认删除</button>
      </div>
    `, { size: 'modal-sm' });
  }

  async function confirmDelete(id) {
    const keep = Boolean($('#modal-root input[name="keep_data"]')?.checked);
    try {
      await api(`/api/instances/${id}?keep_data=${keep ? 1 : 0}`, { method: 'DELETE' });
      closeModal();
      state.detail = null;
      state.detailId = null;
      toast(keep ? '实例已删除，工作区已保留' : '实例与工作区已删除', 'success');
      await refreshOverview(true);
    } catch (error) {
      toast(error.message, 'error', 6000);
    }
  }

  function openResetModal(id) {
    const item = (state.overview?.instances || []).find((instance) => instance.id === id) || state.detail?.instance;
    if (!item) return;
    openModal(`
      ${modalHeader('重置 SSH / Jupyter 凭据', item.name)}
      <div class="modal-body">
        <div class="alert alert-warning"><span class="alert-dot"></span><div class="alert-body"><strong>旧密码与 Token 将立即失效</strong><div class="alert-detail">如果容器正在运行，会自动重启以应用新密码。</div></div></div>
        <form data-form="reset-secret" data-id="${id}" class="mt-16">
          <label class="field"><span>新密码（留空自动生成）</span><input type="text" name="password" minlength="6" maxlength="128" placeholder="留空使用随机强密码"></label>
        </form>
      </div>
      <div class="modal-footer">
        <button class="btn" data-close-modal>取消</button>
        <button class="btn btn-warning" data-action="confirm-reset-secret" data-id="${id}">${icon('key')}确认重置</button>
      </div>
    `, { size: 'modal-sm' });
  }

  async function confirmResetSecret(id) {
    const password = ($('#modal-root input[name="password"]')?.value || '').trim() || null;
    try {
      const data = await api(`/api/instances/${id}/reset-secret`, { method: 'POST', body: { password } });
      toast('凭据已重置', 'success');
      if (state.detailId === id && state.modalOpen) {
        state.detail.instance.secrets = data.secrets;
        state.detail.instance.connection = data.connection;
      }
      if (state.modalOpen) closeModal();
      openModal(`
        ${modalHeader('凭据已重置', '请通过安全渠道发送给客户')}
        <div class="modal-body">
          <div class="connection-box">
            <div class="connection-line"><span class="label">SSH</span><code>${escapeHtml(data.connection?.ssh_command || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(data.connection?.ssh_command || '')}">${icon('copy')}</button></div>
            <div class="connection-line"><span class="label">密码</span><code class="secret-value">${escapeHtml(data.secrets?.ssh_password || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(data.secrets?.ssh_password || '')}">${icon('copy')}</button></div>
            <div class="connection-line"><span class="label">Jupyter</span><code>${escapeHtml(data.connection?.jupyter_url || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(data.connection?.jupyter_url || '')}">${icon('copy')}</button></div>
            <div class="connection-line"><span class="label">Token</span><code class="secret-value">${escapeHtml(data.secrets?.jupyter_token || '')}</code><button class="icon-btn subtle" data-copy="${escapeAttr(data.secrets?.jupyter_token || '')}">${icon('copy')}</button></div>
          </div>
        </div>
        <div class="modal-footer"><button class="btn btn-primary" data-close-modal>完成</button></div>
      `, { size: 'modal-sm' });
      await refreshOverview(true);
    } catch (error) {
      toast(error.message, 'error', 6000);
    }
  }

  // ------------------------------------------------------------------
  // Images / tasks
  // ------------------------------------------------------------------
  function openPullModal() {
    openModal(`
      ${modalHeader('拉取镜像', '从 Docker Hub 或私有仓库拉取')}
      <div class="modal-body">
        <form data-form="pull-image">
          <label class="field"><span>镜像地址</span><input name="image" placeholder="例如 pytorch/pytorch:2.14.1-cuda12.6-cudnn9-devel 或 nvidia/cuda:13.0.0-base-ubuntu24.04" required></label>
          <p class="hint mt-8">大镜像可能需要几分钟，任务会在后台执行，可关闭窗口。</p>
        </form>
      </div>
      <div class="modal-footer"><button class="btn" data-close-modal>取消</button><button class="btn btn-primary" data-action="confirm-pull">${icon('download')}开始拉取</button></div>
    `, { size: 'modal-sm' });
  }

  async function submitPull() {
    const image = ($('#modal-root input[name="image"]')?.value || '').trim();
    if (!image) { toast('请输入镜像地址', 'warning'); return; }
    try {
      const task = await api('/api/images/pull', { method: 'POST', body: { image } });
      openTaskModal(task);
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  function openBuildModal() {
    const meta = state.overview?.meta || {};
    openModal(`
      ${modalHeader('构建租户基础镜像', '在 pytorch/pytorch 基础上加入 SSH、JupyterLab 与常用工具')}
      <div class="modal-body">
        <form data-form="build-base">
          <div class="form-grid">
            <label class="field"><span>目标镜像标签</span><input name="tag" value="${escapeAttr(meta.default_image || 'fastai/base:latest')}" required></label>
            <label class="field"><span>基础镜像</span><input name="base_image" value="nvidia/cuda:13.0.0-base-ubuntu24.04" required></label>
          </div>
          <p class="hint mt-8">默认从本地已有的 562MB CUDA base 构建，主要耗时在下载 PyTorch/CUDA 依赖（约 3–5GB）。构建完成后即可创建实例。</p>
        </form>
      </div>
      <div class="modal-footer"><button class="btn" data-close-modal>取消</button><button class="btn btn-primary" data-action="confirm-build">${icon('layers')}开始构建</button></div>
    `, { size: 'modal-sm' });
  }

  async function submitBuild() {
    const tag = ($('#modal-root input[name="tag"]')?.value || '').trim();
    const baseImage = ($('#modal-root input[name="base_image"]')?.value || '').trim();
    if (!tag || !baseImage) { toast('镜像标签和基础镜像不能为空', 'warning'); return; }
    try {
      const task = await api('/api/system/build-base', { method: 'POST', body: { tag, base_image: baseImage } });
      openTaskModal(task);
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  function openTaskModal(task) {
    state.currentTask = task;
    openModal(`
      ${modalHeader(task.title || '后台任务', '任务在服务器后台执行，关闭窗口不会中断')}
      <div class="modal-body">
        <div class="flex-between mb-8"><span class="small muted" id="task-status">进行中</span><span class="small muted" id="task-progress-text">0%</span></div>
        <div class="progress"><span id="task-progress" style="width:0%"></span></div>
        <pre class="log-viewer mt-12" id="task-logs"></pre>
      </div>
      <div class="modal-footer"><button class="btn btn-primary" data-close-modal>关闭</button></div>
    `, { size: 'modal-lg' });
    updateTaskModal(task);
    if (state.taskPoll) window.clearInterval(state.taskPoll);
    state.taskPoll = window.setInterval(async () => {
      if (!state.currentTask) return;
      try {
        const latest = await api(`/api/tasks/${state.currentTask.id}`);
        state.currentTask = latest;
        updateTaskModal(latest);
        if (latest.status === 'done' || latest.status === 'failed') {
          window.clearInterval(state.taskPoll);
          state.taskPoll = null;
          if (latest.status === 'done') {
            toast(latest.message || '任务完成', 'success');
            state.images = null;
            if (state.view === 'images') renderImages(true);
            if (state.view === 'system') renderSystem(true);
          } else {
            toast(latest.error || '任务失败', 'error', 7000);
          }
        }
      } catch {
        /* keep polling */
      }
    }, 1000);
  }

  function updateTaskModal(task) {
    const status = $('#task-status');
    const progress = $('#task-progress');
    const text = $('#task-progress-text');
    const logs = $('#task-logs');
    if (status) status.textContent = task.status === 'done' ? '已完成' : task.status === 'failed' ? '失败' : '进行中';
    if (text) text.textContent = task.total > 0 ? `${Math.round((task.current / task.total) * 100)}%` : task.status === 'done' ? '100%' : '—';
    if (progress) progress.style.width = task.total > 0 ? `${Math.min(100, (task.current / task.total) * 100)}%` : task.status === 'done' ? '100%' : '30%';
    if (logs) {
      logs.textContent = (task.logs || []).join('\n');
      logs.scrollTop = logs.scrollHeight;
    }
  }

  // ------------------------------------------------------------------
  // System / settings actions
  // ------------------------------------------------------------------
  async function loadSystemLogs(unit) {
    state.logUnit = unit;
    const pre = $('#system-logs');
    if (pre) pre.textContent = '加载中…';
    try {
      const data = await api(`/api/system/logs?unit=${encodeURIComponent(unit)}&lines=300`);
      if (pre) pre.textContent = (data.lines || []).join('\n') || (data.error || '（无日志）');
    } catch (error) {
      if (pre) pre.textContent = `读取日志失败：${error.message}`;
    }
  }

  async function doBackup() {
    try {
      const data = await api('/api/system/backup', { method: 'POST' });
      toast(`备份已创建：${data.path}（${fmtBytes(data.size)}）`, 'success', 7000);
    } catch (error) {
      toast(error.message, 'error', 6000);
    }
  }

  function downloadDiagnostics() {
    if (!state.system) return;
    const blob = new Blob([JSON.stringify(state.system, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `fastai-diagnostics-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    toast('诊断信息已下载', 'success');
  }

  async function useImage(image) {
    try {
      await api('/api/settings', { method: 'POST', body: { default_image: image } });
      toast('默认镜像已更新', 'success');
      state.images = null;
      renderImages(true);
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  // ------------------------------------------------------------------
  // Event handlers
  // ------------------------------------------------------------------
  function setView(view) {
    if (!VIEW_META[view]) view = 'dashboard';
    if (state.modalOpen) closeModal();
    if (state.stressTimer) {
      window.clearInterval(state.stressTimer);
      state.stressTimer = null;
    }
    state.view = view;
    state.renderedView = null;
    destroyCharts();
    $$('.nav-item[data-view]').forEach((item) => item.classList.toggle('is-active', item.dataset.view === view));
    const meta = VIEW_META[view];
    const title = $('#page-title');
    const subtitle = $('#page-subtitle');
    if (title) title.textContent = meta[0];
    if (subtitle) subtitle.textContent = meta[1];
    closeSidebar();
    if (window.location.hash !== `#${view}`) {
      history.replaceState(null, '', `#${view}`);
    }
    renderCurrent(true);
  }

  function closeSidebar() {
    $('#sidebar')?.classList.remove('is-open');
    $('#sidebar-backdrop')?.classList.remove('is-open');
  }

  function openSidebar() {
    $('#sidebar')?.classList.add('is-open');
    $('#sidebar-backdrop')?.classList.add('is-open');
  }

  async function refreshAll() {
    try {
      await refreshOverview();
      if (state.view === 'workspaces') await loadWorkspaces(true);
      if (state.view === 'stress') await loadStressPage(true);
      if (state.view === 'usage') await renderUsage(true);
      if (state.view === 'rentals') await renderRentals(true);
      if (state.view === 'images') await renderImages(true);
      if (state.view === 'system') await renderSystem(true);
      if (state.view === 'settings') await renderSettings(true);
      if (state.view === 'dashboard') await loadHistory();
      toast('已刷新', 'success', 1600);
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  async function refreshOverview(silent = false) {
    try {
      const data = await api('/api/overview');
      state.overview = data;
      state.lastMessage = Date.now();
      applyReadOnlyMeta(data);
      setLive(true);
      updateSidebarStatus();
      renderCurrent();
      return data;
    } catch (error) {
      setLive(false);
      if (!silent) toast(error.message, 'error', 6000);
      throw error;
    }
  }

  function renderCurrent(force = false) {
    if (!state.overview) {
      const root = $('#view-root');
      if (root && force) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法连接后端</strong><div class="alert-detail">请检查 fastai-panel 服务状态。</div></div></div><div class="mt-12"><button class="btn" data-action="refresh">${icon('refresh')}重试</button></div>`;
      }
      return;
    }
    if (state.modalOpen) {
      updateDetailLive();
      return;
    }
    if (!force && state.renderedView === state.view) {
      updateLiveView();
      return;
    }
    switch (state.view) {
      case 'dashboard': renderDashboard(); break;
      case 'instances': renderInstances(); break;
      case 'workspaces': renderWorkspaces(); break;
      case 'gpu': renderGpu(); break;
      case 'stress': renderStress(); break;
      case 'usage': renderUsage(); break;
      case 'rentals': renderRentals(); break;
      case 'images': renderImages(); break;
      case 'system': renderSystem(); break;
      case 'settings': renderSettings(); break;
      default: renderDashboard();
    }
  }

  function updateLiveView() {
    switch (state.view) {
      case 'dashboard': updateDashboard(); break;
      case 'instances': updateInstancesTable(); updateSidebarStatus(); break;
      case 'gpu': updateGpuPage(); updateSidebarStatus(); break;
      default: updateSidebarStatus();
    }
  }

  function connectStream() {
    if (!window.EventSource) {
      state.pollTimer = window.setInterval(() => refreshOverview(true).catch(() => {}), 8000);
      return;
    }
    if (state.stream) state.stream.close();
    const stream = new EventSource('/api/stream');
    state.stream = stream;
    stream.onopen = () => setLive(true);
    stream.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        state.overview = data;
        state.lastMessage = Date.now();
        applyReadOnlyMeta(data);
        setLive(true);
        updateSidebarStatus();
        renderCurrent();
      } catch {
        /* ignore malformed event */
      }
    };
    stream.onerror = () => {
      setLive(false);
    };
  }

  function handleClick(event) {
    const closeButton = event.target.closest('[data-close-modal]');
    if (closeButton) {
      event.preventDefault();
      closeModal();
      return;
    }
    // Deliberately do not close on backdrop clicks: dragging from an input
    // and releasing outside the modal produces a click on the backdrop and
    // used to discard a half-filled create form. Use X / Cancel / Esc instead.
    const viewButton = event.target.closest('[data-view]');
    if (viewButton) {
      event.preventDefault();
      setView(viewButton.dataset.view);
      return;
    }
    const tabButton = event.target.closest('[data-detail-tab]');
    if (tabButton) {
      event.preventDefault();
      state.detailTab = tabButton.dataset.detailTab;
      updateDetailPanel();
      return;
    }
    const toggleSecret = event.target.closest('[data-toggle-secret]');
    if (toggleSecret) {
      event.preventDefault();
      const key = toggleSecret.dataset.toggleSecret;
      const code = $(`#modal-root [data-secret="${key}"]`);
      if (code) {
        const hidden = code.dataset.hidden === '1';
        code.dataset.hidden = hidden ? '0' : '1';
        code.style.filter = hidden ? '' : 'blur(5px)';
        toggleSecret.innerHTML = icon(hidden ? 'eye' : 'eyeOff');
      }
      return;
    }
    const copyButton = event.target.closest('[data-copy]');
    if (copyButton) {
      event.preventDefault();
      copyText(copyButton.dataset.copy || '');
      return;
    }
    const actionButton = event.target.closest('[data-action]');
    if (!actionButton) return;
    event.preventDefault();
    const action = actionButton.dataset.action;
    const id = actionButton.dataset.id;
    const readonlyBlocked = new Set([
      'create', 'start-instance', 'stop-instance', 'restart-instance', 'delete-instance',
      'confirm-delete', 'reset-secret', 'confirm-reset-secret', 'edit-expiry', 'expiry-add',
      'expiry-clear', 'edit-power', 'confirm-power', 'config-idle', 'toggle-idle', 'resize',
      'recommend-resize-gpu', 'recommend-gpu', 'use-image', 'pull-image', 'confirm-pull',
      'build-base', 'confirm-build', 'backup', 'delete-workspace', 'confirm-delete-workspace',
    ]);
    if (state.readOnly && readonlyBlocked.has(action)) {
      toast('节点端为只读监控模式，请在控制端执行此操作', 'warning');
      return;
    }
    if (action === 'create') { openCreateModal(); return; }
    if (action === 'refresh') { refreshAll(); return; }
    if (action === 'usage-range') {
      const nextRange = actionButton.dataset.range || '24h';
      if (nextRange !== state.usageRange) {
        state.usageRange = nextRange;
        state.usage = null;
        renderUsage(true);
      }
      return;
    }
    if (action === 'usage-custom-range') {
      const start = $('#usage-start')?.value || '';
      const end = $('#usage-end')?.value || '';
      if (!start || !end) { toast('请选择自定义开始和结束时间', 'warning'); return; }
      if (start >= end) { toast('结束时间必须晚于开始时间', 'warning'); return; }
      state.usageStart = start;
      state.usageEnd = end;
      state.usageRange = 'custom';
      state.usage = null;
      renderUsage(true);
      return;
    }
    if (action === 'refresh-usage') { state.usage = null; renderUsage(true); return; }
    if (action === 'refresh-rentals') { renderRentals(true); return; }
    if (action === 'refresh-stress') { loadStressPage(true); return; }
    if (action === 'refresh-workspaces') { loadWorkspaces(true); return; }
    if (action === 'delete-workspace') { openWorkspaceDeleteModal(actionButton.dataset.path || ''); return; }
    if (action === 'confirm-delete-workspace') { confirmDeleteWorkspace(actionButton); return; }
    if (action === 'refresh-images') { renderImages(true); return; }
    if (action === 'view-instance') { openDetail(id); return; }
    if (action === 'start-instance') { instanceAction('start', id, actionButton); return; }
    if (action === 'stop-instance') { instanceAction('stop', id, actionButton); return; }
    if (action === 'restart-instance') { instanceAction('restart', id, actionButton); return; }
    if (action === 'delete-instance') { openDeleteModal(id); return; }
    if (action === 'confirm-delete') { confirmDelete(id); return; }
    if (action === 'reset-secret') { openResetModal(id); return; }
    if (action === 'confirm-reset-secret') { confirmResetSecret(id); return; }
    if (action === 'refresh-detail-logs') { loadDetailLogs(id); return; }
    if (action === 'edit-expiry') { openExpiryModal(id); return; }
    if (action === 'expiry-add') { adjustExpiry(actionButton.dataset.minutes || 0); return; }
    if (action === 'expiry-clear') { clearExpiryInput(); return; }
    if (action === 'edit-power') { openPowerModal(id); return; }
    if (action === 'confirm-power') { submitPower(id); return; }
    if (action === 'config-idle') { openIdleModal(id); return; }
    if (action === 'toggle-idle') { toggleIdle(id); return; }
    if (action === 'idle-logs') { openIdleLogs(id); return; }
    if (action === 'refresh-idle-logs') { loadIdleLogs(id); return; }
    if (action === 'resize') { openResizeModal(id); return; }
    if (action === 'recommend-resize-gpu') { recommendResizeGpuPair(); return; }
    if (action === 'recommend-gpu') { recommendGpuPair(); return; }
    if (action === 'use-image') { useImage(actionButton.dataset.image); return; }
    if (action === 'pull-image') { openPullModal(); return; }
    if (action === 'confirm-pull') { submitPull(); return; }
    if (action === 'build-base') { openBuildModal(); return; }
    if (action === 'confirm-build') { submitBuild(); return; }
    if (action === 'backup') { doBackup(); return; }
    if (action === 'download-diagnostics') { downloadDiagnostics(); return; }
    if (action === 'refresh-logs') { loadSystemLogs($('#log-unit')?.value || state.logUnit); return; }
  }

  function recommendGpuPair() {
    const gpus = state.overview?.gpus || [];
    const available = gpus
      .filter((gpu) => !(gpu.allocations || []).length && !(gpu.external_processes || []).length)
      .map((gpu) => gpu.index);
    const pairs = state.overview?.topology?.nvlink_pairs || [];
    const pair = pairs.find((link) => available.includes(link.a) && available.includes(link.b));
    $$('#gpu-options input[name="gpu"]').forEach((input) => { input.checked = false; });
    if (pair) {
      const a = $(`#gpu-options input[name="gpu"][value="${pair.a}"]`);
      const b = $(`#gpu-options input[name="gpu"][value="${pair.b}"]`);
      if (a) a.checked = true;
      if (b) b.checked = true;
      updateGpuSelection();
      toast(`已选择 GPU${pair.a} + GPU${pair.b}（${pair.label}）`, 'success');
      return;
    }
    if (available.length >= 2) {
      const inputs = available.slice(0, 2).map((index) => $(`#gpu-options input[name="gpu"][value="${index}"]`));
      inputs.forEach((input) => { if (input) input.checked = true; });
      updateGpuSelection();
      toast('没有可用的 NVLink 配对，已选择两张空闲 GPU', 'warning');
      return;
    }
    toast('当前没有足够的空闲 GPU', 'warning');
  }

  function handleChange(event) {
    const target = event.target;
    if (target.id === 'log-unit') {
      loadSystemLogs(target.value);
      return;
    }
    if (target.matches('#gpu-options input[name="gpu"]')) {
      updateGpuSelection();
    }
    if (target.matches('#resize-gpu-options input[name="gpu"]')) {
      updateResizeGpuSelection();
    }
    if (target.id === 'create-workspace-source') {
      applyRetainedWorkspaceSelection();
    }
    if (target.id === 'workspace-filter') {
      state.workspaceFilter = target.value || 'all';
      renderWorkspacesTable();
    }
    if (target.matches('[data-stress-toggle]')) {
      if (state.readOnly) { target.checked = !target.checked; toast('节点端为只读监控模式，请在控制端执行压测', 'warning'); return; }
      toggleStressGpu(Number(target.dataset.stressToggle), target.checked);
      return;
    }
    if (target.id === 'stress-master-toggle') {
      if (state.readOnly) { target.checked = !target.checked; toast('节点端为只读监控模式，请在控制端执行压测', 'warning'); return; }
      toggleStressAll(target.checked);
      return;
    }
    if (target.id === 'stress-range') {
      state.stressRange = Number(target.value) || 30;
      const subtitle = $$('#view-root .chart-card .card-header p');
      if (subtitle.length >= 2) {
        subtitle[0].textContent = `单位 °C · 最近 ${state.stressRange} 分钟`;
        subtitle[1].textContent = `GPU 利用率 % · 最近 ${state.stressRange} 分钟`;
      }
      loadStressPage(false);
    }
  }

  async function handleSubmit(event) {
    const form = event.target.closest('form[data-form]');
    if (!form) return;
    event.preventDefault();
    const kind = form.dataset.form;
    if (state.readOnly && !['settings', 'password'].includes(kind)) {
      toast('节点端为只读监控模式，请在控制端执行此操作', 'warning');
      return;
    }
    if (kind === 'create-instance') { await submitCreate(form); return; }
    if (kind === 'edit-expiry') { await submitExpiry(form); return; }
    if (kind === 'gpu-power') { await submitPower(form.dataset.id); return; }
    if (kind === 'idle-config') { await submitIdle(form); return; }
    if (kind === 'resize-instance') { await submitResize(form); return; }
    if (kind === 'edit-instance') {
      const id = form.dataset.id;
      const payload = {
        customer_name: form.elements.customer_name.value.trim(),
        customer_contact: form.elements.customer_contact.value.trim(),
        notes: form.elements.notes.value,
        price_monthly: form.elements.price_monthly.value ? Number(form.elements.price_monthly.value) : null,
        expires_at: form.elements.expires_at.value || null,
      };
      try {
        await api(`/api/instances/${id}`, { method: 'PATCH', body: payload });
        toast('备注已保存', 'success');
        await refreshOverview(true);
        await refreshDetail();
      } catch (error) {
        toast(error.message, 'error');
      }
      return;
    }
    if (kind === 'settings') {
      const formData = new FormData(form);
      const payload = {
        panel_title: formData.get('panel_title'),
        public_host: formData.get('public_host'),
        default_image: formData.get('default_image'),
        currency: formData.get('currency'),
        auto_stop_expired: formData.get('auto_stop_expired') === 'on',
      };
      try {
        await api('/api/settings', { method: 'POST', body: payload });
        toast('设置已保存', 'success');
        state.settings = null;
        await renderSettings(true);
        const brand = $('.brand-text strong');
        if (brand) brand.textContent = payload.panel_title;
      } catch (error) {
        toast(error.message, 'error');
      }
      return;
    }
    if (kind === 'password') {
      const formData = new FormData(form);
      if (formData.get('new_password') !== formData.get('confirm_password')) {
        toast('两次输入的新密码不一致', 'error');
        return;
      }
      try {
        await api('/api/settings/password', {
          method: 'POST',
          body: { current_password: formData.get('current_password'), new_password: formData.get('new_password') },
        });
        toast('管理员密码已修改', 'success');
        form.reset();
      } catch (error) {
        toast(error.message, 'error');
      }
      return;
    }
    if (kind === 'delete-instance') {
      await confirmDelete(form.dataset.id);
      return;
    }
    if (kind === 'reset-secret') {
      await confirmResetSecret(form.dataset.id);
    }
  }

  function handleKeydown(event) {
    if (event.key === 'Escape' && state.modalOpen) closeModal();
  }

  async function init() {
    state.csrf = document.body.dataset.csrf || '';
    state.version = document.body.dataset.version || '';
    document.addEventListener('click', handleClick);
    document.addEventListener('change', handleChange);
    document.addEventListener('submit', handleSubmit);
    document.addEventListener('keydown', handleKeydown);
    $('#mobile-menu')?.addEventListener('click', openSidebar);
    $('#sidebar-backdrop')?.addEventListener('click', closeSidebar);
    $('#create-btn')?.addEventListener('click', () => {
      if (state.readOnly) { toast('节点端为只读监控模式，请在控制端创建实例', 'warning'); return; }
      openCreateModal();
    });
    $('#refresh-btn')?.addEventListener('click', refreshAll);
    const hash = window.location.hash.replace(/^#\/?/, '');
    const initialView = VIEW_META[hash] ? hash : 'dashboard';
    try {
      await refreshOverview(true);
      setView(initialView);
      connectStream();
      api('/api/images').then((data) => { state.images = data; }).catch(() => {});
    } catch (error) {
      const root = $('#view-root');
      if (root) {
        root.innerHTML = `<div class="alert alert-danger"><span class="alert-dot"></span><div class="alert-body"><strong>无法连接后端</strong><div class="alert-detail">${escapeHtml(error.message)}</div></div></div><div class="mt-12"><button class="btn" data-action="refresh">${icon('refresh')}重试</button></div>`;
      }
      setLive(false);
    }
    window.addEventListener('hashchange', () => {
      const next = window.location.hash.replace(/^#\/?/, '');
      if (VIEW_META[next] && next !== state.view) setView(next);
    });
    window.setInterval(() => {
      if (state.stream && state.lastMessage && Date.now() - state.lastMessage > 15000) {
        setLive(false);
      }
    }, 5000);
  }

  document.addEventListener('DOMContentLoaded', init);
})();
