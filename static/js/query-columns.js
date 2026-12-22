import { el, button, clear } from './common.js';
import { hasDisplayValue } from './report-fields.js?v=report-workspace-1';
import { contextText, matchFields } from './field-catalog.js?v=report-workspace-1';

const identity = 'sample_no';
const contextKeys = ['depth', 'well', 'stratum', 'testing_no', 'record_type'];

export function resultValue(record, key) {
  return record.values && Object.hasOwn(record.values, key) ? record.values[key] : record[key];
}

export function commonColumnKeys(columns, records, filters) {
  const keys = new Set(columns.map(column => column.key));
  const chosen = new Set([identity]);
  for (const filter of filters) if (keys.has(filter.field)) chosen.add(filter.field);
  const ranked = columns.map(column => ({
    column, count: records.filter(record => hasDisplayValue(resultValue(record, column.key))).length
  })).filter(item => item.count && !chosen.has(item.column.key));
  const byCoverage = (a, b) => b.count - a.count || Number(Boolean(b.column.common_priority)) - Number(Boolean(a.column.common_priority));
  const context = ranked.filter(item => contextKeys.includes(item.column.key))
    .sort((a, b) => b.count - a.count || contextKeys.indexOf(a.column.key) - contextKeys.indexOf(b.column.key));
  const metrics = ranked.filter(item => !contextKeys.includes(item.column.key)).sort((a, b) =>
    byCoverage(a, b) || Number(b.column.group === 'metrics') - Number(a.column.group === 'metrics'));
  const add = item => { if (item && chosen.size < 5) chosen.add(item.column.key); };
  add(metrics[0]);
  add(context[0]);
  metrics.forEach(add);
  context.forEach(add);
  return [...chosen];
}

export function selectedColumns(columns, keys) {
  const byKey = new Map(columns.map(column => [column.key, column]));
  const ordered = [identity, ...(keys || byKey.keys())];
  return [...new Set(ordered)].map(key => byKey.get(key)).filter(Boolean);
}

export function createColumnControls(columns, defaults, selection, apply) {
  const labels = new Map();
  const headings = new Map();
  for (const column of columns) {
    const heading = JSON.stringify([column.label, column.unit || '']);
    labels.set(column.label, (labels.get(column.label) || 0) + 1);
    headings.set(heading, (headings.get(heading) || 0) + 1);
  }
  const count = el('span', { class: 'muted', 'aria-live': 'polite' });
  const picker = el('section', { class: 'query-column-picker', hidden: true, 'aria-label': '选择显示列' });
  const common = button('常用列', () => select('common'), 'secondary-button');
  const all = button('全部列', () => select('all'), 'secondary-button');
  const choose = button('显示列', () => picker.hidden ? openPicker() : closePicker(), 'secondary-button',
    { 'aria-expanded': 'false' });
  const toolbar = el('div', { class: 'query-column-toolbar' }, common, all, choose, count);
  function visible() {
    return selectedColumns(columns, selection.mode === 'all' ? null : selection.mode === 'custom' ? selection.keys : defaults);
  }
  function update() {
    common.setAttribute('aria-pressed', String(selection.mode === 'common'));
    all.setAttribute('aria-pressed', String(selection.mode === 'all'));
    choose.setAttribute('aria-pressed', String(selection.mode === 'custom'));
    count.textContent = `显示 ${visible().length} / ${columns.length} 个字段`;
  }
  function closePicker(focus = true) {
    picker.hidden = true;
    picker.replaceChildren();
    choose.setAttribute('aria-expanded', 'false');
    if (focus) choose.focus();
  }
  function select(mode, keys = null) {
    selection.mode = mode;
    if (keys) selection.keys = keys;
    closePicker(!picker.hidden);
    update();
    apply(visible());
  }
  function openPicker() {
    const draft = new Set(visible().map(column => column.key));
    const search = el('input', { type: 'search', class: 'query-column-search', placeholder: '搜索字段名称或单位',
      'aria-label': '搜索显示列', onInput: drawChoices });
    const choices = el('div', { class: 'query-column-options' });
    const selected = el('span', { class: 'muted', 'aria-live': 'polite' });
    function drawChoices() {
      const matches = matchFields(columns, search.value, true);
      clear(choices, ...(matches.length ? matches.map(column => {
        const heading = JSON.stringify([column.label, column.unit || '']);
        const context = headings.get(heading) > 1 ? contextText(column) : '';
        const fullLabel = column.label + (column.unit ? '（' + column.unit + '）' : '') + (context ? ' · ' + context : '');
        const checkbox = el('input', { type: 'checkbox', checked: draft.has(column.key), disabled: column.key === identity,
          'aria-label': '显示' + (labels.get(column.label) > 1 ? fullLabel : column.label), onChange: () => {
            if (checkbox.checked) draft.add(column.key);
            else draft.delete(column.key);
            selected.textContent = `已选 ${draft.size} 项`;
          } });
        return el('label', {}, checkbox, el('span', {}, fullLabel,
          column.key === identity ? ' · 固定' : ''));
      }) : [el('p', { class: 'hint' }, '没有匹配的字段')]));
      selected.textContent = `已选 ${draft.size} 项`;
    }
    clear(picker, search, choices, el('div', { class: 'query-column-actions' }, selected,
      button('恢复默认', () => select('common'), 'text-button'),
      button('取消', () => closePicker(), 'secondary-button'),
      button('应用', () => select('custom', columns.filter(column => draft.has(column.key)).map(column => column.key)), 'primary-button')));
    drawChoices();
    picker.hidden = false;
    choose.setAttribute('aria-expanded', 'true');
    search.focus();
  }
  picker.addEventListener('keydown', event => { if (event.key === 'Escape') closePicker(); });
  update();
  return { toolbar, picker, visible };
}
