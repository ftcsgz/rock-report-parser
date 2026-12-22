import { api, button, clear, display, downloadLink, el, errorMessage } from './common.js';

let nextPanelId = 0;

function fieldOptions(row) {
  const options = [];
  function add(field) {
    const ids = [...new Set([field.sourceId, ...(field.sourceIds || [])].filter(Boolean))];
    if (!ids.length) ids.push(null);
    ids.forEach((id, index) => options.push({
      field, id, title: ids.length > 1 ? `${field.label} · 来源 ${index + 1}` : field.label
    }));
  }
  if (row.fields?.length) {
    row.fields.forEach(add);
    if (row.sourceId && options.every(option => option.id !== row.sourceId)) {
      add({ ...row, label: '记录定位单元格' });
    }
  } else add(row);
  return options;
}

function sourceLocation(source, omitColumn = false) {
  const loc = source.location;
  if (typeof loc === 'string') return loc;
  if (!loc) return '';
  const parts = [loc.section];
  for (const [key, label] of [['page', '页'], ['table', '表'], ['row', '行'], ['column', '列'], ['paragraph', '段']]) {
    if (omitColumn && key === 'column') continue;
    if (Number.isInteger(loc[key]) && loc[key] > 0) parts.push(`第 ${loc[key]} ${label}`);
  }
  return parts.filter(Boolean).join(' · ');
}

// Reader cell coordinates are one-based Word grid positions. Merged cells keep
// their own source IDs, including vertical continuation cells.
function matchesCell(entry, source) {
  return entry && source?.kind === 'cell' && entry.id === source.id &&
    entry.row === source.location?.row && entry.column === source.location?.column &&
    String(entry.text ?? '') === String(source.text ?? '');
}

function tablePreview(table, cell, wholeRow) {
  if (!Array.isArray(table?.rows) || !table.rows.length) return null;
  const rows = table.rows;
  const focus = cell ? rows[cell.location?.row - 1] : null;
  if (cell && (!Array.isArray(focus) || focus.filter(entry => matchesCell(entry, cell)).length !== 1)) return null;
  const indices = new Set();
  for (let i = 0; i < Math.min(rows.length, cell ? 3 : 5); i++) indices.add(i);
  if (cell) {
    for (let i = Math.max(0, cell.location.row - 2); i < Math.min(rows.length, cell.location.row + 1); i++) indices.add(i);
  }
  const body = el('tbody');
  const gaps = [];
  let prior = -1, width = 1;
  for (const index of [...indices].sort((a, b) => a - b)) {
    if (!Array.isArray(rows[index])) continue;
    if (index > prior + 1) {
      const gap = el('td', {}, el('span', {}, `中间省略 ${index - prior - 1} 行`));
      gaps.push(gap);
      body.append(el('tr', { class: 'source-compare-gap' }, gap));
    }
    prior = index;
    const rowHit = wholeRow && cell.location.row === index + 1;
    const tr = el('tr', { class: rowHit ? 'source-compare-row-hit' : null },
      el('th', { scope: 'row' }, `第 ${index + 1} 行`));
    let column = 1;
    for (const entry of rows[index]) {
      const start = Number(entry?.column);
      if (start > column) tr.append(el('td', { colSpan: start - column }));
      const span = Number(entry?.colspan) || 1;
      const isHit = Boolean(!wholeRow && cell && entry?.id === cell.id);
      tr.append(el('td', { colSpan: span, class: isHit ? 'source-compare-hit' : null,
        'aria-label': isHit ? `对应原文：${entry.text || '空单元格'}` : null },
        typeof entry === 'object' ? entry?.text ?? '' : entry ?? ''));
      column = (start || column) + span;
    }
    width = Math.max(width, column);
    body.append(tr);
  }
  for (const gap of gaps) gap.colSpan = width;
  return el('div', { class: 'source-compare-extract' },
    el('div', { class: 'source-compare-table-wrap', tabIndex: 0, role: 'region', 'aria-label': '原表片段' },
      el('table', { class: 'source-compare-table' }, body)),
    el('p', { class: 'hint source-compare-count' }, `原表共 ${rows.length} 行，当前显示 ${indices.size} 行`));
}

function pointLabel(row) {
  if (!Number.isInteger(row.pointNumber) || row.pointNumber < 1) return row.label;
  const ordinal = row.kind === 'measurement' ? `第 ${row.pointNumber} 个测点` : `第 ${row.pointNumber} 行`;
  return [row.experimentLabel, ordinal].filter(Boolean).join(' · ');
}

function fieldSummary(sample, row, field, wholeRow) {
  const value = field.value === undefined ? '' : display(field.value);
  const unit = value && field.unit && field.unit !== '—' ? field.unit : '';
  const valueKind = field.corrected ? '人工修改值' : '解析值';
  return [
    el('h3', { class: 'source-compare-title' },
      el('span', { class: 'source-compare-label' }, wholeRow ? pointLabel(row) : field.label),
      value && ' ', value && el('span', { class: 'source-compare-value' }, value),
      unit && ' ', unit && el('span', { class: 'source-compare-unit' }, unit)),
    el('div', { class: 'source-compare-meta' },
      el('span', { class: 'source-compare-sample' }, sample),
      wholeRow ? el('span', { class: 'source-compare-value-kind' }, `${row.fields.length} 项数据`) :
        value && el('span', { class: 'source-compare-value-kind' }, valueKind),
      !wholeRow && row.fields && el('span', { class: 'source-compare-point' }, pointLabel(row))),
    el('div', { class: 'source-compare-compact' }, el('span', {}, sample),
      row.fields && el('span', {}, row.label),
      !wholeRow && el('strong', {}, field.label),
      wholeRow && el('strong', {}, `当前测点 · ${row.fields.length} 项`),
      value && el('span', {}, `${valueKind} ${value}${unit ? ' ' + unit : ''}`))
  ];
}

function alignSource(body, result) {
  const wrap = result.querySelector('.source-compare-table-wrap');
  const hit = result.querySelector('.source-compare-hit');
  const target = hit || result.querySelector('.source-compare-row-hit');
  if (!wrap || !target) return;
  const bounds = wrap.getBoundingClientRect(), cell = target.getBoundingClientRect();
  if (hit && cell.right > bounds.right) {
    wrap.scrollLeft += Math.min(cell.right - bounds.right + 8, cell.left - bounds.left);
  }
  const viewport = body.getBoundingClientRect();
  let top = cell.top;
  let visibleBottom = viewport.bottom;
  if (window.matchMedia('(min-width: 761px)').matches) {
    visibleBottom = Math.min(viewport.bottom, window.innerHeight);
    const firstRow = wrap.querySelector('tr');
    const firstTop = firstRow.getBoundingClientRect().top;
    // The leading rows are reproduced literally. Keep them and the selection in
    // view together whenever the visible source pane can accommodate the span.
    if (cell.bottom - firstTop <= visibleBottom - viewport.top) top = firstTop;
  }
  if (top < viewport.top) body.scrollTop += top - viewport.top;
  else if (cell.bottom > visibleBottom) body.scrollTop += Math.min(cell.bottom - visibleBottom + 2, top - viewport.top);
}

function sameAnchor(source, snapshot) {
  if (!snapshot) return true;
  const keys = ['part', 'page', 'table', 'row', 'column', 'paragraph', 'parent_cell'];
  return source.kind === snapshot.kind && source.parent_id === snapshot.parent_id &&
    String(source.text ?? '') === String(snapshot.text ?? '') &&
    keys.every(key => source.location?.[key] === snapshot.location?.[key]);
}

export function createSourceCompare(reportId, sampleLabel, blocks) {
  let active = null, disposed = false, index;
  function snapshot(id) {
    if (!Array.isArray(blocks)) return null;
    if (!index) index = new Map(blocks.map(block => [block.id, block]));
    return index.get(id);
  }
  function loadSource(id, signal) {
    return api.get(`/api/reports/${encodeURIComponent(reportId)}/sources/${encodeURIComponent(id)}`,
      undefined, { signal });
  }
  function provenRow(row, table, anchor) {
    if (!row.fields?.length || !anchor || ['property', 'parameter'].includes(row.kind) ||
        !row.tableId || row.tableId !== table?.id || !row.sourceId || row.sourceId !== anchor.id ||
        anchor.parent_id !== table.id || table.kind !== 'table' || anchor.kind !== 'cell' ||
        !Number.isInteger(anchor.location?.row) || anchor.location.row < 1 ||
        table.location?.table !== anchor.location?.table) return false;
    const cells = table.rows?.[anchor.location.row - 1];
    if (!Array.isArray(cells) || !cells.some(entry => matchesCell(entry, anchor))) return false;
    const allIds = new Set();
    for (const field of row.fields) {
      const ids = [field.sourceId, ...(field.sourceIds || [])].filter(Boolean);
      if (!ids.length) return false;
      for (const id of ids) allIds.add(id);
    }
    return [...allIds].every(id => {
      const source = snapshot(id);
      return source && source.parent_id === table.id && source.location?.row === anchor.location.row &&
        source.location.table === table.location.table && cells.filter(entry => matchesCell(entry, source)).length === 1;
    });
  }
  function onEscape(event) {
    if (event.key === 'Escape' && !event.defaultPrevented && active) {
      event.preventDefault();
      active.close(true);
    }
  }
  function controls() {
    let rows = [], selected = null, request = null, paneResize;
    const context = el('div', { class: 'source-compare-context' });
    const body = el('div', { class: 'source-compare-body' });
    const panel = el('section', { class: 'source-compare-panel', id: `source-compare-${++nextPanelId}`,
      hidden: true, 'aria-label': '原文对照' },
      el('div', { class: 'source-compare-header' },
        el('div', { class: 'source-compare-heading' }, el('h3', {}, '原文对照'),
          button('×', () => close(true), 'text-button source-compare-close',
            { 'aria-label': '收起原文对照', title: '收起原文对照' })), context), body);
    const toggle = button('原文对照', () => panel.hidden ? open() : close(true),
      'text-button source-compare-toggle', { 'aria-controls': panel.id, 'aria-expanded': 'false' });

    function cancel() {
      request?.abort();
      request = null;
      paneResize?.disconnect();
      paneResize = null;
    }
    function enableRow(entry, enabled) {
      entry.tr.classList.toggle('source-compare-row', enabled);
      if (enabled) entry.tr.tabIndex = 0;
      else entry.tr.removeAttribute('tabindex');
    }
    function mark(entry) {
      if (selected) {
        selected.tr.classList.remove('source-compare-selected');
        selected.tr.removeAttribute('aria-current');
      }
      selected = entry;
      if (entry) {
        entry.tr.classList.add('source-compare-selected');
        entry.tr.setAttribute('aria-current', 'true');
      }
    }
    function close(focus) {
      let anchor, before;
      if (focus && window.matchMedia('(min-width: 761px)').matches) {
        const visible = node => {
          if (!node) return false;
          const rect = node.getBoundingClientRect();
          return rect.bottom > 0 && rect.top < window.innerHeight;
        };
        anchor = visible(selected?.tr) ? selected.tr : rows.find(entry => visible(entry.tr))?.tr;
        if (anchor) before = anchor.getBoundingClientRect().top;
      }
      cancel();
      mark(null);
      rows.forEach(entry => enableRow(entry, false));
      panel.hidden = true;
      panel.parentElement?.classList.remove('source-compare-open');
      toggle.setAttribute('aria-expanded', 'false');
      toggle.textContent = '原文对照';
      clear(context);
      clear(body);
      if (active?.panel === panel) active = null;
      document.removeEventListener('keydown', onEscape);
      if (focus && toggle.isConnected) toggle.focus({ preventScroll: true });
      if (anchor?.isConnected) {
        const delta = anchor.getBoundingClientRect().top - before;
        if (Math.abs(delta) >= 1) window.scrollBy({ top: delta, behavior: 'instant' });
      }
    }
    function open() {
      if (disposed) return;
      active?.close(false);
      active = { panel, close };
      panel.hidden = false;
      panel.parentElement?.classList.add('source-compare-open');
      toggle.setAttribute('aria-expanded', 'true');
      toggle.textContent = '收起对照';
      document.addEventListener('keydown', onEscape);
      rows.forEach(entry => enableRow(entry, true));
      const first = rows.find(entry => fieldOptions(entry.data).some(option => option.id)) || rows[0];
      if (first) selectRow(first);
      else clear(body, el('p', {}, '当前没有可对照的解析行。'), downloadLink(reportId));
    }

    function selectRow(entry) {
      cancel();
      mark(entry);
      const options = fieldOptions(entry.data);
      if (entry.data.fields && entry.data.tableId &&
          provenRow(entry.data, snapshot(entry.data.tableId), snapshot(entry.data.sourceId))) {
        options.unshift({ field: entry.data, id: entry.data.sourceId, title: '当前测点整行', wholeRow: true });
      }
      const start = Math.max(0, options.findIndex(option => option.id));
      const picker = options.length > 1 ? el('label', { class: 'source-compare-picker' }, '对照项',
        el('select', { 'aria-label': '选择对照项', onChange: event => show(Number(event.target.value)) },
          options.map((option, i) => el('option', { value: String(i), selected: i === start }, option.title)))) : null;
      const result = el('div', { class: 'source-compare-result', 'aria-live': 'polite' });
      clear(body, picker, result);
      show(start);

      async function show(i) {
        cancel();
        const { field, id, wholeRow } = options[i];
        clear(context, ...fieldSummary(sampleLabel, entry.data, field, wholeRow));
        if (!id) {
          clear(result, el('p', {}, '这一项没有保存原文位置，可下载原文件核对。'), downloadLink(reportId));
          return;
        }
        const current = new AbortController();
        request = current;
        const valid = () => request === current && !disposed && active?.panel === panel && entry === selected;
        clear(result, el('p', {}, '正在读取原文…'));
        try {
          const source = await loadSource(id, current.signal);
          if (!valid()) return;
          if (source?.id !== id || !sameAnchor(source, snapshot(id))) {
            clear(result, el('p', {}, '当前来源与已打开的解析结果不一致，请刷新后核对。'), downloadLink(reportId));
            return;
          }
          let preview;
          if (source.kind === 'cell' && source.parent_id) {
            let parent = snapshot(source.parent_id);
            if (!parent) {
              try { parent = await loadSource(source.parent_id, current.signal); } catch { /* Cell text remains usable. */ }
            }
            if (!valid()) return;
            if (parent?.id === source.parent_id && parent.kind === 'table' &&
                parent.location?.table === source.location?.table && (!wholeRow || provenRow(entry.data, parent, source))) {
              preview = tablePreview(parent, source, wholeRow);
            }
          } else if (source.kind === 'table') preview = tablePreview(source);
          const rowLocation = wholeRow && preview;
          const location = sourceLocation(source, rowLocation);
          const column = source.location?.column;
          clear(result, el('div', { class: 'source-compare-source-heading' },
            el('strong', { class: 'source-compare-section-label' }, preview ? '原表片段' : '原文片段'),
            location && el('p', { class: 'source-compare-location' }, location,
              rowLocation && Number.isInteger(column) && el('span', { class: 'source-compare-compact' }, ` · 第 ${column} 列`))),
            preview || el('div', {}, wholeRow && el('p', { class: 'hint' }, '可核实的定位单元格'),
              el('div', { class: 'source-excerpt' }, source.text || source.raw_text || '该位置没有可显示的原文文字。')),
            source.original_available === false ? el('p', { class: 'hint' }, '原文件当前不可用，以上为已保存的原文片段。') :
              downloadLink(reportId));
          alignSource(body, result);
          if (preview && window.matchMedia('(min-width: 761px)').matches) {
            // A zoom or a narrower split can clip the rightmost cell after it was revealed.
            let width = body.clientWidth, height = body.clientHeight;
            paneResize = new ResizeObserver(() => {
              if (!valid() || (width === body.clientWidth && height === body.clientHeight)) return;
              width = body.clientWidth;
              height = body.clientHeight;
              alignSource(body, result);
            });
            paneResize.observe(body);
          }
        } catch (error) {
          if (valid()) clear(result, el('p', {}, `来源读取失败。${errorMessage(error)}`), downloadLink(reportId));
        }
      }
    }
    function row(tr, data) {
      const entry = { tr, data };
      rows.push(entry);
      enableRow(entry, !panel.hidden);
      tr.addEventListener('click', event => {
        if (!panel.hidden && !event.target.closest('a,button,input,select,textarea,summary')) selectRow(entry);
      });
      tr.addEventListener('keydown', event => {
        if (panel.hidden || event.target !== tr || !['Enter', ' '].includes(event.key)) return;
        event.preventDefault();
        selectRow(entry);
      });
      if (!panel.hidden && !selected) queueMicrotask(() => {
        if (!disposed && !panel.hidden && !selected && rows.includes(entry)) {
          selectRow(rows.find(item => fieldOptions(item.data).some(option => option.id)) || entry);
        }
      });
      return tr;
    }
    function resetRows() {
      cancel();
      mark(null);
      rows = [];
      clear(context);
      clear(body);
    }
    return { button: toggle, panel, row, resetRows };
  }
  return { controls, dispose() { disposed = true; active?.close(false); index = null; } };
}
