import {
  api,
  request,
  state,
  el,
  clear,
  button,
  statusBadge,
  notice,
  empty,
  loading,
  card,
  pageHeading,
  formatDate,
  display,
  errorMessage,
  toast,
  table,
  downloadLink,
  openPanel,
  meta
} from './common.js';
import { extractedFields, fieldPresentation, fieldDisplayable } from './report-fields.js?v=report-workspace-1';
import { groupRecordEntries, recordLabel, partitionRecordFields, detailColumns,
  reportAssetGroups, chartPlan } from './detail-content.js?v=report-workspace-1';
import { recordSections } from './report-sections.js?v=report-workspace-1';
import { presentDetailValue } from './numeric-presentation.js?v=report-workspace-1';
import { createSourceCompare } from './source-compare.js?v=report-workspace-1';

export function sortDetectionRecords(records) {
  const collator=new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'});
  return records.map((record,index)=>({record,index})).sort((a,b)=>{
    const left=String(a.record.testing_no ?? '').trim(),right=String(b.record.testing_no ?? '').trim();
    if(Boolean(left)!==Boolean(right))return left ? -1 : 1;
    return collator.compare(left,right) || collator.compare(String(a.record.sample_no ?? ''),String(b.record.sample_no ?? '')) || a.index-b.index;
  }).map(item=>item.record);
}

export function mountDetail(root, reportId, requestedRecord) {
  if (!reportId) {
    clear(root, pageHeading('解析详情'), card(null, empty('请先选择一份报告',
      '从报告管理中打开解析结果。', el('a', {
        href: '#reports',
        class: 'primary-button',
        style: 'display:inline-block;padding:8px 16px;border-radius:5px'
      }, '前往报告管理'))));
    return () => {};
  }
  state.selectedReport = reportId;
  let disposed = false,
    pollTimer = null,
    compare = null,
    selectedRecord = requestedRecord;
  async function load() {
    if (disposed) return;
    compare?.dispose();
    compare = null;
    clear(root, loading('正在读取报告与检测记录…'));
    try {
      const data = await api.get(`/api/reports/${encodeURIComponent(reportId)}`);
      if (disposed) return;
      render(data);
      if (['queued', 'processing'].includes(data.task?.status)) pollTimer = setTimeout(load, 2500);
    } catch (error) {
      if (!disposed) clear(root, pageHeading('解析详情', '报告数据暂不可用'), notice('报告读取失败', errorMessage(error), 'error'), el(
        'a', {
          href: '#reports'
        }, '返回报告管理'));
    }
  }

  function render(data) {
    const report = data.report,
      records = sortDetectionRecords(data.records || []),
      assets = data.assets || [];
    const entries = groupRecordEntries(records);
    const parseStatus = el('div', {}, statusBadge(report.display_status || report.status));
    const parseAction = report.status === 'uploaded' ? '开始解析' :
      ['failed', 'interrupted'].includes(report.status) ? '重试解析' : '重新解析';
    const reparse = button(parseAction, async () => {
      reparse.disabled = true;
      try {
        await api.post(`/api/reports/${encodeURIComponent(reportId)}/parse`, {});
        toast('已提交解析任务');
        load();
      } catch (error) {
        toast(errorMessage(error), 'error');
        reparse.disabled = false;
      }
    }, 'secondary-button', {
      disabled: ['queued', 'processing'].includes(report.status)
    });
    const topActions = el('div', {
      class: 'toolbar-group'
    }, downloadLink(reportId), reparse);
    clear(root, pageHeading(report.file_name, null, topActions));
    root.append(card(null, el('div', {
      class: 'card-body'
    }, el('div', {
        class: 'meta-grid'
      }, meta('报告类型', report.report_type || '待识别'), el('div', {}, el('div', {
        class: 'meta-label'
      }, '解析状态'), parseStatus), meta('检测记录 / 图像图表', `${records.length} / ${assets.length}`),
      meta('上传时间', formatDate(report.created_at))))));
    const recordList = el('div', {
        class: 'record-list'
      }),
      content = el('div'),
      recordNav = card('样品 / 检测入口', recordList, el('span', {
        class: 'record-count'
      }, String(entries.length)));
    if (!records.length) content.append(card(null, empty('暂无检测记录', '')));
    else {
      selectedRecord = records.some(x => x.id === selectedRecord) ? selectedRecord : records[0].id;
      for (const entry of entries) {
        const record = entryRecord(entry);
        const item = button('', () => selectRecord(entryRecord(entry)), `record-button ${record.id === selectedRecord ? 'active' : ''}`, {
          dataset: {
            entryKey: entry.key
          }
        });
        item.append(el('strong', {}, entry.label), el('small', {}, record.record_type || report.report_type || '检测记录'),
          el('small', {}, [entry.well, entry.records.length > 1 ? `${entry.records.length} 次试验` : null].filter(Boolean).join(' · ')));
        recordList.append(item);
      }
      drawRecord(records.find(x => x.id === selectedRecord));
    }
    root.append(el('div', { class: 'detail-compare-host' },
      el('div', { class: 'detail-layout' }, el('aside', {}, recordNav), content)));

    function entryRecord(entry) {
      return entry.records.find(record => record.id === selectedRecord) || entry.records[0];
    }

    function selectRecord(record, restoreFocusTo) {
      selectedRecord = record.id;
      history.replaceState(history.state,'',`#detail/${encodeURIComponent(reportId)}/${encodeURIComponent(record.id)}`);
      drawRecord(record);
      const selectedEntry = entries.find(entry => entry.records.some(row => row.id === record.id));
      recordList.querySelectorAll('button').forEach(button => button.classList.toggle('active', selectedEntry.key === button.dataset.entryKey));
      if (restoreFocusTo) {
        const control = content.querySelector(restoreFocusTo);
        const target = control?.getClientRects().length ? control : content.querySelector('.record-heading');
        target?.focus({ preventScroll: true });
      }
    }

    function drawRecord(record) {
      const entry = entries.find(entry => entry.records.some(row => row.id === record.id));
      const sampleLabel = entry?.label || recordLabel(record);
      compare?.dispose();
      compare = createSourceCompare(reportId, sampleLabel, data.document?.blocks);
      const sampleSwitch = el('label', { class: 'source-compare-sample-switch' }, '切换样品',
        el('select', { 'aria-label': '切换样品', disabled: entries.length === 1, onChange: event => {
          const next = entries.find(item => item.key === event.target.value);
          if (next) selectRecord(entryRecord(next), '.source-compare-sample-switch select');
        } }, entries.map(item => {
          const detail = item.records.length > 1 ? `${item.records.length} 次试验` : item.records[0].testing_no;
          const label = [item.label, item.well, detail].filter(Boolean).join(' · ');
          return el('option', { value: item.key, selected: item === entry }, label);
        })));
      clear(content, el('div', {
        class: 'section-title'
      }, el('h2', {
        class: 'record-heading', tabIndex: -1
      }, sampleLabel), sampleSwitch));
      if (entry?.records.length > 1) {
        const selector = el('select', { 'aria-label': '当前试验', onChange: event => selectRecord(
          entry.records.find(row => row.id === event.target.value), '.experiment-selector select') },
          entry.records.map((row, index) => el('option', { value: row.id, selected: row.id === record.id }, experimentLabel(row, index))));
        content.append(el('div', { class: 'experiment-selector' }, el('label', {}, '当前试验', selector)));
      }
      const fieldsBody = el('div', { class: 'record-content-sections' });
      fieldsBody.append(...renderRecordSections(recordSections(record, data), reportId, records, compare, record.record_type));
      content.append(fieldsBody);
    }
    for (const [scope, items] of reportAssetGroups(assets)) {
      const gallery = renderAssetSections(items, reportId, records, scopeTitles[scope] + '图库');
      if (gallery) root.append(el('details', { class: 'card content-disclosure' },
        el('summary', {}, `${scopeTitles[scope]}图像与图表 · ${items.length}`), gallery));
    }
  }
  load();
  return () => {
    disposed = true;
    compare?.dispose();
    clearTimeout(pollTimer);
  };
}
const scopeTitles = { record: '当前记录', report: '报告共有', shared: '共享' };

function renderRecordSections(sections, reportId, records, compare, recordType) {
  return sections.map(section => {
    const title = String(section.title || '').replace(/^\s*(?:第[一二三四五六七八九十百\d]+(?:章|节|部分)\s*|[（(][一二三四五六七八九十百\d]+[)）][、.．]?\s*|[一二三四五六七八九十百]+[、.．\s]+|\d+(?:[.．]\d+)*(?:[、．]|\.(?!\d)|\s+|(?=[\u4e00-\u9fff]))\s*)/, '').trim() || section.title;
    // A parser table group may take its name from a merged footer cell.
    // Use the displayed section or the record's experiment identity for the comparison.
    const useRecordType = section.id.startsWith('section:unheaded:') || /^(?:实验|试验|测试)(?:数据|明细)$/.test(title);
    const experimentLabel = useRecordType ? (recordType || '').replace(/报告$/, '') || '当前试验' : title;
    const body = el('div', { class: 'report-section-body' });
    const tables = [];
    for (const item of section.items) {
      if (item.kind === 'fields' || item.kind === 'details') {
        const controls = compare.controls();
        const content = item.kind === 'fields'
          ? fieldTable(item.fields, reportId, controls)
          : renderDetailTable(item.group, controls, experimentLabel);
        const layout = el('div', { class: 'source-compare-layout' }, content, controls.panel);
        body.append(layout);
        tables.push({ layout, button: controls.button });
      }
      else if (item.kind === 'text' && item.text) body.append(el('p', { class: 'paragraph report-original-text' }, item.text));
      else if (item.kind === 'assets') {
        let run = [];
        const append = () => { const gallery = run.length ? renderAssets(run, reportId, records, null) : null; if (gallery) body.append(gallery); };
        for (const asset of item.assets) {
          if (run.length && (run[0].kind === 'chart') !== (asset.kind === 'chart')) { append(); run = []; }
          run.push(asset);
        }
        append();
      }
    }
    if (!body.childNodes.length) return null;
    if (tables.length > 1) {
      for (const group of tables) group.layout.before(el('div', { class: 'source-compare-toolbar' }, group.button));
    }
    const node = card(title, body, tables.length === 1 ? tables[0].button : null);
    node.classList.add('record-report-section');
    node.dataset.sectionId = section.id;
    node.dataset.sectionTitle = title;
    return node;
  }).filter(Boolean);
}

function experimentLabel(record, index) {
  const conditions = partitionRecordFields(record, extractedFields(record)).condition;
  const selected = conditions.filter(field => ['number', 'range'].includes(field.value_type)).slice(0, 2).map(field => {
    const shown = fieldPresentation(field);
    return `${shown.label} ${display(shown.value)}${shown.unit === '未注明' || shown.unit === '—' ? '' : ' ' + shown.unit}`;
  });
  return [`试验 ${index + 1}`, record.testing_no ? `检测 ${record.testing_no}` : '', ...selected].filter(Boolean).join(' · ');
}

function fieldValueCell(field, limit = 120) {
  const formatted = presentDetailValue(field);
  return el('div', { class: formatted.numeric ? 'detail-cell-value numeric-value' : 'detail-cell-value' },
    longText(formatted.text, limit), field.manual_correction ?
    el('small', { class: 'field-raw' }, '人工修改 · 原始解析值：', display(field.manual_correction.original_value)) : null);
}

function describeField(field) {
  const { label, unit } = fieldPresentation(field);
  const sourceIds = [...new Set([field.source_id, ...(field.display_source_ids || []),
    ...(field.members || []).map(member => member.source_id)].filter(Boolean))];
  return { label, value: presentDetailValue(field).text, unit, corrected: Boolean(field.manual_correction),
    sourceId: sourceIds.length === 1 ? sourceIds[0] : '', sourceIds };
}

function renderDetailTable(group, compareControls, experimentLabel) {
  const body = el('div', { class: 'report-data-table', dataset: { tableKey: group.key } }), rowsArea = el('div'), controls = el('div', { class: 'detail-table-pagination' }), size = 25;
  const { columns, rows } = detailColumns(group.details);
  let page = 0;
  const previous = button('上一页', () => { page--; draw(); }, 'secondary-button'), next = button('下一页', () => { page++; draw(); }, 'secondary-button'), count = el('span', { class: 'hint', 'aria-live': 'polite' });
  function draw() {
    body.dataset.page = String(page);
    compareControls.resetRows();
    const visible = rows.slice(page * size, (page + 1) * size);
    const wrapped = table(columns.map(column => el('div', { class: 'detail-column-heading' }, el('span', {}, column.label), el('small', { class: 'field-unit' }, column.unit))),
      visible.map(({ cells }) => columns.map(column => cells.has(column.key) ? cells.get(column.key).map(field => fieldValueCell(field)) : '—')), 'detail-data-table');
    clear(rowsArea, wrapped);
    wrapped.querySelectorAll('tbody > tr').forEach((tr, index) => {
      const { detail, cells } = visible[index];
      const fields = columns.flatMap(column => (cells.get(column.key) || []).map(describeField));
      const pointNumber = page * size + index + 1;
      compareControls.row(tr, { label: `${group.title} · 第 ${pointNumber} 行`, experimentLabel, pointNumber,
        kind: detail.kind, tableId: detail.table_source_id,
        sourceId: detail.row_source_id || detail.source_id || '', fields });
    });
    previous.disabled = page === 0;
    next.disabled = (page + 1) * size >= rows.length;
    count.textContent = `${page * size + 1}–${Math.min((page + 1) * size, rows.length)} / ${rows.length} 行`;
  }
  controls.append(previous, count, next);
  body.append(rowsArea);
  if (rows.length > size) body.append(controls);
  draw();
  return body;
}

export function fieldTable(fields, reportId, compareControls) {
  const visible = fields.filter(fieldDisplayable);
  const wrapped = table(['字段', '值', '单位'], visible.map(field => {
    const presented = fieldPresentation(field);
    return [el('div', {}, presented.label),
      fieldValueCell(field, 180),
      el('span', { class: 'field-unit' }, presented.unit)];
  }), 'fields-table');
  if (compareControls) {
    wrapped.querySelectorAll('tbody > tr').forEach((tr, index) => compareControls.row(tr, describeField(visible[index])));
  }
  return wrapped;
}

function longText(text, limit = 180) {
  if (text.length <= limit) return text;
  return el('details', {}, el('summary', {
    class: 'hint'
  }, text.slice(0, 70) + '… 展开原文'), el('div', {
    class: 'paragraph'
  }, text));
}

function renderAssets(assets, reportId, records, title) {
  const body = el('div', {
      class: 'card-body'
    }),
    images = assets.filter(a => a.kind !== 'chart'),
    charts = assets.filter(a => a.kind === 'chart' && chartPlan(a).valid);
  if (!images.length && !charts.length) return null;
  if (images.length) {
    const grid = el('div', {
      class: 'asset-grid'
    });
    let shown = 0;
    const more = button('显示更多图片', appendImages, 'secondary-button', {
      style: 'margin-top:18px'
    });

    function appendImages() {
      for (const asset of images.slice(shown, shown + 40)) {
        const url = asset.url || `/api/reports/${encodeURIComponent(reportId)}/assets/${encodeURIComponent(asset.id)}`,
          preview = asset.preview_url || url,
          names = records.filter(x => (asset.record_ids || []).includes(x.id)).map((x, index) => recordLabel(x, index)),
          ownership = asset.scope && asset.scope !== 'record' ? scopeTitles[asset.scope] || '' : names.join('、');
        const open = () => {
          const {
            body: modalBody
          } = openPanel('原始图像', {
            modal: true
          });
          const original = el('img', {
            src: preview,
            alt: asset.caption || '报告原始图像'
          });
          original.addEventListener('error', () => original.remove());
          modalBody.append(original, el('div', { class: 'modal-caption' },
            ownership ? el('p', {}, ownership) : null,
            asset.caption ? el('p', {}, asset.caption) : null,
            el('a', { href: url, target: '_blank', rel: 'noopener' }, '查看原图文件'), downloadLink(reportId)));
        };
        const img = el('img', { src: preview, alt: asset.caption || '报告原始图像', loading: 'lazy' });
        img.addEventListener('error', () => img.closest('.asset-card')?.remove());
        const imageButton = button('', open, 'asset-image-button', {
          'aria-label': `查看原始图像 ${asset.id}`
        });
        imageButton.append(img);
        grid.append(el('article', { class: 'asset-card' }, imageButton,
          asset.caption ? el('div', { class: 'asset-caption' }, el('p', {}, longText(asset.caption, 90))) : null));
      }
      shown = Math.min(shown + 40, images.length);
      more.textContent = `显示更多图片（已显示 ${shown} / ${images.length} 张）`;
      more.hidden = shown >= images.length;
    }
    body.append(grid, more);
    appendImages();
  }
  if (charts.length) {
    const chartList = el('div');
    let shown = 0;
    const more = button('显示更多图表', appendCharts, 'secondary-button', {
      style: 'margin-top:18px'
    });

    function appendCharts() {
      for (const chart of charts.slice(shown, shown + 10)) chartList.append(renderChart(chart, reportId));
      shown = Math.min(shown + 10, charts.length);
      more.textContent = `显示更多图表（已显示 ${shown} / ${charts.length} 个）`;
      more.hidden = shown >= charts.length;
    }
    body.append(chartList, more);
    appendCharts();
  }
  return card(title, body, el('span', {
    class: 'muted'
  }, `${assets.length} 个`));
}

function renderAssetSections(assets, reportId, records, title) {
  const body = el('div'), regular = assets.filter(asset => !['method', 'document_header_footer'].includes(asset.role));
  const gallery = renderAssets(regular, reportId, records, title);
  if (gallery) body.append(gallery);
  for (const [role, label] of [['method', '方法图像'], ['document_header_footer', '页眉页脚图像']]) {
    const items = assets.filter(asset => asset.role === role), group = renderAssets(items, reportId, records, label);
    if (group) body.append(el('details', { class: 'card content-disclosure' }, el('summary', {}, `${label} · ${items.length}`), group));
  }
  return body.childNodes.length ? body : null;
}

const chartLayouts = new WeakMap();

function loadChartLayout(chart, reportId) {
  if (!chartLayouts.has(chart)) {
    const url = chart.url || `/api/reports/${encodeURIComponent(reportId)}/assets/${encodeURIComponent(chart.id)}`;
    chartLayouts.set(chart, request('get', url, undefined, { responseType: 'text', timeout: 10000, transformResponse: [value => value] }).then(source => {
      // Read the existing chart asset; document strings are never inserted as HTML.
      if (typeof source !== 'string' || /<!DOCTYPE/i.test(source)) throw new Error('无效的图表 XML');
      const xml = new DOMParser().parseFromString(source, 'application/xml');
      if (xml.getElementsByTagName('parsererror').length) throw new Error('无效的图表 XML');
      const c = 'http://schemas.openxmlformats.org/drawingml/2006/chart', a = 'http://schemas.openxmlformats.org/drawingml/2006/main';
      const child = (node, name) => Array.from(node?.children || []).find(item => item.namespaceURI === c && item.localName === name);
      const titleText = node => node ? Array.from(node.getElementsByTagNameNS(a, 't')).map(item => item.textContent).join('') ||
        Array.from(node.getElementsByTagNameNS(c, 'v')).map(item => item.textContent).join('') : '';
      const chartNode = xml.getElementsByTagNameNS(c, 'chart')[0], plot = child(chartNode, 'plotArea');
      if (!plot) throw new Error('图表缺少绘图区');
      const axes = Array.from(plot.children).filter(node => node.namespaceURI === c && ['valAx', 'catAx', 'dateAx'].includes(node.localName));
      const readAxis = positions => {
        const matches = axes.filter(node => positions.includes(child(node, 'axPos')?.getAttribute('val')));
        // Only read labels; XML layout must not change the existing plotted scale.
        if (matches.length !== 1) return {};
        return { title: titleText(child(matches[0], 'title')) };
      };
      const normalize = value => String(value || '').replace(/\s+/g, '');
      const flattenedTitles = Array.from(xml.getElementsByTagNameNS(c, 'title')).flatMap(node =>
        Array.from(node.getElementsByTagNameNS(a, 't')).map(item => item.textContent)).join(' ');
      return { title: titleText(child(chartNode, 'title')) || (normalize(chart.caption) !== normalize(flattenedTitles) ? chart.caption : ''),
        x: readAxis(['b', 't']), y: readAxis(['l', 'r']) };
    }));
  }
  return chartLayouts.get(chart);
}

function renderChart(chart, reportId) {
  const panel = el('div', { class: 'chart-panel' });
  const plan = chartPlan(chart), series = plan.series;
  if (!plan.valid) return panel;
  const heading = el('h3'), plot = el('div');
  heading.style.display = 'none';
  panel.append(heading, plot);
  // Keep the previous 558 x 219 plot area; add space only for axis titles.
  const width = 664,
    height = 309,
    pad = {
      left: 82,
      right: 24,
      top: 22,
      bottom: 68
    },
    colors = ['#397ad6', '#e49b45', '#529a81', '#936abc', '#b86578'];
  const numericX = plan.numericX;
  const points = series.map(s => s.points),
    all = points.flat();
  const rawMinX = Math.min(...all.map(p => p.x)),
    rawMaxX = Math.max(...all.map(p => p.x)),
    rawMinY = Math.min(...all.map(p => p.y)),
    rawMaxY = Math.max(...all.map(p => p.y));
  function draw(layout = {}) {
    const minX = rawMinX,
      maxX = rawMaxX === rawMinX ? rawMinX + 1 : rawMaxX,
      minY = rawMinY,
      maxY = rawMaxY === rawMinY ? rawMinY + 1 : rawMaxY;
    const sx = x => pad.left + (x - minX) / (maxX - minX) * (width - pad.left - pad.right),
      sy = y => height - pad.bottom - (y - minY) / (maxY - minY) * (height - pad.top - pad.bottom);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
    svg.setAttribute('class', 'chart-svg');
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', [layout.title, layout.x?.title, layout.y?.title].filter(Boolean).join('；') || chart.caption || '实验曲线');

    function part(tag, attrs, text) {
      const n = document.createElementNS(svg.namespaceURI, tag);
      for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
      if (text !== undefined) n.textContent = text;
      svg.append(n);
      return n;
    }
    for (let i = 0; i < 5; i++) {
      const y = minY + (maxY - minY) * i / 4;
      part('line', {
        x1: pad.left,
        x2: width - pad.right,
        y1: sy(y),
        y2: sy(y),
        stroke: '#e8edf5'
      });
      part('text', {
        x: pad.left - 9,
        y: sy(y) + 4,
        'text-anchor': 'end',
        fill: '#8997aa',
        'font-size': 11
      }, Number(y.toPrecision(4)));
    }
    part('line', {
      x1: pad.left,
      x2: pad.left,
      y1: pad.top,
      y2: height - pad.bottom,
      stroke: '#cbd5e3'
    });
    part('line', {
      x1: pad.left,
      x2: width - pad.right,
      y1: height - pad.bottom,
      y2: height - pad.bottom,
      stroke: '#cbd5e3'
    });
    const labels = numericX ? Array.from({ length: 5 }, (_, i) => ({
      x: minX + (maxX - minX) * i / 4,
      label: Number((minX + (maxX - minX) * i / 4).toPrecision(4))
    })) : points[0].filter((_, i, a) => i === 0 || i === a.length - 1 || i % Math.max(1, Math.ceil(a.length / 7)) === 0);
    labels.forEach(p => part('text', {
      x: sx(p.x),
      y: height - pad.bottom + 20,
      'text-anchor': 'middle',
      fill: '#8997aa',
      'font-size': 11
    }, String(p.label).slice(0, 15)));
    const xCenter = (pad.left + width - pad.right) / 2, yCenter = (pad.top + height - pad.bottom) / 2;
    if (layout.x?.title) part('text', { x: xCenter, y: height - 12, 'text-anchor': 'middle', fill: '#344767', 'font-size': 12,
      ...(layout.x.title.length > 55 ? { textLength: width - pad.left - pad.right, lengthAdjust: 'spacingAndGlyphs' } : {}) }, layout.x.title);
    if (layout.y?.title) part('text', { transform: `translate(18 ${yCenter}) rotate(-90)`, 'text-anchor': 'middle', fill: '#344767', 'font-size': 12,
      ...(layout.y.title.length > 22 ? { textLength: height - pad.top - pad.bottom, lengthAdjust: 'spacingAndGlyphs' } : {}) }, layout.y.title);
    points.forEach((values, index) => {
      part('polyline', {
        points: values.map(p => `${sx(p.x)},${sy(p.y)}`).join(' '),
        fill: 'none',
        stroke: colors[index % colors.length],
        'stroke-width': 2
      });
      values.forEach(p => {
        const point = part('circle', {
          cx: sx(p.x),
          cy: sy(p.y),
          r: 3,
          fill: colors[index % colors.length]
        });
        const title = document.createElementNS(svg.namespaceURI, 'title');
        title.textContent = `${p.label}: ${p.y}`;
        point.append(title);
      });
    });
    clear(plot, svg);
    heading.textContent = layout.title || '';
    heading.style.display = layout.title ? '' : 'none';
  }
  draw();
  loadChartLayout(chart, reportId).then(layout => draw(layout)).catch(() => {});
  if (series.length > 1) panel.append(el('div', {
    class: 'chart-legend'
  }, series.map((s, i) => el('span', {}, el('span', {
    class: 'legend-dot',
    style: `background:${colors[i%colors.length]}`
  }), s.name || `系列 ${i+1}`))));
  return panel;
}

export async function showRelated(recordId) {
  const {
    body
  } = openPanel('跨报告相关候选');
  body.append(loading());
  try {
    const data = await api.get(`/api/records/${encodeURIComponent(recordId)}/related`);
    clear(body);
    if (!data.items.length) body.append(empty('暂无相关记录', ''));
    for (const record of data.items) body.append(el('article', {
      class: 'related-item'
    }, el('h3', {}, record.file_name || record.report_type || '相关报告'), el('p', {}, [record.well, record.stratum,
      record.sample_no, record.record_type
    ].filter(Boolean).join(' · ')), record.match_reason ? el('p', {}, display(record.match_reason)) : null, el(
      'a', {
        href: `#detail/${record.report_id}/${record.id}`,
        onClick: () => document.querySelector('.close-button')?.click()
      }, '查看记录')));
  } catch (error) {
    clear(body, notice('候选读取失败', errorMessage(error), 'error'));
  }
}
