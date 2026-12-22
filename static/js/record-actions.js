import { api, button, clear, display, el, errorMessage, notice, toast } from './common.js';

const writesInProgress = new Set();

function fieldEditor(field) {
  const isRange = field.kind === 'range';
  const isText = field.kind === 'text';
  const canRestoreEmpty = isText && field.corrected && (field.original_value === null || field.original_value === '') &&
    typeof field.value === 'string' && field.value !== '';
  const names = isRange ? ['min', 'max'] : ['value'];
  const initial = names.map(name => String((isRange ? field.value?.[name] : field.value) ?? ''));
  const controls = names.map((name, i) => {
    const label = isRange ? field.label + (i === 0 ? '下限' : '上限') : field.label;
    const attrs = { 'aria-label': label, value: initial[i], required: !canRestoreEmpty };
    if (field.date) return el('input', { ...attrs, type: 'date' });
    if (!isText) return el('input', { ...attrs, type: 'number', step: 'any', placeholder: name === 'max' ? '上限' : isRange ? '下限' : '' });
    if (field.max_length) attrs.maxLength = field.max_length;
    if (initial[i].includes('\n') || initial[i].length > 100 || field.max_length > 255) {
      return el('textarea', { ...attrs, rows: 2 });
    }
    return el('input', { ...attrs, type: 'text' });
  });
  const group = el('div', { class: 'record-edit-inputs' }, controls[0],
    isRange ? el('span', { 'aria-hidden': 'true' }, '至') : null, isRange ? controls[1] : null);
  return {
    node: el('div', { class: 'record-edit-field' },
      el('strong', {}, field.label, field.unit ? '（' + field.unit + '）' : ''), group,
      el('small', { class: 'muted' }, '原始解析值：', canRestoreEmpty ? '空（清空输入可撤回人工修改）' : display(field.original_value))),
    changed: () => controls.some((input, i) => input.value !== initial[i] || input.validity.badInput),
    read() {
      if (canRestoreEmpty && controls[0].value === '' && !controls[0].validity.badInput) return null;
      for (const control of controls) {
        if (!control.reportValidity()) return;
        if (!control.value.trim()) {
          control.focus();
          throw new Error('“' + field.label + '”不能为空。');
        }
      }
      if (isRange && controls[0].valueAsNumber > controls[1].valueAsNumber) {
        controls[0].focus();
        throw new Error('“' + field.label + '”的下限不能大于上限。');
      }
      return isRange ? { min: controls[0].value, max: controls[1].value } : controls[0].value;
    }
  };
}

export function renderRecordAction(panel, record, data, mode, reopen, refresh, onDelete) {
  if (writesInProgress.has(record.id)) {
    clear(panel.body, notice('正在提交这条记录', '请在提交完成后重新读取。', 'info', button('重新读取记录', reopen, 'text-button')));
    return;
  }
  const editing = mode === 'edit';
  const path = '/api/records/' + encodeURIComponent(record.id);
  const feedback = el('div', { 'aria-live': 'polite' });
  const editors = editing ? data.fields.map(field => ({ key: field.key, ...fieldEditor(field) })) : [];
  const save = button(editing ? '保存修改' : '确认删除', submit, editing ? 'primary-button' : 'danger-button');
  const cancel = button('取消', panel.close, 'secondary-button');
  const fields = el('fieldset', { class: 'record-edit-fields' }, editors.map(editor => editor.node));
  const form = el('form', { class: 'record-action-form', noValidate: true,
    onSubmit: event => { event.preventDefault(); submit(); } },
    el('div', { class: 'record-action-identity' },
      el('strong', {}, '样品编号：', data.sample_no || '未填写'),
      el('div', {}, '来源报告：', data.file_name),
      el('div', { class: 'hint' }, [record.testing_no && ('检测编号：' + record.testing_no), record.record_type].filter(Boolean).join(' · ')),
      el('small', { class: 'muted' }, '记录 ID：', record.id)),
    editing ? fields : el('p', {}, '确认删除这条检测记录？该记录将从查询结果和报告详情中移除，原始报告文件和其他检测记录保留。'),
    editing && !editors.length ? el('p', {}, '当前记录没有可修改的字段。') : null,
    feedback, el('div', { class: 'record-action-buttons' }, cancel, save));
  let blocked = false;
  function updateSave() {
    save.disabled = blocked || writesInProgress.has(record.id) || (editing && !editors.some(editor => editor.changed()));
  }
  fields.addEventListener('input', updateSave);
  updateSave();
  clear(panel.body, form);

  async function submit() {
    if (save.disabled || writesInProgress.has(record.id)) return;
    const changes = Object.create(null);
    if (editing) {
      try {
        for (const editor of editors.filter(item => item.changed())) {
          const value = editor.read();
          if (value === undefined) return;
          changes[editor.key] = value;
        }
      } catch (error) {
        clear(feedback, notice('请检查修改内容', error.message, 'error'));
        return;
      }
    }
    clear(feedback);
    writesInProgress.add(record.id);
    fields.disabled = cancel.disabled = save.disabled = true;
    save.textContent = editing ? '正在保存…' : '正在删除…';
    try {
      if (editing) await api.patch(path, { version: data.version, changes });
      else {
        const removed = await api.delete(path, { params: { version: data.version } });
        onDelete({ ...record, file_name: data.file_name, sample_no: data.sample_no }, removed.version);
      }
      if (panel.panel.isConnected) panel.close();
      if (editing) toast('已保存记录修改。', 'success');
    } catch (error) {
      if (!panel.panel.isConnected) return;
      const status = error.response?.status;
      blocked = status === 404 || status === 409;
      const action = status === 409 ? button('重新读取记录', reopen, 'text-button')
        : status === 404 ? button('刷新查询结果', refresh, 'text-button') : null;
      clear(feedback, notice(editing ? '保存失败' : '删除失败', errorMessage(error), 'error', action));
    } finally {
      writesInProgress.delete(record.id);
      fields.disabled = cancel.disabled = false;
      save.textContent = editing ? '保存修改' : '确认删除';
      updateSave();
    }
  }
}
