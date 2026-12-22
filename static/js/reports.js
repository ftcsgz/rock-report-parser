import {
  api,
  state,
  el,
  clear,
  button,
  badge,
  statusBadge,
  empty,
  loading,
  card,
  foldableCard,
  pageHeading,
  formatDate,
  errorMessage,
  toast,
  pagination,
  table,
  databaseNotice,
  refreshHealth,
  showConfiguration,
  openPanel,
  watchTask,
  terminalStatuses
} from './common.js';

const reportListStorage = 'rock-report:report-list:v1';
const parseRetryStatuses = new Set(['failed', 'interrupted']);
const activeParseStatuses = new Set(['queued', 'processing']);

function readReportListState() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(reportListStorage));
    if (saved && typeof saved === 'object') return saved;
  } catch {
    // Storage can be unavailable without affecting report browsing.
  }
  return {};
}

function filterText(value) {
  return typeof value === 'string' ? value.slice(0, 255) : '';
}

export function mountReports(root, { onListReady } = {}) {
  const saved = readReportListState();
  let page = Number.isInteger(saved.page) && saved.page > 0 && saved.page <= 100000 ? saved.page : 1,
    appliedSearch = filterText(saved.appliedSearch),
    total = 0,
    reportTypes = state.reportTypes,
    requestId = 0,
    disposed = false,
    pollTimer = null,
    deletionDialog = null,
    listReady = false;
  const pageSize = 12,
    uploadControllers = new Set(),
    uploadReports = new Map(),
    parseSubmissions = new Set(),
    listedReports = new Map(),
    deletingReports = new Set(),
    deletedReports = new Set();
  const search = el('input', {
    type: 'search',
    placeholder: '搜索报告文件名…',
    class: 'search-input',
    maxLength: 255,
    value: typeof saved.search === 'string' ? filterText(saved.search) : appliedSearch,
    'aria-label': '搜索报告'
  });
  const typeSelect = el('select', {
    'aria-label': '按报告类型筛选'
  }, el('option', {
    value: ''
  }, '全部报告类型'), saved.reportType ? el('option', {
    value: filterText(saved.reportType)
  }, filterText(saved.reportType)) : null);
  typeSelect.value = filterText(saved.reportType);
  const statusSelect = el('select', {
    'aria-label': '按解析状态筛选'
  }, [
    ['', '全部状态'],
    ['uploaded', '待解析'],
    ['processing', '正在解析'],
    ['success', '解析完成']
  ].map(([v, t]) => el('option', {
    value: v
  }, t)));
  statusSelect.value = ['', 'uploaded', 'processing', 'success'].includes(saved.status) ? saved.status : '';
  const list = el('div'),
    stats = el('div', {
      class: 'stats-grid'
    }),
    noticeArea = el('div'),
    uploadList = el('div', {
      class: 'upload-list'
    }),
    countLabel = el('span', {
      class: 'muted'
    }, '正在读取');
  const picker = el('input', {
    type: 'file',
    multiple: true,
    tabIndex: -1,
    class: 'screen-reader',
    'aria-label': '选择需要上传的报告文件',
    onChange: e => {
      uploadFiles(e.target.files);
      e.target.value = '';
    }
  });
  const chooseButton = button('选择报告文件', () => picker.click(), 'secondary-button');
  const uploadArea = el('div', {
    class: 'upload-area',
    onClick: e => {
      if (e.target !== chooseButton && !chooseButton.contains(e.target)) picker.click();
    }
  }, el('div', {
    class: 'upload-icon',
    'aria-hidden': 'true'
  }, '↥'), el('div', {}, el('h3', {}, '拖放报告到这里，或选择本地文件'), el('p', {
    id: 'format-hint'
  }, '文件格式以服务端读取插件为准 · 支持多选 · 单文件不超过 512 MiB')), chooseButton);
  const importCard = foldableCard('导入报告', el('div', { class: 'card-body' }, uploadArea, uploadList),
    { id: 'report-import-body', open: false });
  const importAnnouncement = el('span', { class: 'screen-reader import-announcement', role: 'status',
    'aria-live': 'polite', 'aria-atomic': 'true' });
  importCard.node.classList.add('report-import-card');
  importCard.node.append(picker, importAnnouncement);
  importCard.node.addEventListener('dragover', event => {
    event.preventDefault();
    if (!event.dataTransfer?.types.includes('Files')) return;
    importCard.node.classList.add('dragging');
  });
  importCard.node.addEventListener('dragleave', event => {
    if (!importCard.node.contains(event.relatedTarget)) importCard.node.classList.remove('dragging');
  });
  importCard.node.addEventListener('drop', event => {
    event.preventDefault();
    importCard.node.classList.remove('dragging');
    if (event.dataTransfer?.files.length) uploadFiles(event.dataTransfer.files);
  });
  updateImportSummary();
  clear(root, pageHeading('报告管理', null, button('＋ 上传报告', () => picker.click(), 'primary-button')),
    noticeArea, stats, importCard.node, card('报告列表', el('div', {}, el('form', {
    class: 'toolbar',
    onSubmit: e => {
      e.preventDefault();
      searchReports();
    }
  }, el('div', {
    class: 'toolbar-group'
  }, search, typeSelect, statusSelect), el('div', {
    class: 'toolbar-group'
  }, button('查询', () => searchReports()), button('刷新', async () => {
    await refreshHealth();
    if (disposed) return;
    renderHealth();
    searchReports({ resetPage: false });
  }, 'text-button'))), list), countLabel));

  function rememberList() {
    try {
      sessionStorage.setItem(reportListStorage, JSON.stringify({
        search: search.value,
        appliedSearch,
        reportType: typeSelect.value,
        status: statusSelect.value,
        page
      }));
    } catch {
      // Keep the current form usable if browser storage is blocked.
    }
  }

  function searchReports({ resetPage = true } = {}) {
    const next = search.value.trim();
    if (resetPage || next !== appliedSearch) page = 1;
    appliedSearch = next;
    loadList();
  }

  function notifyListReady() {
    if (listReady) return;
    listReady = true;
    onListReady?.();
  }

  function renderHealth() {
    clear(noticeArea, databaseNotice());
    const counts = state.health?.database?.connected ? state.health.counts : null;
    clear(stats, ...[
      ['报告文件', counts?.reports],
      ['检测记录', counts?.records],
      ['图片与图表', counts?.assets],
      ['读取格式', state.health?.formats?.length]
    ].map(([label, value]) => el('div', {
      class: 'stat'
    }, el('div', {
      class: 'stat-label'
    }, label), el('div', {
      class: 'stat-value'
    }, typeof value === 'number' ? value.toLocaleString('zh-CN') : '—'))));
    const formats = state.health?.formats;
    if (formats?.length) {
      picker.accept = formats.map(x => String(x).startsWith('.') ? x : '.' + x).join(',');
      document.querySelector('#format-hint').textContent =
        `${formats.map(x=>String(x).toUpperCase().replace(/^\./,'')).join(' / ')} · 支持多选 · 单文件不超过 512 MiB`;
    }
  }

  function updateTypes(types) {
    reportTypes = types || reportTypes;
    state.reportTypes = reportTypes;
    const selected = typeSelect.value;
    clear(typeSelect, el('option', {
      value: ''
    }, '全部报告类型'), ...reportTypes.map(x => el('option', {
      value: x
    }, x)));
    typeSelect.value = reportTypes.includes(selected) ? selected : '';
    return Boolean(selected && !typeSelect.value);
  }
  function reportBusy(report) {
    return activeParseStatuses.has(report.status) || parseSubmissions.has(report.id) ||
      [...uploadReports.values()].includes(report.id);
  }

  function refreshDeleteButtons() {
    for (const node of list.querySelectorAll('[data-delete-report]')) {
      const report = listedReports.get(node.dataset.deleteReport);
      node.disabled = !report || reportBusy(report) || deletingReports.has(report.id);
    }
  }

  function closeDeleteDialog(dialog = deletionDialog) {
    if (dialog?.panel.isConnected) dialog.close();
    if (deletionDialog === dialog) deletionDialog = null;
  }

  function removeUploadedReport(reportId) {
    for (const row of [...uploadList.children]) {
      if (row.dataset.reportId === reportId) row.remove();
    }
    updateImportSummary();
    for (const [controller, owner] of uploadReports) {
      if (owner !== reportId) continue;
      controller.abort();
      uploadReports.delete(controller);
      uploadControllers.delete(controller);
    }
  }

  function confirmDeleteReport(report) {
    if (disposed || deletedReports.has(report.id) || deletingReports.has(report.id) || reportBusy(report)) return;
    const dialog = openPanel('删除报告', { modal: true });
    deletionDialog = dialog;
    const cancel = button('取消', () => closeDeleteDialog(dialog), 'secondary-button');
    const confirm = button('确认删除', async () => {
      if (disposed || deletingReports.has(report.id) || deletedReports.has(report.id)) return;
      if (reportBusy(listedReports.get(report.id) || report)) {
        closeDeleteDialog(dialog);
        toast('处理中的报告暂不能删除。', 'neutral');
        return;
      }
      deletingReports.add(report.id);
      refreshDeleteButtons();
      confirm.disabled = true;
      confirm.textContent = '正在删除…';
      cancel.disabled = true;
      // An older GET may have started before DELETE committed. It must never
      // restore the removed report after the mutation resolves.
      ++requestId;
      let result;
      try {
        result = await api.delete(`/api/reports/${encodeURIComponent(report.id)}`, { timeout: 600000 });
      } catch (error) {
        if (!disposed) toast(errorMessage(error), 'error');
        confirm.disabled = false;
        confirm.textContent = '确认删除';
        cancel.disabled = false;
        deletingReports.delete(report.id);
        if (!disposed) {
          refreshDeleteButtons();
          clearTimeout(pollTimer);
          pollTimer = setTimeout(() => loadList({ silent: true }), 2500);
        }
        return;
      }
      deletedReports.add(report.id);
      deletingReports.delete(report.id);
      ++requestId;
      clearTimeout(pollTimer);
      removeUploadedReport(report.id);
      if (state.selectedReport === report.id) state.selectedReport = null;
      closeDeleteDialog(dialog);
      if (!disposed) toast(result?.message || '报告已删除，可以重新上传。');
      await refreshHealth();
      if (!disposed) {
        renderHealth();
        await loadList({ silent: true });
      }
    }, 'danger-button');
    dialog.body.append(el('p', { class: 'paragraph' }, `确认删除“${report.file_name}”？`),
      el('p', { class: 'paragraph' }, '删除后可以重新上传此文件。'),
      el('div', { class: 'toolbar-group' }, cancel, confirm));
  }

  function deleteButton(report) {
    const busy = reportBusy(report);
    return button('删除', () => confirmDeleteReport(report), 'text-button danger-text-button', {
      disabled: busy || deletingReports.has(report.id),
      title: busy ? '处理中的报告暂不能删除' : '删除报告',
      'aria-label': `删除 ${report.file_name}`,
      dataset: { deleteReport: report.id }
    });
  }

  async function loadList({
    silent = false
  } = {}) {
    if (disposed) return;
    rememberList();
    const current = ++requestId;
    clearTimeout(pollTimer);
    if (!silent) clear(list, loading());
    if (disposed || current !== requestId) return;
    try {
      const data = await api.get('/api/reports', {
        page,
        page_size: pageSize,
        search: appliedSearch,
        report_type: typeSelect.value,
        status: statusSelect.value
      });
      if (disposed || current !== requestId) return;
      total = data.total;
      if (updateTypes(data.report_types)) {
        page = 1;
        return loadList({ silent });
      }
      const lastPage = Math.max(1, Math.ceil(total / pageSize));
      if (page > lastPage) {
        page = lastPage;
        return loadList({ silent });
      }
      const items = data.items.filter(report => !deletedReports.has(report.id));
      countLabel.textContent = `${total} 份报告`;
      listedReports.clear();
      for (const report of items) listedReports.set(report.id, report);
      if (!items.length) {
        const filtered = appliedSearch || typeSelect.value || statusSelect.value;
        clear(list, empty(filtered ? '没有符合条件的报告' : '还没有导入报告',
          filtered ? '调整搜索词或筛选条件后重新查询。' : '选择本地报告后，系统会保存文件并排队解析。'));
        notifyListReady();
        return;
      }
      clear(list, table(['报告文件', '报告类型', '上传时间', '解析状态', '操作', '删除'], items.map(report => [
        el('div', {
          class: 'file-cell'
        }, el('span', {
          class: 'file-icon'
        }, String(report.format || report.file_name.split('.').pop()).replace('.', '').toUpperCase()), el(
          'div', {}, el('a', {
            href: `#detail/${report.id}`,
            class: 'file-name'
          }, report.file_name))),
        report.report_type || '解析后识别', formatDate(report.created_at), el('div', {
          class: 'status-cell'
        }, statusBadge(report.display_status || report.status)), el('div', {
          class: 'row-actions'
        }, el('a', {
          href: `#detail/${report.id}`
        }, '查看结果')), deleteButton(report)
      ])), pagination(total, page, pageSize, newPage => {
        page = newPage;
        loadList();
      }));
      notifyListReady();
      const hasActiveParse = items.some(x => ['queued', 'processing'].includes(x.status));
      if (hasActiveParse) pollTimer = setTimeout(() => loadList({
        silent: true
      }), 2500);
    } catch (error) {
      if (disposed || current !== requestId) return;
      countLabel.textContent = '数据暂不可用';
      clear(list, empty('报告列表暂不可用', errorMessage(error), button('检查连接与配置', showConfiguration, 'text-button')));
    }
  }
  function updateImportSummary() {
    const rows = [...uploadList.children];
    if (!rows.length) {
      importCard.summary.textContent = '可拖入报告文件，或点击“上传报告”';
      importCard.summary.removeAttribute('title');
      return;
    }
    const busy = rows.filter(row => row.dataset.importActive === 'true');
    const problems = rows.filter(row => row.querySelector('.upload-error').textContent);
    const example = busy[0] || problems[0] || rows.at(-1);
    const name = example.querySelector('.upload-name').textContent;
    const progress = example.querySelector('[role="status"]').textContent;
    const parts = [rows.length + ' 个文件'];
    if (busy.length) parts.push(busy.length + ' 个进行中');
    if (problems.length) parts.push(problems.length + ' 个需处理');
    importCard.summary.title = [...parts, name, progress, example.querySelector('.upload-error').textContent].filter(Boolean).join(' · ');
    const shortName = name.length > 38 ? name.slice(0, 23) + '…' + name.slice(-12) : name;
    importCard.summary.textContent = [...parts, shortName, progress].join(' · ');
  }

  function showUpload(entry, label, { message = '', problem = '', action = null, active = false, announcement } = {}) {
    if (disposed || deletedReports.has(entry.row.dataset.reportId)) return;
    clear(entry.progress, label, message ? el('span', { class: 'hint' }, ' · ' + message) : null);
    clear(entry.actions, action, entry.duplicate ? el('a', {
      href: `#detail/${encodeURIComponent(entry.row.dataset.reportId)}`
    }, '查看已有报告') : null);
    entry.errorText.textContent = problem;
    entry.row.dataset.importActive = String(active);
    updateImportSummary();
    const status = announcement || [label.textContent, message, problem].filter(Boolean).join(' · ');
    if (status !== entry.announced) {
      entry.announced = status;
      importAnnouncement.textContent = entry.row.querySelector('.upload-name').textContent + '：' + status;
    }
  }

  function showParseState(entry, status, { problem = '', message = '' } = {}) {
    const retry = parseRetryStatuses.has(status);
    const action = status === 'uploaded' || retry ? button(
      retry ? '重试解析' : '开始解析', () => submitParse(entry, status), 'text-button') : null;
    const note = message || (status === 'queued' ? '已排队' : entry.duplicate ? '重复文件' : '');
    showUpload(entry, statusBadge(status), { message: note, problem, action, active: activeParseStatuses.has(status) });
  }

  function refreshAfterUpload() {
    if (disposed) return;
    refreshHealth().then(() => {
      if (disposed) return;
      renderHealth();
      loadList({ silent: true });
    });
  }

  function trackParse(entry, taskId, initialStatus) {
    if (!taskId || disposed || deletedReports.has(entry.row.dataset.reportId)) return;
    let currentStatus = initialStatus;
    showParseState(entry, currentStatus);
    const controller = new AbortController();
    uploadControllers.add(controller);
    uploadReports.set(controller, entry.row.dataset.reportId);
    refreshDeleteButtons();
    watchTask(taskId, update => {
      if (disposed || deletedReports.has(entry.row.dataset.reportId)) return;
      if (update.status === 'poll_error' || terminalStatuses.has(update.status)) {
        uploadControllers.delete(controller);
        uploadReports.delete(controller);
        refreshDeleteButtons();
      }
      if (update.status === 'poll_error') {
        showUpload(entry, statusBadge(currentStatus), {
          problem: '暂时无法读取解析进度。',
          action: button('查看进度', () => trackParse(entry, taskId, currentStatus), 'text-button')
        });
        return;
      }
      currentStatus = update.status;
      showParseState(entry, currentStatus, {
        problem: parseRetryStatuses.has(currentStatus) ? '解析未完成，文件已保存。' : '',
        message: currentStatus === 'processing' ? update.stage : ''
      });
      if (terminalStatuses.has(currentStatus)) refreshAfterUpload();
    }, { signal: controller.signal });
  }

  async function submitParse(entry, priorStatus = null) {
    const reportId = entry.row.dataset.reportId;
    if (deletedReports.has(reportId) || deletingReports.has(reportId) ||
        parseSubmissions.has(reportId) || (priorStatus && disposed)) return;
    parseSubmissions.add(reportId);
    refreshDeleteButtons();
    showUpload(entry, statusBadge('uploaded'), { message: '正在提交解析', active: true });
    const url = `/api/reports/${encodeURIComponent(reportId)}`;
    try {
      if (priorStatus) {
        // A lost submission response can mean the server already accepted the task.
        const { report, task } = await api.get(url);
        if (disposed || deletedReports.has(reportId) || deletingReports.has(reportId)) return;
        const status = task?.status || report.status;
        if (activeParseStatuses.has(status)) {
          trackParse(entry, task?.id || report.task_id, status);
          return;
        }
        if (report.display_status === 'success' || (terminalStatuses.has(status) && !parseRetryStatuses.has(status))) {
          showParseState(entry, 'success');
          return;
        }
      }
      const task = await api.post(url + '/parse', {});
      trackParse(entry, task.task_id, task.status);
    } catch (error) {
      if (error?.response?.status === 404) {
        showUpload(entry, badge('报告不可用'), { problem: '报告可能已删除，请刷新列表。' });
      } else {
        showParseState(entry, priorStatus || 'uploaded', {
          problem: '文件已保存，暂未确认解析启动。' + errorMessage(error)
        });
      }
    } finally {
      parseSubmissions.delete(reportId);
      if (!disposed) refreshDeleteButtons();
    }
  }

  async function uploadFiles(fileList) {
    const files = [...fileList];
    if (!files.length) return;
    if (!state.health?.database?.connected) {
      toast('MySQL 尚未连接，请先完成本机数据库配置。', 'error');
      showConfiguration();
      return;
    }
    importCard.setOpen(true);
    for (const file of files) {
      const entry = {
        progress: el('span', { role: 'status', 'aria-live': 'off' }),
        actions: el('span', { class: 'row-actions' }),
        errorText: el('span', { class: 'upload-error' }),
        duplicate: false
      };
      entry.row = el('div', { class: 'upload-item' }, el('span', { class: 'upload-name' }, file.name),
        entry.progress, entry.actions, entry.errorText);
      if (!disposed) uploadList.append(entry.row);
      if (file.size > 512 * 1024 * 1024) {
        showUpload(entry, badge('文件过大', 'error'), { problem: '单文件不得超过 512 MiB。' });
        continue;
      }
      const form = new FormData();
      form.append('file', file);
      showUpload(entry, badge('正在上传', 'info'), { active: true });
      let result;
      let acceptingProgress = true;
      try {
        result = await api.post('/api/reports', form, {
          timeout: 600000,
          onUploadProgress: ({ loaded, total }) => {
            if (!acceptingProgress || !Number.isFinite(loaded) || !(total > 0)) return;
            const label = loaded >= total ? '传输完成，正在保存' : `正在上传 ${Math.floor(100 * loaded / total)}%`;
            if (entry.progress.textContent !== label) showUpload(entry, badge(label, 'info'), {
              active: true, announcement: loaded >= total ? '传输完成，正在保存' : '正在上传'
            });
          }
        });
      } catch (error) {
        showUpload(entry, badge('上传未完成', 'neutral'), { problem: errorMessage(error) });
        continue;
      } finally {
        acceptingProgress = false;
      }
      const report = result.report;
      entry.row.dataset.reportId = report.id;
      if (deletedReports.has(report.id)) {
        entry.row.remove();
        updateImportSummary();
        continue;
      }
      entry.duplicate = result.duplicate;
      if (result.duplicate) {
        if (activeParseStatuses.has(report.status) && report.task_id) trackParse(entry, report.task_id, report.status);
        else showParseState(entry, report.display_status === 'success' ? 'success' : report.status);
      } else {
        await submitParse(entry);
      }
    }
    refreshAfterUpload();
  }
  search.addEventListener('input', rememberList);
  typeSelect.addEventListener('change', () => searchReports());
  statusSelect.addEventListener('change', () => searchReports());
  renderHealth();
  refreshHealth().then(() => {
    if (!disposed) renderHealth();
  });
  loadList();
  return () => {
    disposed = true;
    clearTimeout(pollTimer);
    closeDeleteDialog();
    uploadControllers.forEach(controller => controller.abort());
    uploadReports.clear();
  };
}
