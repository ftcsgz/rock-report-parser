import { test } from 'node:test';
import assert from 'node:assert/strict';
import { comparisonData, comparisonModel, comparisonRows } from '../static/js/query-compare.js';

const depth = { key: 'depth', label: '深度', unit: 'm', value_type: 'number' };
const pressure = { key: 'pressure', label: '压力', unit: 'MPa', value_type: 'number' };
const note = { key: 'note', label: '说明', value_type: 'text' };

test('selected records keep their own catalogue, unit and source precision across queries', () => {
  const rows = comparisonRows([
    { record: { id: 'A', sample_no: '001', file_name: 'demo-a.docx', report_type: '甲类', depth: 57,
      values: { pressure: [1.2, 2], note: '<精度待查>' }, display_values: { pressure: ['1.200', '2.00'] } },
      columns: [depth, pressure, note] },
    { record: { id: 'B', sample_no: '001', file_name: 'demo-b.docx', report_type: '乙类',
      values: { pressure: 0, secondary: 89 }, display_values: { pressure: '0.00' } },
      columns: [{ ...pressure, unit: 'kPa' }, { ...pressure, key: 'secondary' }] },
    { record: { id: 'C', file_name: 'demo-a.docx', report_type: '甲类', depth: 12,
      values: { depth: '57.00700', pressure: 0, note: '/' } }, columns: [depth, pressure, note] }
  ]);
  assert.deepEqual(rows.map(({ column, cells }) => [column.key, column.unit, ...cells.map(cell => cell?.text ?? null)]), [
    ['file_name', undefined, 'demo-a.docx', 'demo-b.docx', 'demo-a.docx'],
    ['report_type', undefined, '甲类', '乙类', '甲类'],
    ['depth', 'm', '57.00', null, '57.00700'],
    ['pressure', 'MPa', '1.200、2.00', null, '0'],
    ['note', undefined, '<精度待查>', null, null],
    ['pressure', 'kPa', null, '0.00', null],
    ['secondary', 'MPa', null, '89', null]
  ]);
});

test('metadata comes from the selected source, empty-only metrics and search-only fields stay out', () => {
  const rows = comparisonRows([{ record: { file_name: 'demo-source.doc', values: {
    file_name: 'demo-field.doc', sample_no: '00', depth: null, pressure: [], note: '—', original_text: '全文'
  } }, columns: [depth, pressure, note, { key: 'sample_no' }, { key: 'file_name' },
    { key: 'original_text', search_only: true }] }]);
  assert.deepEqual(rows.map(({ column, cells }) => [column.key, cells[0].text]), [['file_name', 'demo-source.doc']]);
});

test('the export includes full common rows in sample order regardless of a local search or collapsed group', () => {
  const columns = [depth, pressure, note];
  const samples = [
    { record: { id: 'A', sample_no: '0009', well: 'DEMO-A', file_name: 'demo-1.docx', record_type: '密度测定',
      values: { depth: 0, pressure: 1.2, note: '原样' }, display_values: { pressure: '1.200' } }, columns },
    { record: { id: 'B', sample_no: '0009', well: 'DEMO-B', file_name: 'demo-2.docx', record_type: '密度测定',
      values: { depth: 0, pressure: 0 } }, columns },
  ];
  const model = comparisonModel(samples.reverse());
  const common = comparisonData(model, { commonOnly: true });
  assert.deepEqual(common.headings, ['0009（DEMO-B）', '0009（DEMO-A）']);
  assert.deepEqual(common.rows.map(row => row.label), ['报告名称', '深度', '压力']);
  assert.deepEqual(common.rows.at(-1).cells.map(cell => cell.text), ['0', '1.200']);
  const collapsed = new Set(['密度测定']);
  assert.deepEqual(comparisonData(model, { collapsed }).rows.map(row => row.label), ['报告名称', '深度']);
  assert.deepEqual(comparisonData(model, { term: '压力', collapsed }).rows.map(row => row.label), ['压力']);
  assert.deepEqual(comparisonData(model, { commonOnly: true }), common);
});

test('report qualifiers remain distinct when abbreviation would hide the only differing character', () => {
  const prefix = '共用报告标题'.repeat(5), suffix = '共用名称末尾'.repeat(3) + '.docx';
  const names = ['甲', '乙'].map(tag => prefix + tag + suffix);
  const model = comparisonModel(names.map((file_name, index) => ({
    record: { id: String(index), sample_no: 'S', well: 'DEMO', file_name, values: { file_name: '指标内容', pressure: 1 } },
    columns: [pressure]
  })));
  assert.equal(new Set(model.headings).size, 2);
  assert.ok(model.headings[0].includes('甲') && model.headings[1].includes('乙'));
  assert.deepEqual(comparisonData(model).rows[0].cells.map(cell => cell.text), names);
});

test('qualified duplicate field labels and incompatible units stay distinct in the exported rows', () => {
  const other = { ...pressure, key: 'gas_pressure', context: '气体试验' };
  const model = comparisonModel([
    { record: { values: { pressure: 3, gas_pressure: 4 } }, columns: [{ ...pressure, context: '注水试验' }, other] },
    { record: { values: { pressure: 5, gas_pressure: 6 } }, columns: [{ ...pressure, unit: 'kPa' }, other] },
  ]);
  assert.deepEqual(comparisonData(model).rows.map(({ label, unit }) => [label, unit]), [
    ['压力（注水试验）', 'MPa'], ['压力（气体试验）', 'MPa'], ['压力', 'kPa']
  ]);
  assert.deepEqual(comparisonData(model, { commonOnly: true }).rows.map(row => row.label), ['压力（气体试验）']);
});
