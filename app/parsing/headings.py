"""Shared, open-ended header recognition. Unknown scientific labels remain eligible."""
import re
import unicodedata
from app.field_units import unit_info

def clean(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).replace('：', ':')

def heading_issue(value):
    text = clean(value).strip(':')
    if text in ('','/','／','—','--','未提供','空白'): return 'empty_heading'
    if text in ('图像记录','工作原理'):return 'group_title'
    if re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[~～至–-][+-]?\d+(?:\.\d*)?)?', text): return 'numeric_heading'
    if re.fullmatch(r'第\d+组[,，]共\d+组', text): return 'group_title'
    if re.search(r'[=＝]\s*[+-]?\d', text): return 'measurement_as_heading'
    if len(text)>80 or re.search(r'[。；;]|岩石镜下|岩石主要成分', text): return 'narrative_heading'
    if re.search(r'工作原理|基本原理|统计直方图', text): return 'explanatory_title'
    return None

def is_header_row(cells):
    texts = [clean(c.get('text', '')) for c in cells if c and clean(c.get('text','')) not in ('','/','／','—') and heading_issue(c.get('text',''))!='group_title']
    return len(texts)>=2 and all(not heading_issue(t) and len(t)<=36 for t in texts) and sum(bool(re.search(r'[\u4e00-\u9fffA-Za-z]',t)) for t in texts)>=2

def join_header(parent, child):
    """Preserve levels instead of concatenating a prose row into a column name."""
    parent, child = str(parent or '').strip(), str(child or '').strip()
    if not child or child==parent: return parent
    if heading_issue(child): return parent
    return parent+' / '+child if parent else child

def measurement_pair(text):
    # Layout whitespace may surround '=', but must never glue digits into a number.
    token=unicodedata.normalize('NFKC',str(text or '')).strip()
    match=re.fullmatch(r'([A-Za-z][A-Za-z0-9_]{0,15})\s*=\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:\s*\(([^()]*)\))?',token)
    return (match[1],match[2],match[3] or '') if match else None

def transposed_properties(rows):
    """An explicit 名称 axis followed by a property axis; preserve both levels."""
    result=[]
    for index,row in enumerate(rows[:-1]):
        for axis in row:
            if not clean(axis['text']).endswith('名称'):continue
            following=rows[index+1]
            prop=next((c for c in following if c['column']==axis['column']),None)
            if not prop or not re.search(r'[\u4e00-\u9fff]',prop['text']) or heading_issue(prop['text']) or len(clean(prop['text']))>24:continue
            if not re.search('颜色|含量|产状|形态|特征|组分|比例',clean(prop['text'])):continue
            parents=[clean(c['text']) for c in row if c['column']<axis['column'] and clean(c['text'])]
            parent=' / '.join(parents) or clean(axis['text'])
            for name_cell in row:
                if name_cell['column']<=axis['column'] or heading_issue(name_cell['text']):continue
                target=next((c for c in following if c['column']==name_cell['column']),None)
                if target is None:continue
                name=' / '.join([parent,clean(name_cell['text']),clean(prop['text'])])
                result.append((name,target))
    return result

def is_unit_row(cells):
    texts=[clean(c['text']) for c in cells if c and c['text'].strip()]
    hits=sum(not unit_info(t.strip('()'))[0].startswith('unknown:') or bool(re.match(r'^(?:[×x]?10[-^]|[×x]10)',t)) for t in texts)
    return len(texts)>=2 and hits>=max(2,len(texts)//2) and not any(re.search(r'[\u4e00-\u9fff]',t) for t in texts)
