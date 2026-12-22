from __future__ import annotations
import hashlib
import re
from .fields import compact, known_label, make_field, key_for, name_unit
from .headings import measurement_pair, transposed_properties
from .table_segments import (SAMPLE_LABELS, matrix_header, matrix_labels,
                             measurements, metric_heading, statistic_fields)
from .sections import (layout_table, field_role, symbol_pair, prose_role, heading_text,
                       explicit_record_heading, main_experiment_card, sample_group, member_samples,
                       implicit_measurement, property_value_rows)

META_KEYS={'sample_no','well','stratum','depth','testing_no'}

def title_of(text):
    text=compact(text)
    if len(text)>90:return None
    if ':' not in text and (text.endswith('报告') or text.endswith('报告(续页)')):
        return re.sub(r'\(续页\)$','',text)
    if text.endswith('激光共聚焦显微分析'):return '激光共聚焦显微分析'
    m=re.search(r'([\w\-\u4e00-\u9fff（）()、·]{2,70}(?:报告|宏观描述))(?:\(续页\))?$',text)
    if m and not any(s in text for s in ['本报告','检测报告如','报告无','检验报告']):return re.sub(r'\(续页\)$','',m[1])
    return None

def report_category(titles):
    joined=' '.join(titles)
    rules=[('敏感性','敏感性检测'),('真密度','真密度、视密度'),('裂隙','煤岩裂隙'),('核磁共振','核磁共振'),('高压物性','天然气高压物性'),('碳同位素','天然气碳同位素'),('等温吸附','等温吸附'),('激光拉曼','激光拉曼'),('氩离子','氩离子抛光扫描电镜'),('扫描电镜能谱','扫描电镜能谱'),('电子显微镜','扫描电镜'),('扫描电镜','扫描电镜'),('岩矿鉴定','岩矿鉴定'),('QEMSCAN','QEMSCAN矿物定量'),('包裹体','包裹体鉴定与测温')]
    for token,label in rules:
        if token in joined:return label
    return titles[0] if titles else '未分类报告'

def inline_pairs(text,source):
    # Labels are anchored by a colon, not by sample values or known file names.
    names=['检测编号','样品编号','样品号','样品编码','样号','井号','井名','层位','样品深度','取样深度','井深','井段','深度','鉴定名称','岩性定名','岩性','分析日期','检测日期','实验日期','试验日期','鉴定日期','取样日期','地区','送样单位','报告编号','原始重量','分析用量']
    label_patterns=['\\s*'.join(re.escape(c) for c in name) for name in names]
    common=re.compile('('+ '|'.join(label_patterns)+r')(?:\s*[（(][^）)]*[）)])?\s*[:：]\s*')
    common_matches=list(common.finditer(text))
    if common_matches:
        return [make_field(m[0].rstrip(' :：'),text[m.end():common_matches[i+1].start() if i+1<len(common_matches) else len(text)].strip(' \n\t，,；;'),source) for i,m in enumerate(common_matches) if text[m.end():common_matches[i+1].start() if i+1<len(common_matches) else len(text)].strip()]
    # Word symbol placeholders retain their raw glyph codes but contain no
    # label separator. In particular, do not read "[w:sym ...]" as a field "w".
    pattern=r'(?<!\[)([\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z\d\s()（）%℃μ/³·⁻¹-]{0,28})\s*[:：]\s*'
    matches=list(re.finditer(pattern,text));result=[]
    for i,m in enumerate(matches):
        name=m[1].strip(); value=text[m.end():matches[i+1].start() if i+1<len(matches) else len(text)].strip()
        if '\n' in name:name=name.rsplit('\n',1)[-1]
        if compact(name).endswith('日期') and compact(value)=='年月日':continue
        if name and value:result.append(make_field(name,value,source))
    return result

def cell_grid(rows):
    width=max((c['column']+c.get('colspan',1)-1 for r in rows for c in r),default=0)
    grid=[];origins={}
    for row in rows:
        line=[None]*width
        for c in row:
            origins[c['id']]=c
            if c.get('vertical_merge')=='continue' and c.get('merge_origin') in origins:
                item=dict(c,text=origins[c['merge_origin']]['text'],origin_id=c['merge_origin'])
            else:item=c
            for col in range(c['column']-1,min(width,c['column']-1+c.get('colspan',1))):line[col]=item
        grid.append(line)
    return grid

def logical_table_segments(block):
    """A physical table may contain repeated metadata cards for several samples."""
    rows=block['rows'];sample_rows=[];testing_rows=[];headers=[]
    for ri,row in enumerate(rows):
        if matrix_header(row):
            headers.append(ri)
            continue
        keys=set()
        for ci,cell in enumerate(row):
            if ':' in compact(cell['text']):keys.update(f['key'] for f in inline_pairs(cell['text'],cell['id']))
            if ci+1<len(row) and known_label(cell['text']) and row[ci+1]['text'] and not known_label(row[ci+1]['text']):
                keys.add(key_for(cell['text'])[0])
        if 'sample_no' in keys:sample_rows.append(ri)
        if 'testing_no' in keys:testing_rows.append(ri)
    # Keep one physical source for every cell, even when columns change order.
    if len(sample_rows)<2 and len(headers)<2:return [block]
    cuts=[0, *headers[1:]]
    for previous,ri in zip(sample_rows,sample_rows[1:]):
        preceding=[r for r in testing_rows if previous<r<=ri]
        cuts.append(preceding[0] if preceding else ri)
    cuts=sorted(set(cuts+[len(rows)]))
    return [dict(block,rows=rows[start:end],text='\n'.join(' | '.join(c['text'] for c in row) for row in rows[start:end])) for start,end in zip(cuts,cuts[1:])]

def extract(document,assets):
    blocks=document['blocks'];by_id={b['id']:b for b in blocks}
    caption_cells={a['caption_source_id'] for a in assets if a.get('caption_source_id')}
    top=[b for b in blocks if b['kind'] in ('table','paragraph') and b['location'].get('section','正文')=='正文']
    top=[segment for b in top for segment in (logical_table_segments(b) if b['kind']=='table' else [b])]
    titles=[]
    for b in top:
        candidates=[b['text']] if b['kind']=='paragraph' else [r[0]['text'] for r in b['rows'] if len(r)==1]
        for text in candidates:
            t=title_of(text)
            if t and t not in titles:titles.append(t)
    if not titles and any('煤岩描述' in b['text'] for b in top):titles=['煤岩宏观描述']
    category=report_category(titles);current_type=titles[0] if titles else category
    records=[];issues=[];summaries=[];current=None;context=[];block_records={}
    content_groups=[];block_scopes={};section_title='';section_source=None;active_scope='report';section_role='other'
    active_table=None
    def group(role,source,rec=None,title=None,scope=None,detail=None,asset=None,field=None):
        owner=rec['id'] if rec else ''
        scope=scope or ('record' if rec else active_scope)
        title=title or section_title or {'symbol':'符号说明','conclusion':'原文结论','narrative':'原文描述','layout':'版式信息','method':'方法说明'}.get(role,role)
        # Table details share a group; paragraphs retain their own source anchor.
        anchor=active_table['id'] if detail and active_table else source
        token='|'.join([owner,scope,role,title,anchor])
        gid='g'+hashlib.sha1(token.encode()).hexdigest()[:18]
        item=next((g for g in content_groups if g['id']==gid),None)
        if item is None:
            item={'id':gid,'role':role,'scope':scope,'title':title,'source_ids':[], 'detail_ids':[], 'asset_ids':[], 'field_refs':[]}
            if rec and scope=='record':item['record_id']=rec['id']
            content_groups.append(item)
            if rec:rec['content_groups'].append(item)
        for sid in [anchor,source]:
            if sid and sid not in item['source_ids']:item['source_ids'].append(sid)
            if sid and rec and scope=='record' and sid not in rec['source_ids']:rec['source_ids'].append(sid)
        if detail and detail['id'] not in item['detail_ids']:item['detail_ids'].append(detail['id'])
        if asset and asset['id'] not in item['asset_ids']:item['asset_ids'].append(asset['id'])
        if field:
            ref={'key':field['key'],'source_id':field['source_id']}
            if ref not in item['field_refs']:item['field_refs'].append(ref)
        return item
    def scope_block(block,owners=None,scope=None,role=None):
        owners=owners if owners is not None else ([current['id']] if current else [])
        block_records[block['id']]=owners
        block_scopes[block['id']]={'record_ids':owners,'scope':scope or ('record' if owners else active_scope), 'role':role or section_role,'title':section_title}
    def issue(code,message,source=None,rec=None):
        entry={'code':code,'message':message}
        if source:entry['source_id']=source
        if rec:entry['record_id']=rec['id']
        if entry not in issues:issues.append(entry)
    def new_record(fields,b,force=False):
        nonlocal current,active_scope
        meta={f['key']:f['raw_value'] for f in fields if f['key'] in META_KEYS}
        sample=meta.get('sample_no');test=meta.get('testing_no')
        well=meta.get('well') or next((f['raw_value'] for f in reversed(context) if f['key']=='well'),None)
        if not sample and not test:return None
        def same_well(a,b):
            if not a or not b or a==b:return True
            return a.rstrip('井')==b.rstrip('井') or ('井' in a and '井' in b and a.split('井')[0]==b.split('井')[0])
        existing=next((r for r in reversed(records) if r['sample_no']==sample and same_well(r['well'],well) and r['record_type']==current_type and (not test or not r['testing_no'] or r['testing_no']==test)),None)
        if existing and not force:current=existing
        else:
            token='|'.join([b['id'],sample or '',test or '',current_type])
            # Distinct wells may reuse an ID in separate sections of one table.
            identity='r'+hashlib.sha1(token.encode()).hexdigest()[:18]
            if any(r['id']==identity for r in records):
                token+='|'+next(f['source_id'] for f in fields if f['key'] in ('sample_no','testing_no'))
                identity='r'+hashlib.sha1(token.encode()).hexdigest()[:18]
            current={'id':identity,'sample_no':sample,'well':well,'stratum':None,'depth':None,'testing_no':test,'record_type':current_type,'fields':[],'details':[],'source_ids':[], 'entity_kind':'experiment' if main_experiment_card(b,fields) else 'detection','instance_source_ids':[], 'content_groups':[]}
            records.append(current)
            add_fields(current,context)
        active_scope='record'
        add_fields(current,fields);block_records.setdefault(b['id'],[])
        if b['id'] not in current['instance_source_ids']:current['instance_source_ids'].append(b['id'])
        if sample and ('井' in sample or len(sample.split())>1):
            issue('composite_sample_identifier','样品编号原文包含井号或多个编号；按原文作为组合记录保留，未擅自拆分或改写。',next((f['source_id'] for f in fields if f['key']=='sample_no'),b['id']),current)
        if current['id'] not in block_records[b['id']]:block_records[b['id']].append(current['id'])
        return current
    def add_fields(rec,fields):
        for f in fields:
            if not f['label']:continue
            f.setdefault('role',field_role(f))
            if not any(old['key']==f['key'] and old['raw_value']==f['raw_value'] and old['source_id']==f['source_id'] for old in rec['fields']):rec['fields'].append(f)
            group(f['role'],f['source_id'],rec,field=f)
            if f['source_id'] not in rec['source_ids']:rec['source_ids'].append(f['source_id'])
            if f['key'] in META_KEYS and f['value'] is not None:
                old=rec.get(f['key'])
                if not old:rec[f['key']]=f['raw_value']
                elif old!=f['raw_value']:
                    issue('metadata_difference',f"{f['label']}出现不同原文值：{old} / {f['raw_value']}；保留各自来源。",f['source_id'],rec)
                    # Explicit clean well identifier from a photo card may resolve appended junk;
                    # keep original field untouched and mark the discrepancy.
                    if f['key']=='well' and old.startswith(f['raw_value']) and f['raw_value'].endswith('井'):rec['well']=f['raw_value']
            if f['value_type']=='range' and f['value']['min']>f['value']['max']:f['review_required']=True;issue('reversed_range',f"{f['label']}区间上下界倒置，按原文保留。",f['source_id'],rec)
            if f['review_required'] and f['value_type']=='text' and re.search(r'\d[ \t]+\d',f['raw_value']):issue('ambiguous_number',f"{f['label']}数字之间有空格，可能缺小数点或属于多个值，未强制转换。",f['source_id'],rec)
    def add_detail(rec,fields,label,source,kind=None,parent_context=None):
        if not rec or not fields:return
        table=active_table or by_id.get(source,{})
        table_source=table.get('id') if table.get('kind')=='table' else by_id.get(source,{}).get('parent_id')
        table_title=next((r[0]['text'] for r in table.get('rows',[]) if len(r)==1 and r[0]['text'].strip()),None)
        title=table_title or section_title or label
        names=' '.join(f['raw_name'] for f in fields)
        if kind is None:kind='field_of_view' if '视域' in names else ('distribution' if re.search(r'孔隙|粒径|直径|孔径|档位',names) and re.search(r'频率|频数|累计',names) else ('property' if label=='转置表属性' else 'parameter' if label=='原文参数表达式' else 'measurement'))
        parent={'title':title,'source_ids':list(dict.fromkeys(s for s in [section_source,table_source] if s)), 'sample_no':rec['sample_no']}
        if parent_context:parent.update(parent_context)
        detail={'id':'d'+hashlib.sha1((rec['id']+source+str(len(rec['details']))).encode()).hexdigest()[:18],'label':label,'fields':fields,'source_id':source,'kind':kind,'table_source_id':table_source,'row_source_id':source,'parent_context':parent}
        rec['details'].append(detail)
        for f in fields:f.setdefault('role',field_role(f))
        group('result',source,rec,title=title,detail=detail)
        for f in fields:
            if f['source_id'] not in rec['source_ids']:rec['source_ids'].append(f['source_id'])
    def handle_text(text,source):
        nonlocal current_type,current,context,section_title,section_source,active_scope,section_role
        t=title_of(text)
        if t:
            current_type=t;section_title=t;section_source=source;section_role='other'
            # Word page headers often repeat the same report title. They do not
            # end an explicitly identified sample/experiment; a different report
            # type does. New primary cards are split separately below.
            if '续页' not in text and (current is None or current['record_type'] != t):
                current=None;active_scope='report'
            return
        explicit=explicit_record_heading(text,records)
        if explicit:
            current=explicit;active_scope='record';section_title=text.strip();section_source=source;section_role='result'
            group('result',source,current,title=section_title)
            return
        role=prose_role(text)
        if role=='shared':
            current=None;active_scope='shared';section_title=text.strip();section_source=source;section_role='other'
            group('other',source,scope='shared');return
        heading=heading_text(text)
        if heading:
            section_title=heading;section_source=source;section_role=role or 'other'
            if role=='method':current=None;active_scope='report'
            group(role or 'other',source,current);return
        if role=='method':
            group('method',source,current);return
        pairs=inline_pairs(text,source)
        symbols=[f for f in pairs if symbol_pair(f)]
        if symbols:
            group('symbol',source,current,title='符号说明')
            pairs=[f for f in pairs if f not in symbols]
        # Sentence conclusions stay readable under one stable label. Explicit
        # numerical results below are still extracted from the same source.
        conclusion=role=='conclusion'
        if conclusion:pairs=[f for f in pairs if not re.search(r'结论为|结论',f['raw_name'])]
        # These two explicitly labelled conditions may share one paragraph;
        # generic greedy label parsing must not turn HCl into a new label.
        if re.search(r'实验酸液\s*[:：]',text) and re.search(r'注入倍数\s*[:：]',text):
            pairs=[f for f in pairs if f['key'] in META_KEYS]
        if any(f['key']=='sample_no' for f in pairs):
            new_record(pairs,by_id[source]);return
        if any(f['key']=='well' for f in pairs):
            keys={f['key'] for f in pairs}
            context=[f for f in context if f['key'] not in keys]+pairs
            if current and any(f['key']=='well' and f['raw_value']!=current['well'] for f in pairs):return
        if current:
            add_fields(current,pairs)
            if conclusion:
                add_fields(current,[make_field('实验结论',text,source)])
                summaries.append({'text':text,'source_id':source})
            m=re.search(r'临界流速\s*([\d.]+)\s*(mL/min|ml/min)',text)
            if m:add_fields(current,[make_field('临界流速(mL/min)',m[1],source)])
            m=re.search(r'(\d+(?:\.\d+)?\s*%\s*HCl)',text,re.I)
            if m:add_fields(current,[make_field('酸液条件',m[1],source)])
            m=re.search(r'(?:注入倍数|注入量)[^\d]{0,10}(\d+(?:\.\d+)?)\s*PV',text,re.I)
            if m:add_fields(current,[make_field('注入倍数(PV)',m[1],source)])
            if text.strip() and not pairs and not symbols and not conclusion:
                group('narrative',source,current)
        elif pairs:context.extend(pairs)
        elif text.strip() and not symbols:group('narrative',source,scope=active_scope)
    for b in top:
        active_table=b if b['kind']=='table' else None
        if b['kind']=='paragraph':
            handle_text(b['text'],b['id'])
            scope_block(b,role=prose_role(b['text']))
            continue
        rows=b.get('rows',[]);grid=cell_grid(rows)
        if not grid:continue
        if layout_table(rows):
            group('layout',b['id'],scope='report',title='版式信息')
            scope_block(b,owners=[],scope='report',role='layout')
            continue
        for row in rows:
            if len(row)==1 and title_of(row[0]['text']):
                current_type=title_of(row[0]['text'])
                section_title=row[0]['text'];section_source=row[0]['id'];section_role='other'
        # Horizontal sample matrix: locate the actual header by its semantic fields.
        header_i=next((i for i,row in enumerate(rows) if matrix_header(row)),None)
        if header_i is not None:
            hrow=grid[header_i];sample_col=next((j for j,c in enumerate(hrow) if c and name_unit(c['text'])[0] in SAMPLE_LABELS),None)
            test_col=next((j for j,c in enumerate(hrow) if c and name_unit(c['text'])[0]=='检测编号'),None)
            pivot=sample_col if sample_col is not None else test_col
            data_start=None
            for i in range(header_i+1,len(grid)):
                c=grid[i][pivot] if pivot is not None else None;value=compact(c['text']) if c else ''
                if value and (re.search(r'\d',value) or re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]*',value)) and not known_label(value):data_start=i;break
            if data_start is not None:
                headers=matrix_labels(grid[header_i:data_start],sample_col)
                latest=None
                child_axis={j for j,label in enumerate(headers) if re.search(r'取芯角度|岩芯编号|子(?:岩)?芯编号',compact(label))}
                child_columns=set()
                if len(child_axis)>=2:
                    for j,label in enumerate(headers):
                        cells=[r[j] for r in grid[data_start:] if r[j] and r[j]['text'].strip()]
                        if j in child_axis or (key_for(label)[0] not in META_KEYS and not re.search(r'^序号$',compact(label)) and cells and not any(c.get('vertical_merge') or c.get('merge_origin') for c in cells)):
                            child_columns.add(j)
                for raw,row in zip(rows[data_start:],grid[data_start:]):
                    if metric_heading(raw):
                        issue('unresolved_table_section','表内切换了表头，未能确认新的样品列。后续数据保留在原表中。',raw[0]['id'])
                        break
                    cell=row[pivot] if pivot is not None else None;ident=compact(cell['text']) if cell else ''
                    if not ident or any(s in ident for s in ['以下','空白','特征描述']):
                        for c in row:
                            if c and ('样品“' in c['text'] or '样品"' in c['text']):
                                for m in re.finditer(r'样品[“"]([^”"]+)[”"]([^“"]+?)(?=样品[“"]|$)',c['text']):
                                    for r in records:
                                        if r['sample_no']==m[1]:add_fields(r,[make_field('特征描述',m.group(0),c['id'])])
                        continue
                    if not (re.search(r'\d',ident) or re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]*',ident)) or re.search(r'(组|段|系|统|层)(?:[（(].*[）)])?$',ident):
                        if latest and re.search(r'组|段|系|统|层',ident):
                            add_fields(latest,[make_field('层位',cell['text'],cell['id'])])
                            extras=[make_field(headers[j]+'（原文下行未注明含义）',c['text'],c['id'],review=True) for j,c in enumerate(row) if c and c['text'] and j!=pivot and not c.get('merge_origin')]
                            if extras:add_detail(latest,extras,'原文下行（含义待核对）',cell['id']);issue('unexplained_subrow','范围下行另列数值，原文未说明统计意义；未认定为平均值。',cell['id'],latest)
                        continue
                    fs=[];child_fs=[];seen=set()
                    for j,c in enumerate(row):
                        if c and c['id'] not in seen and headers[j]:
                            target=child_fs if j in child_columns else fs
                            target.append(make_field(headers[j],c['text'],c.get('origin_id',c['id'])));seen.add(c['id'])
                    existing=next((r for r in records if r['sample_no']==ident and r['record_type']==current_type),None) if sample_col is not None else None
                    latest=new_record(fs,b)
                    if child_fs and latest:
                        child_meta={}
                        for f in child_fs:
                            if '角度' in f['raw_name']:child_meta['direction']=f['raw_value']
                            if re.search(r'岩芯编号|子(?:岩)?芯编号',f['raw_name']):child_meta['core_no']=f['raw_value']
                        # The row anchor must belong to this physical row even
                        # when the sample identity is a vertical-merge origin.
                        anchor=next((c['id'] for c in row if c and c['column']-1 in child_axis),cell['id'])
                        add_detail(latest,child_fs,'子芯 '+child_meta.get('direction',''),anchor,kind='subcore',parent_context=child_meta)
                    elif existing and latest is existing:
                        # A short summary repeats parent evidence; it is not an
                        # extra measurement. New original fields still survive.
                        row_has_measurements=any(f['key'] not in META_KEYS and f['value_type'] in ('number','range') for f in fs)
                        summary=bool(re.search(r'分析结果|汇总|总结',section_title))
                        if row_has_measurements and not summary:add_detail(latest,fs,'重复测量 / 图像观察',cell['id'])
                    for c in row:
                        if c and latest:scope_block(c,[latest['id']],scope='record')
                owners=block_records.get(b['id'],[])
                scope_block(b,owners,scope='record' if len(owners)==1 else 'shared')
                continue
        # Repeated field/value cards: all pairs are gathered before creating a sample.
        pairs=[];used_cells=set(caption_cells)
        table_identity=any(any(s in compact(c['text']) for s in SAMPLE_LABELS) for row in rows for c in row)
        matrix_boundary=None
        for ri,row in enumerate(rows):
            nonempty=[c['text'] for c in row if c['text']]
            if ri+1<len(rows) and metric_heading(row):
                # In a key/value card the next row also contains identity labels.
                following=rows[ri+1]
                if not any(known_label(c['text']) for c in following) and any(
                        re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)', compact(c['text'])) for c in following):
                    matrix_boundary=ri;break
            if len(nonempty)>=3 and not any(known_label(t) or ':' in compact(t) for t in nonempty) and all(len(t)<65 for t in nonempty) and not any(re.fullmatch(r'[\d.+/~～-]+',compact(t)) for t in nonempty) and sum(bool(re.search('[\u4e00-\u9fffA-Za-z]',t)) for t in nonempty)==len(nonempty):
                matrix_boundary=ri;break
        for ri,row in enumerate(rows):
            summary=statistic_fields(row,grid[ri])
            if summary:
                pairs.extend(summary)
                used_cells.update(c['id'] for c in row)
                continue
            for c in row:
                if c['id'] in caption_cells:continue
                if ':' in compact(c['text']):
                    ps=inline_pairs(c['text'],c['id'])
                    if ps:pairs.extend(ps);used_cells.add(c['id'])
                else:
                    measured=implicit_measurement(c['text'])
                    if measured:
                        name,value=measured
                        pairs.append(make_field(name,value,c['id']));used_cells.add(c['id'])
            j=0
            while j+1<len(row):
                left,right=row[j],row[j+1];label=compact(left['text']).strip(':')
                if left['id'] in caption_cells or right['id'] in caption_cells:j+=2;continue
                if matrix_boundary is not None and ri>=matrix_boundary:break
                is_label=known_label(left['text']) or ((table_identity or len(rows)<=2) and len(label)<=36 and bool(re.search(r'[\u4e00-\u9fff]',label)) and not re.search(r'^\d|以下|空白|照片|典型|谱图|图像',label))
                if left['id'] not in used_cells and is_label and right['text'] and not (known_label(right['text']) and not known_label(left['text'])) and (len(row)%2==0 or known_label(left['text'])):
                    pairs.append(make_field(left['text'],right['text'],right['id']));used_cells.update([left['id'],right['id']]);j+=2
                else:j+=1
        has_identity=any(f['key']=='sample_no' for f in pairs)
        if has_identity:
            current=new_record(pairs,b,force=main_experiment_card(b,pairs))
        elif pairs and any(f['key'] in META_KEYS for f in pairs):
            if current:add_fields(current,pairs)
            else:context.extend(pairs)
        elif pairs and current:add_fields(current,pairs)
        properties=property_value_rows(rows)
        if current and properties:
            for field,row_source in properties:
                add_detail(current,[field],'原文性质',row_source,kind='property')
            for row in rows:
                used_cells.update(c['id'] for c in row)
        # Narrative single-cell sections, preserving descriptions and conclusions.
        for row in rows:
            if len(row)==1 and row[0]['text'] and row[0]['id'] not in caption_cells and not title_of(row[0]['text']):
                c=row[0]
                if current and len(c['text'])>60 and not any(f['source_id']==c['id'] for f in pairs):add_fields(current,[make_field('特征描述',c['text'],c['id'])])
                handle_text(c['text'],c['id'])
        if current:
            block_records.setdefault(b['id'],[current['id']])
            if b['id'] not in current['instance_source_ids']:current['instance_source_ids'].append(b['id'])
            scope_block(b)
            for row in rows:
                for c in row:
                    if c['id'] not in block_records:scope_block(c)
        else:
            scope_block(b)
            # An unassigned original table remains readable at report scope;
            # lack of a sample owner must not make its source disappear in UI.
            group('other', b['id'], scope=active_scope, title=section_title or '原文表格')
        # Shared experimental matrix path: excludes metadata rows using semantic used cells.
        transposed=transposed_properties(rows)
        if current:
            for name,c in transposed:
                add_detail(current,[make_field(name,c['text'],c['id'])],'转置表属性',c['id'])
        expressions=[(c,measurement_pair(c['text'])) for row in rows for c in row if measurement_pair(c['text'])]
        if current and expressions:
            for c,(name,value,unit) in expressions:
                add_detail(current,[make_field(name+('('+unit+')' if unit else ''),value,c['id'])],'原文参数表达式',c['id'])
        if current:
            for fields,source in measurements(rows,grid,used_cells,transposed):
                add_detail(current,fields,'实验数据',source)
    # Prefer the real containing cell/table. Every top-level paragraph, including
    # an explicit shared/report boundary, has a scope entry: nearest context can
    # therefore never silently jump across a known scope reset.
    for a in assets:
        parent=a.get('parent_source_id',a['source_id']);b=by_id.get(parent,{})
        if b.get('location',{}).get('section','正文')!='正文':
            a['record_ids']=[];a['role']='document_header_footer';a['scope']='report';continue
        evidence=block_scopes.get(parent) or block_scopes.get(b.get('parent_id'))
        if evidence is None:
            source_index=next((i for i,b in enumerate(blocks) if b['id']==a['source_id']),0)
            for prior in reversed(blocks[:source_index]):
                if b.get('location',{}).get('page') and prior.get('location',{}).get('page')!=b['location']['page']:break
                if prior['id'] in block_scopes:evidence=block_scopes[prior['id']];break
        evidence=evidence or {'record_ids':[],'scope':'unresolved','role':'other','title':''}
        a['record_ids']=list(evidence['record_ids']);a['scope']=evidence['scope']
        a['role']='method' if evidence['role']=='method' else a['kind']
        if len(a['record_ids'])>1:
            a['record_ids']=[];a['scope']='shared';issue('asset_ambiguous','图像所在上下文涉及多个样品，未自动分配。',a['source_id'])
        rec=next((r for r in records if r['id'] in a['record_ids']),None)
        # Asset references use their own block's section, not the final section
        # reached by the extractor. The image itself remains the only bitmap.
        active_table=None
        group('method' if a['role']=='method' else 'result',a['source_id'],rec,title=a.get('caption') or evidence.get('title') or '图片与图表',scope=a['scope'],asset=a)
    for rec in records:
        rec['sample_group']=sample_group(rec)
        rec['member_sample_nos']=member_samples(rec['sample_no'])
        if rec['member_sample_nos']:rec['entity_kind']='composite'
        texts=[f['raw_value'] for f in rec['fields'] if f['key']=='description']
        dev=[f['raw_value'] for f in rec['fields'] if f['key']=='fracture_development']
        if any('不发育' in t for t in texts) and any(t in ['发育','较发育','极发育'] for t in dev):issue('description_difference','汇总表裂隙发育程度与描述中的“不发育”表述不同，保留原文待核对。',next(f['source_id'] for f in rec['fields'] if f['key']=='description'),rec)
        for f in rec['fields']:
            if f['key']=='description' and '组分' in f['raw_value']:
                first=f['raw_value'].split('反射光')[0]
                components=re.findall(r'(?:镜煤|泥质|砂质|方解石|铁质)(?:[，,]?(?:含量)?约|为主，含量约)?\s*(\d+(?:\.\d+)?)\s*%',first)
                if components and sum(map(float,components))<99 and '少量' in first:issue('incomplete_composition',f'原文已列组分数值合计 {sum(map(float,components)):g}%，另有“少量”等表述；可能缺项或口径不同，未补齐。',f['source_id'],rec)
    if not records:issue('no_records','已读取文档，但未可靠识别样品或检测记录，请核对原文及表格结构。')
    for w in document['warnings']:issue('reader_warning',w)
    return {'document':document,'report_type':category,'records':records,'assets':assets,'issues':issues,'summaries':summaries,'content_groups':content_groups,'status':'partial' if issues else 'success'}
