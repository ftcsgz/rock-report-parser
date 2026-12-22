import test from 'node:test';
import assert from 'node:assert/strict';
import { groupRecordEntries, recordLabel, partitionRecordFields, identityRows, groupDetails, detailColumns, sourceIndex, contentText, contentFieldsToRender, recordAssets, reportAssetGroups, chartPlan, fieldReviewPresentation, originalSubrowEvidence } from '../static/js/detail-content.js';
import { extractedFields } from '../static/js/report-fields.js';

const field = (key, value, source = 's1', extra = {}) => ({ key, raw_name: key, raw_value: value, value, source_id: source, value_type: 'number', unit: 'MPa', ...extra });

test('only explicit report-local sample groups combine experiment entries; requested record remains present', () => {
  const records = Array.from({ length: 6 }, (_, index) => ({ id: `r${index}`, sample_no: `A${Math.min(index, 4)}`, sample_group: { key: `g${Math.min(index, 4)}` }, entity_kind: 'experiment' }));
  const entries = groupRecordEntries(records);
  assert.equal(entries.length, 5);
  assert.deepEqual(entries[4].records.map(record => record.id), ['r4', 'r5']);
  assert.equal(entries.find(group => group.records.some(record => record.id === 'r5')).key, 'sample:g4');
  assert.equal(groupRecordEntries([{ id: 'x', sample_no: 'A' }, { id: 'y', sample_no: 'A' }]).length, 2);
});

test('missing sample identifiers use real detection identifiers; composites never become individual samples', () => {
  assert.equal(recordLabel({ testing_no: 'D001' }), '检测 D001');
  assert.equal(recordLabel({ sample_no: 'A' }), '样品 A');
  const records = [1, 2].map(id => ({ id, entity_kind: 'composite', sample_no: 'A、B', member_sample_nos: ['A', 'B'], sample_group: { key: 'same' } }));
  const entries = groupRecordEntries(records);
  assert.equal(entries.length, 2);
  assert.equal(entries[0].label, '组合 A、B');
  assert.equal(records[0].member_sample_nos.length, 2);
});

test('roles partition fields without mutating values and keep basic information in one section', () => {
  const fields = [field('depth', '32.0'), field('pressure', '22', 's2', { role: 'condition' }), field('strength', '44.125'), field('note', 'Ka为渗透率', 's3')];
  const record = { content_groups: [{ role: 'symbol', field_refs: [{ key: 'note', source_id: 's3' }] }] };
  const before = structuredClone(fields), sections = partitionRecordFields(record, fields);
  assert.deepEqual(sections.identity.map(f => f.key), ['depth']);
  assert.deepEqual(sections.condition.map(f => f.key), ['pressure']);
  assert.deepEqual(sections.result.map(f => f.key), ['strength']);
  assert.deepEqual(sections.symbol.map(f => f.key), ['note']);
  assert.deepEqual(fields, before);
});

test('original measurement keeps its method, role and precision', () => {
  const original = field('pressure', '22.0', 's2', { role: 'condition' });
  const fields = extractedFields({ fields: [original] });
  const sections = partitionRecordFields({}, fields);
  assert.equal(sections.condition.length, 1);
  assert.deepEqual(sections.condition[0].methods, ['rule']);
  assert.equal(sections.condition[0].raw_value, '22.0');
});

test('field references cannot reclassify a different source with the same key', () => {
  assert.equal(partitionRecordFields({ content_groups: [{ role: 'identity', field_refs: [{ key: 'pressure', source_id: 's9' }] }] }, [field('pressure', 10)]).result.length, 1);
});

test('repeated original identity is displayed once with all sources; conflicts and distinct headings remain', () => {
  const fields = [field('well', 'DEMO-A', 's1', { value_type: 'text', unit: '' }), field('well', 'DEMO-A', 's2', { value_type: 'text', unit: '' }), field('well', 'DEMO-B', 's3', { value_type: 'text', unit: '' }), field('depth', '32.0', 's4', { raw_name: '井深' }), field('depth', '32.0', 's5', { raw_name: '样品深度' })];
  const rows = identityRows(fields);
  assert.equal(rows.length, 4);
  assert.deepEqual(rows[0].display_source_ids, ['s1', 's2']);
  assert.equal(rows[0].members.length, 2);
  assert.equal(fields.length, 5);
});

test('details group only by original table, parent evidence and kind; old payload stays separate', () => {
  const parent_context = { title: '孔隙分布', sample_no: 'A', source_ids: ['context-a'] };
  const details = [1, 2].map(id => ({ id, table_source_id: 'table-a', parent_context, kind: 'distribution' }));
  details.push({ id: 3, table_source_id: 'table-a', parent_context: { ...parent_context, sample_no: 'B' }, kind: 'distribution' });
  details.push({ id: 4, table_source_id: 'table-b', parent_context, kind: 'distribution' });
  details.push({ id: 5, label: '实验数据' }, { id: 6, label: '实验数据' });
  const groups = groupDetails(details);
  assert.equal(groups.length, 5);
  assert.equal(groups[0].details.length, 2);
  assert.equal(groups[0].tableSourceId, 'table-a');
});

test('horizontal tables keep original precision, units, duplicate cells and row evidence', () => {
  const rows = [{ source_id: 'row1', fields: [field('pressure', '32.0'), field('pressure', '33.0'), field('pressure', '0.0320', 's2', { unit: 'GPa' })] }];
  const result = detailColumns(rows);
  assert.equal(result.columns.length, 2);
  assert.equal(result.columns[0].label, 'pressure');
  assert.equal(result.columns[0].unit, 'MPa');
  assert.equal(result.rows[0].cells.get(result.columns[0].key).length, 2);
  assert.equal(result.rows[0].cells.get(result.columns[0].key)[0].raw_value, '32.0');
  assert.equal(result.rows[0].detail.source_id, 'row1');
});

test('display tables omit empty rows and columns while retaining literal restricted values and zero', () => {
  const emptyRow = { source_id: 'empty', fields: [field('side', '原文未提供', 'empty-cell', { value_type: 'text', unit: '' })] };
  const valueRow = { source_id: 'row', fields: [field('side', '—'), field('zero', '0.00', 'zero', { value: 0 }),
    field('length', '/0.25', 'literal', { review_required: true, numeric_eligible: false })] };
  const before = structuredClone([emptyRow, valueRow]), result = detailColumns([emptyRow, valueRow]);
  assert.deepEqual(result.columns.map(column => column.label), ['zero', 'length']);
  assert.equal(result.rows.length, 1);
  assert.equal(result.rows[0].detail, valueRow);
  assert.equal(result.rows[0].cells.get(result.columns[0].key)[0].raw_value, '0.00');
  assert.equal(result.rows[0].cells.get(result.columns[1].key)[0].numeric_eligible, false);
  assert.deepEqual([emptyRow, valueRow], before);
});

test('large tables produce a bounded group model rather than thousands of inferred cards', () => {
  const details = Array.from({ length: 1280 }, (_, index) => ({ id: index, table_source_id: `t${Math.floor(index / 80)}`, kind: 'distribution', parent_context: { title: '分布', sample_no: 'A' }, fields: [field('x', `${index}.0`)] }));
  assert.equal(groupDetails(details).length, 16);
  assert.equal(detailColumns(groupDetails(details)[0].details).rows.length, 80);
});

test('four subcore directions remain four rows of one original parent table', () => {
  const details = ['0', '45', '90', '垂直'].map(direction => ({ table_source_id: 't1', kind: 'subcore', parent_context: { title: '试验结果', sample_no: 'A', source_ids: ['parent', 't1'], direction, core_no: `A-${direction}` } }));
  const groups = groupDetails(details);
  assert.equal(groups.length, 1);
  assert.deepEqual(groups[0].details.map(detail => detail.parent_context.direction), ['0', '45', '90', '垂直']);
});

test('original narrative comes from cited document blocks with intact text and source ids', () => {
  const sources = sourceIndex({ document: { blocks: [{ id: 's1', text: '完整第一行\n第二行' }, { id: 's2', text: '符号 μm' }] } });
  assert.deepEqual(contentText({ source_ids: ['s1', 'missing', 's2'] }, sources), [{ sourceId: 's1', text: '完整第一行\n第二行' }, { sourceId: 's2', text: '符号 μm' }]);
});

test('same-source calculated conclusions remain visible beside original prose', () => {
  const original = field('conclusion', '合成结果甲', 's1', { role: 'conclusion', value_type: 'text', unit: '', method: '规则提取' });
  const calculated = { ...original, method: 'system_calculation' };
  const fields = extractedFields({ fields: [original, calculated] });
  const visible = contentFieldsToRender(fields, [{ sourceId: 's1', text: '该样品的实验结论为：合成结果甲。' }]);
  assert.equal(visible.length, 1);
  assert(visible.some(field => field.methods.includes('system_calculation')));
  assert.equal(original.raw_value, '合成结果甲');
});

test('only the fully rendered plain program text is redundant; shared source alone proves nothing', () => {
  const original = field('description', '原文完整观察', 's1', { value_type: 'text', unit: '' });
  const unmatchedValue = { ...original, raw_value: '原文未呈现的另一观察' };
  const otherSource = { ...original, source_id: 's2' };
  const truncatedValue = { ...original, raw_value: '原文完整观察及更多内容' };
  assert.deepEqual(contentFieldsToRender([original, unmatchedValue, otherSource, truncatedValue], [{ sourceId: 's1', text: '原文完整观察' }]), [unmatchedValue, otherSource, truncatedValue]);
  assert.deepEqual(contentFieldsToRender([original], []), [original]);
});

test('problem values and quantitative rows retain methods, sources, units and quality', () => {
  const original = field('description', '原文观察', 's1', { value_type: 'text', unit: '' });
  const reviewed = { ...original, review_required: true };
  const uncertain = { ...original, numeric_eligible: false, numeric_quality: { label: '含义未确认', reasons: ['需核对'] } };
  const numeric = field('critical_rate', '2.25', 's1', { unit: 'mL/min' });
  const visible = contentFieldsToRender([reviewed, uncertain, numeric], [{ sourceId: 's1', text: '原文观察 2.25mL/min' }]);
  assert.deepEqual(visible, [reviewed, uncertain, numeric]);
  assert.equal(visible[1].numeric_quality.reasons[0], '需核对');
  assert.equal(visible[2].raw_value, '2.25');
});

test('shared and report assets stay separate from records; unresolved assets stay out of the page', () => {
  const assets = [{ id: 1, record_ids: ['a'], scope: 'record' }, { id: 2, record_ids: ['a'], scope: 'shared' }, { id: 3, record_ids: [], scope: 'report' }, { id: 4, record_ids: [], scope: 'unresolved' }, { id: 5, record_ids: ['b'] }];
  assert.deepEqual(recordAssets(assets, 'a').map(asset => asset.id), [1]);
  const groups = reportAssetGroups(assets);
  assert.deepEqual([...groups.keys()], ['shared', 'report']);
});

test('legacy multi-owner assets stay shared without guessing one exclusive owner', () => {
  const assets = [{ id: 1, record_ids: ['a', 'b'] }];
  assert.equal(recordAssets(assets, 'a').length, 0);
  assert.deepEqual(reportAssetGroups(assets).get('shared'), assets);
});

test('mismatched numeric axes never fall back to ordinal physical curves', () => {
  assert.equal(chartPlan({ series: [{ x: [0, 1], y: [2, 3, 4] }] }).valid, false);
  assert.equal(chartPlan({ series: [{ x: [0, 1], y: [2, 3], pairable: false, pairing_reason: 'cache_index_mismatch', points: [] }] }).valid, false);
  assert.equal(chartPlan({ series: [{ y: [2, 3] }] }).valid, false);
});

test('paired numeric charts use original indexed coordinates and sparse indexes', () => {
  const plan = chartPlan({ series: [{ pairable: true, x_kind: 'numeric', points: [{ idx: '0', x: 25, y: 2 }, { idx: '3', x: 50, y: 4 }] }] });
  assert.equal(plan.valid, true);
  assert.equal(plan.numericX, true);
  assert.deepEqual(plan.series[0].points.map(p => [p.idx, p.x, p.y]), [['0', 25, 2], ['3', 50, 4]]);
});

test('category axes keep original labels including numeric-looking categories', () => {
  const plan = chartPlan({ series: [{ pairable: true, x_kind: 'category', points: [{ idx: '0', x: '1.00', y: 2 }, { idx: '1', x: '干燥', y: 3 }] }] });
  assert.equal(plan.valid, true);
  assert.equal(plan.numericX, false);
  assert.deepEqual(plan.series[0].points.map(p => p.label), ['1.00', '干燥']);
  assert.equal(chartPlan({ series: [{ x: ['干燥', '饱水'], y: [1, 2] }] }).valid, true);
});

test('malformed paired points or conflicting category sequences cannot render', () => {
  assert.equal(chartPlan({ series: [{ pairable: true, x_kind: 'numeric', points: [{ idx: '0', x: null, y: 2 }] }] }).valid, false);
  const series = ['A', 'B'].map(label => ({ pairable: true, x_kind: 'category', points: [{ idx: '0', x: label, y: 2 }] }));
  assert.equal(chartPlan({ series }).valid, false);
});

const confirmedIssue = (source_id, extra = {}) => ({ record_id: 'r1', source_id, fingerprint: 'a'.repeat(64), review: { decision: 'original_confirmed' }, ...extra });

test('field confirmation reflects only the current record and source while leaving numeric restrictions intact', () => {
  const value = field('width', '36', 'cell1', { review_required: true, numeric_eligible: false, numeric_quality: { status: 'unit_unresolved', reasons: ['含义未说明'] } });
  const before = structuredClone(value), issue = confirmedIssue('cell1');
  assert.deepEqual(fieldReviewPresentation(value, { recordId: 'r1', issues: [issue] }), { label: '已核对原文', kind: 'neutral', confirmed: true });
  assert.equal(fieldReviewPresentation(value, { recordId: 'r2', issues: [issue] }).label, '待核对');
  assert.equal(fieldReviewPresentation(value, { recordId: 'r1', issues: [confirmedIssue('another-cell')] }).label, '待核对');
  assert.equal(fieldReviewPresentation({ ...value, review_required: false }, { recordId: 'r1', issues: [issue] }), null);
  assert.deepEqual(value, before);
});

test('subrow confirmation applies to its explicit detail fields, never a neighbouring row or another sample', () => {
  const values = [field('length', '/0.25', 'c1', { review_required: true }), field('width', '36', 'c2', { review_required: true })];
  const detail = { source_id: 'row1', row_source_id: 'row1', fields: values };
  const issue = confirmedIssue('row1', { code: 'unexplained_subrow' });
  for (const value of values) assert.equal(fieldReviewPresentation(value, { recordId: 'r1', detail, issues: [issue] }).confirmed, true);
  assert.equal(fieldReviewPresentation(field('height', '/0.55', 'c3', { review_required: true }), { recordId: 'r1', detail, issues: [issue] }).confirmed, false);
  assert.equal(fieldReviewPresentation(values[0], { recordId: 'r1', detail: { ...detail, source_id: 'row2', row_source_id: 'row2' }, issues: [issue] }).confirmed, false);
  assert.equal(fieldReviewPresentation(values[0], { recordId: 'r2', detail, issues: [issue] }).confirmed, false);
  assert.equal(fieldReviewPresentation(values[0], { recordId: 'r1', detail, issues: [{ ...issue, code: 'metadata_difference' }] }).confirmed, false);
});

test('pending or legacy issues cannot be hidden by a confirmed issue for the same field', () => {
  const value = field('width', '36', 'cell1', { review_required: true });
  const confirmed = confirmedIssue('cell1');
  for (const pending of [confirmedIssue('cell1', { review: { decision: 'pending' } }), confirmedIssue('cell1', { fingerprint: undefined }), { record_id: 'r1', source_id: 'cell1' }]) {
    assert.equal(fieldReviewPresentation(value, { recordId: 'r1', issues: [confirmed, pending] }).confirmed, false);
  }
  assert.equal(fieldReviewPresentation(value, { recordId: 'r1', issues: ['legacy notice'] }).confirmed, false);
  assert.equal(fieldReviewPresentation(value, { recordId: 'r1', issues: [confirmed, confirmedIssue('other-cell', { review: { decision: 'pending' } })] }).confirmed, true);
});

test('row-source confirmation requires a unique detail when the current record details are provided', () => {
  const value = field('width', '36', 'c1', { review_required: true });
  const detail = { id: 'd1', row_source_id: 'row1', fields: [value] };
  const issue = confirmedIssue('row1', { code: 'unexplained_subrow' });
  const state = details => fieldReviewPresentation(value, { recordId: 'r1', detail, details, issues: [issue] });
  assert.equal(state([detail]).confirmed, true);
  assert.equal(state([detail, { ...detail, id: 'd2' }]).confirmed, false);
  assert.equal(state([]).confirmed, false);
  assert.equal(state([{ ...detail }]).confirmed, false);
  assert.equal(fieldReviewPresentation(value, { recordId: 'r1', details: [], issues: [confirmedIssue('c1')] }).confirmed, true);
});

test('original subrow evidence reads each stored source instead of derived values or the anchor cell alone', () => {
  const detail = { source_id: 'row1', fields: [field('length', 'derived-value-must-not-be-used', 'c1'), field('width', 123456, 'c2')] };
  const record = { id: 'r1', sample_no: 'A', details: [detail] };
  const data = { document: { blocks: [{ id: 'row1', text: '层位', location: { table: 1, row: 5 } }, { id: 'c1', text: '/0.25', location: { table: 1, row: 5, column: 5 } }, { id: 'c2', text: '36', location: { table: 1, row: 5, column: 7 } }] } };
  const before = structuredClone({ record, data });
  const evidence = originalSubrowEvidence(record, confirmedIssue('row1', { code: 'unexplained_subrow' }), data);
  assert.equal(evidence.sampleNo, 'A');
  assert.deepEqual(evidence.parts.map(part => part.text), ['/0.25', '36']);
  assert.deepEqual(evidence.parts.map(part => part.sourceId), ['c1', 'c2']);
  assert.deepEqual({ record, data }, before);
});

test('subrow evidence rejects ambiguous ownership, missing text and another source row', () => {
  const detail = { source_id: 'row1', fields: [field('length', 'derived', 'c1')] };
  const record = { id: 'r1', details: [detail] };
  const issue = confirmedIssue('row1', { code: 'unexplained_subrow' });
  const data = { document: { blocks: [{ id: 'row1', text: '层位', location: { table: 1, row: 5 } }, { id: 'c1', text: '/0.25', location: { table: 1, row: 5 } }] } };
  assert.equal(originalSubrowEvidence({ ...record, id: 'r2' }, issue, data), null);
  assert.equal(originalSubrowEvidence({ ...record, details: [detail, { ...detail }] }, issue, data), null);
  assert.equal(originalSubrowEvidence(record, issue, { document: { blocks: data.document.blocks.slice(0, 1) } }), null);
  assert.equal(originalSubrowEvidence(record, issue, { document: { blocks: [data.document.blocks[0], { ...data.document.blocks[1], text: '' }] } }), null);
  assert.equal(originalSubrowEvidence(record, issue, { document: { blocks: [data.document.blocks[0], { ...data.document.blocks[1], location: { table: 1, row: 6 } }] } }), null);
  assert.equal(originalSubrowEvidence(record, issue, { document: { blocks: [data.document.blocks[0], { ...data.document.blocks[1], kind: 'table' }] } }), null);
});
