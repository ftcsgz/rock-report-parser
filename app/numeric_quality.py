"""One positive eligibility contract for SQL, display, export and future aggregates."""
import math
from sqlalchemy import and_,or_,func,select
from app.models import QueryFieldValue as Q,Record,Report

MISSING=('missing_in_source','missing_unconfirmed')
LABELS={'valid':'可靠数值','unit_unresolved':'单位或缩放未确认','parse_issue':'解析或区间异常',
        'header_as_value':'说明行误作值','interpretation_unresolved':'含义未确认',
        'missing_in_source':'原文未填写','missing_unconfirmed':'未保存取值，原文情况未确认'}

def eligible_sql(Value=Q):
    return and_(Value.value_status=='valid',Value.field_status.in_(['canonical','value_issues']),
        or_(and_(Value.value_type=='number',Value.numeric_value.is_not(None)),
            and_(Value.value_type=='range',Value.range_min.is_not(None),Value.range_max.is_not(None),Value.range_min<=Value.range_max)))

def eligible(row):
    if row.value_status!='valid' or row.field_status not in ('canonical','value_issues'):return False
    if row.value_type=='number':return row.numeric_value is not None and math.isfinite(row.numeric_value)
    return row.value_type=='range' and row.range_min is not None and row.range_max is not None and all(map(math.isfinite,(row.range_min,row.range_max))) and row.range_min<=row.range_max

def quality_entry(row):
    evidence=row.evidence or {};status=row.value_status
    if status=='valid' and row.field_status in ('unresolved','misextracted'):status='interpretation_unresolved'
    return {'status':status,'label':LABELS.get(status,'非数值或含义待核对'),'numeric_eligible':eligible(row),
            'raw_name':evidence.get('original_name'),'raw_value':evidence.get('original_value'),
            'raw_unit':evidence.get('original_unit'),'source_id':row.source_id,'origin_id':row.origin_id,
            'detail_id':row.detail_id,'location':evidence.get('location'),'reasons':evidence.get('reasons',[])}

def exclusions(session,request,columns):
    selected={f.field for f in request.filters if f.op in ('eq','gt','lt','between')}
    selected.add(request.sort_by)
    keys=[c['key'] for c in columns if c['value_type'] in ('number','range','numeric') and (c['key'] in selected or selected.intersection(c['storage_keys']))]
    if not keys:return None
    statement=select(func.count(Q.id),func.count(func.distinct(Q.record_id))).join(Record,Record.id==Q.record_id).join(Report,Report.id==Record.report_id).where(Q.field_key.in_(keys),~eligible_sql(),~Q.value_status.in_(MISSING))
    from app.record_corrections import installed,not_hidden
    if installed(session):statement=statement.where(not_hidden())
    if request.report_type:statement=statement.where(Report.report_type==request.report_type)
    values,records=session.execute(statement).one()
    return {'scope':'当前报告类型范围内的所选数值字段（应用数值条件前）','value_count':values,'record_count':records,'field_keys':keys} if values else None
