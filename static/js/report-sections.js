// Arrange existing record content by its actual document position. No stored facts change.
import { extractedFields, fieldPresentation, fieldDisplayable } from './report-fields.js?v=report-workspace-1';
import { groupDetails, recordAssets, identityRows, contentFieldsToRender } from './detail-content.js?v=report-workspace-1';

const clean = value => String(value ?? '').trim();
const compact = value => clean(value).normalize('NFKC').replace(/\s+/g, '');
const identities = new Set(['well', 'stratum', 'sample_no', 'testing_no', 'depth']);
const proseRoles = new Set(['narrative', 'conclusion', 'symbol', 'method', 'other']);
const indexCache = new WeakMap();

function documentIndex(data) {
  const document = data.document || data;
  if (indexCache.has(document)) return indexCache.get(document);
  const blocks = document.blocks || [], byId = new Map(), positions = new Map(), headings = [];
  blocks.forEach((block, index) => { byId.set(block.id, block); positions.set(block.id, index); });
  const addHeading = (block, title, bodyText = '') => {
    if (!title || headings.some(item => item.sourceId === block.id)) return;
    headings.push({ sourceId: block.id, title, position: positions.get(block.id), bodyText });
  };
  const numbered = value => /^(?:[（(]?[一二三四五六七八九十]+[)）、.．]\s*|[0-9]{1,2}(?:\.[0-9]{1,2})*[、.．]?\s*)(?=[\u4e00-\u9fff])/.test(value);
  const headingParts = value => {
    const match = value.match(/^([^。；;]+)([。；;])([\s\S]*)$/);
    return match && match[1].length <= 65 ? [match[1], match[3].trim()] : [value, ''];
  };
  for (const block of blocks) {
    if (block.kind !== 'paragraph' || block.parent_id) continue;
    const value = clean(block.text);
    if (!value || value.length > 160) continue;
    if (numbered(value) && !/^[0-9]{4}年/.test(value)) {
      const [title, body] = headingParts(value);
      if (title.length <= 80) addHeading(block, title, body);
    } else if (value.length <= 80 && /(?:报告(?:[（(]续页[)）])?|成果表|显微分析)$/.test(value)) addHeading(block, value);
  }
  // One spanning cell is a real table-internal heading, unlike a column label.
  for (const table of blocks.filter(block => block.kind === 'table')) {
    for (const row of table.rows || []) {
      if (row.length !== 1) continue;
      const cell = byId.get(row[0].id) || row[0], value = clean(cell.text);
      if (!value || value.length > 80 || /[。；;]/.test(value)) continue;
      if (numbered(value) || (/[\u4e00-\u9fff]/.test(value) && !/[0-9]/.test(value) && (!/[:：]/.test(value) || /[:：]$/.test(value)))) addHeading(cell, value);
    }
  }
  // Explicit sample headings already retained by the parser are also original text.
  for (const group of data.content_groups || document.content_groups || []) {
    for (const id of group.source_ids || []) {
      const block = byId.get(id), title = clean(group.title);
      if (block && ['paragraph', 'cell'].includes(block.kind) && title.length <= 140 && compact(block.text) === compact(title) && !group.field_refs?.length && !group.asset_ids?.length && !group.detail_ids?.length) addHeading(block, title);
    }
  }
  headings.sort((a, b) => a.position - b.position);
  const headingById = new Map(headings.map(heading => [heading.sourceId, heading]));
  const rootOf = id => {
    const seen = new Set();
    let block = byId.get(id);
    while (block?.parent_id && byId.has(block.parent_id) && !seen.has(block.parent_id)) { seen.add(block.id); block = byId.get(block.parent_id); }
    return block?.id || id;
  };
  const value = { blocks, byId, positions, headings, headingById, rootOf };
  indexCache.set(document, value);
  return value;
}

function nearestHeading(index, position) {
  let low = 0, high = index.headings.length - 1, found = null;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (index.headings[middle].position <= position) { found = index.headings[middle]; low = middle + 1; }
    else high = middle - 1;
  }
  return found;
}

// A literal measurement already present in a rendered conclusion paragraph does not
// need a second, generated table. Keep actual source tables and independent
// calculated or uncertain values visible; this never removes stored query values.
function repeatedConclusionMeasurement(field, conclusions) {
  const programMethods = new Set(['rule', '规则提取']);
  const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return [field, ...(field.members || [])].every(member => {
    if (![member.method || 'rule', ...(member.methods || [])].every(method => programMethods.has(method)) ||
        !['number', 'range'].includes(member.value_type) || member.review_required || member.heading_issue ||
        member.numeric_eligible === false || member.numeric_quality || member.detail_id) return false;
    const original = conclusions.get(member.source_id), shown = fieldPresentation(member);
    const name = compact(shown.label), value = compact(shown.value), unit = compact(member.unit);
    if (!original || !name || !value) return false;
    // Match the original name, exact value lexeme (including trailing zeros), and
    // supplied unit together. Do not infer equivalence from a matching number alone.
    const literal = new RegExp(`${escape(name)}[:：=＝]*${escape(value)}${escape(unit)}(?![\\d.])`);
    return literal.test(compact(original));
  });
}

export function recordSections(record = {}, data = {}) {
  const index = documentIndex(data), events = [], prose = [], proseSeen = new Set(), conclusionSources = new Set();
  let sequence = 0;
  const positionOf = id => index.positions.get(id) ?? Number.MAX_SAFE_INTEGER;
  const add = (kind, id, value, fallbackTitle) => events.push({ kind, sourceId: id, position: positionOf(id), sequence: sequence++, fallbackTitle, ...value });

  for (const group of record.content_groups || []) {
    if (group.scope && group.scope !== 'record') continue;
    if (group.record_id && group.record_id !== record.id) continue;
    if (!proseRoles.has(group.role)) continue;
    for (const id of group.source_ids || []) {
      const block = index.byId.get(id), original = clean(block?.text);
      if (group.role === 'conclusion' && block?.kind === 'paragraph' && !block.parent_id) conclusionSources.add(id);
      // A shared table may contain several samples: never copy its complete text.
      if (!original || block.kind === 'table' || proseSeen.has(id)) continue;
      proseSeen.add(id);
      const heading = index.headingById.get(id), value = heading ? heading.bodyText : original;
      if (value) prose.push({ sourceId: id, text: value });
    }
  }
  const conclusions = new Map(prose.filter(fragment => conclusionSources.has(fragment.sourceId)).map(fragment => [fragment.sourceId, fragment.text]));
  const extracted = extractedFields(record).filter(fieldDisplayable), visible = contentFieldsToRender(extracted, prose)
    .filter(field => field.manual_correction || !repeatedConclusionMeasurement(field, conclusions));
  const fields = [...visible.filter(field => !identities.has(field.key)), ...identityRows(visible.filter(field => identities.has(field.key)))];
  const detailGroups = groupDetails(record.details || []).filter(group => group.details.some(detail => (detail.fields || []).some(fieldDisplayable)));
  const detailMembers = new Set(detailGroups.flatMap(group => group.details.flatMap(detail => (detail.fields || []).map(field => JSON.stringify([field.key, field.source_id, field.raw_name, field.raw_value, field.unit, field.value_type])))));
  const buckets = new Map(), exactSeen = new Set();
  for (const field of fields) {
    const signature = JSON.stringify([field.key, field.source_id, field.raw_name, field.raw_value, field.unit, field.value_type]);
    if (detailMembers.has(signature)) continue;
    const exact = JSON.stringify([signature, field.method, field.review_required, field.numeric_eligible, field.numeric_quality]);
    if (exactSeen.has(exact)) continue;
    exactSeen.add(exact);
    const position = positionOf(field.source_id), heading = nearestHeading(index, position);
    const container = index.rootOf(field.source_id), key = `${heading?.sourceId || 'untitled'}|${container}`;
    if (!buckets.has(key)) buckets.set(key, { fields: [], sourceId: field.source_id });
    const bucket = buckets.get(key);
    bucket.fields.push(field);
    if (position < positionOf(bucket.sourceId)) bucket.sourceId = field.source_id;
  }
  for (const bucket of buckets.values()) {
    bucket.fields.sort((a, b) => positionOf(a.source_id) - positionOf(b.source_id));
    add('fields', bucket.sourceId, { fields: bucket.fields });
  }
  for (const group of detailGroups) {
    const source = group.details.reduce((best, detail) => positionOf(detail.row_source_id || detail.source_id) < positionOf(best) ? detail.row_source_id || detail.source_id : best, group.details[0]?.row_source_id || group.details[0]?.source_id);
    add('details', source, { group }, group.title);
  }
  for (const fragment of prose) add('text', fragment.sourceId, { text: fragment.text });
  for (const asset of recordAssets(data.assets || record.assets || [], record.id)) add('assets', asset.source_id || asset.parent_source_id, { assets: [asset] });
  events.sort((a, b) => a.position - b.position || a.sequence - b.sequence);

  const sections = [], sectionById = new Map();
  for (const event of events) {
    const heading = event.position === Number.MAX_SAFE_INTEGER ? null : nearestHeading(index, event.position);
    const id = heading ? `section:${heading.sourceId}` : `section:unheaded:${index.rootOf(event.sourceId || '') || 'record'}`;
    if (!sectionById.has(id)) {
      const originalFallback = index.blocks.find(block => clean(block.text) === clean(event.fallbackTitle));
      const section = { id, title: heading?.title || (originalFallback && event.fallbackTitle) || record.record_type || '报告内容', position: heading?.position ?? event.position, items: [] };
      sectionById.set(id, section); sections.push(section);
    }
    const section = sectionById.get(id), previous = section.items.at(-1);
    // Consecutive photos/curves share a gallery, but cannot jump across original text/tables.
    if (event.kind === 'assets' && previous?.kind === 'assets') previous.assets.push(...event.assets);
    else { const { fallbackTitle, sequence: unused, ...item } = event; section.items.push(item); }
  }
  return sections;
}
