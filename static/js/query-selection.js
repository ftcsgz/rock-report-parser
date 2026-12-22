import { button, display, el, openPanel } from './common.js';
import { hasDisplayValue } from './report-fields.js?v=report-workspace-1';
import { resultValue } from './query-columns.js?v=report-workspace-1';

function sampleLabel(record) {
  const sample = resultValue(record, 'sample_no');
  if (hasDisplayValue(sample)) return display(sample);
  const testing = resultValue(record, 'testing_no');
  return hasDisplayValue(testing) ? '检测编号 ' + display(testing) : '记录 ' + record.id;
}

export function createQuerySelection({ selectedRecords, header, results, onChange, onCompare }) {
  let panel = null;
  let comparing = false;
  let busy = false;
  const trigger = button('', openManager, 'text-button query-selection-trigger', {
    hidden: true, 'aria-haspopup': 'dialog', title: '管理已选样品'
  });
  const manage = button('', openManager, 'text-button', { 'aria-haspopup': 'dialog' });
  const compare = button('查看对比', onCompare, 'primary-button', { 'aria-label': '从快捷栏查看对比' });
  const bar = el('div', { class: 'query-selection-bar', hidden: true },
    el('div', { class: 'query-selection-bar-actions' }, manage, compare));
  results.append(bar);

  // A bottom-sticky bar remains inside the results, including at the last row.
  function updateBar() {
    const eligible = selectedRecords.size >= 2 && !comparing && !results.hidden;
    bar.hidden = !(eligible && header.getBoundingClientRect().bottom <= 0 &&
      results.getBoundingClientRect().bottom > 0);
  }
  const visibility = new IntersectionObserver(updateBar);
  visibility.observe(header);
  visibility.observe(results);

  function change(id, step) {
    if (busy || !selectedRecords.has(id)) return;
    const entries = [...selectedRecords];
    const index = entries.findIndex(([key]) => key === id);
    if (step) {
      const next = index + step;
      if (next < 0 || next >= entries.length) return;
      [entries[index], entries[next]] = [entries[next], entries[index]];
      selectedRecords.clear();
      for (const [key, value] of entries) selectedRecords.set(key, value);
    } else {
      selectedRecords.delete(id);
    }
    onChange();
    // Removing a comparison column may switch the page underneath the open drawer.
    if (panel?.panel.isConnected && !panel.panel.contains(document.activeElement)) {
      const rows = panel.body.querySelectorAll('.query-selection-item');
      rows[Math.min(index, rows.length - 1)]?.querySelector('button:enabled')?.focus({ preventScroll: true });
    }
  }

  function openManager() {
    if (!selectedRecords.size || busy) return;
    panel = openPanel('已选样品');
    panel.panel.classList.add('query-selection-drawer');
    renderList();
  }

  function renderList() {
    if (!panel?.panel.isConnected) return;
    if (!selectedRecords.size) {
      panel.close();
      panel = null;
      return;
    }
    const active = document.activeElement;
    const oldRow = active.closest('.query-selection-item');
    const oldIndex = oldRow ? [...oldRow.parentNode.children].indexOf(oldRow) : -1;
    const items = [...selectedRecords.entries()].map(([id, { record }], index) => {
      const sample = sampleLabel(record);
      const well = resultValue(record, 'well');
      const source = el('div', { class: 'query-selection-source' },
        hasDisplayValue(well) ? el('span', {}, display(well)) : null,
        el('span', {}, record.file_name));
      const action = (label, step, unavailable) => button(label, () => change(id, step), 'text-button', {
        disabled: busy || unavailable, 'aria-label': label + '：' + sample,
        dataset: { action: label }
      });
      return el('li', { class: 'query-selection-item', dataset: { recordId: id } },
        el('strong', {}, sample), source,
        el('div', { class: 'query-selection-item-actions' }, action('左移', -1, index === 0),
          action('右移', 1, index === selectedRecords.size - 1), action('移除', 0, false)));
    });
    panel.body.replaceChildren(el('ol', { class: 'query-selection-list', 'aria-label': '样品列顺序' }, items));
    if (oldRow) {
      const row = items.find(item => item.dataset.recordId === oldRow.dataset.recordId)
        || items[Math.min(oldIndex, items.length - 1)];
      const target = [...row.querySelectorAll('button:enabled')].find(btn => btn.dataset.action === active.dataset.action)
        || row.querySelector('button:enabled') || panel.panel.querySelector('.close-button');
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: 'nearest' });
    }
  }

  function update(options) {
    comparing = options.comparing;
    busy = options.busy;
    const count = selectedRecords.size;
    trigger.hidden = !count;
    trigger.disabled = compare.disabled = manage.disabled = busy;
    trigger.textContent = `已选 ${count} 条`;
    manage.textContent = `管理已选 ${count} 条`;
    renderList();
    updateBar();
  }

  function destroy() {
    visibility.disconnect();
    if (panel?.panel.isConnected) panel.close();
    bar.remove();
  }
  return { trigger, update, destroy };
}
