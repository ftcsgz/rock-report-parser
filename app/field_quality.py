"""Evidence-aware, rebuildable field projection. Never changes original fields or values."""
from __future__ import annotations
import gzip, hashlib, json, math, re, threading
from datetime import date
from zipfile import BadZipFile
from collections import Counter, defaultdict
from pathlib import Path
from sqlalchemy import BINARY, and_, case, cast, delete, exists, func, inspect, or_, select
from app.config import ROOT,DATA_DIR
from app.numeric_quality import eligible,quality_entry
from app.measurement_display import converted_expression, source_display
from app.field_catalog import unit_only_depth_sql
from app.query_visibility import visible_field
from app.models import AppMeta, FieldDefinition, FieldValue, QueryFieldValue, Record, Report, Source
from app.parsing.fields import DEFINITIONS
from app.parsing.sections import implicit_measurement
from app.parsing.table_segments import horizontal_pairs, label_row, matrix_header
from app.parsing.headings import clean, heading_issue, is_header_row, transposed_properties,measurement_pair
from app.field_units import split_heading, unit_info, unit_token
from app.field_evidence import read_original,compact as evidence_compact
from app import pdf_evidence

VERSION='numeric-quality-v3.5-source-fidelity'
COMMON={'sample_no':'样品编号','well':'井号','stratum':'层位','depth':'深度','testing_no':'检测编号','record_type':'检测类型'}
NUMBER=re.compile(r'^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$')
_lock=threading.RLock()
_base_cache=None

def signature(session):
    stats=session.execute(select(func.count(FieldValue.id),func.max(FieldValue.id),func.sum(FieldValue.id),func.sum(func.crc32(func.concat_ws('|',FieldValue.raw_value,FieldValue.unit,FieldValue.value_type,FieldValue.numeric_value,FieldValue.range_min,FieldValue.range_max))))).one()
    defs=session.execute(select(func.count(FieldDefinition.key),func.sum(func.crc32(func.concat_ws('|',FieldDefinition.key,FieldDefinition.label,FieldDefinition.value_type,FieldDefinition.unit))))).one()
    records=session.execute(select(func.count(Record.id),func.sum(func.crc32(func.concat_ws('|',Record.id,Record.record_type,Record.well,Record.stratum))))).one()
    return VERSION+':'+str(tuple(stats))+str(tuple(defs))+str(tuple(records))

def cached_inputs():
    global _base_cache
    if _base_cache is not None:return {'evidence':dict(_base_cache['evidence']),'tables':_base_cache['tables']}
    path=DATA_DIR/'field-quality-v2/inputs.json.gz'
    if not path.exists():return {'evidence':{},'tables':{}}
    with gzip.open(path,'rt',encoding='utf-8') as stream:
        data=json.load(stream)
    _base_cache={'evidence':data['evidence'],'tables':data['tables']}
    return {'evidence':dict(data['evidence']),'tables':data['tables']}

def current_inputs(session,ids=None):
    records={row.id:dict(row._mapping) for row in session.execute(select(Record.id,Record.report_id,Record.record_type,Record.sample_no,Record.well,Record.stratum))}
    reports={row.id:dict(row._mapping) for row in session.execute(select(Report.id,Report.report_type,Report.file_name,Report.stored_path,Report.file_hash,Report.document['conversion'].label('conversion')))}
    definitions={row.key:dict(row._mapping) for row in session.execute(select(FieldDefinition.__table__))}
    statement=select(FieldValue.__table__)
    if ids is not None:statement=statement.where(FieldValue.id.in_(ids))
    values=[dict(row) for row in session.execute(statement).mappings()]
    cached=cached_inputs()
    paragraphs={}
    pdf_reports={report_id for report_id,report in reports.items()
                 if str(report.get('stored_path') or '').lower().endswith('.pdf')}
    for report_id in {records[value['record_id']]['report_id'] for value in values}:
        # A reader fix (e.g. Symbol μ) must not keep using the historical w:t-only
        # table cache. Re-read the affected source and compare current evidence.
        prefix=report_id+'|'
        cached['tables']={k:v for k,v in cached['tables'].items() if not k.startswith(prefix)}
        cached['evidence']={k:v for k,v in cached['evidence'].items() if not k.startswith(prefix)}
        report=reports[report_id]
        try:
            original=read_original(report['stored_path'],report['conversion'])
            if original['provenance']['original_sha256']!=report['file_hash']:continue
            for (part,number),rows in original['tables'].items():cached['tables'][f'{report_id}|{part}|{number}']=rows
            paragraphs[report_id]=original['paragraphs']
        except (OSError,ValueError,KeyError,BadZipFile):pass
    sources=select(Source.report_id,Source.id,Source.text,Source.payload['location'].label('location'))
    if ids is not None:sources=sources.where(Source.report_id.in_({records[v['record_id']]['report_id'] for v in values}))
    for row in session.execute(sources):
        key=row.report_id+'|'+row.id
        prior=cached['evidence'].get(key)
        if row.report_id in pdf_reports:
            loc=row.location or {}
            ref=f"{row.report_id}|{pdf_evidence.page_part(loc.get('page'))}|{loc.get('table')}"
            cell=pdf_evidence.matching_cell(cached['tables'].get(ref,[]),loc,row.text)
            cached['evidence'][key]={'status':'original_cell_match' if cell else 'stored_source_only',
                'text':row.text,'location':loc,'table_ref':ref if cell else None,
                'pdf_measurement':cell.get('measurement') if cell else None}
        elif not prior or prior['text']!=row.text:
            loc=row.location or {}
            ref=f"{row.report_id}|{loc.get('part','word/document.xml')}|{loc.get('table')}"
            table=cached['tables'].get(ref,[])
            original_cell=at_column(table[loc['row']-1],loc['column']) if loc.get('row') and loc.get('column') and loc['row']<=len(table) else None
            status='original_cell_match' if original_cell and clean(original_cell['text'])==clean(row.text) else 'stored_source_only'
            if not original_cell and evidence_compact(row.text) in paragraphs.get(row.report_id,set()):status='original_paragraph_match'
            cached['evidence'][key]={'status':status,'text':row.text,'location':loc,'table_ref':ref}
    return values,records,reports,definitions,cached

def at_column(row,column):
    return next((cell for cell in row if cell['column']<=column<cell['column']+cell.get('colspan',1)),None)

def unit_row(row):
    texts=[clean(c['text']) for c in row if c['text'].strip()]
    hits=sum(not unit_info(t.strip('()'))[0].startswith('unknown:') or bool(re.match(r'^(?:[×x]?10[-^]|[×x]10)',t)) for t in texts)
    return len(texts)>=2 and hits>=max(2,len(texts)//2) and not any(re.search(r'[\u4e00-\u9fff]',t) for t in texts)

def header_candidate(rows,location):
    target_row=location.get('row',0);column=location.get('column',0)
    if not target_row or not column:return None
    for row in reversed(rows[:target_row-1]):
        if not is_header_row(row) or unit_row(row) or len([c for c in row if not heading_issue(c['text'])])<3:continue
        if not any(re.search('编号|倍数|压力|密度|孔隙度|饱和度|渗透率|温度|序号|时间|流速|长度|直径',clean(c['text'])) for c in row):continue
        cell=at_column(row,column)
        if not cell or not clean(cell['text']) or heading_issue(cell['text']):continue
        name=clean(cell['text'])
        if len(name)<=40 and not re.search(r'橙黄|橙红|暗棕|不发光|[:：]',name):return cell
    return None

def context_token(rows):
    return ' / '.join('|'.join(clean(c['text']) for c in row)
                      for row in rows if not unit_row(row))[:350]


def _table_sections(rows):
    """Map each source row to its local heading band in a single pass."""
    bands = {}
    header = []
    reading = False
    first = None
    for index, row in enumerate(rows, 1):
        if unit_row(row):
            if reading:
                header = []
            if header:
                header.append(row)
            reading = False
        elif label_row(row) or matrix_header(row):
            if reading:
                header = []
            if not header:
                first = index
            header.append(row)
            reading = False
        else:
            if not reading:
                band = (first, header, context_token(header)) if header else (None, [], '')
            # A summary with horizontal name/value pairs overrides the earlier
            # column layout. Only adjacent labels can verify these values.
            bands[index] = (None, [], '') if horizontal_pairs(row) else band
            reading = True
    return bands


def _local_headers(cache, ref, rows, location):
    row = location.get('row')
    column = location.get('column')
    if not rows or not row or not column or not 1 <= row <= len(rows):
        return [], '', [], []
    sections = cache.setdefault('_sections', {})
    if ref not in sections:
        sections[ref] = _table_sections(rows)
        cache.setdefault('_multi_section', {})[ref] = len({
            first for first, _, _ in sections[ref].values() if first is not None}) > 1
    first, band, context = sections[ref].get(row, (None, [], ''))
    columns = cache.setdefault('_header_columns', {})
    key = (ref, first, column)
    if key not in columns:
        labels, units = [], []
        for line in band:
            cell = at_column(line, column)
            if not cell or not clean(cell['text']):
                continue
            token = clean(cell['text']).strip('()')
            if unit_row(line) or (labels and not unit_info(token)[0].startswith('unknown:')):
                if (not unit_info(token)[0].startswith('unknown:')
                        or re.search(r'10[-^]|[×x]10|mPa|MPa|g/cm', token)):
                    units.append(token)
            elif not heading_issue(cell['text']) and cell['text'] not in labels:
                labels.append(cell['text'])
        columns[key] = (labels, units)
    return band, context, *columns[key]


def _same_row_heading(rows, location):
    """A label and its value may be adjacent, including a merged statistic heading."""
    row, column = location.get('row'), location.get('column')
    if not column or not row or not 1 <= row <= len(rows):
        return []
    left = [c for c in rows[row-1] if c['column'] < column]
    if not left or heading_issue(left[-1]['text']):
        return []
    title = left[-1]['text']
    if clean(title) in {'最小值', '最大值', '平均值', '中位数', '标准差'} and len(left) >= 2:
        group = left[-2]
        index = row - 1
        while index > 0 and group and group.get('vertical_merge') == 'continue':
            index -= 1
            group = at_column(rows[index], group['column'])
        if group and not heading_issue(group['text']) and (
                index == row-1 or group.get('vertical_merge') == 'restart'):
            return [group['text'], title]
    return [title]


def _heading_matches(original, labels):
    """Match exact local names. A label elsewhere in a table is not evidence."""
    if not labels:
        return False
    actual = clean(split_heading(original)[0])
    if actual == clean(split_heading(labels[-1])[0]):
        return True
    return any(actual == clean(split_heading(sep.join(labels))[0]) for sep in ('', ' / '))


def _inline_heading(text, original, label, raw):
    if any(clean(k) + ':' in clean(text) for k in (original, label)):
        return True
    pair = measurement_pair(text) or implicit_measurement(text)
    return bool(pair and clean(pair[0]) == clean(split_heading(original)[0])
                and pair[1] == str(raw).strip())


def _declared_units(labels):
    for title in labels:
        _, unit = split_heading(title)
        if unit:
            yield unit
            continue
        # An unfamiliar mass per volume is still a dimensional quantity.
        # Preserve the printed unit without inferring a conversion or meaning.
        suffix = re.search(r'[(,]((?:[µμmk]?g)/(?:[cm]?m\^?3|m?L))\)?$', clean(title))
        if suffix:
            yield suffix[1]


def _conflicting_units(units):
    return len({unit_info(unit) for unit in units if unit}) > 1


def normalize_one(value,record,report,definition,cache):
    evidence=cache['evidence'].get(record['report_id']+'|'+str(value['source_id']),{})
    location=evidence.get('location') or {};rows=cache['tables'].get(evidence.get('table_ref'),[])
    table_ref=evidence.get('table_ref')
    band,header_context,headings,unit_lines=_local_headers(cache,table_ref,rows,location)
    original_name=value.get('raw_name') or definition['label'];raw=value.get('raw_value')
    if raw is None and value.get('text_value') is not None:raw=value['text_value']
    label,unit=split_heading(original_name,value.get('unit') or '')
    reasons=[];correction=None;kind='canonical';value_status='valid'
    issue=heading_issue(label)
    suspicious=issue or len(label)>40 or bool(re.search('发光颜色.*[/]|橙黄|橙红|暗棕|不发光',label))
    assignment=measurement_pair(raw) if raw is not None else None
    if assignment and evidence.get('status','').startswith('original_'):
        label=assignment[0];raw=assignment[1];correction='原单元格内的参数=数值拆分';unit=assignment[2] or ''
    elif suspicious and rows:
        # Transposed cards: the immediately preceding cell is an explicit local label.
        row=rows[location['row']-1] if location.get('row',0)<=len(rows) else []
        left=[c for c in row if c['column']<location.get('column',0)]
        local=left[-1] if left else None
        if local and clean(local['text']) and re.search(r'[\u4e00-\u9fff]',local['text']) and not heading_issue(local['text']) and len(clean(local['text']))<=25 and not re.search(r'[:：]|橙黄|橙红|不发光',local['text']):
            label,unit=split_heading(local['text'],unit);correction='按原表同一行相邻标签纠正'
        else:
            header=header_candidate(band,dict(location,row=len(band)+1))
            if header:
                label,unit=split_heading(header['text'],unit);correction='按原表同列最近表头纠正'
    issue=heading_issue(label)
    if issue:
        kind='misextracted';reasons.append(issue)
    if not evidence.get('status','').startswith('original_'):
        reasons.append('尚未与原始文件核验');kind='unresolved' if kind=='canonical' else kind
    # Prefer a matching row label over earlier column headings, especially
    # when a statistics row follows a distribution matrix in the same table.
    inline=_inline_heading(evidence.get('text'),original_name,label,raw)
    adjacent=_same_row_heading(rows,location)
    nearby=_heading_matches(original_name,adjacent)
    column_match=_heading_matches(original_name,headings)
    local=adjacent if nearby else headings if column_match else []
    unit_conflict=False
    if local and not inline and 'pdf_measurement' not in evidence:
        declared=list(_declared_units(local))
        if not nearby:declared.extend(unit_lines)
        if declared and not unit:
            unit=declared[-1]
            if unit_info(unit)[0].startswith('unknown:'):
                reasons.append('原表单位行含缩放或未解释的量纲，保留原式，未猜测比例')
        unit_conflict=_conflicting_units([*declared,unit,value.get('unit')])
        # A single layout may carry explicit row-level units in stored fields.
        # In mixed layouts those units must not leak across section boundaries.
        mixed=cache.get('_multi_section', {}).get(table_ref, False)
        if (unit and not declared and (mixed or split_heading(original_name)[1])
                and not unit_token(raw).endswith(unit_token(unit))):
            right=at_column(rows[location['row']-1],location['column']+1)
            unit_conflict=not (nearby and right and unit_info(clean(right['text']))==unit_info(unit))
    if rows and 1 <= (location.get('row') or 0) <= len(rows) and unit_row(rows[location['row']-1]):
        value_status='header_as_value';reasons.append('单位/符号说明行被当成实验值')
    # Exact vocabulary aliases only. Different metrics keep different keys.
    fixed=None
    for key,(name,aliases) in DEFINITIONS.items():
        if clean(label) in {clean(name),*(clean(a) for a in aliases)}:fixed=key;label=name;break
    if value['field_key'] in COMMON and not fixed:fixed=value['field_key'];label=COMMON[fixed]
    if fixed in COMMON and kind=='unresolved':kind='canonical'
    word_cell=bool(rows and location.get('column') and location.get('row') and 'pdf_measurement' not in evidence)
    needs_heading=not fixed or (word_cell and value.get('value_type') in ('number','range'))
    if (needs_heading and kind=='canonical' and not correction and not inline and not local):
        kind='unresolved';reasons.append('原值已定位，但所在表段的对应列或相邻名称尚未确认')
    if label.endswith(('，',',','、')) or label.count('(')!=label.count(')') or '原文下行未注明含义' in label:
        kind='unresolved';reasons.append('表头层级不完整或原文含义未说明')
    if len(label)>80:kind='misextracted';reasons.append('仍含描述段落')
    dim,standard,factor=unit_info(unit)
    expected={'true_density':'density','apparent_density':'density','gas_permeability':'permeability','initial_permeability':'permeability',
              'main_fracture_density':'fracture_density','secondary_fracture_density':'fracture_density','depth':'length','critical_flow_rate':'flow'}
    if fixed=='depth' and dim=='length':standard='m';factor/=1000.
    text=None if raw is None else str(raw).strip();number=lo=hi=None;typ='text'
    if text in (None,'','/','／','—','--','未提供','空白'):
        text=None;typ='null';value_status='missing_in_source' if evidence.get('status','').startswith('original_') else 'missing_unconfirmed'
    elif fixed in {'sample_no','well','stratum','testing_no'} or label in {'电话','邮政编码','照片编号','图片编号','序号'}:
        typ='text'
    elif value_status=='header_as_value':text=None;typ='null'
    else:
        token=text.strip()
        spaced_digits=bool(re.search(r'\d[ \t\r\n]+\d',token))
        range_match=re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*[~～至–-]\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))',token)
        if spaced_digits:
            value_status='parse_issue';reasons.append('数字间空白含义未明，未拼接或补小数点');typ=value.get('value_type') if value.get('value_type') in ('number','range') else 'text'
        elif NUMBER.fullmatch(token):number=float(token);typ='number'
        elif range_match:lo,hi=map(float,range_match.groups());typ='range'
        elif value.get('value_type') in ('number','range'):
            atom=r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
            suffix=re.fullmatch(r'('+atom+r')(?:\s*[~～至–-]\s*('+atom+r'))?\s*([^\d\s].*)',token)
            typ=value['value_type']
            if suffix and unit and unit_token(suffix[3])==unit_token(unit):
                if suffix[2] is not None:lo,hi=float(suffix[1]),float(suffix[2]);typ='range'
                else:number=float(suffix[1]);typ='number'
            else:value_status='parse_issue';reasons.append('原始数值格式无法严格解释，未沿用旧解析数值')
        elif value.get('value_type')=='date':
            typ='date'
            match=re.fullmatch(r'(\d{4})[年.\-/](\d{1,2})[月.\-/](\d{1,2})日?',token)
            try:
                if match:text=date(*map(int,match.groups())).isoformat()
                else:value_status='parse_issue';reasons.append('日期格式未能可靠规范')
            except ValueError:value_status='parse_issue';reasons.append('原文日期不合法')
        if typ in ('number','range'):
            if value_status=='parse_issue' or typ=='number' and number is None or typ=='range' and (lo is None or hi is None) or any(v is not None and not math.isfinite(v) for v in (number,lo,hi)) or lo is not None and hi is not None and lo>hi:
                value_status='parse_issue';reasons.append('数值非有限或区间倒置');number=lo=hi=None
            else:number=number*factor if number is not None else None;lo=lo*factor if lo is not None else None;hi=hi*factor if hi is not None else None
            if dim.startswith('unknown:') and unit:
                value_status='unit_unresolved';reasons.append('原文单位或缩放因子尚未可靠解释')
            if fixed in expected and dim!=expected[fixed]:
                value_status='unit_unresolved';reasons.append('该量的原文单位缺失或维度不符，未自动假定单位')
            if not unit and re.search('密度|压力|温度|粘度|黏度|长度|直径|半径|宽度|高度|速度|流速|应力|模量|时间|电压|功率|频率|质量|重量|深度',label) and not re.search('相对|指数|系数|比值',label):
                value_status='unit_unresolved';reasons.append('该物理量没有可核实的原文单位，不能按无量纲处理')
    if not fixed and label in {'密度','结构','含量','平均值','最小值','最大值','类型','频率'}:
        reasons.append('宽泛名称已按报告与实验表头隔离，专业含义仍需核对')
        if kind=='canonical':kind='unresolved'
    if kind=='canonical' and value_status in ('parse_issue','unit_unresolved'):kind='value_issues'
    if unit_conflict and typ in ('number','range'):
        kind='unresolved';value_status='unit_unresolved'
        reasons.append('已保存单位与本段原表单位不一致，不能直接参与数值比较')
    if (typ in ('number','range') and str(report.get('stored_path') or '').lower().endswith('.pdf')
            and not pdf_evidence.measurement_matches(evidence,value,record,unit)):
        kind='unresolved'
        reasons.append('PDF 原格、局部表头、单位或同一行的样品归属未能同时核实')
    if value_status=='valid' and typ in ('number','range') and kind in ('unresolved','misextracted'):
        value_status='interpretation_unresolved';reasons.append('该值的字段归属或表头含义尚未确认，不参与数值比较')
    group='common' if fixed in COMMON else 'conditions' if re.search('温度|压力|条件|日期|仪器|电压|时间|流速|介质|方法|重复次数',label) else 'details' if value.get('detail_id') else 'metrics'
    namespace=report['report_type']+'|'+str(record.get('record_type') or '')
    if label in {'密度','结构','含量','平均值','最小值','最大值','类型','频率','压力','温度'}:namespace+='|'+header_context
    key=fixed or 'cf_'+hashlib.sha256((namespace+'|'+label+'|'+dim).encode()).hexdigest()[:22]
    if kind=='misextracted':key='raw_'+value['field_key']
    out={'id':str(value['id'])+':0','origin_id':value['id'],'record_id':record['id'],'detail_id':value.get('detail_id'),
         'field_key':key,'legacy_key':value['field_key'],'label':label[:255],'unit':standard or None,
         'text_value':str(number) if number is not None else json.dumps({'min':lo,'max':hi}) if lo is not None else text,
         'numeric_value':number,'range_min':lo,'range_max':hi,'value_type':typ,'source_id':value.get('source_id'),
         'field_status':kind,'value_status':value_status,'group_name':group,'context':namespace[:255],
         'evidence':{'original_name':original_name,'original_unit':value.get('unit'),'original_value':value.get('raw_value'),
                     'source_status':evidence.get('status','unknown'),'location':location,'conversion_factor':factor,
                     'correction':correction,'reasons':reasons,'header_context':header_context}}
    return out

def build_projection(inputs):
    values,records,reports,definitions,cache=inputs
    result=[normalize_one(value,records[value['record_id']],reports[records[value['record_id']]['report_id']],definitions[value['field_key']],cache) for value in values]
    # Recover explicit parameter=value cells previously consumed as a header. No
    # positional hardcoding: every recovered number is present in that source cell.
    source_index={}
    for key,evidence in cache['evidence'].items():
        loc=evidence.get('location') or {}
        if loc.get('row') and loc.get('column'):source_index[(evidence.get('table_ref'),loc['row'],loc['column'])]=key.split('|',1)[1]
    table_records={}
    for value in values:
        ev=cache['evidence'].get(records[value['record_id']]['report_id']+'|'+str(value['source_id']),{})
        if measurement_pair(value.get('raw_name')):table_records.setdefault((value['record_id'],ev.get('table_ref')),[]).append(value)
    existing={(r['record_id'],r['source_id']) for r in result}
    for (record_id,ref),origins in table_records.items():
        rows=cache['tables'].get(ref,[])
        cells=[cell for row in rows for cell in row if cell['text'].strip()]
        if not cells or not all(measurement_pair(cell['text']) for cell in cells):continue
        record=records[record_id];report=reports[record['report_id']]
        for cell in cells:
            source_id=source_index.get((ref,cell['row'],cell['column']))
            if not source_id or (record_id,source_id) in existing:continue
            origin=next((value for value in origins if clean(value.get('raw_name'))==clean(cell['text'])),None)
            if origin is None:continue
            recovered=dict(origin,source_id=source_id,raw_name=cell['text'],raw_value=cell['text'],unit='')
            row=normalize_one(recovered,record,report,definitions[origin['field_key']],cache)
            row['id']=str(origin['id'])+':source:'+source_id
            row['evidence']['correction']='从被误当表头的原单元格补回显式参数'
            result.append(row);existing.add((record_id,source_id))
    owners=defaultdict(set);origins={}
    present={(r['record_id'],r['source_id'],r['label']) for r in result}
    for value in values:
        record=records[value['record_id']]
        ev=cache['evidence'].get(record['report_id']+'|'+str(value['source_id']),{})
        ref=ev.get('table_ref')
        if ref:owners[ref].add(record['id']);origins.setdefault((ref,record['id']),value)
    for ref,record_ids in owners.items():
        if len(record_ids)!=1:continue  # Never infer a sample owner across a shared table.
        record_id=next(iter(record_ids));record=records[record_id];report=reports[record['report_id']];origin=origins[(ref,record_id)]
        for name,cell in transposed_properties(cache['tables'].get(ref,[])):
            source_id=source_index.get((ref,cell['row'],cell['column']))
            if not source_id:continue
            recovery_key='recovered_'+hashlib.sha256((report['id']+'|'+source_id+'|'+name).encode()).hexdigest()[:24]
            recovered=dict(origin,field_key=recovery_key,raw_name=name,raw_value=cell['text'],source_id=source_id,unit='',value_type='text',numeric_value=None,range_min=None,range_max=None)
            row=normalize_one(recovered,record,report,{'label':name},cache)
            if (record_id,source_id,row['label']) in present:continue
            row['id']=str(origin['id'])+':transpose:'+source_id
            row['field_status']='canonical';row['evidence']['correction']='按原表明确的名称轴和属性轴补回层级字段'
            row['evidence']['reasons']=[reason for reason in row['evidence']['reasons'] if '表头层级尚未' not in reason]
            if not any(r['id']==row['id'] for r in result):result.append(row)
    return result

def ensure_projection(session, *, rebuild=True):
    if not inspect(session.get_bind()).has_table(QueryFieldValue.__tablename__):return False
    with _lock:
        current=signature(session);meta=session.get(AppMeta,'field_quality_signature')
        if meta and meta.value==current:return True
        if not rebuild:
            return False
        new_ids=list(session.scalars(select(FieldValue.id).where(~exists(select(QueryFieldValue.id).where(QueryFieldValue.origin_id==FieldValue.id)))))
        orphan=~exists(select(FieldValue.id).where(FieldValue.id==QueryFieldValue.origin_id))
        deleted=session.scalar(select(func.count()).select_from(QueryFieldValue).where(orphan))
        incremental=bool(meta and meta.value.startswith(VERSION+':') and (new_ids or deleted))
        rows=build_projection(current_inputs(session,new_ids if incremental else None)) if new_ids or not incremental else []
        session.execute(delete(QueryFieldValue).where(orphan) if incremental else delete(QueryFieldValue))
        for offset in range(0,len(rows),1000):session.execute(QueryFieldValue.__table__.insert(),rows[offset:offset+1000])
        if meta:meta.value=current
        else:session.add(AppMeta(key='field_quality_signature',value=current))
        session.commit()
        return True

def projection_catalog(session,report_type='',*,validated=False):
    if not validated:ensure_projection(session)
    # Field discovery never needs numeric values or full provenance JSON. A
    # source excerpt may be repeated on many rows, so load only catalogue data.
    statement=select(QueryFieldValue.field_key,QueryFieldValue.label,QueryFieldValue.unit,
        QueryFieldValue.legacy_key,QueryFieldValue.value_type,QueryFieldValue.value_status,
        QueryFieldValue.field_status,QueryFieldValue.group_name,QueryFieldValue.context,
        QueryFieldValue.evidence['original_name'].as_string().label('original_name'),
        QueryFieldValue.evidence['source_status'].as_string().label('source_status'),
        QueryFieldValue.evidence['reasons'].label('reasons'),Report.report_type
    ).join(Record,Record.id==QueryFieldValue.record_id).join(Report,Report.id==Record.report_id).where(
        visible_field(Record.report_id, QueryFieldValue.field_key))
    if report_type:statement=statement.where(Report.report_type==report_type)
    groups={key:{'key':key,'label':label,'unit':'m' if key=='depth' else None,'value_type':'number' if key=='depth' else 'text',
        'report_types':[],'storage_keys':[key],'aliases':[],'observed_units':[],'review_reasons':[], 'field_status':'canonical','catalog_status':'regular',
        'category':'field','group':'common','context':'通用信息','value_count':0,'nonempty_count':0,'value_issues':0,'type_distribution':{},'evidence_status':'metadata'} for key,label in COMMON.items()}
    for value in session.execute(statement):
        kind=value.report_type
        field=groups.setdefault(value.field_key,{'key':value.field_key,'label':value.label,'unit':value.unit,'value_type':'text','report_types':[],
            'storage_keys':[value.field_key],'aliases':[],'observed_units':[],'review_reasons':[], 'field_status':value.field_status,
            'catalog_status':'regular','category':'field','group':value.group_name,'context':value.context,'value_count':0,'nonempty_count':0,
            'value_issues':0,'type_distribution':{},'evidence_status':'original_source_checked'})
        for key,val in [('report_types',kind),('storage_keys',value.legacy_key),('aliases',value.original_name)]:
            if val not in field[key]:field[key].append(val)
        if value.unit and value.value_status not in ('unit_unresolved','header_as_value') and value.unit not in field['observed_units']:field['observed_units'].append(value.unit)
        field['value_count']+=1;field['nonempty_count']+=value.value_type!='null'
        field['value_issues']+=value.value_status in {'parse_issue','unit_unresolved','header_as_value'}
        field['type_distribution'][value.value_type]=field['type_distribution'].get(value.value_type,0)+1
        for reason in value.reasons or []:
            if reason not in field['review_reasons']:field['review_reasons'].append(reason)
        if value.field_status in ('unresolved','misextracted'):field['field_status']=value.field_status
        if value.source_status not in ('original_cell_match','original_paragraph_match'):field['evidence_status']='stored_source_only'
    labels = Counter(field['label'] for field in groups.values())
    for field in groups.values():
        if len(field['observed_units'])==1:field['unit']=field['observed_units'][0]
        types=set(field['type_distribution'])-{'null'}
        numeric=bool(types & {'number','range'})
        field['value_type']='number' if numeric else 'date' if types=={'date'} else 'text'
        if numeric and types-{'number','range'}:field['value_issues']+=field['type_distribution'].get('text',0);field['review_reasons'].append('同时存在数值与文本，数值条件仅匹配已规范的数值')
        if field['field_status']=='canonical' and field['value_issues']:field['field_status']='value_issues'
        field['catalog_status']='candidate' if field['field_status'] in ('unresolved','misextracted') else 'regular'
        field['supported_ops']=['eq','gt','lt','between','is_empty'] if numeric else ['eq','contains','is_empty']
        if field['field_status']=='misextracted':field['supported_ops']=['contains','is_empty']
        if field['field_status']=='value_issues' and not numeric:field['supported_ops']=['eq','contains','is_empty']
        # These historical measurement names include their original unit as an
        # attached suffix. Keep the original alias and disambiguating names.
        name, heading_unit = split_heading(field['label'])
        if (name in ('大小', '喉道宽度', '区间') and unit_token(heading_unit) == 'µm'
                and field['observed_units'] == ['mm'] and field['evidence_status'] == 'original_source_checked'
                and not labels[name] and labels[field['label']] == 1 and field['aliases']
                and all(split_heading(alias)[0] == name and unit_token(split_heading(alias)[1]) == 'µm'
                        for alias in field['aliases'])):
            if field['label'] not in field['aliases']:
                field['aliases'].append(field['label'])
            field['label'] = name
            labels[name] += 1
        field['aliases']=[name for name in field['aliases'] if clean(name)!=clean(field['label'])]
    rank={key:i for i,key in enumerate(COMMON)}
    return sorted(groups.values(),key=lambda field:(field['group']!='common',rank.get(field['key'],99),field['catalog_status']!='regular',field['label']))

def _verified_expression_sql():
    value = QueryFieldValue
    evidence = value.evidence
    return and_(value.value_type == 'text', value.unit.is_not(None), value.value_status == 'valid',
                value.field_status.in_(('canonical', 'value_issues')),
                func.char_length(value.text_value).between(1, 320),
                evidence['source_status'].as_string() == 'original_cell_match',
                evidence['conversion_factor'].as_float() != 1,
                cast(value.text_value, BINARY) == cast(evidence['original_value'].as_string(), BINARY))


def query_text_expression(session, key):
    """Use the same proven text in SQL predicates/sorts; deduplicate repeated source spellings."""
    value = QueryFieldValue
    verified = _verified_expression_sql()
    source_unit = value.evidence['original_unit'].as_string()
    factor = value.evidence['conversion_factor'].as_string()
    signature = (value.label, value.unit, source_unit, factor)
    literal = value.text_value.collate('utf8mb4_bin')
    rows = session.execute(select(*signature, literal).join(Record, Record.id == value.record_id).distinct().where(
        value.field_key == key, verified, visible_field(Record.report_id, value.field_key)))
    spellings = defaultdict(dict)
    for label, unit, original, scale, text in rows:
        display = converted_expression(text, label, unit, original, scale)
        if display != text:
            spellings[label, unit, original, scale][text] = display
    if not spellings:
        return value.text_value
    # SQL continues to perform comparison, sorting and pagination with its native collation.
    branches = [(and_(*(column == token for column, token in zip(signature, tokens))),
                 case(mapping, value=literal, else_=value.text_value)) for tokens, mapping in spellings.items()]
    return case((verified, case(*branches, else_=value.text_value)), else_=value.text_value)


def decorate_projection(session,data,columns,*,include_quality=True):
    if not data:return data
    ids=[item['id'] for item in data];keys=[item['key'] for item in columns]
    numeric_row = QueryFieldValue.value_type.in_(('number', 'range'))
    source_needed = or_(numeric_row, _verified_expression_sql())
    statement=select(QueryFieldValue) if include_quality else select(
        QueryFieldValue.record_id,QueryFieldValue.field_key,QueryFieldValue.field_status, QueryFieldValue.label, QueryFieldValue.unit,
        QueryFieldValue.value_status,QueryFieldValue.value_type,QueryFieldValue.numeric_value,
        QueryFieldValue.range_min,QueryFieldValue.range_max,QueryFieldValue.text_value,
        case((numeric_row, QueryFieldValue.evidence['original_value'].as_string())).label('source_text'),
        case((source_needed, QueryFieldValue.evidence['original_unit'].as_string())).label('source_unit'),
        case((source_needed, QueryFieldValue.evidence['conversion_factor'].as_string())).label('source_factor'))
    # MySQL can choose a numeric index for one scope and the primary index for
    # another. Assemble each value list in the same stored field order for
    # compact queries, full records and CSV, including derived rows tied to one origin.
    statement = statement.join(Record, Record.id == QueryFieldValue.record_id).where(
                                QueryFieldValue.record_id.in_(ids), QueryFieldValue.field_key.in_(keys),
                                visible_field(Record.report_id, QueryFieldValue.field_key),
                                ~unit_only_depth_sql(QueryFieldValue)).order_by(QueryFieldValue.origin_id, QueryFieldValue.id)
    rows=session.scalars(statement) if include_quality else session.execute(statement)
    by_record=defaultdict(lambda:defaultdict(list))
    spellings = defaultdict(dict)
    for row in rows:
        if not eligible(row) and row.value_status not in ('missing_in_source','missing_unconfirmed') and (row.value_type in ('number','range') or row.value_status!='valid'):
            if include_quality:by_record[row.record_id]['__quality__'].append((row.field_key,quality_entry(row)))
            continue
        val=row.numeric_value if row.value_type=='number' else {'min':row.range_min,'max':row.range_max} if row.value_type=='range' else row.text_value
        if val is None:
            continue
        if row.value_type == 'text' and row.unit:
            if include_quality:
                proof = row.evidence or {}
                if (row.value_status == 'valid' and row.field_status in ('canonical', 'value_issues')
                    and proof.get('source_status') == 'original_cell_match' and proof.get('original_value') == val):
                    val = converted_expression(val, row.label, row.unit, proof.get('original_unit'), proof.get('conversion_factor'))
            elif row.source_factor is not None:
                val = converted_expression(val, row.label, row.unit, row.source_unit, row.source_factor)
        found = by_record[row.record_id][row.field_key]
        if not include_quality:
            # Use matching indexes even for mixed and multi-valued fields. A
            # duplicate with conflicting source precision falls back to the existing value.
            if eligible(row):
                spell = source_display(row)
                slot = (row.field_key, found.index(val) if val in found else len(found))
                entry = spellings[row.record_id]
                entry[slot] = spell if slot not in entry or entry[slot] == spell else None
        if val not in found:
            found.append(val)
    for item in data:
        if include_quality:
            item['field_quality']={}
            for key,entry in by_record[item['id']].pop('__quality__',[]):item['field_quality'].setdefault(key,[]).append(entry)
            item['raw_values']=dict(item['values'])
        values={key:item.get(key) for key in COMMON}
        for column in columns:values[column['key']]=item.get(column['key']) if column['key'] in COMMON and column['key']!='depth' else None
        for key,found in by_record[item['id']].items():
            if key in COMMON and key!='depth' and values.get(key) is not None and values[key] not in found:found.insert(0,values[key])
            values[key]=found[0] if len(found)==1 else found
        item['values']=values
        if not include_quality and (record_spelling := spellings.get(item['id'])):
            display_values = {}
            for key, found in by_record[item['id']].items():
                if key in COMMON and key != 'depth':
                    continue
                texts = [record_spelling.get((key, i)) for i in range(len(found))]
                if texts and all(text is not None for text in texts):
                    display_values[key] = texts[0] if len(texts) == 1 else texts
            if display_values:
                item['display_values'] = display_values
        # Legacy response keys are aliases of qualified values, never an escape
        # hatch to an unchecked raw number. Original content lives in raw_values.
        aliases=defaultdict(list)
        for column in columns:
            for key in column['storage_keys']:
                if key!=column['key']:aliases[key].append(column['key'])
        for key,targets in aliases.items():
            if len(targets)==1 and key not in COMMON:
                values[key]=values.get(targets[0])
    return data

def annotate_raw_fields(session, data):
    from collections import deque
    from app.models import Detail

    # store_field writes each occurrence in parser order. Even within a single
    # source and detail there may be both valid and invalid values of one key.
    rows = session.execute(
        select(QueryFieldValue, Detail.local_id)
        .outerjoin(Detail, Detail.id == QueryFieldValue.detail_id)
        .where(QueryFieldValue.record_id.in_([r['id'] for r in data]))
        .order_by(QueryFieldValue.origin_id)
    )
    occurrences = defaultdict(deque)
    for row, detail in rows:
        problem = (not eligible(row) and row.value_status not in ('missing_in_source', 'missing_unconfirmed')
                   and (row.value_type in ('number', 'range') or row.value_status != 'valid'))
        key = (row.record_id, detail, row.legacy_key, row.source_id)
        occurrences[key].append(quality_entry(row) if problem else None)

    for record in data:
        def annotate(field, detail=None):
            copied = dict(field)
            matches = occurrences.get((record['id'], detail, field.get('key'), field.get('source_id')))
            if matches and (problem := matches.popleft()):
                copied.update(numeric_eligible=False, numeric_quality=problem)
            return copied

        record['fields'] = [annotate(f) for f in record.get('fields', [])]
        record['details'] = [
            dict(d, fields=[annotate(f, str(d.get('id', i))[:128]) for f in d.get('fields', [])])
            for i, d in enumerate(record.get('details', []))
        ]
    return data
