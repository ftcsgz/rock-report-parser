import { test } from 'node:test';
import assert from 'node:assert/strict';
import { commonColumnKeys, selectedColumns } from '../static/js/query-columns.js';

const columns = ['sample_no', 'well', 'density', 'missing', 'porosity', 'pressure', 'depth', 'rock']
  .map(key => ({ key, label: key }));

test('a zero-valued indicator is eligible, blank indicators are omitted, and an executed filter stays visible even if blank', () => {
  const records = [{ sample_no: 'S-1', well: 'QA', values: { density: 0, missing: '/', rock: null } }];
  const common = commonColumnKeys(columns, records, [{ field: 'porosity' }]);
  assert.deepEqual(new Set(common), new Set(['sample_no', 'well', 'density', 'porosity']));
});

test('every available executed filter survives the default display limit; search-only fields do not become result columns', () => {
  const filters = [...columns.map(c => ({ field: c.key })), { field: 'original_text' }, { field: 'density' }];
  const visible = selectedColumns(columns, commonColumnKeys(columns, [], filters)).map(c => c.key);
  assert.deepEqual(visible, columns.map(c => c.key));
});

test('custom field keys are unique and scoped to the current catalogue; identically named measurements remain distinct', () => {
  const sameName = [{ key: 'sample_no' }, { key: 'd1', label: '密度' }, { key: 'd2', label: '密度' }];
  assert.deepEqual(selectedColumns(sameName, ['d2', 'obsolete', 'd2']).map(c => c.key), ['sample_no', 'd2']);
  assert.deepEqual(selectedColumns(sameName, null), sameName);
});
