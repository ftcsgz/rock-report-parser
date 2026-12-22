// Display source text, units and manual corrections without mutating stored measurements.
const normalize = value => String(value ?? '').normalize('NFKC').replace(/\s+/g, '');
const unitKey = value => normalize(value); // Preserve case: mD and MD must not be treated as identical.

const scalar = '[+-]?(?:\\d+(?:\\.\\d*)?|\\.\\d+)(?:[eE][+-]?\\d+)?';
const measurement = new RegExp(`^\\s*(?:约|≈|<|>|≤|≥)?\\s*${scalar}(?:\\s*(?:~|～|至|—|–|-)\\s*${scalar})?\\s*$`);
const numericTypes = new Set(['number', 'numeric', 'integer', 'float', 'range', 'interval']);

function originalName(field) {
  const unit = unitKey(field.unit), original = String(field.manual_correction?.label || field.display_name || field.raw_name || field.label || field.key || '').trim();
  let name = original.replace(/[：:]\s*$/, '').trim();
  // Only remove a unit already supplied by this field; keep meaningful parentheses such as (约).
  name = name.replace(/[（(]([^()（）]*)[）)]\s*$/, (whole, content) => unit && unitKey(content) === unit ? '' : whole).trim();
  name = name.replace(/\s+(\S+)$/, (whole, content) => unit && unitKey(content) === unit ? '' : whole).trim();
  return name || original;
}

function originalValue(field) {
  if (field.manual_correction) return field.value;
  const value = field.method === 'system_calculation' ? field.value : field.raw_value ?? field.value;
  if (typeof value !== 'string' || !numericTypes.has(field.value_type) || !field.unit) return value;
  // A suffix unit can move to its own column without reformatting the numeric lexeme.
  const text = value.trimEnd();
  for (let cut = Math.max(1, text.length - String(field.unit).length - 5); cut < text.length; cut++) {
    const prefix = text.slice(0, cut).trimEnd();
    if (unitKey(text.slice(cut)) === unitKey(field.unit) && measurement.test(prefix)) return prefix;
  }
  return value;
}

export function fieldPresentation(field) {
  const dimensionless = field.dimensionless === true || field.dimension === 'dimensionless' || /^(?:无量纲|dimensionless)$/i.test(String(field.unit || '').trim());
  // Show a literal source heading without interpreting an unconfirmed unit or
  // changing the stored unit, numeric eligibility, or the original value.
  const rawName=String(field.raw_name || ''),unitUnresolved=field.numeric_quality?.status==='unit_unresolved';
  const rawUnit=(!field.unit && (unitUnresolved || (field.review_required && rawName.includes('原文下行未注明含义'))))
    ? rawName.match(/[（(](\/?(?:cm|mm|μm|µm|um|nm|m))[）)](?:[（(]原文下行未注明含义[）)])?$/)?.[1] : '';
  let label = originalName(field).replace(/[（(](?:原文下行未注明含义|含义待核对|含义未说明|单位未确认)[）)]/g, '').trim();
  if (rawUnit) label = label.replace(/[（(]([^()（）]*)[）)]\s*$/, (whole, content) => unitKey(content) === unitKey(rawUnit) ? '' : whole).trim();
  return {
    label, value: originalValue(field),
    unit: dimensionless ? '无量纲' : String(field.unit || '').trim() || rawUnit || '—',
    methods: field.methods || [field.method || 'rule']
  };
}

// Presentation only: keep zero and source literals such as /0.74, but omit
// absent-value placeholders without changing saved fields or numeric eligibility.
export function hasDisplayValue(value) {
  if (value === null || value === undefined) return false;
  if (typeof value === 'number') return Number.isFinite(value);
  if (Array.isArray(value)) return value.some(hasDisplayValue);
  if (typeof value === 'object') return Object.values(value).some(hasDisplayValue);
  if (typeof value !== 'string') return true;
  const text = value.trim();
  return Boolean(text) && !/^(?:[—–\-\/／]+|原文未提供|未提供|未注明|暂无|无数据|未填写|缺失|null|undefined|n\/?a)$/i.test(text);
}

export function fieldDisplayable(field) {
  return Boolean(field) && hasDisplayValue(originalValue(field));
}

export function extractedFields(record = {}) {
  return (record.fields || []).map(field => ({
    ...field, members: [field], methods: [field.method || 'rule']
  }));
}
