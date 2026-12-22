import assert from 'node:assert/strict';
import { test } from 'node:test';

// The query page registers its cache listener when a browser starts.
globalThis.window = new EventTarget();
const { analyzeQueryFilters } = await import('../static/js/query.js');
delete globalThis.window;

const fields = [{ key: 'depth', label: '深度', value_type: 'number' }, { key: 'well', label: '井号', value_type: 'text' }];
const range = (low, high) => ({ field: 'depth', op: 'between', value: [low, high] });
const well = { field: 'well', op: 'is_empty', value: '' };

test('a blank optional row is ignored; partial ranges and invalid browser input remain drafts', () => {
  assert.deepEqual(analyzeQueryFilters([range('', '')], fields), { filters: [], problems: [] });
  for (const row of [range('', '10'), range('10', ''), range('3', '2')]) {
    const result = analyzeQueryFilters([well, row], fields);
    assert.deepEqual(result.filters, [{ ...well, value: null }]);
    assert.equal(result.problems.length, 1);
    assert.match(result.problems[0], /条件 2（深度）/);
  }
  assert.match(analyzeQueryFilters([range('', '')], fields, [true]).problems[0], /输入格式/);
});

test('range ordering preserves decimal precision and accepts equivalent scientific notation', () => {
  const a = '1.87000000000000000001', b = '1.87000000000000000002';
  for (const row of [range(b, a), range('-' + a, '-' + b), range('1e-601', '1e-602')]) {
    const result = analyzeQueryFilters([row], fields);
    assert.equal(result.filters.length, 0);
    assert.match(result.problems[0], /下限不能大于上限/);
  }
  for (const row of [range(a, b), range('-2.5600e+8', '-256000000'), range('0', '-0'), range('-1', '.1')]) {
    assert.deepEqual(analyzeQueryFilters([row], fields), { filters: [row], problems: [] });
  }
});
