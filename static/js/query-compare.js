import { button, display, el } from './common.js';
import { hasDisplayValue } from './report-fields.js?v=report-workspace-1';
import { contextText, normalize } from './field-catalog.js?v=report-workspace-1';
import { resultValue } from './query-columns.js?v=report-workspace-1';
import { presentQueryValue } from './numeric-presentation.js?v=report-workspace-1';

const sourceColumns = [
  { key: 'file_name', label: '报告名称' },
  { key: 'report_type', label: '报告类型' }
];
const sourceKeys = new Set(sourceColumns.map(column => column.key));

function sampleHeading(record) {
  const sample = resultValue(record, 'sample_no');
  if (hasDisplayValue(sample)) return display(sample);
  const testing = resultValue(record, 'testing_no');
  return hasDisplayValue(testing) ? '检测编号 ' + display(testing) : '记录 ' + record.id;
}

export function comparisonRows(entries) {
  const rows = new Map();
  function add(column, index, value, sourceValue) {
    if (!hasDisplayValue(value)) return;
    // A legacy catalogue can expose a different unit for the same key in a scoped query.
    const identity = JSON.stringify([column.key, column.unit || '']);
    if (!rows.has(identity)) rows.set(identity, { column, cells: Array(entries.length).fill(null) });
    rows.get(identity).cells[index] = presentQueryValue(column, value, sourceValue);
  }
  for (const column of sourceColumns) {
    entries.forEach(({ record }, index) => add(column, index, record[column.key]));
  }
  entries.forEach(({ record, columns }, index) => {
    for (const column of columns) {
      if (column.search_only || column.key === 'sample_no' || sourceKeys.has(column.key)) continue;
      add(column, index, resultValue(record, column.key), record.display_values?.[column.key]);
    }
  });
  return [...rows.values()];
}

function compactReportNames(entries) {
  const fullNames = [...new Set(entries.map(({ record }) => record.file_name).filter(Boolean))];
  const result = new Map();
  const abbreviated = new Map();
  for (const name of fullNames) {
    const letters = Array.from(name);
    const short = letters.length > 32 ? letters.slice(0, 17).join('') + '…' + letters.slice(-11).join('') : name;
    result.set(name, short);
    if (!abbreviated.has(short)) abbreviated.set(short, []);
    abbreviated.get(short).push(name);
  }
  // If two report names differ only in their middle, keep their distinguishing text.
  for (const names of abbreviated.values()) {
    if (names.length > 1) for (const name of names) result.set(name, name);
  }
  return result;
}

function sampleColumns(entries, names) {
  const samples = entries.map(({ record }) => ({ record, title: sampleHeading(record), qualifier: '' }));
  const byTitle = new Map();
  for (const sample of samples) {
    if (!byTitle.has(sample.title)) byTitle.set(sample.title, []);
    byTitle.get(sample.title).push(sample);
  }
  const detailValue = (record, key) => key === 'file_name' ? record.file_name : resultValue(record, key);
  for (const peers of byTitle.values()) {
    if (peers.length === 1) continue;
    for (const sample of peers) {
      for (const key of ['well', 'file_name', 'testing_no']) {
        const value = detailValue(sample.record, key);
        if (hasDisplayValue(value) && peers.filter(peer => detailValue(peer.record, key) === value).length === 1) {
          sample.qualifier = key === 'file_name' ? (names.get(value) || value)
            : key === 'testing_no' ? '检测编号 ' + value : display(value);
          break;
        }
      }
      if (!sample.qualifier) sample.qualifier = '记录 ' + sample.record.id;
    }
  }
  return samples;
}

const basicKeys = new Set([...sourceKeys, 'well', 'stratum', 'depth', 'testing_no', 'record_type']);
function rowGroup(column, cells, entries) {
  if (column.group === 'common' || basicKeys.has(column.key)) return '基本信息';
  if (column.group === 'conditions') return '实验条件';
  const experiments = new Set();
  for (const [index, cell] of cells.entries()) {
    if (cell) experiments.add(resultValue(entries[index].record, 'record_type'));
  }
  if (experiments.size === 1) {
    const [experiment] = experiments;
    if (hasDisplayValue(experiment)) return display(experiment);
  }
  return { metrics: '专业指标', details: '实验明细与观察', other: '其他字段' }[column.group] || '检测指标';
}

export function comparisonModel(entries) {
  const names = compactReportNames(entries);
  const samples = sampleColumns(entries, names);
  const rows = comparisonRows(entries);
  const labels = new Map();
  for (const { column } of rows) {
    const heading = JSON.stringify([column.label, column.unit || '']);
    if (!labels.has(heading)) labels.set(heading, []);
    labels.get(heading).push(contextText(column));
  }
  const groups = new Map();
  for (const { column, cells } of rows) {
    const contexts = labels.get(JSON.stringify([column.label, column.unit || '']));
    const context = contextText(column);
    // Some report types have identically named fields even in the same experiment.
    const uniqueContext = context && contexts.indexOf(context) === contexts.lastIndexOf(context);
    const extra = contexts.length > 1 ? (uniqueContext ? context : column.key) : '';
    const group = rowGroup(column, cells, entries);
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push({
      column, extra, cells, shared: cells.every(cell => cell !== null),
      term: normalize([column.label, extra, column.unit, ...(column.aliases || [])].join(' ')),
      label: extra ? column.label + '（' + extra + '）' : column.label, unit: column.unit || ''
    });
  }
  return { samples, names, groups, headings: samples.map(({ title, qualifier }) => qualifier ? title + '（' + qualifier + '）' : title) };
}

function matches(row, commonOnly, term) {
  return (!commonOnly || row.shared) && row.term.includes(term);
}

export function comparisonData(model, { commonOnly = false, term = '', collapsed = new Set() } = {}) {
  const rows = [];
  for (const [group, members] of model.groups) {
    if (!term && collapsed.has(group)) continue;
    for (const row of members) {
      if (matches(row, commonOnly, term)) rows.push({ label: row.label, unit: row.unit, cells: row.cells });
    }
  }
  return { headings: model.headings, rows };
}

function reportNameCell(fullName, names) {
  const short = names.get(fullName);
  if (!short || short === fullName) return fullName;
  const toggle = button(short, () => {
    const expand = toggle.getAttribute('aria-expanded') === 'false';
    toggle.setAttribute('aria-expanded', String(expand));
    toggle.textContent = expand ? fullName : short;
  }, 'query-compare-name', { title: fullName, 'aria-label': fullName, 'aria-expanded': 'false' });
  return toggle;
}

function metricRow(row, names) {
  const { column, cells, extra } = row;
  return el('tr', { dataset: { fieldKey: column.key } },
    el('th', { scope: 'row' }, column.label,
      column.unit ? el('div', { class: 'field-unit' }, column.unit) : null,
      extra ? el('div', { class: 'field-raw' }, extra) : null),
    cells.map(cell => el('td', {}, el('div', {
      class: 'cell-value' + (cell ? cell.numeric ? ' numeric-value' : '' : ' query-compare-missing')
    }, !cell ? '—' : column.key === 'file_name' ? reportNameCell(cell.text, names) : cell.text))));
}

export function createSampleComparison(entries, { onDetail } = {}) {
  const collapsed = new Set();
  let model, sections;
  const common = el('input', { type: 'checkbox', onChange: filter });
  const search = el('input', { type: 'search', placeholder: '查找指标', 'aria-label': '查找指标', onInput: filter });
  const toolbar = el('div', { class: 'query-compare-tools' }, search,
    el('label', { class: 'query-compare-common' }, common, '只看共有指标'));
  const head = el('thead');
  const table = el('table', { class: 'query-compare-table', 'aria-label': '样品对比' });
  const scroll = el('div', { class: 'query-compare-scroll', role: 'region', tabIndex: 0, 'aria-label': '样品对比表' }, table);
  const noMatch = el('p', { class: 'query-compare-empty muted', role: 'status', hidden: true });
  const node = el('div', { class: 'query-compare-view' }, toolbar, scroll, noMatch);

  function filter() {
    const term = normalize(search.value);
    let count = 0;
    for (const { group, body, toggle, members } of sections) {
      const expanded = Boolean(term) || !collapsed.has(group);
      toggle.setAttribute('aria-expanded', String(expanded));
      toggle.disabled = Boolean(term);
      let groupMatches = 0;
      for (const { row, tr } of members) {
        const match = matches(row, common.checked, term);
        if (match) groupMatches++;
        tr.hidden = !match || !expanded;
      }
      body.hidden = groupMatches === 0;
      count += groupMatches;
    }
    noMatch.hidden = count > 0;
    noMatch.textContent = count ? '' : term ? '没有匹配的指标' : '没有可显示的指标';
  }

  function setEntries(nextEntries) {
    model = comparisonModel(nextEntries);
    head.replaceChildren(el('tr', {}, el('th', { scope: 'col' }, '指标'), model.samples.map(({ record, title, qualifier }, index) =>
      el('th', { scope: 'col', dataset: { recordId: record.id } },
        el('div', { class: 'query-compare-heading' }, el('span', {}, title),
          onDetail ? button('详情', () => onDetail(record), 'text-button query-compare-detail',
            { 'aria-label': '查看 ' + model.headings[index] + ' 详情' }) : null),
        qualifier ? el('div', { class: 'field-raw' }, qualifier) : null))));
    sections = [];
    for (const [group, rows] of model.groups) {
      const toggle = button(group, () => {
        if (!collapsed.delete(group)) collapsed.add(group);
        filter();
      }, 'query-compare-group-toggle');
      const body = el('tbody', {}, el('tr', { class: 'query-compare-group' },
        el('th', { scope: 'rowgroup', colSpan: nextEntries.length + 1 }, toggle)));
      const members = rows.map(row => {
        const tr = metricRow(row, model.names);
        body.append(tr);
        return { row, tr };
      });
      sections.push({ group, toggle, body, members });
    }
    table.style.setProperty('--query-compare-count', nextEntries.length);
    table.replaceChildren(head, ...sections.map(section => section.body));
    filter();
  }

  function updateLayout() {
    if (!node.isConnected || !node.getClientRects().length) return;
    const viewport = window.visualViewport;
    const height = viewport?.height ?? window.innerHeight;
    const top = Math.max(0, scroll.getBoundingClientRect().top - (viewport?.offsetTop ?? 0));
    const available = Math.max(Math.min(160, height), height - top - 16);
    scroll.style.maxHeight = Math.floor(available) + 'px';
  }
  const listeners = new AbortController();
  const options = { passive: true, signal: listeners.signal };
  window.addEventListener('resize', updateLayout, options);
  window.addEventListener('scroll', updateLayout, options);
  window.visualViewport?.addEventListener('resize', updateLayout, options);
  const observer = new ResizeObserver(updateLayout);
  observer.observe(toolbar);
  setEntries(entries);
  return {
    node, setEntries, updateLayout,
    get commonOnly() { return common.checked; },
    getExportData: () => comparisonData(model, { commonOnly: common.checked }),
    getVisibleData: () => comparisonData(model, { commonOnly: common.checked, term: normalize(search.value), collapsed }),
    destroy() { listeners.abort(); observer.disconnect(); }
  };
}
