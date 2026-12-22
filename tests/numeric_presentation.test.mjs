import assert from 'node:assert/strict';
import { test } from 'node:test';
import { presentDetailValue, presentMeasurement, presentQueryValue } from '../static/js/numeric-presentation.js';

const density = { key: 'apparent_density', label: '视密度', unit: 'g/cm³', value_type: 'number' };
const depth = { key: 'depth', label: '深度', unit: 'm', value_type: 'range' };
const pressure = { key: 'pore_pressure', label: '压力', unit: 'MPa', value_type: 'number' };

test('the source decimal replaces the SQL FLOAT display tail and keeps source precision', () => {
  assert.deepEqual(presentQueryValue(density, Math.fround(1.7), '1.70'), { text: '1.70', numeric: true });
  assert.equal(presentQueryValue(density, 1.71, '1.71000').text, '1.71000');
  assert.equal(presentMeasurement(density, '-0').text, '-0.00');
  assert.equal(presentMeasurement(depth, 0).text, '0.00');
  assert.equal(presentMeasurement(density, '1.7').text, '1.70');
  assert.equal(presentMeasurement({ ...density, unit: 'kg/m³' }, '1.7').text, '1.7');
});

test('other measurements, scientific notation and exact manual corrections keep their digits', () => {
  assert.equal(presentMeasurement(pressure, '0.000000000000050000').text, '0.000000000000050000');
  assert.equal(presentMeasurement(density, '1.20e-11').text, '1.20e-11');
  assert.equal(presentQueryValue(density, '0.000123456789012345678900').text, '0.000123456789012345678900');
  assert.equal(presentQueryValue(density, '1.2').text, '1.2');
  const manual = { ...density, value_type: 'text', manual_correction: { kind: 'number' } };
  assert.deepEqual(presentMeasurement(manual, '1.2', { exact: true }), { text: '1.2', numeric: true });
});

test('intervals preserve endpoint precision, signs and raw delimiters, independently of multiple observations', () => {
  assert.equal(presentMeasurement(depth, '-1.1 至 -0.000').text, '-1.10 至 -0.000');
  assert.equal(presentMeasurement(depth, { min: 100, max: '101.4999' }).text, '100.00 ～ 101.4999');
  assert.equal(presentMeasurement(depth, ['100', '101.1'], { rangePair: true }).text, '100.00 ～ 101.10');
  assert.equal(presentQueryValue(depth, [100, 101.1]).text, '100.00 ～ 101.10');
  assert.equal(presentQueryValue(depth, [{ min: 2, max: 3 }, { min: 4, max: 5 }]).text,
    '2.00 ～ 3.00、4.00 ～ 5.00');
  assert.equal(presentQueryValue(depth, { min: '1.1', max: '2.00000000000000000009' }).text,
    '1.1 ～ 2.00000000000000000009');
  assert.equal(presentQueryValue(pressure, [1.2, 2.39], ['1.200', '2.3900']).text, '1.200、2.3900');
  assert.equal(presentQueryValue(pressure, [1.2, 2.39], ['1.200']).text, '1.2、2.39');
});

test('identifiers, literals, unsupported and missing values stay left-aligned and unchanged', () => {
  for (const [field, value] of [
    [{ ...density, key: 'sample_no' }, '0001'], [{ ...density, label: '序号' }, '00002'],
    [{ ...density, value_type: 'date' }, '2000-01-02'], [{ ...density, value_type: 'text' }, '000.0'],
    [{ ...density, numeric_eligible: false }, '1.7'], [{ ...density, review_required: true }, '2.10'],
    [depth, '/0.25'], [pressure, '<0.0001'], [pressure, '约 1.20'], [pressure, '不可测']
  ]) assert.deepEqual(presentQueryValue(field, value, '9.00'), { text: value, numeric: false });
  assert.deepEqual(presentQueryValue(pressure, null, '9.00'), { text: '—', numeric: false });
  assert.deepEqual(presentQueryValue(pressure, 1.2, { min: '9', max: '10' }), { text: '1.2', numeric: true });
});

test('experimental cells use the exact confirmed unit, never infer numeric type from digits or change source data', () => {
  const source = { ...density, raw_value: '1.700 g/cm3', value: 1.7, source_id: 'cell-a' };
  const before = structuredClone(source);
  assert.deepEqual(presentDetailValue(source), { text: '1.700', numeric: true });
  assert.deepEqual(source, before);
  assert.deepEqual(presentDetailValue({ ...source, value_type: undefined }), { text: '1.700 g/cm3', numeric: false });
  assert.deepEqual(presentDetailValue({ ...pressure, raw_value: '0.1000 GPa' }), { text: '0.1000 GPa', numeric: false });
  assert.deepEqual(presentDetailValue({ ...pressure, unit: 'GPa', raw_value: '0.1000 GPa' }),
    { text: '0.1000', numeric: true });
  assert.deepEqual(presentDetailValue({ ...pressure, raw_value: '<0.010 MPa' }), { text: '<0.010', numeric: false });
  assert.deepEqual(presentDetailValue({ ...density, raw_value: '1.7', value_status: 'unit_unresolved' }),
    { text: '1.7', numeric: false });
});
