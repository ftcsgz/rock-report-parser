import test from 'node:test';
import assert from 'node:assert/strict';
import { recordSections } from '../static/js/report-sections.js';

const paragraph = (id, text) => ({ id, kind: 'paragraph', text });
const field = (key, raw, source, extra = {}) => ({ key, raw_name: key, raw_value: raw, value: raw, source_id: source, value_type: 'text', unit: '', ...extra });
const allItems = sections => sections.flatMap(section => section.items);
const allFields = sections => allItems(sections).filter(item => item.kind === 'fields').flatMap(item => item.fields);

test('empty placeholders disappear from sections but valid restricted originals remain', () => {
  const raw = { id: 'sample', record_type: '煤岩成果表', fields: [
    field('side', '原文未提供', 'side'), field('end', '', 'end'),
    field('width', '/0.25', 'width', { review_required: true, numeric_eligible: false }),
    field('zero', '0.00', 'zero', { value: 0, value_type: 'number' })
  ], details: [{ id: 'empty-detail', source_id: 'empty-row', fields: [field('empty', '—', 'empty-cell')] }] };
  const before = structuredClone(raw), sections = recordSections(raw, {});
  assert.deepEqual(allFields(sections).map(value => value.key), ['width', 'zero']);
  assert.equal(allItems(sections).filter(item => item.kind === 'details').length, 0);
  assert.equal(allFields(sections)[0].numeric_eligible, false);
  assert.deepEqual(raw, before);
});

test('actual source chapter occurrence controls order and keeps differently named sections', () => {
  const data = { document: { blocks: [paragraph('h1', '一、基础数据'), paragraph('f1', 'S1'), paragraph('h2', '二、特殊条件'), paragraph('f2', '25.00'), paragraph('h3', '三、实验曲线'), { id: 'a1', kind: 'chart' }, paragraph('h4', '四、实验结论'), paragraph('p1', '原文结论。')] }, assets: [{ id: 'a', kind: 'chart', source_id: 'a1', scope: 'record', record_ids: ['r1'] }] };
  const record = { id: 'r1', fields: [field('temperature', '25.00', 'f2'), field('sample_no', 'S1', 'f1')], content_groups: [{ role: 'conclusion', scope: 'record', record_id: 'r1', source_ids: ['p1'] }] };
  const sections = recordSections(record, data);
  assert.deepEqual(sections.map(section => section.title), ['一、基础数据', '二、特殊条件', '三、实验曲线', '四、实验结论']);
  assert(sections.every((section, index) => section.items.length && (!index || section.position >= sections[index - 1].position)));
  assert.equal(sections[2].items[0].kind, 'assets');
  assert.equal(sections[3].items[0].text, '原文结论。');
});

test('same heading text at distinct original positions does not collapse', () => {
  const data = { document: { blocks: [paragraph('h1', '一、基础数据'), paragraph('s1', '1'), paragraph('h2', '一、基础数据'), paragraph('s2', '2')] } };
  const sections = recordSections({ fields: [field('a', '1', 's1'), field('b', '2', 's2')] }, data);
  assert.equal(sections.length, 2); assert.notEqual(sections[0].id, sections[1].id);
});

test('table internal captions split contents without rendering a shared table containing other samples', () => {
  const table = { id: 't', kind: 'table', text: 'A and B unrelated rows', rows: [[{ id: 'c1', text: '镜下特征：' }], [{ id: 'c2', text: '本样品描述。' }], [{ id: 'c3', text: '典型照片' }]] };
  const data = { document: { blocks: [table, ...table.rows.flat().map(cell => ({ ...cell, kind: 'cell', parent_id: 't' })), { id: 'img', kind: 'image', parent_id: 'c3' }] }, assets: [{ id: 'img1', kind: 'image', source_id: 'img', scope: 'record', record_ids: ['a'] }] };
  const record = { id: 'a', fields: [], content_groups: [{ role: 'narrative', scope: 'record', source_ids: ['t', 'c2'] }] };
  const sections = recordSections(record, data);
  assert.deepEqual(sections.map(section => section.title), ['镜下特征：', '典型照片']);
  assert(!JSON.stringify(sections).includes('unrelated'));
});

test('same-source calculated measurements and numeric zero survive prose presentation', () => {
  const data = { document: { blocks: [paragraph('h', '一、结果'), paragraph('s', '原文完整描述；微孔0.0%。')] } };
  const record = { id: 'a', fields: [field('description', '原文完整描述；微孔0.0%。', 's'), field('description', '独立计算说明', 's', { method: 'system_calculation' }), field('micro', '0.0', 's', { method: 'system_calculation', unit: '%', value_type: 'number', value: 0 })], content_groups: [{ role: 'narrative', scope: 'record', source_ids: ['s'] }] };
  const before = JSON.stringify({ record, data });
  const sections = recordSections(record, data), fields = allFields(sections);
  assert.equal(allItems(sections).filter(item => item.kind === 'text').length, 1);
  assert(fields.some(item => item.raw_value === '独立计算说明'));
  assert(fields.some(item => item.raw_value === '0.0' && item.value === 0));
  assert.equal(JSON.stringify({ record, data }), before);
});

test('record-owned assets only, shared and other-experiment contents do not enter', () => {
  const data = { document: { blocks: [paragraph('h', '一、试验'), paragraph('s', '结果'), { id: 'a1', kind: 'image' }, { id: 'a2', kind: 'image' }] }, assets: [{ id: 'a1', source_id: 'a1', scope: 'record', record_ids: ['r1'] }, { id: 'a2', source_id: 'a2', scope: 'record', record_ids: ['r2'] }, { id: 'a3', source_id: 'a2', scope: 'shared', record_ids: [] }] };
  const record = { id: 'r1', fields: [field('a', '1', 's')] };
  assert.deepEqual(allItems(recordSections(record, data)).filter(item => item.kind === 'assets').flatMap(item => item.assets.map(asset => asset.id)), ['a1']);
});

test('missing source positions retain raw values using neutral fallback rather than invented four-part template', () => {
  const sections = recordSections({ fields: [field('unknown', '0.00', 'missing')], record_type: '检测结果表' }, {});
  assert.equal(sections[0].title, '检测结果表');
  assert.equal(allFields(sections)[0].raw_value, '0.00');
});

test('floating image numbers and chart captions do not become invented chapters', () => {
  const data = { document: { blocks: [paragraph('h', '1、样品全貌'), paragraph('p', '5\n5\n6\n6\n合成图片'), { id: 'img', kind: 'image', text: '5\n5\n6\n6\n合成图片' }] }, assets: [{ id: 'photo', source_id: 'img', scope: 'record', record_ids: ['r'] }], content_groups: [{ title: '5\n5\n6\n6\n合成图片', source_ids: ['img'], asset_ids: ['photo'] }] };
  const sections = recordSections({ id: 'r' }, data);
  assert.deepEqual(sections.map(section => section.title), ['1、样品全貌']);
});
