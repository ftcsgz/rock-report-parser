export const normalize = value => String(value ?? '').normalize('NFKC').replace(/\s+/g,'').toLocaleLowerCase();
export const contextText = field => [...new Set([...(field.report_types || []),...(field.context || '').split('|')].filter(Boolean))].join(' / ');
export function matchFields(definitions, term, review) {
  const word=normalize(term);
  return definitions.filter(f=>(review || f.catalog_status!=='candidate') && normalize([f.label,f.unit,f.key,...(f.aliases||[]),...(f.storage_keys||[]),contextText(f)].join(' ')).includes(word));
}
export function reconcileConditions(conditions,definitions) {
  const kept=[],removed=[];
  for(const condition of conditions) {
    const field=definitions.find(f=>f.key===condition.field);
    if(field && (!field.supported_ops || field.supported_ops.includes(condition.op))) kept.push(condition);
    else removed.push(condition);
  }
  return {kept,removed};
}
