import {
  api,
  state,
  el,
  clear,
  button,
  notice,
  empty,
  loading,
  card,
  foldableCard,
  pageHeading,
  display,
  errorMessage,
  toast,
  pagination,
  table,
  databaseNotice,
  showConfiguration,
  openPanel,
  isRequestCancelled
} from './common.js';
import { fieldPicker } from './field-picker.js?v=report-workspace-1';
import { createReportPicker } from './report-picker.js?v=report-workspace-1';
import { reconcileConditions } from './field-catalog.js?v=report-workspace-1';
import {extractedFields, fieldPresentation, hasDisplayValue} from './report-fields.js?v=report-workspace-1';
import { createFieldCache } from './query-cache.js?v=report-workspace-1';
import { renderRecordAction } from './record-actions.js?v=report-workspace-1';
import { commonColumnKeys, createColumnControls, resultValue } from './query-columns.js?v=report-workspace-1';
import { decorateResultRow, resultValueCell } from './query-record-view.js?v=report-workspace-1';
import { createSampleComparison } from './query-compare.js?v=report-workspace-1';
import { createQuerySelection } from './query-selection.js?v=report-workspace-1';

const numericTypes = new Set(['number', 'numeric', 'range', 'integer', 'float']);
const queryPrompt = '点击“查询记录”查看结果';

function saveDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = el('a', { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

async function downloadError(error) {
  if (error.response?.data instanceof Blob) {
    try {
      const { detail } = JSON.parse(await error.response.data.text());
      if (typeof detail === 'string') return detail;
    } catch {}
  }
  return errorMessage(error);
}

// Number conversion alone makes distinct long decimal endpoints compare equal.
function compareDecimals(a, b) {
  const parts = value => {
    const [coefficient, exponent = '0'] = String(value).trim().toLowerCase().split('e');
    const [whole, fraction = ''] = coefficient.replace(/^[+-]/, '').split('.');
    const digits = (whole + fraction).replace(/^0+/, '');
    return { sign: !digits ? 0 : coefficient.startsWith('-') ? -1 : 1, digits,
      exponent: BigInt(exponent) + BigInt(digits.length - fraction.length) };
  };
  const left = parts(a), right = parts(b);
  if (left.sign !== right.sign || !left.sign) return left.sign - right.sign;
  if (left.exponent !== right.exponent) return (left.exponent < right.exponent ? -1 : 1) * left.sign;
  const length = Math.max(left.digits.length, right.digits.length);
  const x = left.digits.padEnd(length, '0'), y = right.digits.padEnd(length, '0');
  return (x < y ? -1 : x > y ? 1 : 0) * left.sign;
}

export function analyzeQueryFilters(conditions, definitions, invalidInputs = []) {
  const filters = [], problems = [];
  const decimal = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i;
  for (const [index, condition] of conditions.entries()) {
    const field = definitions.find(item => item.key === condition.field);
    const { op, value } = condition;
    const values = (Array.isArray(value) ? value : [value]).map(v => String(v ?? '').trim());
    let error = '';
    if (invalidInputs[index]) error = '输入格式尚未完整。';
    else if (op !== 'is_empty' && values.every(v => v === '')) continue;
    else if (!field) error = '字段已不适用于当前报告类型，请重新选择。';
    else if (op === 'between' && (values.length !== 2 || values.some(v => !v))) error = '区间条件需同时填写下限和上限。';
    else if (numericTypes.has(field.value_type) && ['eq', 'gt', 'lt', 'between'].includes(op)) {
      if (values.some(v => !decimal.test(v) || !Number.isFinite(Number(v)))) error = '需要有效数值。';
      else if (op === 'between' && compareDecimals(values[0], values[1]) > 0) error = '区间下限不能大于上限。';
    }
    if (error) problems.push(`条件 ${index + 1}${field ? '（' + field.label + '）' : ''}：${error}`);
    else filters.push({ field: condition.field, op, value: op === 'is_empty' ? null : value });
  }
  return { filters, problems };
}
function fetchFields(reportType, { signal, knownVersion }, prefetch = false) {
  return api.get('/api/fields', {
    report_type: reportType, compact: true, known_version: knownVersion,
    ...(prefetch ? { prefetch: true } : {})
  }, prefetch ? { signal, timeout: 5000 } : { signal });
}

const fieldCache = createFieldCache(fetchFields);
let fieldPrefetch = null;
window.addEventListener('query-data-changed', () => fieldCache.invalidate());

export function prefetchQueryFields() {
  if (fieldPrefetch || fieldCache.peek()) return;
  fieldPrefetch = fieldCache.load('', {
    fetch: (type, options) => fetchFields(type, options, true)
  }).catch(() => null).finally(() => { fieldPrefetch = null; });
}

function loadQueryFields(reportType, signal) {
  const load = fieldCache.load(reportType, { signal });
  if (reportType || !fieldPrefetch) return load;
  return load.catch(error => {
    if (signal.aborted || isRequestCancelled(error)) throw error;
    return fieldCache.load(reportType, { signal });
  });
}

export function mountQuery(root) {
  let draftChanged = false;
  let queryFailed = false;
  let defaultKeys = null;
  const columnSelection = { mode: 'common', keys: [] };
  const selectedRecords = new Map();
  let resultScroll = null;
  let comparisonView = null;
  let workbookController = null;
  let resultTotal = 0;
  const namePickers = [];
  let definitions = [],
    page = 1,
    sortBy = 'sample_no',
    sortOrder = 'asc',
    requestId = 0,
    fieldRequestId = 0,
    disposed = false,
    lastQuery = null,
    fieldController = null,
    queryController = null,
    exportController = null,
    detailController = null,
    detailPanel = null,
    detailObserver = null,
    refreshTimer = null,
    fieldVersion = '',
    definitionType = null,
    fieldsRendered = false,
    hasRows = false,
    conditions = [];
  const pageSize = 15,
    conditionList = el('div', {
      class: 'condition-list'
    }),
    resultState = el('div', { role: 'status', 'aria-live': 'polite' }),
    undoArea = el('div'),
    resultRows = el('div'),
    results = el('div', {
      class: 'query-results'
    }, undoArea, resultState, resultRows),
    resultCount = el('span', {
      class: 'muted'
    }, '尚未查询'),
    hint = el('span', {
      class: 'query-summary'
    }, '所有条件以 AND 组合'),
    typeSelect = el('select', {
      'aria-label': '查询报告类型'
    }, el('option', {
      value: ''
    }, '全部报告类型')),
    queryError = el('div');
  const exportButton = button('导出查询结果', exportResults, 'secondary-button', {
    disabled: true, title: 'CSV · 全部匹配记录和字段'
  });
  const addButton = button('＋ 添加条件', () => addCondition(), 'text-button', {
      disabled: true
    }),
    queryButton = button('查询记录', () => {
      page = 1;
      runQuery(true);
    }, 'primary-button', {
      disabled: true
    });
  const filterCard = foldableCard('筛选条件', el('div', {
      class: 'card-body'
    }, el('div', {
      class: 'query-controls'
    }, el('div', {}, el('label', {
      class: 'filter-label',
      htmlFor: 'query-report-type'
    }, '报告类型'), typeSelect), el('div', {}, el('div', {
      class: 'filter-label'
    }, '字段条件'), conditionList)), queryError, el('div', {
      class: 'filter-actions'
    }, addButton, el('div', {
      class: 'toolbar-group'
    }, hint, button('重置', reset, 'text-button'), queryButton))), { id: 'query-filter-body' });
  filterCard.node.classList.add('query-filter-card');
  const resultTitle = el('span', {}, '查询结果');
  const compareButton = button('查看对比', showComparison, 'secondary-button', { hidden: true });
  const copyButton = button('复制对比表', copyComparison, 'text-button', { hidden: true,
    title: '复制当前可见指标，可粘贴到 Excel' });
  const workbookButton = button('导出对比表', exportComparison, 'secondary-button', { hidden: true,
    title: 'Excel · 按当前样品顺序和共有指标设置导出，包含查找或收起的指标' });
  const backButton = button('返回查询结果', () => showResults(true), 'secondary-button', { hidden: true });
  const comparison = el('div', { hidden: true });
  const resultActions = el('div', { class: 'query-result-header-actions' },
    resultCount, compareButton, exportButton, copyButton, workbookButton, backButton);
  const resultCard = card(resultTitle, el('div', {}, results, comparison), resultActions);
  resultCard.classList.add('query-result-card');
  clear(root, pageHeading('数据查询'), databaseNotice(), filterCard.node, resultCard);
  const selection = createQuerySelection({ selectedRecords, header: resultCard.querySelector('.card-header'),
    results, onChange: selectionChanged, onCompare: showComparison });
  compareButton.before(selection.trigger);
  typeSelect.id = 'query-report-type';
  clear(conditionList, loading('正在读取字段…'));
  showPrompt();

  function selectionChanged() {
    for (const input of resultRows.querySelectorAll('.query-record-select input')) {
      input.checked = selectedRecords.has(input.dataset.recordId);
    }
    if (comparisonView) {
      workbookController?.abort();
      workbookController = null;
      if (selectedRecords.size < 2) showResults(true);
      else comparisonView.setEntries([...selectedRecords.values()]);
    }
    updateResultHeader();
  }

  function updateResultHeader() {
    const comparing = !comparison.hidden;
    const count = selectedRecords.size;
    resultTitle.textContent = comparing ? `样品对比（${count}）` : '查询结果';
    resultCount.hidden = comparing;
    selection.update({ comparing, busy: Boolean(queryController) });
    compareButton.hidden = comparing || count < 2;
    compareButton.disabled = Boolean(queryController);
    exportButton.hidden = comparing;
    exportButton.disabled = !lastQuery || !resultTotal || Boolean(exportController || queryController);
    exportButton.textContent = exportController ? '正在导出…' :
      lastQuery ? `导出查询结果（${resultTotal} 条）` : '导出查询结果';
    copyButton.hidden = workbookButton.hidden = !comparing;
    workbookButton.disabled = Boolean(workbookController);
    workbookButton.textContent = workbookController ? '正在导出…' : `导出对比表（${count} 个样品）`;
    backButton.hidden = !comparing;
  }

  function showComparison() {
    if (selectedRecords.size < 2 || queryController || !comparison.hidden) return;
    const wrap = resultRows.querySelector('.query-record-grid .table-wrap');
    resultScroll = { x: window.scrollX, y: window.scrollY, left: wrap?.scrollLeft || 0 };
    comparisonView = createSampleComparison([...selectedRecords.values()], { onDetail: record => openRecord(record) });
    clear(comparison, comparisonView.node);
    results.hidden = true;
    comparison.hidden = false;
    updateResultHeader();
    backButton.focus({ preventScroll: true });
    resultCard.scrollIntoView({ block: 'start' });
    comparisonView.updateLayout();
  }

  function showResults(restorePosition = false) {
    if (comparison.hidden) return;
    workbookController?.abort();
    workbookController = null;
    comparisonView.destroy();
    comparisonView = null;
    comparison.hidden = true;
    clear(comparison);
    results.hidden = false;
    updateResultHeader();
    if (restorePosition) {
      const wrap = resultRows.querySelector('.query-record-grid .table-wrap');
      if (wrap) wrap.scrollLeft = resultScroll.left;
      const focusTarget = compareButton.hidden ? selection.trigger : compareButton;
      if (!document.activeElement.closest('[role="dialog"]')) focusTarget.focus({ preventScroll: true });
      window.scrollTo(resultScroll.x, resultScroll.y);
    }
    resultScroll = null;
  }

  function currentFilters() {
    const invalid = [...conditionList.querySelectorAll('.condition-row')].map(row => Boolean(row.querySelector('input:invalid')));
    return analyzeQueryFilters(conditions, definitions, invalid);
  }
  function updateFilterSummary() {
    const operators = { eq: '等于', contains: '包含', gt: '大于', lt: '小于', between: '区间相交', is_empty: '为空' };
    const { filters, problems } = currentFilters();
    const labels = filters.map(condition => {
      const name = definitions.find(field => field.key === condition.field)?.label || '字段';
      const value = condition.op === 'is_empty' ? '' : Array.isArray(condition.value)
        ? condition.value.map(v => v === '' ? '…' : v).join('～') : String(condition.value);
      return name + operators[condition.op] + value;
    });
    const status = queryController ? '查询中' : lastQuery ? '已执行' : problems.length ? '草稿，尚未执行' : queryFailed ? '查询未完成'
      : draftChanged ? '已修改，待查询' : '尚未执行';
    const counts = [filters.length + ' 个有效条件', ...(problems.length ? [problems.length + ' 个待修正'] : [])].join(' · ');
    const prefix = `${typeSelect.value || '全部报告类型'} · ${counts} · ${status}`;
    if (problems.length) labels.unshift(...problems);
    const preview = labels.slice(0, 2).map(label => label.length > 34 ? label.slice(0, 33) + '…' : label);
    if (labels.length > 2) preview.push('另 ' + (labels.length - 2) + ' 项');
    const prior = draftChanged && hasRows && !lastQuery && !queryController ? ['下方保留上次查询结果'] : [];
    filterCard.summary.textContent = [prefix, ...preview, ...prior].join(' · ');
    filterCard.summary.title = [prefix, ...labels, ...prior].join(' · ');
    hint.textContent = problems.length ? counts : filters.length ? counts + ' · AND 组合' : '查询全部匹配记录';
  }

  function cancelQuery() {
    ++requestId;
    queryController?.abort();
    queryController = null;
    exportController?.abort();
    exportController = null;
    queryButton.textContent = '查询记录';
    results.removeAttribute('aria-busy');
    updateResultHeader();
  }

  function showPrompt() {
    if (hasRows) {
      if (resultState.textContent !== queryPrompt) resultState.replaceChildren(el('p', { class: 'paragraph' }, queryPrompt));
    } else if (resultState.textContent !== queryPrompt) {
      clear(resultRows);
      clear(resultState, empty(queryPrompt, ''));
    }
    resultRows.inert = hasRows;
    resultRows.style.opacity = hasRows ? '0.55' : '';
  }

  function applyDefinitions(data, reportType) {
    // This type can temporarily have no visible records after a deletion. Keep
    // the executed zero-result query selectable so undo repeats the same search.
    const reportTypes = [...data.report_types];
    if (reportType && lastQuery?.report_type === reportType && !hasRows && !reportTypes.includes(reportType)) {
      reportTypes.push(reportType);
    }
    const sameFields = fieldsRendered && definitionType === reportType && JSON.stringify(definitions) === JSON.stringify(
      data.items.filter(field => field.catalog_status !== 'candidate').map(field => ({ ...field, label: fieldPresentation(field).label })));
    const nextVersion = data.version || '';
    if (fieldVersion && nextVersion !== fieldVersion) invalidateExport();
    fieldVersion = nextVersion;
    // An unchanged catalogue reuses the controls and their input listeners.
    // Keep the same condition objects that those listeners update.
    const previous = conditions;
    definitions = data.items.filter(field => field.catalog_status !== 'candidate')
      .map(field => ({ ...field, label: fieldPresentation(field).label }));
    definitionType = reportType;
    state.fields = definitions;
    const selected = reportType && reportTypes.includes(reportType) ? reportType : '';
    const oldOptions = [...typeSelect.options].map(option => option.value);
    const nextOptions = ['', ...reportTypes];
    if (JSON.stringify(oldOptions) !== JSON.stringify(nextOptions)) clear(typeSelect,
      el('option', { value: '' }, '全部报告类型'), reportTypes.map(type => el('option', { value: type }, type)));
    typeSelect.value = selected;
    if (selected !== reportType) {
      conditions = [];
      loadDefinitions();
      return;
    }
    const reconciled = reconcileConditions(previous, definitions);
    conditions = reconciled.kept;
    if (sortBy !== 'file_name' && !definitions.some(field => field.key === sortBy)) sortBy = 'sample_no';
    if (!sameFields) {
      if (definitions.length && !previous.length) conditions.push({ field: definitions[0].key, op: 'eq', value: '' });
      renderConditions(false);
      fieldsRendered = true;
    }
    queryButton.disabled = !definitions.length || Boolean(queryController);
    addButton.disabled = !definitions.length;
    clear(queryError);
  }

  async function loadDefinitions({ keepQuery = false } = {}) {
    const current = ++fieldRequestId;
    fieldController?.abort();
    const controller = fieldController = new AbortController();
    const reportType = typeSelect.value;
    if (!keepQuery) {
      invalidateExport();
      page = 1;
    }
    const cached = fieldCache.peek(reportType);
    if (cached) applyDefinitions(cached, reportType);
    else if (!keepQuery) {
      destroyNamePickers();
      definitions = [];
      fieldsRendered = false;
      queryButton.disabled = true;
      addButton.disabled = true;
      clear(conditionList, loading('正在读取字段…'));
    }
    try {
      const data = await loadQueryFields(reportType, controller.signal);
      if (disposed || controller.signal.aborted || current !== fieldRequestId || typeSelect.value !== reportType) return;
      applyDefinitions(data, reportType);
    } catch (error) {
      if (disposed || controller.signal.aborted || current !== fieldRequestId || isRequestCancelled(error)) return;
      if (!cached) {
        destroyNamePickers();
        fieldsRendered = false;
        clear(conditionList, el('p', { class: 'hint' }, '字段暂不可用'));
      }
      clear(queryError, notice('无法加载查询字段', errorMessage(error), 'warning', button('查看连接与配置', showConfiguration,
        'text-button')));
    }
  }

  function addCondition(key) {
    if (!definitions.length) return;
    if (conditions.length >= 20) {
      toast('最多支持 20 个 AND 条件。');
      return;
    }
    const condition = {
      field: key || definitions[0].key,
      op: key === 'file_name' ? 'contains' : 'eq',
      value: ''
    };
    conditions.push(condition);
    renderConditions();
  }

  function destroyNamePickers() {
    for (const picker of namePickers) picker.destroy();
    namePickers.length = 0;
  }

  function renderConditions(invalidate = true) {
    destroyNamePickers();
    if (invalidate) {
      draftChanged = true;
      invalidateExport();
    }
    clear(conditionList, ...conditions.map((condition, index) => {
      const field = definitions.find(x => x.key === condition.field) || definitions[0],
        isNumeric = numericTypes.has(field.value_type);
      const fieldSelect = fieldPicker(definitions, condition.field, `条件 ${index+1} 字段`, key => {
          condition.field = key;
          condition.op = key === 'file_name' ? 'contains' : 'eq';
          condition.value = '';
          renderConditions();
          conditionList.querySelectorAll('.field-picker-trigger')[index]?.focus();
      });
      let options = isNumeric ? [
        ['eq', '等于'],
        ['gt', '大于'],
        ['lt', '小于'],
        ['between', '区间相交'],
        ['is_empty', '为空']
      ] : [
        ['eq', '等于'],
        ['contains', '包含'],
        ['is_empty', '为空']
      ];
      if (field.supported_ops) {
        const labels = {eq:'等于',gt:'大于',lt:'小于',between:'区间相交',contains:'包含',is_empty:'为空'};
        options = field.supported_ops.map(op => [op, labels[op]]);
      }
      if (!options.some(([op]) => op === condition.op)) condition.op = options[0][0];
      const expectsNumber = isNumeric && ['eq','gt','lt','between'].includes(condition.op);
      const operator = el('select', {
        class: 'operator-select',
        'aria-label': `条件 ${index+1} 运算符`,
        onChange: e => {
          condition.op = e.target.value;
          if (field.key !== 'file_name') condition.value = condition.op === 'between' ? ['', ''] : '';
          renderConditions();
        }
      }, options.map(([value, label]) => el('option', {
        value
      }, label)));
      operator.value = condition.op;
      const inputs = [];
      if (condition.op !== 'is_empty') {
        if (condition.op === 'between') {
          if (!Array.isArray(condition.value)) condition.value = ['', ''];
          for (let n = 0; n < 2; n++) inputs.push(el('input', {
            type: 'number',
            step: 'any',
            placeholder: n ? '上限' : '下限',
            value: condition.value[n],
            'aria-label': `条件 ${index+1} ${n?'上限':'下限'}`,
            onInput: e => condition.value[n] = e.target.value
          }));
        } else if (field.key === 'file_name' && condition.op === 'eq') {
          const picker = createReportPicker(report => {
            condition.value = report.file_name;
            draftChanged = true;
            invalidateExport();
          }, {
            label: `条件 ${index+1} 值`, value: condition.value, reportType: typeSelect.value,
            onInput: value => { condition.value = value; }
          });
          namePickers.push(picker);
          inputs.push(picker.root);
        } else inputs.push(el('input', {
          type: expectsNumber ? 'number' : field.value_type === 'date' ? 'date' : 'text',
          step: isNumeric ? 'any' : undefined,
          placeholder: field.key === 'file_name' ? '输入报告名关键词' : expectsNumber ? '输入数值' : `输入${field.label}`,
          value: condition.value,
          'aria-label': `条件 ${index+1} 值`,
          onInput: e => condition.value = e.target.value,
          onKeydown: e => {
            if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
              page = 1;
              runQuery(true);
            }
          }
        }));
      } else inputs.push(el('span', {
        class: 'hint',
        style: 'flex:1'
      }, '查询未填写该字段的记录'));
      return el('div', {
        class: 'condition-row'
      }, el('span', {
        class: 'condition-connector'
      }, index ? 'AND' : '条件'), fieldSelect, operator, ...inputs, button('×', () => {
        conditions.splice(index, 1);
        renderConditions();
      }, 'remove-condition', {
        'aria-label': `删除条件 ${index+1}`
      }));
    }));
    if (!definitions.length) clear(conditionList, el('p', { class: 'hint' }, '暂无可查询字段，请先导入并解析报告。'));
    else if (!conditions.length) conditionList.append(el('p', {
      class: 'hint'
    }, '未添加字段条件，将查询选定报告类型中的所有检测记录。'));
    updateFilterSummary();
  }
  function payload() {
    const { filters, problems } = currentFilters();
    if (problems.length) throw new Error(problems[0]);
    return {
      report_type: typeSelect.value,
      filters,
      page,
      page_size: pageSize,
      sort_by: sortBy,
      sort_order: sortOrder,
      compact: true
    };
  }
  async function resultPage(data, query, columns, current) {
    let paintId = 0;
    const grid = el('div', { class: 'query-record-grid' });
    const mobileSort = el('div', { class: 'query-mobile-sort' });
    const controls = createColumnControls(columns, defaultKeys, columnSelection, draw);
    const view = el('div', { class: 'query-result-display' }, controls.toolbar, controls.picker, mobileSort, grid,
      pagination(data.total, query.page, pageSize, next => { page = next; runQuery(); }));
    const priorities = [...query.filters.map(filter => filter.field), query.sort_by];
    const currentView = id => !disposed && current === requestId && id === paintId;
    const labelOf = column => column.label + (column.unit ? ` (${column.unit})` : '');

    function sort(key, order) {
      sortBy = key;
      sortOrder = order;
      page = 1;
      runQuery();
    }
    function header(key, label) {
      const active = key === query.sort_by;
      const arrow = active ? query.sort_order === 'asc' ? ' ↑' : ' ↓' : ' ↕';
      return button(label + arrow, () => sort(key, active && query.sort_order === 'asc' ? 'desc' : 'asc'),
        'sort-heading', { 'aria-label': '按' + label + '排序' });
    }
    function mobileSortControls(shown) {
      const options = new Map([['file_name', '来源报告'], ...shown.map(col => [col.key, labelOf(col)])]);
      const active = columns.find(col => col.key === query.sort_by);
      if (active) options.set(active.key, labelOf(active));
      const select = el('select', { 'aria-label': '排序字段', onChange: e => sort(e.target.value, 'asc') },
        [...options].map(([value, label]) => el('option', { value }, label)));
      select.value = query.sort_by;
      const ascending = query.sort_order === 'asc';
      return [el('label', {}, '排序', select), button(ascending ? '升序 ↑' : '降序 ↓',
        () => sort(query.sort_by, ascending ? 'desc' : 'asc'), 'secondary-button',
        { 'aria-label': ascending ? '改为降序' : '改为升序' })];
    }
    function resultRow(record, shown) {
      const sample = [resultValue(record, 'sample_no'), resultValue(record, 'testing_no'), record.id].find(hasDisplayValue);
      const checkbox = el('input', { type: 'checkbox', checked: selectedRecords.has(record.id),
        dataset: { recordId: record.id },
        'aria-label': `选择对比：${sample}（${record.file_name}）`,
        onChange: () => {
          if (checkbox.checked) selectedRecords.set(record.id, { record, columns });
          else selectedRecords.delete(record.id);
          updateResultHeader();
        }
      });
      const selection = el('td', { class: 'query-record-select' },
        el('label', {}, checkbox, el('span', { class: 'query-select-label' }, '选择对比')));
      const source = el('td', { class: 'query-record-source', dataset: { label: '来源报告', fieldKey: 'file_name' } },
        el('a', { href: `#detail/${record.report_id}/${record.id}`, title: record.file_name }, record.file_name),
        el('div', { class: 'field-raw' }, record.report_type));
      const cells = shown.map(col => {
        const value = resultValue(record, col.key), identifier = col.key === 'sample_no';
        const testingNo = identifier && !hasDisplayValue(value) ? resultValue(record, 'testing_no') : null;
        return el('td', { class: identifier ? 'query-record-identity' : 'query-record-field',
          dataset: { label: labelOf(col), fieldKey: col.key } },
          resultValueCell(record, col),
          identifier && !hasDisplayValue(value) ? el('small', { class: 'query-record-fallback muted' },
            hasDisplayValue(testingNo) ? '检测编号：' + display(testingNo) : '记录 ID：' + record.id) : null);
      });
      const actions = el('td', { class: 'query-record-actions', dataset: { label: '操作' } },
        el('div', { class: 'row-actions' }, button('详情', () => openRecord(record), 'text-button'),
          button('编辑', () => openRecord(record, 'edit'), 'text-button'),
          button('删除', () => openRecord(record, 'delete'), 'text-button record-delete-link')));
      const row = el('tr', {}, selection, source, cells, actions);
      decorateResultRow(row, record, shown, priorities, columns);
      return row;
    }
    async function draw(shown) {
      const id = ++paintId;
      // The replacement rows are built over several frames from the current selection.
      grid.inert = true;
      const resultTable = table(['选择', header('file_name', '来源报告'), ...shown.map(col => header(col.key, labelOf(col))),
        '操作'], [], 'query-record-table');
      resultTable.querySelector('th').classList.add('query-record-select');
      const tbody = resultTable.querySelector('tbody');
      let start = performance.now();
      for (const record of data.items) {
        tbody.append(resultRow(record, shown));
        if (performance.now() - start > 8) {
          await new Promise(resolve => requestAnimationFrame(resolve));
          if (!currentView(id)) return;
          start = performance.now();
        }
      }
      if (!currentView(id)) return;
      for (const input of tbody.querySelectorAll('.query-record-select input')) {
        input.checked = selectedRecords.has(input.dataset.recordId);
      }
      view.dataset.mode = columnSelection.mode;
      clear(mobileSort, ...mobileSortControls(shown));
      clear(grid, resultTable);
      grid.inert = false;
    }
    await draw(controls.visible());
    return view;
  }

  async function runQuery(newSearch = false) {
    let query;
    try {
      query = structuredClone(payload());
    } catch (error) {
      toast(error.message, 'error');
      return;
    }
    if (newSearch) showResults();
    cancelQuery();
    const current = requestId;
    const controller = queryController = new AbortController();
    lastQuery = null;
    updateResultHeader();
    queryFailed = false;
    updateFilterSummary();
    queryButton.disabled = true;
    queryButton.textContent = '查询中…';
    exportButton.disabled = true;
    results.setAttribute('aria-busy', 'true');
    resultRows.inert = true;
    resultRows.style.opacity = hasRows ? '0.55' : '';
    resultCount.textContent = '正在查询…';
    clear(resultState, loading('正在查询…'));
    try {
      const data = await api.post('/api/query', query, { signal: controller.signal });
      if (disposed || controller.signal.aborted || current !== requestId) return;
      const lastPage = Math.max(1, Math.ceil(data.total / pageSize));
      if (query.page > lastPage) {
        page = lastPage;
        return runQuery(newSearch);
      }
      hasRows = data.items.length > 0;
      if (!hasRows) {
        if (newSearch) defaultKeys = null;
        clear(resultRows, empty('未找到满足条件的结果', '请调整查询条件。'));
      } else {
        const metadata = new Map(definitions.map(field => [field.key, field]));
        const columns = (data.columns || definitions).filter(column => !column.search_only).map(column => ({
          ...metadata.get(column.key), ...column, label: fieldPresentation(column).label
        }));
        if (!columns.some(column => column.key === 'sample_no')) {
          columns.unshift({ key: 'sample_no', label: '样品编号' });
        }
        if (newSearch || !defaultKeys) defaultKeys = commonColumnKeys(columns, data.items, query.filters);
        const view = await resultPage(data, query, columns, current);
        if (disposed || controller.signal.aborted || current !== requestId) return;
        for (const record of data.items) {
          if (selectedRecords.has(record.id)) selectedRecords.set(record.id, { record, columns });
        }
        clear(resultRows, view);
      }
      lastQuery = query;
      resultTotal = data.total;
      draftChanged = false;
      // A newer query response is authoritative over field validation that
      // started before it. Refresh controls without discarding these results.
      if (data.version && data.version !== fieldVersion) {
        fieldController?.abort();
        ++fieldRequestId;
        fieldCache.invalidate();
        fieldVersion = data.version;
        queueMicrotask(() => {
          if (!disposed && current === requestId) loadDefinitions({ keepQuery: true });
        });
      }
      resultCount.textContent = `共 ${data.total} 条记录`;
      exportButton.disabled = data.total === 0;
      clear(resultState);
      resultRows.inert = false;
      resultRows.style.opacity = '';
    } catch (error) {
      if (disposed || controller.signal.aborted || current !== requestId || isRequestCancelled(error)) return;
      resultCount.textContent = '查询未完成';
      queryFailed = true;
      clear(resultState, empty('查询失败', errorMessage(error), button('检查连接与配置', showConfiguration, 'text-button')));
    } finally {
      if (!disposed && current === requestId) {
        queryController = null;
        updateResultHeader();
        updateFilterSummary();
        queryButton.disabled = !definitions.length;
        queryButton.textContent = '查询记录';
        results.removeAttribute('aria-busy');
      }
    }
  }
  async function exportResults() {
    if (!lastQuery || !resultTotal || exportController) return;
    const controller = exportController = new AbortController();
    updateResultHeader();
    try {
      const blob = await api.post('/api/export', structuredClone(lastQuery), {
        responseType: 'blob',
        timeout: 120000,
        signal: controller.signal
      });
      if (controller.signal.aborted) return;
      saveDownload(blob, `岩心报告查询-${new Date().toLocaleDateString('sv-SE')}.csv`);
      toast('已导出当前已执行筛选的全部结果。', 'success');
    } catch (error) {
      if (!controller.signal.aborted) toast(await downloadError(error), 'error');
    } finally {
      if (exportController === controller) {
        exportController = null;
        updateResultHeader();
      }
    }
  }

  async function exportComparison() {
    if (!comparisonView || workbookController) return;
    const controller = workbookController = new AbortController();
    updateResultHeader();
    try {
      const matrix = comparisonView.getExportData();
      if ((matrix.rows.length + 1) * (matrix.headings.length + 2) > 1000000) {
        toast('对比表超过 100 万格，请减少样品数或只导出共有指标。', 'error');
        return;
      }
      const scopeName = comparisonView.commonOnly ? '共有指标' : '全部指标';
      const blob = await api.post('/api/export/comparison', matrix, {
        responseType: 'blob', timeout: 120000, signal: controller.signal
      });
      if (controller.signal.aborted) return;
      saveDownload(blob, `样品对比-${matrix.headings.length}个样品-${scopeName}-${new Date().toLocaleDateString('sv-SE')}.xlsx`);
      toast('已导出样品对比表。', 'success');
    } catch (error) {
      if (!controller.signal.aborted) toast(await downloadError(error), 'error');
    } finally {
      if (!disposed && workbookController === controller) {
        workbookController = null;
        updateResultHeader();
      }
    }
  }

  async function copyComparison() {
    if (!comparisonView) return;
    const { headings, rows } = comparisonView.getVisibleData();
    if (!rows.length) return toast('没有可复制的指标，请调整查找条件或展开指标组。');
    // Protect formula-like text when pasting TSV into a spreadsheet. Real
    // signed scalar measurements can be pasted as numbers.
    function safeText(text, numeric = false) {
      if (numeric && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(text)) return text;
      return /^[=+@-]/.test(text.trimStart()) ? "'" + text : text;
    }
    const matrix = [['指标', '单位', ...headings.map(text => safeText(text))],
      ...rows.map(row => [safeText(row.label), safeText(row.unit || ''),
        ...row.cells.map(cell => cell ? safeText(cell.text, cell.numeric) : '—')])];
    const tsv = matrix.map(row => row.map(text => /["\t\r\n]/.test(text)
      ? '"' + text.replaceAll('"', '""') + '"' : text).join('\t')).join('\r\n');
    try {
      if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
        const html = el('table', {}, matrix.map(row => el('tr', {}, row.map(text => {
          const cell = el('td', {}, text);
          cell.setAttribute('style', 'mso-number-format:"\\@";white-space:pre-wrap');
          return cell;
        })))).outerHTML;
        await navigator.clipboard.write([new ClipboardItem({
          'text/plain': new Blob([tsv], { type: 'text/plain' }),
          'text/html': new Blob([html], { type: 'text/html' })
        })]);
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(tsv);
      } else {
        const buffer = el('textarea', { value: tsv, readOnly: true, style: 'position:fixed;top:0;left:0;opacity:0' });
        document.body.append(buffer);
        try {
          buffer.select();
          if (!document.execCommand('copy')) throw new Error('clipboard unavailable');
        } finally {
          buffer.remove();
          copyButton.focus({ preventScroll: true });
        }
      }
      if (!disposed) toast(`已复制 ${rows.length} 行，可粘贴到 Excel。`, 'success');
    } catch {
      if (!disposed) toast('浏览器未允许访问剪贴板，可点击「导出对比表」保存文件。', 'error');
    }
  }

  function reset() {
    showResults();
    draftChanged = false;
    fieldsRendered = false;
    defaultKeys = null;
    columnSelection.mode = 'common';
    columnSelection.keys = [];
    conditions=[];
    sortBy = 'sample_no';
    sortOrder = 'asc';
    page = 1;
    typeSelect.value = '';
    lastQuery = null;
    exportButton.disabled = true;
    resultCount.textContent = '尚未查询';
    hasRows = false;
    clear(resultRows);
    showPrompt();
    loadDefinitions();
  }
  root.addEventListener('input', invalidateExport);

  function invalidateExport(event) {
    if(event && (!event.target.closest('.condition-row') || event.target.closest('.field-picker-popup')))return;
    if (event) draftChanged = true;
    queryFailed = false;
    cancelQuery();
    lastQuery = null;
    updateResultHeader();
    updateFilterSummary();
    exportButton.disabled = true;
    queryButton.disabled=!definitions.length;
    resultCount.textContent = '尚未查询';
    showPrompt();
  }

  function closeRecord() {
    detailController?.abort();
    detailController = null;
    detailObserver?.disconnect();
    detailObserver = null;
    if (detailPanel?.panel.isConnected) detailPanel.close();
    detailPanel = null;
  }

  async function openRecord(record, mode = 'detail') {
    closeRecord();
    const controller = detailController = new AbortController();
    const panel = detailPanel = openPanel({ detail: '检测记录详情', edit: '编辑检测记录', delete: '删除检测记录' }[mode],
      { modal: mode === 'delete' });
    const { body } = panel;
    body.append(loading('正在读取当前检测记录…'));
    detailObserver = new MutationObserver(() => {
      if (!body.isConnected) {
        controller.abort();
        detailObserver?.disconnect();
      }
    });
    detailObserver.observe(document.querySelector('#overlay-root'), { childList: true, subtree: true });
    const refresh = () => { closeRecord(); runQuery(); };
    try {
      if (mode !== 'detail') {
        const data = await api.get(`/api/records/${encodeURIComponent(record.id)}/edit`, undefined, { signal: controller.signal });
        if (!disposed && !controller.signal.aborted && body.isConnected) {
          renderRecordAction(panel, record, data, mode, () => openRecord(record, mode), refresh, showUndo);
        }
        return;
      }
      const [data, { fieldTable }] = await Promise.all([
        api.get(`/api/records/${encodeURIComponent(record.id)}`, undefined, { signal: controller.signal }),
        import('./detail.js?v=report-workspace-1')
      ]);
      if (disposed || controller.signal.aborted || !body.isConnected) return;
      record = { ...record, ...data };
      const fields = extractedFields(record);
      const correctionKey = field => JSON.stringify([field.key, field.source_id || '']);
      const included = new Set(fields.filter(field => field.manual_correction).map(correctionKey));
      for (const detail of record.details || []) {
        for (const field of detail.fields || []) {
          if (!field.manual_correction || included.has(correctionKey(field))) continue;
          included.add(correctionKey(field));
          fields.push(field);
        }
      }
      clear(body, el('h3', {}, record.sample_no || record.testing_no || record.record_type || '检测记录'),
        el('p', { class: 'hint' }, [record.file_name, record.well, record.stratum].filter(Boolean).join(' · ')),
        fields.length ? fieldTable(fields, record.report_id) : null,
        el('div', { class: 'source-link-row' }, el('a', {
          href: `#detail/${record.report_id}/${record.id}`, onClick: () => closeRecord()
        }, '打开完整报告详情')));
    } catch (error) {
      if (disposed || controller.signal.aborted || !body.isConnected || isRequestCancelled(error)) return;
      clear(body, notice('记录读取失败', errorMessage(error), 'error',
        error.response?.status === 404 ? button('刷新查询结果', refresh, 'text-button')
          : button('重试', () => openRecord(record, mode), 'text-button')));
    } finally {
      if (detailController === controller) {
        detailObserver?.disconnect();
        detailObserver = null;
      }
    }
  }

  function showUndo(record, version) {
    if (disposed) return;
    const undo = button('撤销删除', async () => {
      if (undo.disabled) return;
      undo.disabled = true;
      undo.textContent = '正在恢复…';
      try {
        await api.post(`/api/records/${encodeURIComponent(record.id)}/restore`, { version });
        if (!disposed) {
          if (undoArea.contains(undo)) clear(undoArea);
          toast('已恢复这条检测记录。', 'success');
        }
      } catch (error) {
        if (disposed || !undoArea.contains(undo)) return;
        toast(errorMessage(error), 'error');
        undo.disabled = false;
        undo.textContent = '撤销删除';
      }
    }, 'text-button');
    const label = record.sample_no || record.testing_no || record.id;
    clear(undoArea, notice('已删除检测记录', `样品：${label} · 来源报告：${record.file_name}`, 'info', undo));
  }

  function dataChanged(event) {
    closeRecord();
    const changedRecord = /^\/api\/records\/([^/]+)(?:\/restore)?$/.exec(event.detail?.url || '');
    const previousCount = selectedRecords.size;
    if (changedRecord) selectedRecords.delete(decodeURIComponent(changedRecord[1]));
    else selectedRecords.clear();
    if (previousCount !== selectedRecords.size) {
      showResults();
      updateResultHeader();
      toast('数据已更新，受影响的记录已移出对比。');
    }
    const refreshResults = (lastQuery || queryController) && changedRecord;
    if (refreshResults) {
      fieldController?.abort();
      ++fieldRequestId;
      clearTimeout(refreshTimer);
      runQuery();
      return;
    }
    invalidateExport();
    hasRows = false;
    clear(resultRows);
    showPrompt();
    fieldController?.abort();
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(() => { if (!disposed) loadDefinitions(); }, 60);
  }
  window.addEventListener('query-data-changed', dataChanged);
  typeSelect.addEventListener('change', () => {
    showResults();
    draftChanged = true;
    defaultKeys = null;
    columnSelection.mode = 'common';
    columnSelection.keys = [];
    page = 1;
    sortBy = 'sample_no';
    lastQuery = null;
    exportButton.disabled = true;
    hasRows = false;
    clear(resultRows);
    loadDefinitions();
  });
  loadDefinitions();
  return () => {
    disposed = true;
    destroyNamePickers();
    cancelQuery();
    workbookController?.abort();
    comparisonView?.destroy();
    selection.destroy();
    ++fieldRequestId;
    fieldController?.abort();
    closeRecord();
    clearTimeout(refreshTimer);
    window.removeEventListener('query-data-changed', dataChanged);
    root.removeEventListener('input', invalidateExport);
  };
}
