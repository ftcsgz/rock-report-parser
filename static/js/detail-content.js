// Display organization only. This module never changes stored values or infers sample ownership.
import { fieldPresentation, fieldDisplayable } from './report-fields.js?v=report-workspace-1';

const identityKeys = new Set(['sample_no', 'well', 'stratum', 'testing_no', 'depth']);
const roles = new Set(['identity', 'condition', 'result', 'narrative', 'conclusion', 'symbol', 'layout', 'method', 'other']);
const text = value => String(value ?? '').trim();

export function recordLabel(record, index = 0) {
  if (record.entity_kind === 'composite') return `组合 ${record.sample_no || (record.member_sample_nos || []).join('、') || index + 1}`;
  if (record.sample_no) return `样品 ${record.sample_no}`;
  if (record.testing_no) return `检测 ${record.testing_no}`;
  return `检测记录 ${index + 1}`;
}

export function groupRecordEntries(records = []) {
  const groups = new Map();
  records.forEach((record, index) => {
    // Old payloads have no evidence for merging. Composite units must remain independent.
    const key = record.entity_kind !== 'composite' && record.sample_group?.key ? `sample:${record.sample_group.key}` : `record:${record.id || index}`;
    if (!groups.has(key)) groups.set(key, { key, label: recordLabel(record, index), well: record.sample_group?.well || record.well, records: [] });
    groups.get(key).records.push(record);
  });
  return [...groups.values()];
}

function referenceMatches(ref, field) {
  return ref.key === field.key && Boolean(ref.source_id) && ref.source_id === field.source_id;
}

export function fieldRole(field, record = {}) {
  if (roles.has(field.role)) return field.role;
  const members = field.members || [field];
  const group = (record.content_groups || []).find(group => (group.field_refs || []).some(ref => members.some(member => referenceMatches(ref, member))));
  if (group && roles.has(group.role)) return group.role;
  return identityKeys.has(field.key) ? 'identity' : 'result';
}

export function partitionRecordFields(record = {}, fields = []) {
  const sections = Object.fromEntries([...roles].map(role => [role, []]));
  fields.forEach(field => sections[fieldRole(field, record)].push(field));
  return sections;
}

// Repeated page identities are one displayed fact with every source retained. Measurements
// continue through extractedFields' stricter cross-method logic and are never joined here.
export function identityRows(fields = []) {
  const rows = new Map();
  fields.forEach(field => {
    const shown = fieldPresentation(field);
    const key = JSON.stringify([field.key, shown.label, shown.value, shown.unit, field.value_type, field.review_required || false, field.numeric_eligible, field.numeric_quality]);
    const sources = field.source_id ? [field.source_id] : [];
    if (!rows.has(key)) rows.set(key, { ...field, display_source_ids: sources, methods: [...shown.methods], members: [...(field.members || [field])] });
    else {
      const row = rows.get(key);
      row.display_source_ids = [...new Set([...row.display_source_ids, ...sources])];
      row.methods = [...new Set([...row.methods, ...shown.methods])];
      row.members.push(...(field.members || [field]));
    }
  });
  return [...rows.values()];
}

export function groupDetails(details = []) {
  const groups = new Map();
  details.forEach((detail, index) => {
    const parent = detail.parent_context || {};
    // Never join old rows by label alone: a repeated label does not prove a common original table.
    // Subcore direction/number identify rows of the same parent sample table, not new parent tables.
    const rowIdentity = detail.kind === 'subcore';
    const key = detail.table_source_id ? JSON.stringify([detail.table_source_id, parent.title || '', parent.source_ids || [], parent.sample_no || '', rowIdentity ? '' : parent.direction || '', rowIdentity ? '' : parent.core_no || '', detail.kind || '']) : `legacy:${detail.id || index}`;
    if (!groups.has(key)) groups.set(key, { key, tableSourceId: detail.table_source_id || '', title: parent.title || detail.label || '实验明细', parent, kind: detail.kind, details: [] });
    groups.get(key).details.push(detail);
  });
  return [...groups.values()];
}

export function detailColumns(details = []) {
  const columns = new Map();
  const fieldKey = field => {
    const shown = fieldPresentation(field);
    return JSON.stringify([field.key || '', shown.label, shown.unit]);
  };
  details.forEach(detail => (detail.fields || []).filter(fieldDisplayable).forEach(field => {
    const key = fieldKey(field);
    if (!columns.has(key)) columns.set(key, { key, ...fieldPresentation(field) });
  }));
  return { columns: [...columns.values()], rows: details.map(detail => {
    const cells = new Map();
    (detail.fields || []).filter(fieldDisplayable).forEach(field => {
      const key = fieldKey(field);
      if (!cells.has(key)) cells.set(key, []);
      cells.get(key).push(field);
    });
    return { detail, cells };
  }).filter(row => row.cells.size) };
}

function issueOwnsRecord(issue, recordId) {
  if (!recordId || !issue || typeof issue !== 'object') return false;
  return issue.record_id === recordId || (Array.isArray(issue.record_ids) && issue.record_ids.includes(recordId));
}

// Acknowledging the original text is separate from interpreting its unit or meaning.
// Only current, record-owned issues for this exact source (or explicit subrow) apply.
export function fieldReviewPresentation(field, { recordId, detail, details, issues = [] } = {}) {
  if (!field.review_required) return null;
  const sources = new Set([field.source_id, ...(field.members || []).map(member => member.source_id)].filter(Boolean));
  const belongsToDetail = (detail?.fields || []).some(member => member.source_id && sources.has(member.source_id) && member.key === field.key);
  const rowSources = belongsToDetail ? new Set([detail.row_source_id, detail.source_id].filter(Boolean)) : new Set();
  const matching = issues.filter(issue => {
    if (!issueOwnsRecord(issue, recordId) || !issue.source_id) return false;
    if (sources.has(issue.source_id)) return true;
    if (issue.code !== 'unexplained_subrow' || !rowSources.has(issue.source_id)) return false;
    if (details === undefined) return true;
    const rows = Array.isArray(details) ? details.filter(row => [row.row_source_id, row.source_id].includes(issue.source_id)) : [];
    return rows.length === 1 && rows[0] === detail;
  });
  const confirmed = matching.length > 0 && matching.every(issue =>
    /^[a-f0-9]{64}$/.test(issue.fingerprint || '') && issue.review?.decision === 'original_confirmed');
  return { label: confirmed ? '已核对原文' : '待核对', kind: confirmed ? 'neutral' : 'warning', confirmed };
}

export function originalSubrowEvidence(record, issue, data = {}) {
  if (issue?.code !== 'unexplained_subrow' || !issue.source_id || !issueOwnsRecord(issue, record?.id)) return null;
  const matches = (record.details || []).filter(detail => [detail.row_source_id, detail.source_id].includes(issue.source_id));
  if (matches.length !== 1 || !matches[0].fields?.length) return null;
  const detail = matches[0], sources = sourceIndex(data), anchor = sources.get(issue.source_id);
  const anchorLocation = anchor?.location || anchor?.payload?.location || {};
  const parts = [], seen = new Set();
  for (const field of detail.fields) {
    if (!field.source_id) return null;
    if (seen.has(field.source_id)) continue;
    seen.add(field.source_id);
    const source = sources.get(field.source_id), originalText = source?.text ?? source?.payload?.text;
    const location = source?.location || source?.payload?.location || {};
    if (!source || source.kind === 'table' || typeof originalText !== 'string' || !originalText.trim()) return null;
    if (['table', 'row'].some(key => anchorLocation[key] !== undefined && location[key] !== undefined && anchorLocation[key] !== location[key])) return null;
    parts.push({ sourceId: field.source_id, label: field.raw_name || field.label || '', text: originalText, location });
  }
  return { sampleNo: record.sample_no || '', parts };
}

export function sourceIndex(data = {}) {
  const sources = Array.isArray(data.sources) ? data.sources : Object.entries(data.sources || {}).map(([id, value]) => typeof value === 'string' ? { id, text: value } : { id, ...value });
  return new Map([...(data.document?.blocks || []), ...sources].filter(block => block.id || block.source_id).map(block => [block.id || block.source_id, block]));
}

export function contentText(group, sources) {
  const seen = new Set();
  return (group.source_ids || []).flatMap(id => {
    const block = sources.get(id), value = text(block?.text ?? block?.payload?.text);
    if (!value || seen.has(id)) return [];
    seen.add(id);
    return [{ sourceId: id, text: value }];
  });
}

// Plain original prose may replace its own redundant rule-extracted text row. Adopted,
// calculated, uncertain or genuinely different values still need the field table's audit UI.
export function contentFieldsToRender(fields = [], renderedFragments = []) {
  const originalText = new Map(renderedFragments.map(part => [part.sourceId, part.text]));
  const programMethods = new Set(['rule', '规则提取']);
  const isPlainProgramText = field => {
    const methods = [field.method || 'rule', ...(field.methods || [])];
    return methods.every(method => programMethods.has(method)) &&
      field.value_type === 'text' && !field.unit &&
      !field.review_required && !field.heading_issue && field.numeric_eligible !== false && !field.numeric_quality;
  };
  return fields.filter(field => {
    if (field.manual_correction) return true;
    if (![field, ...(field.members || [])].every(isPlainProgramText)) return true;
    const value = field.raw_value ?? field.value, original = originalText.get(field.source_id);
    if (typeof value !== 'string' || !value.trim() || !original) return true;
    return !original.replace(/\r\n?/g, '\n').includes(value.replace(/\r\n?/g, '\n').trim());
  });
}

export function recordAssets(assets = [], recordId) {
  return assets.filter(asset => (asset.scope === 'record' || (!asset.scope && (asset.record_ids || []).length === 1)) && (asset.record_ids || []).includes(recordId));
}

export function reportAssetGroups(assets = []) {
  const groups = new Map();
  assets.forEach(asset => {
    const owners = (asset.record_ids || []).length;
    const scope = asset.scope || (owners > 1 ? 'shared' : owners ? 'record' : 'unresolved');
    if (!['report', 'shared'].includes(scope)) return;
    const key = scope;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(asset);
  });
  return groups;
}

const finite = value => ['number', 'string'].includes(typeof value) && String(value).trim() !== '' && Number.isFinite(Number(value));

export function chartPlan(chart = {}) {
  const series = chart.series || [];
  if (!series.length) return { valid: false, reason: 'empty', series: [] };
  const planned = [];
  for (const item of series) {
    let kind, points;
    if ('pairable' in item) {
      if (!item.pairable || !Array.isArray(item.points) || !item.points.length) return { valid: false, reason: item.pairing_reason || 'missing_axis', series: [] };
      kind = item.x_kind;
      if (!['numeric', 'category'].includes(kind)) return { valid: false, reason: 'missing_axis', series: [] };
      const seen = new Set();
      points = item.points.map((p, index) => {
        const idx = String(p.idx ?? '');
        if (!/^\d+$/.test(idx) || seen.has(idx) || !finite(p.y) || (kind === 'numeric' ? !finite(p.x) : p.x === null || p.x === undefined || p.x === '')) return null;
        seen.add(idx);
        return { idx, x: kind === 'numeric' ? Number(p.x) : index, y: Number(p.y), label: p.x };
      });
      if (points.some(p => !p)) return { valid: false, reason: 'invalid_numeric', series: [] };
    } else {
      // Legacy caches can be used only when both axes are complete and have the same length.
      if (!Array.isArray(item.x) || !Array.isArray(item.y) || !item.y.length || item.x.length !== item.y.length || !item.y.every(finite) || item.x.some(value => value === null || value === undefined || value === '')) return { valid: false, reason: 'cache_index_mismatch', series: [] };
      kind = item.x.every(finite) ? 'numeric' : 'category';
      if (item.x_kind === 'numeric' && kind !== 'numeric') return { valid: false, reason: 'invalid_numeric', series: [] };
      points = item.y.map((y, i) => ({ idx: String(i), x: kind === 'numeric' ? Number(item.x[i]) : i, y: Number(y), label: item.x[i] }));
    }
    planned.push({ ...item, kind, points });
  }
  if (new Set(planned.map(s => s.kind)).size !== 1) return { valid: false, reason: 'mixed_axes', series: [] };
  if (planned[0].kind === 'category' && planned.some(s => JSON.stringify(s.points.map(p => p.label)) !== JSON.stringify(planned[0].points.map(p => p.label)))) return { valid: false, reason: 'missing_category', series: [] };
  return { valid: true, numericX: planned[0].kind === 'numeric', series: planned };
}
