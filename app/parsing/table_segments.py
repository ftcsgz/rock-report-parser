"""Resolve local headers inside physical tables without changing source coordinates."""
import re

from app.field_units import unit_info
from .fields import compact, known_label, make_field, name_unit
from .headings import heading_issue, is_header_row, is_unit_row, join_header

SAMPLE_LABELS = ('样品编号', '样号', '样品号', '样品编码')


def matrix_header(row):
    """An explicit sample/test axis, rather than a metadata label followed by its ID."""
    if not any('样' in c['text'] or '检' in c['text'] for c in row):
        return False
    texts = [compact(c['text']) for c in row if c['text'].strip()]
    if len(texts) < 2 or any(':' in t for t in texts):
        return False
    names = [name_unit(t)[0] for t in texts]
    sample = any(name in SAMPLE_LABELS for name in names)
    if not (sample or '检测编号' in names):
        return False
    for j, name in enumerate(names[:-1]):
        if name not in (*SAMPLE_LABELS, '检测编号'):
            continue
        candidate = texts[j + 1]
        if re.search(r'\d', candidate) and not known_label(candidate) and not re.search(
                r'体积|孔隙|含量|长度|半径|密度|压力|温度|MgCO|CaCO', candidate):
            return False
    if sum(bool(re.fullmatch(r'[\d./~～-]+', t) or re.match(r'AJC\d', t)) for t in texts) >= 2:
        return False
    # The sample number can move when the next section changes its columns.
    if sum(map(known_label, texts)) >= 3 or (sample and len(texts) >= 3 and names[0] in SAMPLE_LABELS):
        return True
    return (sample and label_row(row)
            and (any(name_unit(t)[1] for t in texts)
                 or (len(texts) >= 3 and all(re.search(r'[\u4e00-\u9fff]', t) for t in texts))))


def label_row(cells):
    """Avoid treating scientific notation or values with suffix units as new headers."""
    if not is_header_row(cells):
        return False
    for c in cells:
        text = compact(c['text'])
        if text in ('/', '／', '—', '--') or ':' in re.sub(r'\([^()]*\)', '', text):
            return False
        if re.match(r'^[<>≤≥~～]?[+-]?(?:\d|\.\d)', text):
            return False
    return True


def metric_heading(cells):
    if not label_row(cells) or any(compact(c['text']) in (*SAMPLE_LABELS, '检测编号') for c in cells):
        return False
    return any(known_label(c['text']) or name_unit(c['text'])[1] for c in cells)


def statistic_fields(cells, line):
    """Rows of [metric, statistic, reading], possibly with a merged metric."""
    if len(cells) < 3 or len(cells) % 3:
        return []
    result = []
    for i in range(0, len(cells), 3):
        parent, stat, value = cells[i:i + 3]
        label = line[parent['column'] - 1]
        if (compact(stat['text']) not in {'最小值', '最大值', '平均值', '中位数', '标准差'}
                or heading_issue(label['text']) or ':' in compact(label['text'])):
            return []
        field = make_field(join_header(label['text'], stat['text']), value['text'], value['id'])
        if field['value_type'] not in ('number', 'range', 'null'):
            return []
        if not field['unit']:
            field['unit'] = name_unit(label['text'])[1]
        field['header_source_ids'] = [label.get('origin_id', label['id']), stat['id']]
        result.append(field)
    return result


def horizontal_pairs(cells):
    """Detect embedded summary rows such as count | n | maximum | x | minimum | y."""
    if len(cells) < 4:
        return []
    pairs = []
    i = len(cells)
    while i >= 2:
        key, value = cells[i-2:i]
        label = compact(key['text'])
        if not re.search(r'[\u4e00-\u9fff]', label) or heading_issue(label) or ':' in label:
            break
        field = make_field(key['text'], value['text'], value.get('id'))
        if field['value_type'] not in ('number', 'range'):
            break
        pairs.append(field)
        i -= 2
    # Some tables prefix the measurements with a group or method name. A lone
    # text + number could also be a normal data row such as a material name.
    if len(pairs) < 2 or i > 2 or any(re.search(r'\d', c['text']) for c in cells[:i]):
        return []
    return list(reversed(pairs))


def matrix_labels(header_rows, sample_col):
    """Build a fresh column map for this segment, including separate unit rows."""
    labels = []
    for j, top in enumerate(header_rows[0]):
        pieces = []
        for row in header_rows:
            cell = row[j]
            if not cell or not cell['text'] or compact(cell['text']) in {compact(t) for t in pieces}:
                continue
            pieces.append(cell['text'])
        if j == sample_col:
            pieces = [top['text']]
        labels.append(''.join('('+p+')' if i and is_unit(p) else p for i, p in enumerate(pieces)))
    return labels


def is_unit(text):
    return bool(text) and not unit_info(text)[0].startswith('unknown:')


def measurements(rows, grid, used_cells, transposed):
    """Yield local row fields and their actual first source. Never reuse a stale header."""
    labels = []
    header_ids = set()
    seen_data = False
    for raw, row in zip(rows, grid):
        if not raw or any('以下' in c['text'] for c in raw):
            continue
        # A chart in the preceding row can have its caption anchored to the
        # next header's first cell. It must not conceal the other column names.
        new_heading = seen_data and label_row(raw) and not is_unit_row(raw)
        if not new_heading and any(c['id'] in used_cells for c in raw):
            continue
        if not labels or new_heading:
            if transposed and not any(re.search('编号|序号', c['text']) for c in raw):
                continue
            if not is_header_row(raw):
                continue
            labels = [c['text'] if c else '' for c in row]
            header_ids = {c['id'] for c in raw}
            seen_data = False
            continue
        if is_unit_row(raw):
            if not seen_data:
                for j, c in enumerate(row):
                    if c and labels[j] and is_unit(c['text']) and not name_unit(labels[j])[1]:
                        labels[j] += '(' + c['text'] + ')'
            continue
        if not seen_data and label_row(raw):
            header_ids.update(c['id'] for c in raw)
            for j, c in enumerate(row):
                if c and c['text'] and c['text'] not in labels[j].split(' / '):
                    labels[j] = join_header(labels[j], c['text'])
            continue
        if not any(re.search(r'\d', c['text']) for c in raw):
            continue
        fields = horizontal_pairs(raw)
        if fields:
            yield fields, raw[0]['id']
            seen_data = True
            continue
        fields = []
        for cell in raw:
            j = cell['column'] - 1
            if labels[j] and not heading_issue(labels[j]):
                value = row[j]
                source = value.get('origin_id', value['id'])
                if source in header_ids:
                    continue
                field = make_field(labels[j], value['text'], source)
                if not field['unit'] and ' / ' in labels[j]:
                    # A spanning label can provide e.g. % for all its children.
                    units = {name_unit(level)[1] for level in labels[j].split(' / ')} - {''}
                    if len(units) == 1:
                        field['unit'] = units.pop()
                fields.append(field)
        if fields:
            yield fields, raw[0]['id']
            seen_data = True
