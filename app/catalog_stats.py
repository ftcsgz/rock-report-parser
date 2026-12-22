"""One scoped catalogue/value counting contract. No semantic field merging."""
from collections import Counter,defaultdict
import copy,re
from sqlalchemy import select,func
from app.models import FieldDefinition,FieldValue,QueryFieldValue as Q,Record,Report,AppMeta
from app.numeric_quality import eligible,MISSING
from app.parsing.fields import DEFINITIONS
from app.models import RecordCorrection
from app.record_corrections import HIDDEN, installed, not_hidden

_cache={}
REASONS={'unit':'单位或缩放问题','parse':'解析或区间问题','meaning':'含义未确认','header':'说明行误作值','other':'其他限制'}


def invalidate_statistics():
    """Drop this process's catalogue counts after an active report is removed."""
    _cache.clear()

def numeric_candidate(row,original_type):
    if row.value_type=='text' and row.value_status=='valid':return False
    return row.value_type in ('number','range') or original_type in ('number','range') or (
        row.value_status=='parse_issue' and original_type!='date' and bool(re.search(r'\d',str((row.evidence or {}).get('original_value') or ''))))

def reason_codes(row):
    reasons='；'.join((row.evidence or {}).get('reasons',[]));codes=set()
    if row.value_status=='unit_unresolved' or re.search('单位.*(?:缺失|不符|尚未|没有)|缩放|量纲',reasons):codes.add('unit')
    if row.value_status=='parse_issue' or re.search('数字间空白|数值非有限|区间倒置|数值格式无法|日期不合法',reasons):codes.add('parse')
    if row.value_status=='interpretation_unresolved' or row.field_status in ('unresolved','misextracted'):codes.add('meaning')
    if row.value_status=='header_as_value':codes.add('header')
    return codes or {'other'}

def statistics(session,catalog,report_type=''):
    # A report with no extracted fields does not change the field projection's
    # signature. Include report membership so deletion/re-upload cannot reuse
    # stale counts, including caches in another running application process.
    reports=tuple(session.execute(select(Report.id,Report.report_type).order_by(Report.id)).all())
    hidden = tuple(session.scalars(select(RecordCorrection.record_id).where(RecordCorrection.field_key==HIDDEN)
                                   .order_by(RecordCorrection.record_id))) if installed(session) else ()
    signature=session.get(AppMeta,'field_quality_signature');key=(signature.value if signature else '',reports,report_type,hidden)
    if key in _cache:return copy.deepcopy(_cache[key])
    statement=select(Q,FieldValue.value_type,Report.id).join(Record,Record.id==Q.record_id).join(Report,Report.id==Record.report_id).outerjoin(FieldValue,FieldValue.id==Q.origin_id)
    if hidden:statement=statement.where(not_hidden())
    if report_type:statement=statement.where(Report.report_type==report_type)
    counts=Counter();reasons=Counter();combinations=Counter();status=Counter();fields=defaultdict(Counter)
    affected={name:set() for name in ('reports','records','fields','origins')};numeric_affected={name:set() for name in ('reports','records','fields')}
    mapping=defaultdict(set)
    for row,original_type,report_id in session.execute(statement):
        counts['projection_values']+=1;status[row.value_status]+=1;mapping[row.legacy_key].add(row.field_key)
        f=fields[row.field_key];f['values']+=1;f['detail_values']+=bool(row.detail_id)
        missing=row.value_status in MISSING;candidate=numeric_candidate(row,original_type)
        restricted=not missing and (row.value_status!='valid' or row.value_type in ('number','range') and not eligible(row))
        counts['missing_values']+=missing;counts['numeric_candidates']+=candidate and not missing
        counts['reliable_numeric_values']+=eligible(row)
        f['reliable_numeric_values']+=eligible(row)
        if restricted:
            counts['restricted_values']+=1;f['restricted_values']+=1
            codes=reason_codes(row);reasons.update(codes);combinations['+'.join(sorted(codes))]+=1
            for name,value in [('reports',report_id),('records',row.record_id),('fields',row.field_key),('origins',row.origin_id)]:affected[name].add(value)
            if candidate:
                counts['restricted_numeric_candidates']+=1
                for name,value in [('reports',report_id),('records',row.record_id),('fields',row.field_key)]:numeric_affected[name].add(value)
    referenced=select(FieldValue.field_key).join(Record,Record.id==FieldValue.record_id).join(Report,Report.id==Record.report_id)
    if hidden:referenced=referenced.where(not_hidden())
    if report_type:referenced=referenced.where(Report.report_type==report_type)
    referenced_count=session.scalar(select(func.count()).select_from(referenced.distinct().subquery()))
    definition_keys=set(session.scalars(select(FieldDefinition.key)));all_definitions=len(definition_keys)
    legacy_mapping={k:v for k,v in mapping.items() if k in definition_keys}
    supplemental_mapping={k:v for k,v in mapping.items() if k not in definition_keys}
    business=[f for f in catalog if not f.get('search_only')];regular=[f for f in business if f['catalog_status']=='regular']
    field_status=Counter(f['field_status'] for f in business)
    summary={'raw_definitions_global':all_definitions,'referenced_definitions':referenced_count,
        'unreferenced_definitions_global':all_definitions-referenced_count if not report_type else None,
        'canonical_fields_with_values':len(fields),'business_options':len(business),
        'metadata_only_options':sum(f['key'] not in fields for f in business),
        'default_options':len(regular),'search_entries':sum(bool(f.get('search_only')) for f in catalog),
        'candidate_options':len(business)-len(regular),'field_status_counts':dict(field_status),
        'options_with_restricted_values':sum(bool(fields[f['key']]['restricted_values']) for f in business),
        'default_options_with_restricted_values':sum(bool(fields[f['key']]['restricted_values']) for f in regular),
        'legacy_keys':len(legacy_mapping),'mapping_edges':sum(map(len,legacy_mapping.values())),
        'split_legacy_keys':sum(len(v)>1 for v in legacy_mapping.values()),
        'renamed_mapping_edges':sum(old!=new for old,targets in legacy_mapping.items() for new in targets),
        'supplemental_keys':len(supplemental_mapping),'supplemental_mapping_edges':sum(map(len,supplemental_mapping.values())),
        'alias_entries':sum(len(f.get('aliases',[])) for f in business)}
    denominator=counts['numeric_candidates']
    result={'scope':{'report_type':report_type or None,'values':'规范查询表行，包含有依据的补回项；非原始字段值行','definitions':'定义总数为全库；引用数按所选报告类型'},
        'catalog':summary,'values':dict(counts),'value_status_counts':dict(status),
        'reason_counts':{code:{'label':REASONS[code],'count':reasons[code]} for code in REASONS},
        'reason_combinations':dict(combinations),'multi_reason_values':sum(v for k,v in combinations.items() if '+' in k),
        'affected':{k:len(v) for k,v in affected.items()},'numeric_affected':{k:len(v) for k,v in numeric_affected.items()},
        'restricted_numeric_ratio':counts['restricted_numeric_candidates']/denominator if denominator else None,
        'ratio_scope':'分母：非缺失数值/区间候选（规范数值类型、尚未可靠规范的原始数值、非日期数字解析失败），已明确规范为文本的编号/序号不计；分子：其中受限值。非数值说明行异常另计。',
        'field_counts':{k:dict(v) for k,v in fields.items()},'legacy_mapping':{k:sorted(v) for k,v in legacy_mapping.items()},'supplemental_mapping':{k:sorted(v) for k,v in supplemental_mapping.items()}}
    if len(_cache)>=64:_cache.clear()
    _cache[key]=copy.deepcopy(result)
    return result

def enrich_catalog(catalog,stats):
    common={'sample_no','well','stratum','depth','testing_no','record_type'}
    conditions={'acid_condition','injection_pv'}
    for field in catalog:
        values=stats['field_counts'].get(field['key'],{});field.update(restricted_value_count=values.get('restricted_values',0),reliable_numeric_count=values.get('reliable_numeric_values',0))
        if field.get('search_only'):field.setdefault('group','search')
        elif field['key'] in common:field['group']='common'
        elif field['key'] in conditions:field['group']='conditions'
        elif values.get('detail_values')==values.get('values') and values.get('values'):field['group']='details'
        elif field['key'] in DEFINITIONS:field['group']='metrics'
        else:field['group']='other'
        field['group_basis']='全文入口/通用元数据/明确语义映射/实际明细归属；无法确定用途的项列其他'
        field['quality_label']='疑似误提取' if field['field_status']=='misextracted' else '含义待核对' if field['field_status']=='unresolved' else '可用，部分值受限' if field['restricted_value_count'] else '可用，含非数值取值' if field['field_status']=='value_issues' else '可用，未发现值限制'
        field['common_priority']=field['group']=='common' or field['key'] in ('true_density','apparent_density','gas_permeability','lithology')
    return catalog
