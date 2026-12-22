import { el } from './common.js';
import {matchFields,contextText} from './field-catalog.js?v=report-workspace-1';

let nextId = 0;

// Keep large field catalogues inside the page renderer: native select popups
// can exceed the browser/desktop surface limits with long report headings.
export function fieldPicker(definitions, value, label, onChange) {
  const id = `field-picker-${++nextId}`;
  const context = contextText;
  const text = field => field.label;
  const groups = { common: '通用信息', metrics: '专业指标', conditions: '实验条件', details: '实验明细与观察', other: '其他字段', search: '原文与图注检索' };
  const available = definitions.filter(field => field.catalog_status !== 'candidate');
  const selected = available.find(field => field.key === value) || available[0];
  if (!selected) return el('span', { class: 'hint' }, '暂无可选字段');
  const trigger = el('button', {
    type: 'button', class: 'field-picker-trigger', 'aria-label': label,
    'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-controls': `${id}-list`,
    title: `${text(selected)} · ${context(selected)}`
  }, el('span', {}, text(selected)));
  const search = el('input', {
    type: 'search', class: 'field-picker-search', placeholder: '搜索规范名称、旧名称、单位或上下文…',
    'aria-label': '搜索可用字段', 'aria-controls': `${id}-list`, autocomplete: 'off'
  });
  const list = el('div', { id: `${id}-list`, class: 'field-picker-list', role: 'listbox', 'aria-label': label });
  const noMatches = el('div', { class: 'hint', role: 'status', hidden: true }, '没有匹配的字段');
  const popup = el('div', { class: 'field-picker-popup', popover: 'auto' }, search, noMatches, list);
  const root = el('div', { class: 'field-select field-picker' }, trigger, popup);
  let active = -1;
  let options = [];

  function activate(index, scroll = true) {
    active = Math.max(0, Math.min(index, options.length - 1));
    options.forEach((option, n) => option.classList.toggle('is-active', n === active));
    if (options[active]) {
      search.setAttribute('aria-activedescendant', options[active].id);
      if (scroll) options[active].scrollIntoView({ block: 'nearest' });
    } else search.removeAttribute('aria-activedescendant');
  }

  function draw() {
    const matches = matchFields(available,search.value,false);
    const groupOf = field => field.group || (field.search_only ? 'search' : 'other');
    const order = Object.keys(groups);
    matches.sort((a, b) => order.indexOf(groupOf(a)) - order.indexOf(groupOf(b)) || Number(!!b.common_priority)-Number(!!a.common_priority));
    options = matches.map((field, index) => el('button', {
      type: 'button', role: 'option', id: `${id}-option-${index}`, tabindex: -1,
      'aria-selected': String(field.key === value), class: 'field-picker-option', title: `${context(field)}\n字段键：${field.key}`,
      onClick: () => {
        popup.hidePopover();
        onChange(field.key);
      }
    }, el('span', {}, text(field))));
    const children = []; let lastGroup = '';
    matches.forEach((field, index) => {
      const group = groupOf(field);
      if (group !== lastGroup) children.push(el('div', { class: 'field-picker-group', role: 'presentation' }, groups[group] || group));
      lastGroup = group; children.push(options[index]);
    });
    list.replaceChildren(...children);
    noMatches.hidden = matches.length > 0;
    activate(Math.max(0, matches.findIndex(field => field.key === value)), false);
  }

  function position() {
    const rect = trigger.getBoundingClientRect();
    const view=window.visualViewport;
    const viewWidth=view?.width || window.innerWidth,viewHeight=view?.height || window.innerHeight;
    const left=view?.offsetLeft || 0,top=view?.offsetTop || 0;
    const width = Math.min(Math.max(rect.width, 420), viewWidth - 24);
    const below = top+viewHeight - rect.bottom - 12;
    const above = rect.top-top - 12;
    const height = Math.max(120,Math.min(480, Math.max(below, above)));
    popup.style.width = `${width}px`;
    popup.style.maxHeight = `${height}px`;
    popup.style.left = `${Math.max(left+12, Math.min(rect.left, left+viewWidth - width - 12))}px`;
    const actual=popup.matches(':popover-open') ? Math.min(height,popup.getBoundingClientRect().height) : height;
    popup.style.top = `${Math.max(top+8,Math.min(top+viewHeight-actual-8,below >= Math.min(480, above) ? rect.bottom + 4 : rect.top - actual - 4))}px`;
  }

  trigger.addEventListener('click', () => {
    if (popup.matches(':popover-open')) popup.hidePopover();
    else {
      search.value = '';
      draw();
      position();
      popup.showPopover();
      position();
      search.focus();
      activate(active);
    }
  });
  trigger.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      trigger.click();
    }
  });
  search.addEventListener('input', event => {
    event.stopPropagation();
    draw();
  });
  popup.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      activate(active + (event.key === 'ArrowDown' ? 1 : -1));
    } else if (event.key === 'Enter' && event.target === search) {
      event.preventDefault();
      options[active]?.click();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      popup.hidePopover();
      trigger.focus();
    } else if (event.key === 'Tab') {
      // Wait for native keyboard focus movement. Pointer blur (especially on
      // scrollbar thumbs) must not dismiss the menu during a drag.
      setTimeout(() => {
        if (popup.isConnected && popup.matches(':popover-open') && !popup.contains(document.activeElement)) popup.hidePopover();
      }, 0);
    }
  });
  let positionEvents;
  popup.addEventListener('toggle', () => {
    const open=popup.matches(':popover-open');trigger.setAttribute('aria-expanded',String(open));
    positionEvents?.abort();
    if(open){positionEvents=new AbortController();window.addEventListener('resize',position,{signal:positionEvents.signal});window.addEventListener('scroll',position,{signal:positionEvents.signal,capture:true});window.visualViewport?.addEventListener('resize',position,{signal:positionEvents.signal});window.visualViewport?.addEventListener('scroll',position,{signal:positionEvents.signal});}
  });
  // Listeners belong to the component, so removing a condition leaves none on window/document.
  return root;
}
