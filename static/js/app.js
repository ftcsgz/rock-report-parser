import {
  state,
  refreshHealth,
  showConfiguration
} from './common.js';
import {
  mountReports
} from './reports.js?v=report-workspace-1';
import {
  mountDetail
} from './detail.js?v=report-workspace-1';
import {
  mountQuery,
  prefetchQueryFields
} from './query.js?v=report-workspace-1';
import { createRuntimeSession } from './runtime-session.js?v=report-workspace-1';

let unmount = () => {};

function scheduleQueryPrefetch() {
  const prepare = () => {
    if (state.route === 'reports' && !document.hidden && state.health?.database?.connected) {
      prefetchQueryFields();
    }
  };
  if (typeof window.requestIdleCallback === 'function') window.requestIdleCallback(prepare, { timeout: 1200 });
  else window.setTimeout(prepare, 150);
}

function navigate() {
  unmount();
  const [rawRoute, reportId, recordId] = location.hash.replace(/^#/, '').split('/');
  const route = ['reports', 'detail', 'query'].includes(rawRoute) ? rawRoute : 'reports';
  state.route = route;
  document.querySelectorAll('[data-nav]').forEach(link => {
    link.classList.toggle('active', link.dataset.nav === route);
    if (link.dataset.nav === route) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  const label = {
    reports: '报告管理',
    detail: '解析详情',
    query: '数据查询'
  } [route];
  document.querySelector('#breadcrumb-current').textContent = label;
  document.title = `${label} · 岩心报告智能解析系统`;
  const root = document.querySelector('#main');
  switch (route) {
    case 'query': unmount = mountQuery(root); break;
    case 'detail': unmount = mountDetail(root, reportId || state.selectedReport, recordId); break;
    default: unmount = mountReports(root, { onListReady: scheduleQueryPrefetch });
  }
  window.scrollTo(0, 0);
}
document.querySelector('#configuration-button').addEventListener('click', showConfiguration);
window.addEventListener('hashchange', navigate);
const runtimeSession = createRuntimeSession();
runtimeSession.start();
await refreshHealth();
navigate();
let statusPollTimer = null, statusPolling = false, pageActive = true, nextHealthCheck = Date.now() + 10000;
function scheduleStatusPoll() {
  clearTimeout(statusPollTimer);
  if (!pageActive) return;
  statusPollTimer = setTimeout(async () => {
    if (!pageActive || statusPolling) return;
    statusPolling = true;
    try {
      if (Date.now() >= nextHealthCheck) {
        await refreshHealth();
        nextHealthCheck = Date.now() + 10000;
      }
    } finally {
      statusPolling = false;
      scheduleStatusPoll();
    }
  }, 10000);
}
window.addEventListener('pagehide', () => {
  pageActive = false;
  clearTimeout(statusPollTimer);
});
window.addEventListener('pageshow', () => {
  pageActive = true;
  nextHealthCheck = 0;
  if (!statusPolling) scheduleStatusPoll();
});
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') {
    nextHealthCheck = 0;
    if (!statusPolling) scheduleStatusPoll();
  }
});
scheduleStatusPoll();
