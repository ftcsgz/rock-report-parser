"""Manual corrections for query records, separate from parser and source evidence."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import uuid

from fastapi import HTTPException
from sqlalchemy import Numeric, and_, case, cast, exists, func, inspect, select
from sqlalchemy.schema import CreateTable

from app.models import Detail, FieldValue, QueryFieldValue, Record, RecordCorrection as Change, Source, Task
from app.numeric_quality import eligible


HIDDEN = '__deleted__'
IDENTITY = {'sample_no': '样品编号', 'well': '井号', 'stratum': '层位',
            'testing_no': '检测编号', 'record_type': '检测类型'}


def installed(session):
    if 'record_corrections_installed' not in session.info:
        session.info['record_corrections_installed'] = inspect(session.connection()).has_table(Change.__tablename__)
    return session.info['record_corrections_installed']


def ensure_table(session):
    # Inspect and create on the same connection. MySQL may retain even the
    # negative DESCRIBE metadata lock until its read transaction closes.
    with session.get_bind().begin() as conn:
        if not inspect(conn).has_table(Change.__tablename__):
            conn.execute(CreateTable(Change.__table__, if_not_exists=True))
    session.info['record_corrections_installed'] = True


def digest(value):
    value = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    return hashlib.sha256(value.encode()).hexdigest()


def fingerprint(record):
    return digest([record.local_id, record.payload, record.sample_no, record.testing_no,
                   record.well, record.stratum, record.depth, record.record_type])


def source_stamps(session, record, extra_ids=()):
    """Bind manual decisions to the original text and location, including re-used source IDs."""
    payload = record.payload or {}
    bound = set(payload.get('source_ids') or [])
    for group in [payload, *(payload.get('details') or [])]:
        bound.add(group.get('source_id'))
        bound.update(f.get('source_id') for f in group.get('fields') or [])
    ids = bound | set(extra_ids)
    ids.discard(None)
    if not ids:
        return {}, digest({})
    rows = session.execute(select(Source.id,Source.kind,Source.text,Source.payload['location']).where(
        Source.report_id == record.report_id, Source.id.in_(ids)))
    stamps = {key:digest([kind,text,location]) for key,kind,text,location in rows}
    return stamps, digest({k:v for k,v in stamps.items() if k in bound})


def read_changes(session, record_ids):
    result = defaultdict(dict)
    if record_ids and installed(session):
        for row in session.scalars(select(Change).where(Change.record_id.in_(record_ids))):
            result[row.record_id][row.field_key] = row
    return result


def not_hidden():
    return ~exists(select(Change.record_id).where(Change.record_id == Record.id, Change.field_key == HIDDEN))


def corrected_predicate(key, op, value, original, numeric):
    """Choose the manual predicate for edited cells, including empty checks and aliases."""
    base = select(Change.record_id).where(Change.record_id == Record.id, Change.field_key == key)
    if op == 'is_empty':
        return and_(~exists(base), original)
    if numeric:
        numbers = value if op == 'between' else [value]
        nums = [Decimal(str(number)) for number in numbers]
        if op == 'between':
            match = and_(Change.high >= nums[0], Change.low <= nums[1])
        elif op == 'gt':
            match = Change.low > nums[0]
        elif op == 'lt':
            match = Change.high < nums[0]
        else:
            match = and_(Change.low == nums[0], Change.high == nums[0])
    else:
        val = str(value if value is not None else '')
        match = Change.text_value.contains(val, autoescape=True) if op == 'contains' else Change.text_value == val
    return case((exists(base), exists(base.where(match))), else_=original)


def corrected_sort(key, original, numeric=False):
    value = Change.low if numeric else Change.text_value
    override = select(value).where(Change.record_id == Record.id, Change.field_key == key).correlate(Record).scalar_subquery()
    return func.coalesce(override, cast(original,Numeric(65,30)) if numeric else original)


def overlay(items, changes, columns=()):
    """Apply only to response copies. Raw source text and stored record JSON remain immutable."""
    for item in items:
        rows = changes.get(item['id'], {})
        if not rows:
            continue
        for key, change in rows.items():
            if key == HIDDEN:
                continue
            field = change.metadata_snapshot
            value = change.value
            if key in IDENTITY or key == 'depth':
                item[key] = value if key != 'depth' or not isinstance(value, dict) else f"{value['min']}～{value['max']}"
            item.setdefault('values', {})[key] = value
            if 'display_values' in item:
                item['display_values'].pop(key, None)
            for col in columns:
                if col['key'] == key:
                    for alias in col['storage_keys']:
                        if alias == key or sum(alias in c['storage_keys'] for c in columns) == 1:
                            item['values'][alias] = value
            if 'fields' not in item:
                continue
            marker = {'original_value':field['original_value'], 'unit':field.get('unit'),
                      'label':field['label'], 'kind':field['kind']}
            found = False
            def replace(fields):
                nonlocal found
                output = []
                for member in fields:
                    match = member.get('key') == field.get('legacy_key', key) and member.get('source_id') == field.get('source_id')
                    if match:
                        member = dict(member, value=value, unit=field.get('unit'), manual_correction=marker)
                        found = True
                    output.append(member)
                return output
            detail_id = field.get('detail_id')
            if detail_id is None:
                item['fields'] = replace(item.get('fields') or [])
            else:
                details = []
                for index,detail in enumerate(item.get('details') or []):
                    local_id = str(detail.get('id',index))[:128]
                    if local_id == field.get('detail_local_id') or detail_id == detail.get('id'):
                        detail = dict(detail,fields=replace(detail.get('fields') or []))
                    details.append(detail)
                item['details'] = details
            if not found:
                item['fields'] = [*item.get('fields',[]),{'key':key,'label':field['label'],'value':value,
                                  'unit':field.get('unit'),'value_type':field['kind'],'manual_correction':marker}]
    return [item for item in items if HIDDEN not in changes.get(item['id'], {})]


def available_fields(session, record, projected):
    grouped = defaultdict(list)
    targets = Counter()
    if projected:
        for row in session.scalars(select(QueryFieldValue).where(QueryFieldValue.record_id == record.id)):
            grouped[row.field_key].append(row)
            targets[row.legacy_key,row.source_id,row.detail_id] += 1
    result = {}
    for key, label in IDENTITY.items():
        original = getattr(record, key)
        rows = grouped.get(key, [])
        # Distinct aliases may denote multiple original identifiers.
        if len(rows) > 1 or rows and original and rows[0].text_value not in (None, original):
            continue
        value = original or (rows[0].text_value if rows else None)
        result[key] = dict(key=key,label=label,kind='text',unit=None,original_value=value,max_length=255)
        if rows:
            result[key].update(legacy_key=rows[0].legacy_key, source_id=rows[0].source_id,
                               detail_id=rows[0].detail_id)
    if not projected:
        # Unverified historical numeric values keep their existing read-only semantics.
        from app.api import query_catalog
        from app.models import Report
        catalog = query_catalog(session,session.get(Report,record.report_id).report_type,projected=False)
        raw = defaultdict(list)
        for value in session.scalars(select(FieldValue).where(FieldValue.record_id==record.id)):
            raw[value.field_key].append(value)
        for col in catalog:
            rows = [r for alias in col['storage_keys'] for r in raw[alias]]
            if col['key'] in IDENTITY or col.get('catalog_status')!='regular' or len(rows)!=1:
                continue
            row = rows[0]
            if row.value_type not in ('text','date') or row.review_required or not row.text_value:
                continue
            result[col['key']] = dict(key=col['key'],label=col['label'],kind='text',unit=col['unit'],
                date=row.value_type=='date',original_value=row.text_value,max_length=2000,
                legacy_key=row.field_key,source_id=row.source_id,detail_id=row.detail_id)
    for key, rows in grouped.items():
        if key in IDENTITY or len(rows) != 1:
            continue
        row = rows[0]
        if targets[row.legacy_key,row.source_id,row.detail_id] != 1:
            continue
        if row.field_status not in ('canonical','value_issues') or row.value_status != 'valid':
            continue
        if row.value_type in ('number','range'):
            if not eligible(row):
                continue
            # The original is already stored in the vetted display unit. Avoid SQL FLOAT artefacts.
            try:
                value = json.loads(row.text_value) if row.text_value else None
            except (ValueError, TypeError):
                value = None
            if row.value_type == 'range' and (not isinstance(value,dict) or set(value)!={'min','max'}):
                value = {'min':row.range_min, 'max':row.range_max}
            elif row.value_type == 'number' and not isinstance(value,(int,float)):
                value = row.numeric_value
        elif row.value_type in ('date','text') and row.text_value:
            value = row.text_value
        else:
            continue
        result[key] = dict(key=key,label=row.label,kind='text' if row.value_type=='date' else row.value_type,
                           date=row.value_type=='date', unit=row.unit,original_value=value,max_length=2000,
                           legacy_key=row.legacy_key,source_id=row.source_id,detail_id=row.detail_id,
                           source_value=(row.evidence or {}).get('original_value'),
                           source_unit=(row.evidence or {}).get('original_unit'))
    if any(field.get('detail_id') for field in result.values()):
        local_ids = dict(session.execute(select(Detail.id,Detail.local_id).where(Detail.record_id==record.id)).all())
        for field in result.values():
            if field.get('detail_id'):
                field['detail_local_id'] = local_ids.get(field['detail_id'])
    return result


def form(session, record, report, projected, changes):
    fields = available_fields(session, record, projected)
    stamps, record_stamp = source_stamps(session,record,[f.get('source_id') for f in fields.values()])
    for field in fields.values():
        field['source_stamp'] = stamps.get(field['source_id']) if field.get('source_id') else record_stamp
    version = digest([fingerprint(record),fields,sorted((k,v.revision) for k,v in changes.items())])
    return dict(id=record.id,report_id=report.id,file_name=report.file_name,
                sample_no=changes['sample_no'].value if 'sample_no' in changes else record.sample_no,
                version=version,fields=[dict(field,corrected=k in changes,value=changes[k].value if k in changes else field['original_value'])
                                        for k,field in fields.items()])


def decimal_value(value):
    if isinstance(value,bool) or not isinstance(value,(str,float,int)) or len(str(value)) > 100:
        raise HTTPException(422,'请输入有效的十进制数。')
    if not re.fullmatch(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', str(value).strip()):
        raise HTTPException(422,'请输入有效的十进制数。')
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise HTTPException(422,'请输入有效的十进制数。')
    if not number.is_finite() or number.adjusted() >= 35 or number.as_tuple().exponent < -30:
        raise HTTPException(422,'数值须为有限数，且不超过 35 位整数和 30 位小数。')
    return number


def validated(field, value):
    if field['kind'] == 'text':
        if not isinstance(value,str) or not value.strip() or len(value.strip()) > field['max_length']:
            raise HTTPException(422,f"“{field['label']}”须为非空文本，最多 {field['max_length']} 字。")
        value = value.strip()
        if field.get('date'):
            try:
                value=date.fromisoformat(value).isoformat()
            except ValueError:
                raise HTTPException(422,'日期须为有效的年-月-日。')
        return value, value, None, None
    if field['kind']=='range':
        if not isinstance(value,dict) or set(value)!={'min','max'}:
            raise HTTPException(422,'区间须同时提供上下限。')
        low, high = decimal_value(value['min']), decimal_value(value['max'])
        if low > high:
            raise HTTPException(422,'区间下限不能超过上限。')
        rendered = {'min':str(low),'max':str(high)}
        return rendered, json.dumps(rendered), low, high
    number = decimal_value(value)
    return str(number), str(number), number, number


def require_idle(session, report):
    if report.status in ('queued','processing') or session.scalar(select(Task.id).where(
            Task.report_id == report.id, Task.status.in_(('queued','processing'))).limit(1)):
        raise HTTPException(409,'该报告正在处理，请在任务完成后重试。')


def restore(session,record,report,projected,changes,expected):
    require_idle(session,report)
    marker = changes.get(HIDDEN)
    if not marker or marker.revision != expected:
        raise HTTPException(409,'这次删除已被撤销或记录已发生变化，请刷新查询结果。')
    if marker.record_fingerprint != fingerprint(record):
        raise HTTPException(409,'记录来源已变化，无法撤销此次删除。')
    session.delete(marker)
    report.record_count += 1
    session.flush()
    del changes[HIDDEN]
    return {'id':record.id,'version':form(session,record,report,projected,changes)['version']}


def mutate(session, record, report, projected, changes, expected, updates=None):
    require_idle(session,report)
    if HIDDEN in changes:
        raise HTTPException(404,'该检测记录已删除。')
    current = form(session, record, report, projected, changes)
    if current['version'] != expected:
        raise HTTPException(409,'记录已发生变化，请重新打开后再操作。')
    fields = {f['key']:f for f in current['fields']}
    revision = str(uuid.uuid4())
    if updates is None:
        session.add(Change(record_id=record.id,report_id=report.id,field_key=HIDDEN,revision=revision,
                           record_fingerprint=fingerprint(record),metadata_snapshot={'sample_no':record.sample_no,
                           'source_stamp':source_stamps(session,record)[1]}))
        report.record_count = max(0,report.record_count-1)
    else:
        if not updates or len(updates)>len(fields) or updates.keys()-fields.keys():
            raise HTTPException(422,'请求含不可修改的字段，或没有提供修改内容。')
        for key, edit in updates.items():
            field = {k:v for k,v in fields[key].items() if k not in ('value','corrected')}
            existing = changes.get(key)
            if edit is None:
                if existing is None:
                    raise HTTPException(422,'该字段没有人工修正可撤销。')
                session.delete(existing)
                continue
            value, text, low, high = validated(field,edit)
            original = field['original_value']
            same = value == original
            if original is not None and field['kind'] == 'range':
                same = (low,high) == (Decimal(str(original['min'])),Decimal(str(original['max'])))
            elif original is not None and field['kind'] == 'number':
                same = low == Decimal(str(original))
            if same:
                if existing:
                    session.delete(existing)
                continue
            row = existing or Change(record_id=record.id,field_key=key,report_id=report.id)
            row.revision, row.record_fingerprint, row.metadata_snapshot = revision, fingerprint(record), field
            row.value, row.text_value, row.low, row.high = value, text, low, high
            session.add(row)
    session.flush()
    result = read_changes(session, [record.id])[record.id]
    return {'id':record.id,'version':revision if updates is None else form(session,record,report,projected,result)['version']}


def validate_reparse(session, report, changes):
    if not changes:
        return
    by_id = {r.id:r for r in session.scalars(select(Record).where(Record.report_id==report.id))}
    saved = defaultdict(list)
    for change in changes:
        saved[change.record_id].append(change)
    for record_id, rows in saved.items():
        record = by_id.get(record_id)
        if record is None or any(fingerprint(record) != row.record_fingerprint for row in rows):
            raise ValueError('重新解析改变了已人工修改或删除记录的来源，已保留原有记录及人工操作。')
        stamps, record_stamp = source_stamps(session,record,[row.metadata_snapshot.get('source_id') for row in rows])
        for row in rows:
            snapshot = row.metadata_snapshot
            if 'source_stamp' not in snapshot:
                continue
            stamp = stamps.get(snapshot['source_id']) if snapshot.get('source_id') else record_stamp
            if stamp != snapshot['source_stamp']:
                raise ValueError('重新解析改变了已人工处理记录的来源原文或位置，已保留原有记录及人工操作。')
    report.record_count -= sum(row.field_key==HIDDEN for row in changes)
