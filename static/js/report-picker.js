import { api, button, clear, el, isRequestCancelled } from './common.js';

const pageSize = 20;
let nextPickerId = 0;

export function createReportPicker(onSelect, { label = '搜索或选择报告', value = '', onInput, reportType = '' } = {}) {
  const listId = `report-picker-options-${++nextPickerId}`;
  // The query form accepts the typed filename even without a selected option.
  const input = el('input', {
    type: 'search', role: 'combobox', value, maxLength: 255, autocomplete: 'off',
    placeholder: '输入完整报告名，或搜索后选择',
    'aria-label': label, 'aria-autocomplete': 'list', 'aria-expanded': 'false', 'aria-controls': listId
  });
  const list = el('div', { id: listId, role: 'listbox', 'aria-label': '报告候选' });
  const status = el('div', { class: 'report-picker-status', role: 'status', hidden: true });
  const popup = el('div', { class: 'report-picker-popup', tabIndex: -1, hidden: true }, list, status);
  const root = el('div', { class: 'report-picker' }, input, popup);

  let request = null, timer = null, positionEvents = null;
  let query = '', page = 0, total = 0, active = -1, failed = false;
  const options = [];
  const seen = new Set();

  function setStatus(message, action = null) {
    clear(status, message ? el('span', {}, message) : null, action);
    status.hidden = !message && !action;
  }

  function activate(index, scroll = true) {
    options[active]?.node.classList.remove('is-active');
    active = index;
    const node = options[active]?.node;
    if (!node) {
      input.removeAttribute('aria-activedescendant');
      return;
    }
    node.classList.add('is-active');
    input.setAttribute('aria-activedescendant', node.id);
    if (scroll) node.scrollIntoView({ block: 'nearest' });
  }

  function cancelRead() {
    clearTimeout(timer);
    timer = null;
    request?.abort();
    request = null;
  }

  function close() {
    cancelRead();
    positionEvents?.abort();
    positionEvents = null;
    popup.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    activate(-1);
  }

  function choose(report) {
    input.value = report.file_name;
    close();
    onSelect(report);
  }

  function positionSuggestions(event) {
    if (event?.type === 'scroll' && event.target === popup) return;
    const rect = root.getBoundingClientRect();
    const view = window.visualViewport;
    const left = view?.offsetLeft || 0, top = view?.offsetTop || 0;
    const width = view?.width || document.documentElement.clientWidth, height = view?.height || window.innerHeight;
    const menuWidth = Math.min(Math.max(rect.width, 360), width - 24);
    const below = top + height - rect.bottom - 12, above = rect.top - top - 12;
    const maxHeight = Math.min(320, height * 0.45);
    const opensUp = below < maxHeight && above > below;
    popup.style.width = menuWidth + 'px';
    popup.style.left = Math.max(left + 12, Math.min(rect.left, left + width - menuWidth - 12)) - rect.left + 'px';
    popup.style.top = opensUp ? 'auto' : 'calc(100% + 5px)';
    popup.style.bottom = opensUp ? 'calc(100% + 5px)' : 'auto';
    popup.style.maxHeight = Math.max(0, Math.min(maxHeight, opensUp ? above : below)) + 'px';
  }

  function loadNearEnd() {
    if (page && !failed && popup.scrollHeight - popup.scrollTop - popup.clientHeight < 48) loadNext();
  }

  async function loadNext() {
    if (popup.hidden || request || (page && page * pageSize >= total)) return;
    const controller = new AbortController();
    request = controller;
    const isCurrent = () => request === controller && !controller.signal.aborted && !popup.hidden;
    const nextPage = page + 1;
    failed = false;
    setStatus('正在加载…');
    try {
      const data = await api.get('/api/reports', {
        search: query, page: nextPage, page_size: pageSize, ...(reportType ? { report_type: reportType } : {})
      }, { signal: controller.signal });
      if (!isCurrent()) return;
      page = nextPage;
      total = data.total;
      const added = [];
      for (const report of data.items) {
        const identity = report.file_name;
        if (seen.has(identity)) continue;
        seen.add(identity);
        const node = el('button', {
          type: 'button', role: 'option', tabIndex: -1, id: `${listId}-option-${options.length}`,
          class: 'report-picker-option', 'aria-selected': String(report.file_name === input.value),
          onMouseDown: event => event.preventDefault(), onClick: () => choose(report)
        }, report.file_name);
        options.push({ report, node });
        added.push(node);
      }
      list.append(...added);
      setStatus(options.length ? '' : '没有匹配的报告');
      if (active >= 0) activate(active, false);
    } catch (error) {
      if (!isCurrent() || isRequestCancelled(error)) return;
      failed = true;
      setStatus('报告暂时无法加载', button('重试', () => {
        input.focus();
        loadNext();
      }, 'text-button', { tabIndex: -1 }));
    } finally {
      if (isCurrent()) {
        request = null;
        loadNearEnd();
      }
    }
  }

  function search(value, delay = 0) {
    cancelRead();
    popup.hidden = false;
    if (!positionEvents) {
      positionSuggestions();
      positionEvents = new AbortController();
      const events = { signal: positionEvents.signal, passive: true };
      window.addEventListener('scroll', positionSuggestions, { ...events, capture: true });
      window.addEventListener('resize', positionSuggestions, events);
      window.visualViewport?.addEventListener('resize', positionSuggestions, events);
      window.visualViewport?.addEventListener('scroll', positionSuggestions, events);
    }
    input.setAttribute('aria-expanded', 'true');
    activate(-1);
    query = value;
    page = 0;
    total = 0;
    failed = false;
    options.length = 0;
    seen.clear();
    clear(list);
    popup.scrollTop = 0;
    setStatus('正在加载…');
    if (delay) {
      timer = setTimeout(() => {
        timer = null;
        loadNext();
      }, delay);
    } else loadNext();
  }

  function openRecent() {
    if (!popup.hidden) return;
    search(input.value.trim());
  }

  function closeOutside(event) {
    if (!popup.hidden && !root.contains(event.target)) close();
  }

  input.addEventListener('focus', openRecent);
  input.addEventListener('click', openRecent);
  input.addEventListener('input', event => {
    onInput?.(input.value);
    if (!event.isComposing) search(input.value.trim(), 250);
  });
  input.addEventListener('compositionend', () => search(input.value.trim(), 250));
  // A native scrollbar press focuses its scroll container. Keep keyboard input
  // on the combobox without scrolling or interrupting the browser's drag.
  popup.addEventListener('focus', () => input.focus({ preventScroll: true }));
  popup.addEventListener('scroll', loadNearEnd);
  root.addEventListener('focusout', event => {
    if (!popup.hidden && event.relatedTarget && !root.contains(event.relatedTarget)) close();
  });
  input.addEventListener('keydown', event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      openRecent();
      if (!options.length) {
        active = 0;
        return;
      }
      const index = event.key === 'ArrowDown' ? active + 1 : active < 0 ? options.length - 1 : active - 1;
      activate(Math.max(0, Math.min(index, options.length - 1)));
      if (index >= options.length) loadNext();
    } else if (!popup.hidden && event.key === 'Enter') {
      event.preventDefault();
      if (options[active]) choose(options[active].report);
      else close();
    } else if (!popup.hidden && event.key === 'Escape') {
      event.preventDefault();
      close();
    } else if (event.key === 'Tab') close();
  });
  document.addEventListener('pointerdown', closeOutside);

  return {
    root,
    destroy() {
      close();
      document.removeEventListener('pointerdown', closeOutside);
    }
  };
}
