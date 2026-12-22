import { button, display, el } from './common.js';
import { hasDisplayValue } from './report-fields.js?v=report-workspace-1';
import { resultValue } from './query-columns.js?v=report-workspace-1';
import { presentQueryValue } from './numeric-presentation.js?v=report-workspace-1';

function columnLabel(column) {
  return column.unit ? `${column.label} (${column.unit})` : column.label;
}

export function resultValueCell(record, column) {
  const shown = presentQueryValue(column, resultValue(record, column.key), record.display_values?.[column.key]);
  return el('div', { class: shown.numeric ? 'cell-value numeric-value' : 'cell-value', title: shown.text }, shown.text);
}

// One table row serves both widths. Only an explicit expansion creates cells
// for values outside the selected columns, and only for this record.
export function decorateResultRow(row, record, columns, priorityKeys = [], allColumns = columns) {
  const byKey = new Map(columns.map(column => [column.key, column]));
  const fieldCells = [...row.querySelectorAll('td.query-record-field')];
  const available = new Set(fieldCells.map(cell => cell.dataset.fieldKey));
  const preview = new Set();
  for (const key of priorityKeys) {
    const column = byKey.get(key) || columns.find(item => item.storage_keys?.includes(key));
    if (column && available.has(column.key)) preview.add(column.key);
    if (preview.size === 3) break;
  }
  for (const cell of fieldCells) {
    if (preview.size === 3) break;
    const key = cell.dataset.fieldKey;
    if (hasDisplayValue(resultValue(record, key))) preview.add(key);
  }
  for (const cell of fieldCells) {
    cell.classList.add(preview.has(cell.dataset.fieldKey) ? 'query-record-preview' : 'query-record-extra');
  }

  const additional = allColumns.filter(column => !byKey.has(column.key) && hasDisplayValue(resultValue(record, column.key)));
  const extraCount = fieldCells.length - preview.size + additional.length;
  const longPreview = [...preview].some(key => display(resultValue(record, key)).length > 36);
  const actions = row.querySelector('.query-record-actions');
  if ((!extraCount && !longPreview) || !actions) return row;

  const collapsedLabel = extraCount ? `展开其余 ${extraCount} 项` : '展开完整内容';
  const toggle = button(collapsedLabel, () => {
    const expanded = row.classList.toggle('query-record-expanded');
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.textContent = expanded ? '收起字段' : collapsedLabel;
    if (expanded) {
      const cells = document.createDocumentFragment();
      for (const column of additional) {
        const cell = el('td', {
          class: 'query-record-field query-record-extra query-record-additional',
          dataset: { fieldKey: column.key, label: columnLabel(column) }
        }, resultValueCell(record, column));
        cells.append(cell);
      }
      actions.before(cells);
    } else {
      row.querySelectorAll('.query-record-additional').forEach(cell => cell.remove());
    }
  }, 'text-button query-record-toggle', { 'aria-expanded': 'false' });
  actions.append(toggle);
  return row;
}
