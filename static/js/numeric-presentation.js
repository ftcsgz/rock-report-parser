import { display } from './common.js';
import { fieldPresentation } from './report-fields.js?v=report-workspace-1';

const measurementTypes = new Set(['number', 'numeric', 'float', 'integer', 'range', 'interval']);
const identityKeys = new Set(['sample_no', 'testing_no', 'well', 'stratum', 'record_type']);
const decimalPattern = '[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)(?:[eE][+-]?[0-9]+)?';
const decimal = new RegExp('^' + decimalPattern + '$');
const interval = new RegExp('^(' + decimalPattern + ')(\\s*(?:~|～|至|—|–|-)\\s*)(' + decimalPattern + ')$');

function measurement(field) {
  const key = String(field.key || '').toLowerCase();
  return measurementTypes.has(field.manual_correction?.kind ?? field.value_type) && !identityKeys.has(key) &&
    !/(?:^|_)(?:id|no|code|phone|date)(?:_|$)/.test(key) &&
    !/编号|序号|井号|层位|编码|电话|日期/.test(field.label || field.raw_name || '') &&
    field.numeric_eligible !== false && !field.numeric_quality && !field.review_required && !field.heading_issue &&
    (!field.value_status || field.value_status === 'valid') &&
    !['unresolved','misextracted'].includes(field.field_status);
}

// The source reports use hundredths for these measurements. Other indicators
// retain their own precision. No branch rounds a number or drops digits.
function minimumPlaces(field) {
  const unit = String(field.unit || '').normalize('NFKC').replace(/\s+/g, '');
  const depth = field.key === 'depth' || ['井深','取样深度','样品深度','深度'].includes(field.label);
  const density = ['true_density','apparent_density'].includes(field.key) || ['真密度','视密度'].includes(field.label);
  if (depth && ['m','米'].includes(unit)) return 2;
  if (density && ['g/cm3','g/cm^3'].includes(unit)) return 2;
  return 0;
}

function scalar(value, places) {
  if (typeof value !== 'string' && !(typeof value === 'number' && Number.isFinite(value))) return null;
  const text = Object.is(value, -0) ? '-0' : String(value).trim();
  if (!decimal.test(text)) return null;
  if (!places || /[eE]/.test(text)) return text;
  const dot = text.indexOf('.');
  if (dot < 0) return text + '.' + '0'.repeat(places);
  return text.padEnd(Math.max(text.length, dot + 1 + places), '0');
}

function numericText(value, places, rangePair) {
  if (Array.isArray(value)) {
    if (!value.length) return null;
    const values = value.map(item => numericText(item, places, false));
    if (values.some(item => item === null)) return null;
    const endpoints = rangePair && value.length === 2 && value.every(item => scalar(item, 0) !== null);
    return values.join(endpoints ? ' ～ ' : '、');
  }
  if (value && typeof value === 'object') {
    const low = scalar(value.min ?? value.lower, places), high = scalar(value.max ?? value.upper, places);
    return low === null || high === null ? null : low + ' ～ ' + high;
  }
  const text = scalar(value, places);
  if (text !== null || typeof value !== 'string') return text;
  const match = value.trim().match(interval);
  return match ? scalar(match[1], places) + match[2] + scalar(match[3], places) : null;
}

export function presentMeasurement(field, value, { exact = false, rangePair = false } = {}) {
  if (value == null || value === '') return { text: '—', numeric: false };
  const text = measurement(field) ? numericText(value, exact ? 0 : minimumPlaces(field), rangePair) : null;
  return text === null ? { text: display(value), numeric: false } : { text, numeric: true };
}

export function presentDetailValue(field) {
  const shown = fieldPresentation(field);
  return presentMeasurement({ ...field, label: shown.label, unit: shown.unit }, shown.value, {
    exact: Boolean(field.manual_correction),
    rangePair: ['range','interval'].includes(field.manual_correction?.kind ?? field.value_type)
  });
}

function sameShape(value, hint) {
  if (Array.isArray(value) || Array.isArray(hint)) {
    return Array.isArray(value) && Array.isArray(hint) && value.length === hint.length &&
      value.every((item, index) => sameShape(item, hint[index]));
  }
  return (value !== null && typeof value === 'object') === (hint !== null && typeof hint === 'object');
}

export function presentQueryValue(column, value, sourceValue) {
  // Manual decimals arrive as strings (including both interval ends); keep all
  // of their digits and trailing zeros. Older numeric JSON still works.
  const exact = typeof value === 'string' || (value && typeof value === 'object' &&
    !Array.isArray(value) && (typeof value.min === 'string' || typeof value.max === 'string'));
  const rangePair = ['range','interval'].includes(column.value_type);
  const fallback = presentMeasurement(column, value, { exact, rangePair });
  if (!fallback.numeric || sourceValue == null || !sameShape(value, sourceValue)) return fallback;
  const sourced = presentMeasurement(column, sourceValue, { rangePair });
  return sourced.numeric ? sourced : fallback;
}
