export const state = {
  health: null,
  healthError: null,
  fields: [],
  reportTypes: [],
  selectedReport: null,
  queryDataRevision: 0,
  route: 'reports'
};
export function invalidateQueryData(url = '') {
  state.queryDataRevision += 1;
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('query-data-changed', { detail: { url } }));
  }
}
export function isRequestCancelled(error) {
  return error?.name === 'AbortError' || error?.name === 'CanceledError' || error?.code === 'ERR_CANCELED';
}
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(),
      value);
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key in node && !key.startsWith('aria')) node[key] = value;
    else node.setAttribute(key, value === true ? '' : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child !== null && child !== undefined && child !== false) node.append(child instanceof Node ? child : document
      .createTextNode(String(child)));
  }
  return node;
}
export function clear(node, ...children) {
  node.replaceChildren(...children.flat().filter(Boolean));
  return node;
}
export function button(text, onClick, cls = 'secondary-button', attrs = {}) {
  return el('button', {
    type: 'button',
    class: cls,
    onClick,
    ...attrs
  }, text);
}
export function badge(text, kind = 'neutral') {
  return el('span', {
    class: `badge ${kind}`
  }, text);
}
const statuses = {
  uploaded: ['待解析', 'neutral'],
  queued: ['待解析', 'neutral'],
  pending: ['待解析', 'neutral'],
  processing: ['正在解析', 'info'],
  reading: ['正在解析', 'info'],
  success: ['解析完成', 'success'],
  completed: ['解析完成', 'success'],
  partial: ['解析完成', 'success'],
  notices: ['解析完成', 'success'],
  review_required: ['解析完成', 'success'],
  failed: ['待解析', 'neutral'],
  interrupted: ['待解析', 'neutral']
};
export function statusBadge(value) {
  const [label, kind] = statuses[value] || statuses.uploaded;
  return badge(label, kind);
}
export function statusLabel(value) {
  return (statuses[value] || statuses.uploaded)[0];
}
export function notice(title, message, kind = 'warning', action) {
  return el('div', {
    class: `notice ${kind}`,
    role: kind === 'error' ? 'alert' : 'status'
  }, el('span', {
    class: 'notice-icon',
    'aria-hidden': 'true'
  }, kind === 'error' ? '!' : 'ⓘ'), el('div', {}, el('strong', {}, title), el('p', {}, message), action));
}
export function empty(title, message, action) {
  return el('div', {
    class: 'empty-state'
  }, el('div', {
    class: 'empty-icon',
    'aria-hidden': 'true'
  }, '▤'), el('strong', {}, title), el('p', {}, message), action);
}
export function loading(message = '正在读取数据…') {
  return el('div', {
    class: 'loading-block',
    role: 'status'
  }, message);
}
export function card(title, body, extra) {
  return el('section', {
    class: 'card'
  }, title ? el('div', {
    class: 'card-header'
  }, el('h2', {}, title), extra) : null, body);
}
export function foldableCard(title, body, { id, open = true }) {
  body.id = id;
  const summary = el('span', { class: 'fold-card-summary muted' });
  const toggle = button('', () => setOpen(body.hidden), 'text-button fold-card-toggle', { 'aria-controls': id });
  const node = el('section', { class: 'card fold-card' },
    el('div', { class: 'card-header fold-card-header' }, el('h2', {}, title), summary, toggle), body);
  function setOpen(value) {
    body.hidden = !value;
    summary.hidden = value;
    toggle.setAttribute('aria-expanded', String(value));
    toggle.setAttribute('aria-label', (value ? '收起' : '展开') + title);
    toggle.textContent = value ? '收起 ▴' : '展开 ▾';
  }
  setOpen(open);
  return { node, summary, setOpen };
}
export function pageHeading(title, subtitle, action, eyebrow) {
  return el('div', {
    class: 'page-heading'
  }, el('div', {}, eyebrow ? el('div', {
    class: 'eyebrow'
  }, eyebrow) : null, el('h1', {}, title), subtitle ? el('p', {
    class: 'page-subtitle'
  }, subtitle) : null), action);
}
export function formatDate(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false
  });
}
export function display(value) {
  if (value === null || value === undefined || value === '') return '—';
  if (Array.isArray(value)) return value.map(display).join(' ～ ');
  if (typeof value === 'object') {
    if ('min' in value || 'max' in value) return `${value.min??'—'} ～ ${value.max??'—'}`;
    return JSON.stringify(value);
  }
  return String(value);
}
export function errorMessage(error) {
  const detail = error?.response?.data?.detail;
  return typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(x => x.msg).join('；') : error
    ?.message === 'Network Error' ? '无法连接本地服务，请检查网站是否正在运行。' : error?.message || '请求未完成，请重试。';
}
export async function request(method, url, data, config = {}) {
  if (!window.axios) throw new Error('本地 Axios 文件未加载，请检查 static/vendor/axios.min.js。');
  const response = await window.axios({
    method,
    url,
    data,
    timeout: 30000,
    ...config
  });
  const readonlyPosts = new Set(['/api/query', '/api/export', '/api/export/comparison', '/api/query/quality', '/api/query/problems',
    '/api/runtime/heartbeat', '/api/runtime/release']);
  if (['post', 'put', 'patch', 'delete'].includes(String(method).toLowerCase()) &&
      !readonlyPosts.has(String(url).split('?')[0])) invalidateQueryData(url);
  return response.data;
}
export const api = {
  get: (url, params, config = {}) => request('get', url, undefined, {
    params,
    ...config
  }),
  post: (url, data, config) => request('post', url, data, config),
  patch: (url, data, config) => request('patch', url, data, config),
  delete: (url, config) => request('delete', url, undefined, config)
};
export function toast(message, kind = 'info') {
  const node = el('div', {
    class: `toast ${kind}`,
    role: kind === 'error' ? 'alert' : 'status'
  }, message);
  document.querySelector('#toasts').append(node);
  // A previous success should never cover the next drawer or its actions.
  function dismiss() {
    node.remove();
    clearTimeout(timer);
    document.removeEventListener('click', dismiss, true);
  }
  const timer = setTimeout(dismiss, 7000);
  if (kind === 'success') document.addEventListener('click', dismiss, { capture: true, once: true });
}
export function pagination(total, page, pageSize, onPage) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return el('div', {
    class: 'pagination'
  }, el('span', {}, `共 ${total} 条 · 每页 ${pageSize} 条`), el('div', {
    class: 'pagination-controls'
  }, button('上一页', () => onPage(page - 1), '', {
    disabled: page <= 1
  }), el('span', {}, `${page} / ${pages}`), button('下一页', () => onPage(page + 1), '', {
    disabled: page >= pages
  })));
}
export function table(headers, rows, cls = '') {
  return el('div', {
    class: 'table-wrap'
  }, el('table', {
    class: cls
  }, el('thead', {}, el('tr', {}, headers.map(x => el('th', {}, x)))), el('tbody', {}, rows.map(row => el(
    'tr', {}, row.map(x => el('td', {}, x)))))));
}
export function downloadLink(reportId, text = '下载原报告') {
  return el('a', {
    href: `/api/reports/${encodeURIComponent(reportId)}/original`,
    class: 'text-button',
    download: ''
  }, text);
}
let closeOverlay = null;
export function openPanel(title, {
  modal = false
} = {}) {
  if (closeOverlay) closeOverlay();
  const previousFocus = document.activeElement,
    root = document.querySelector('#overlay-root');
  const body = el('div', {
    class: modal ? 'modal-body' : 'drawer-body'
  });
  const heading = el('h2', {
    id: 'overlay-title'
  }, title);
  const close = () => {
    root.replaceChildren();
    document.body.style.overflow = '';
    document.removeEventListener('keydown', onKey);
    closeOverlay = null;
    if (previousFocus?.isConnected) previousFocus.focus();
  };
  const closeButton = button('×', close, 'close-button', {
    'aria-label': '关闭面板'
  });
  const panel = el('section', {
    class: modal ? 'modal' : 'drawer',
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': 'overlay-title'
  }, el('div', {
    class: modal ? 'modal-header' : 'drawer-header'
  }, heading, closeButton), body);
  const backdrop = el('div', {
    class: `overlay-backdrop ${modal?'modal-backdrop':''}`,
    onClick: e => {
      if (e.target === backdrop) close();
    }
  }, panel);

  function onKey(e) {
    if (e.key === 'Escape') close();
    if (e.key === 'Tab') {
      const focusable = [...panel.querySelectorAll('button,a[href],input,select,textarea,[tabindex="0"]')].filter(x => !
        x.disabled);
      const first = focusable[0],
        last = focusable.at(-1);
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last?.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first?.focus();
      }
    }
  }
  clear(root, backdrop);
  document.body.style.overflow = 'hidden';
  document.addEventListener('keydown', onKey);
  closeButton.focus();
  closeOverlay = close;
  return {
    body,
    close,
    panel
  };
}
export function meta(label, value) {
  return el('div', {}, el('div', {
    class: 'meta-label'
  }, label), el('div', {
    class: 'meta-value'
  }, display(value)));
}
export async function showSource(reportId, sourceId, {onBack} = {}) {
  if (!sourceId) {
    toast('这项内容没有可用的来源定位。');
    return;
  }
  const {
    body
  } = openPanel('原文来源');
  body.append(loading('正在读取真实来源…'));
  try {
    const source = await api.get(
      `/api/reports/${encodeURIComponent(reportId)}/sources/${encodeURIComponent(sourceId)}`);
    if(!body.isConnected)return;
    clear(body, el('div', {
      class: 'meta-grid'
    }, meta('报告文件',source.file_name),meta('来源标识', source.id || sourceId), meta('内容类型', source.kind || source.type)), el('h3', {}, '原文位置'), el(
      'div', {
        class: 'source-location'
      }, typeof source.location === 'object' ? Object.entries(source.location || {}).map(([k, v]) =>
        `${k}: ${display(v)}`).join(' · ') : source.location || '该来源未提供额外位置'), el('h3', {
      style: 'margin-top:24px'
    }, source.original_available===false ? '已保存的原文片段' : '提取的原文'), el('div', {
      class: 'source-excerpt'
    }, source.text || source.raw_text || '该来源未包含可显示文字。'));
    if (Array.isArray(source.rows) && source.rows.length) {
      const rows = source.rows.map(row => Array.isArray(row) ? row.map(c => typeof c === 'object' ? c.text ?? display(
        c) : c) : [display(row)]);
      body.append(table(rows[0], rows.slice(1)));
    }
    body.append(el('div', {
      class: 'source-link-row'
    }, el('span', {
      class: 'hint'
    }, 'Word 以段落或表格定位，页码仅在原文可确认时展示。'), source.original_available===false ? notice('原文件当前不可用',source.original_status,'warning') : downloadLink(reportId)));
  } catch (error) {
    if(!body.isConnected)return;
    clear(body, notice('来源读取失败', errorMessage(error), 'error'));
  }
  if(onBack && body.isConnected)body.prepend(button('← 返回数据',onBack,'text-button'));
}
export function sourceButton(reportId, sourceId, label = '查看来源') {
  return sourceId ? button(label, () => showSource(reportId, sourceId), 'text-button source-button') : el('span', {
    class: 'hint'
  }, '来源未提供');
}
export function showConfiguration() {
  const {
    body
  } = openPanel('连接与配置');
  const health = state.health;
  body.append(notice(health?.database?.connected ? 'MySQL 已连接' : 'MySQL 尚未就绪', health?.database?.message || state
    .healthError || '正在检查连接状态', health?.database?.connected ? 'success' : 'warning'), el('h3', {}, '在本机完成配置'), el(
    'p', {
      class: 'paragraph'
    }, '在项目根目录打开终端并运行以下命令。输入的数据库密码只保存在本机配置文件中。'), el('code', {
    class: 'command'
  }, '.\\.venv\\Scripts\\python.exe setup_local.py'), el('ol', {
    class: 'configuration-steps'
  }, el('li', {}, '填写实际的 MySQL 主机、端口、用户名和密码。'), el('li', {}, '确认本项目数据库名称，完成连接检查和初始化。'), el('li', {},
    '配置完成后，点击下方按钮重新检查连接。')), button('重新检查连接', async () => {
    await refreshHealth();
    showConfiguration();
  }, 'primary-button'));
}
export function databaseNotice() {
  if (state.health?.database?.connected) return null;
  return notice('数据库连接尚未就绪', state.health?.database?.message || state.healthError || '请完成本机 MySQL 配置后上传与查询报告。',
    'warning', button('查看配置步骤', showConfiguration, 'text-button'));
}
let healthRequestId = 0;
export async function refreshHealth() {
  const requestId = ++healthRequestId;
  try {
    const health = await request('get', '/api/health', undefined, { timeout: 5000 });
    if (requestId !== healthRequestId) return state.health;
    state.health = health;
    state.healthError = null;
  } catch (error) {
    if (requestId !== healthRequestId) return state.health;
    state.health = null;
    state.healthError = errorMessage(error);
  }
  const connected = Boolean(state.health?.database?.connected),
    dot = document.querySelector('#sidebar-dot');
  dot.className = `status-dot ${connected?'ready':'blocked'}`;
  document.querySelector('#sidebar-status').textContent = connected ? 'MySQL 已连接' : state.healthError ? '服务未连接' :
    state.health?.database?.configured ? 'MySQL 未连接' : 'MySQL 待配置';
  return state.health;
}
export const terminalStatuses = new Set(['success', 'partial', 'failed', 'interrupted', 'completed']);
export async function watchTask(taskId, onUpdate, {
  signal
} = {}) {
  while (!signal?.aborted) {
    let task;
    try {
      task = await api.get(`/api/tasks/${encodeURIComponent(taskId)}`, undefined, { signal });
    } catch (error) {
      if (signal?.aborted || isRequestCancelled(error)) return;
      onUpdate({
        status: 'poll_error',
        message: errorMessage(error)
      });
      return;
    }
    if (signal?.aborted) return;
    if (terminalStatuses.has(task.status)) invalidateQueryData();
    onUpdate(task);
    if (terminalStatuses.has(task.status)) return;
    await new Promise(resolve => setTimeout(resolve, 1600));
  }
}
