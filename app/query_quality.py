"""Read-only quality scopes. Restricted values are never inferred to match a predicate."""
from collections import Counter,defaultdict
from pathlib import Path
from sqlalchemy import select,func,case,and_,or_
from sqlalchemy.orm import defer
from app.models import QueryFieldValue as Q,Record,Report,Detail,Source
from app.numeric_quality import eligible_sql,eligible,quality_entry,MISSING
from app.catalog_stats import reason_codes,REASONS
from app.config import DATA_DIR
from app.record_corrections import installed, not_hidden

def restricted_sql():
    # Exactly the v4 restricted-value definition; valid nonnumeric text is separate.
    return and_(~Q.value_status.in_(MISSING),or_(Q.value_status!='valid',and_(Q.value_type.in_(['number','range']),~eligible_sql())))

def scope_rows(session,report_type,keys=None,record_query=None):
    statement=select(Q).join(Record,Record.id==Q.record_id).join(Report,Report.id==Record.report_id)
    if installed(session):statement=statement.where(not_hidden())
    if report_type:statement=statement.where(Report.report_type==report_type)
    if keys is not None:statement=statement.where(Q.field_key.in_(keys))
    if record_query is not None:statement=statement.where(Record.id.in_(record_query.order_by(None).correlate(None)))
    return statement

def summary(session,report_type,fields,record_query=None):
    keys=[f['key'] for f in fields];base=scope_rows(session,report_type,keys,record_query)
    totals={key:{'value_count':total,'reliable_numeric_values':int(reliable or 0),'missing_values':int(missing or 0)}
        for key,total,reliable,missing in session.execute(base.with_only_columns(Q.field_key,func.count(Q.id),func.sum(case((eligible_sql(),1),else_=0)),func.sum(case((Q.value_status.in_(MISSING),1),else_=0))).group_by(Q.field_key))}
    sets={name:set() for name in ('values','records','reports')};by_field=defaultdict(lambda:{'records':set(),'reports':set(),'values':set(),'reasons':Counter(),'overlap':0})
    reasons=Counter();overlap=0
    for row,report_id in session.execute(base.add_columns(Report.id).where(restricted_sql())):
        codes=reason_codes(row);reasons.update(codes);overlap+=len(codes)>1
        sets['values'].add(row.id);sets['records'].add(row.record_id);sets['reports'].add(report_id)
        f=by_field[row.field_key];f['values'].add(row.id);f['records'].add(row.record_id);f['reports'].add(report_id);f['reasons'].update(codes);f['overlap']+=len(codes)>1
    result=[]
    for field in fields:
        f=by_field[field['key']]
        result.append({'field_key':field['key'],'label':field['label'],'value_type':field['value_type'],
            **totals.get(field['key'],{'value_count':0,'reliable_numeric_values':0,'missing_values':0}),
            'restricted_values':len(f['values']),'record_count':len(f['records']),'report_count':len(f['reports']),
            'reasons':{c:{'label':REASONS[c],'count':f['reasons'][c]} for c in REASONS if f['reasons'][c]},'multi_reason_values':f['overlap']})
    return {'report_type':report_type or None,'fields':result,'field_keys':keys,'restricted_values':len(sets['values']),
        'record_count':len(sets['records']),'report_count':len(sets['reports']),'reasons':{c:{'label':REASONS[c],'count':reasons[c]} for c in REASONS if reasons[c]},
        'multi_reason_values':overlap,'count_rule':'按规范查询值ID去重；记录和报告分别去重；原因可重叠，不相加推断条件影响。'}

def original_available(report):
    if not report.stored_path:return False
    path=Path(report.stored_path).resolve()
    return path.is_relative_to(DATA_DIR.resolve()) and path.is_file()

def problem_values(session,report_type,keys,record_query,page,page_size):
    base=scope_rows(session,report_type,keys,record_query).where(restricted_sql())
    total=session.scalar(base.with_only_columns(func.count(Q.id)))
    statement=base.with_only_columns(Q,Record,Report,Detail,Source).outerjoin(Detail,and_(Detail.id==Q.detail_id,Detail.record_id==Q.record_id)).outerjoin(Source,and_(Source.report_id==Report.id,Source.id==Q.source_id))
    # Only small identifiers participate in ordering; report JSON never enters filesort.
    statement=statement.order_by(Q.record_id,Q.id).offset((page-1)*page_size).limit(page_size)
    statement=statement.options(defer(Record.payload),defer(Report.document),defer(Report.summaries))
    items=[]
    for row,record,report,detail,source in session.execute(statement):
        entry=quality_entry(row);codes=reason_codes(row)
        items.append({'id':row.id,'field_key':row.field_key,'label':row.label,'report_id':report.id,'file_name':report.file_name,'report_type':report.report_type,
            'record_id':record.id,'sample_no':record.sample_no,'testing_no':record.testing_no,'record_type':record.record_type,
            'detail_id':row.detail_id,'detail_label':detail.label if detail else None,'detail_local_id':detail.local_id if detail else None,
            'detail_association':'confirmed' if detail else 'unconfirmed' if row.detail_id else 'record',
            'context':row.context,'normalized_value':None,'normalized_status':'没有可靠规范数值','normalized_unit':row.unit,
            **entry,'reason_labels':[REASONS[c] for c in sorted(codes)],
            'source_state':'available' if source else 'missing','original_available':original_available(report),
            'location':(source.payload or {}).get('location') if source else entry['location']})
    return {'items':items,'total':total,'page':page,'page_size':page_size}
