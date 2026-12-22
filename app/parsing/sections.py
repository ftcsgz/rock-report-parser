"""Small evidence-based content roles; these never change original source IDs/values."""
from __future__ import annotations
import hashlib
import re
from .fields import compact, make_field
from .headings import heading_issue

IDENTITY_KEYS = {'sample_no', 'well', 'stratum', 'depth', 'testing_no'}


def layout_text(text):
    return bool(re.fullmatch(r'第\d+[组页][,，]?共\d+[组页]', compact(text)))


def layout_table(rows):
    texts = [c['text'] for row in rows for c in row if c['text'].strip()]
    return bool(texts) and all(layout_text(t) for t in texts)


def field_role(field):
    if field['key'] in IDENTITY_KEYS:
        return 'identity'
    name = compact(field.get('raw_name', field.get('label', '')))
    if field['key'] == 'conclusion':
        return 'conclusion'
    if field['key'] == 'description' or re.search(r'特征描述|镜下特征|宏观描述', name):
        return 'narrative'
    if field['value_type'] == 'date' or re.search(r'日期|温度|围压|岩心状态|流动介质|酸液|注入倍数', name):
        return 'condition'
    return 'result'


def symbol_pair(field):
    """A Latin label alone is not enough: its value must be definitional prose."""
    name = compact(field['raw_name'])
    return (bool(re.fullmatch(r'(?:注:|式中:)?[A-Za-z][A-Za-z0-9_/]{0,15}', name))
            and field['value_type'] == 'text'
            and bool(re.search(r'[\u4e00-\u9fff]', field['raw_value']))
            and bool(re.search(r'实验条件下|分别为|表示|是指|渗透率|损害率|系数|应力', field['raw_value'])))


def prose_role(text):
    text = compact(text)
    if re.search(r'结论为|实验结论[:：]|试验结论[:：]', text):
        return 'conclusion'
    if re.match(r'^(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+)[、.．]?[^。；;]{0,35}$', text):
        if re.search(r'原理|方法|装置|流程', text):
            return 'method'
    if re.fullmatch(r'(?:声发射)?样品照片|(?:样品|岩芯)?照片汇总|(?:共享|全部)照片', text):
        return 'shared'
    if re.search(r'工作原理|基本原理|取芯方法|取心方式|流程及', text):
        return 'method'
    return None


def heading_text(text):
    text = str(text or '').strip()
    short = compact(text)
    if ':' in short:
        return None
    if len(short) <= 65 and re.match(r'^表\d+(?:[-－.]\d+)*', short):
        return text
    if 1 < len(short) <= 48 and re.match(r'^(?:[一二三四五六七八九十]+[、.]|\d+(?:\.\d+)*[、.．]?)', short) and not re.search(r'[。；;]|\d+(?:\.\d+)?MPa', short):
        return text
    return None


def implicit_measurement(text):
    """A filled inline form slot without a colon, never a bare unit template.

    Whitespace is mandatory between a Chinese label and its value. Numeric
    exponents in m3/m3, CO2 and unit-only placeholders cannot satisfy this form.
    Preserve the matched value substring, including its precision and spacing.
    """
    token = str(text or '').strip()
    if ':' in compact(token):
        return None
    match = re.fullmatch(
        r'(?P<label>[\u4e00-\u9fff][\u4e00-\u9fff\s（）()/%℃μ³·⁻¹-]{1,35}?)\s+'
        r'(?P<value>(?:\d{4}(?:年|[./-])\d{1,2}(?:月|[./-])\d{1,2}日?'
        r'|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
        r'(?:\s*(?:[~～至–-])\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+))?'
        r'(?:\s*[A-Za-zμµ℃°%³][A-Za-z0-9μµ℃°%³/^·⁻¹+-]*)?))', token)
    return (match['label'].strip(), match['value']) if match else None


def property_value_rows(rows):
    """A vertical property table has one named value per row, optionally a unit.

    Require the entire filled table to agree with this shape. This prevents a
    measurement matrix's first data row becoming its own column headers.
    """
    filled = [row for row in rows if any(c['text'].strip() for c in row)]
    if len(filled) < 2:
        return []
    result = []
    for row in filled:
        if len(row) not in (2, 3):
            return []
        label, value = row[:2]
        name = compact(label['text'])
        if not re.search(r'[\u4e00-\u9fff]', name) or heading_issue(name):
            return []
        field = make_field(label['text'], value['text'], value['id'])
        if field['key'] in IDENTITY_KEYS or field['value_type'] not in ('number', 'range'):
            return []
        if len(row) == 3 and row[2]['text'].strip():
            unit = row[2]
            # A third numeric value is another measurement, not a unit column.
            # Explicit powers/scales and inverse units are retained verbatim.
            token = compact(unit['text'])
            if re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)', token):
                return []
            field['unit'] = unit['text'].strip()
            field['unit_source_id'] = unit['id']
        result.append((field, value['id']))
    return result


def explicit_record_heading(text, records):
    """Only short, explicit sample headings may switch the active known record."""
    text = compact(text)
    # Label/value paragraphs must continue through inline_pairs so a repeated
    # sample identifier cannot swallow later measurements in the same paragraph.
    if ':' in text:
        return None
    if len(text) > 140 or not re.search(r'样品|岩样|岩芯|试验结果|实验结果', text):
        return None
    hits = []
    for record in records:
        sample = compact(record.get('sample_no'))
        if not sample:
            continue
        # A numeric bottle/sample number cannot be inferred from a footnote or
        # formula index such as "注(1)...样品体积".
        if sample.isdecimal() and not re.search(
                r'(?:样品(?:编号|号)?|岩样(?:编号)?|岩芯(?:编号)?)' + re.escape(sample) + r'(?!\d)|(?<!\d)' + re.escape(sample) + r'号(?:样品|岩样|岩芯)', text):
            continue
        # Prevent sample A-1 matching the beginning of A-10 or A-1/2.
        if not re.search(r'(?<![A-Za-z0-9/.-])' + re.escape(sample) + r'(?![A-Za-z0-9/.-])', text):
            continue
        if record.get('well') and '井' in text and compact(record['well']) not in text:
            continue
        hits.append(record)
    return hits[0] if len(hits) == 1 else None


def main_experiment_card(block, fields):
    titles = [c['text'] for row in block.get('rows', []) if len(row) == 1 for c in row]
    if not any(re.search(r'(?:实验|试验|测试|检测)报告', compact(t)) and '续页' not in t for t in titles):
        return False
    keys = {f['key'] for f in fields}
    numerical = [f for f in fields if f['key'] not in IDENTITY_KEYS and f['value_type'] in ('number', 'range')]
    return {'sample_no', 'testing_no'} <= keys and len(numerical) >= 3


def sample_group(record):
    well = record.get('well')
    sample = record.get('sample_no')
    identity = sample or ('检测编号:' + (record.get('testing_no') or record['id']))
    token = '|'.join([compact(well).removesuffix('井'), compact(identity)])
    return {'key': 'sg' + hashlib.sha1(token.encode()).hexdigest()[:18],
            'sample_no': sample, 'well': well,
            'source_ids': list(dict.fromkeys(f['source_id'] for f in record['fields'] if f['key'] in IDENTITY_KEYS))}


def member_samples(sample):
    # The original combined label is retained; only explicit whitespace-separated
    # identifiers after a well prefix become a navigation index.
    original = str(sample or '').strip()
    rest = re.sub(r'^\S*?井\s*', '', original)
    parts = rest.split()
    if '井' in original and parts and all(re.fullmatch(r'[A-Za-z0-9]+(?:[-/]\w+)+', p) for p in parts):
        return list(dict.fromkeys(parts))
    return []
