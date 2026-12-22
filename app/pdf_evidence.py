"""Verify PDF cells against their text layer and the local sample matrix."""
from __future__ import annotations

import re
import threading
from collections import Counter

from app.field_units import unit_info, unit_token
from app.parsing.fields import key_for
from app.parsing.headings import is_header_row


# PyMuPDF table extraction shares process state. A query can recheck a PDF
# while another upload is being read by the parser worker.
PDF_LOCK = threading.RLock()


def page_part(page):
    """Table numbers restart at one on every page."""
    return f'pdf/page-{page}'


def table_rows(table):
    """Match PyMuPDF's extracted text to the rectangle of the same grid cell."""
    grid = table.rows
    for i, values in enumerate(table.extract()):
        boxes = grid[i].cells if i < len(grid) else []
        row = []
        for j, value in enumerate(values):
            box = boxes[j] if len(boxes) == len(values) else None
            row.append({'row': i + 1, 'column': j + 1, 'colspan': 1, 'text': value or '',
                        'bbox': [round(v, 3) for v in box] if box else None})
        yield row


def _mark_measurements(rows):
    """Only a plain, explicit, single-level sample matrix can establish ownership."""
    active = None
    for row in rows:
        if is_header_row(row):
            # A new section invalidates the last one even if the new header
            # is incomplete, merged, or lacks a sample identifier.
            active = None
            if not all(cell['verified'] for cell in row):
                continue
            columns = [key_for(cell['text']) for cell in row]
            keys = [key for key, _, _ in columns]
            counts = Counter(keys)
            if counts['sample_no'] != 1 or counts['well'] > 1:
                continue
            metrics = {i: unit for i, (key, _, unit) in enumerate(columns)
                       if counts[key] == 1 and unit and not unit_info(unit)[0].startswith('unknown:')}
            if metrics:
                active = row, keys.index('sample_no'), keys.index('well') if 'well' in keys else None, metrics
            continue
        if active is None:
            continue
        header, sample_col, well_col, metrics = active
        if (len(row) != len(header) or not row[sample_col]['verified']
                or (well_col is not None and not row[well_col]['verified'])
                or not any(re.match(r'^[+\-.\d]', row[i]['text'].strip()) for i in metrics)):
            active = None
            continue
        for index, unit in metrics.items():
            row[index]['measurement'] = {
                'header': header[index]['text'], 'unit': unit,
                'sample_no': row[sample_col]['text'].strip(),
                'well': row[well_col]['text'].strip() if well_col is not None else None,
            }


def read_tables(path):
    """Reread the original without extracting or saving any assets."""
    import pymupdf

    tables = {}
    cells = {}
    try:
        with PDF_LOCK, pymupdf.open(path) as document:
            if document.is_encrypted or not document.is_pdf:
                raise ValueError('无法读取 PDF 原件')
            for page in document:
                part = page_part(page.number + 1)
                text_page = page.get_textpage()
                if not text_page.extractText().strip():
                    continue
                for number, table in enumerate(page.find_tables().tables, 1):
                    rows = list(table_rows(table))
                    for row in rows:
                        for cell in row:
                            box = cell['bbox']
                            text = cell['text'].strip()
                            # Do not collapse spaces between digits. An unverified
                            # rectangle, empty slot or merged continuation is not evidence.
                            cell['verified'] = bool(box and text and text == page.get_textbox(
                                pymupdf.Rect(box), textpage=text_page).strip())
                            if cell['verified']:
                                cells[part, number, cell['row'], cell['column']] = text
                    _mark_measurements(rows)
                    tables[part, number] = rows
    except RuntimeError as exc:
        raise ValueError('无法核验 PDF 原件') from exc
    return tables, cells


def matching_cell(rows, location, text):
    """Return a verified cell only at the original page, table, grid and rectangle."""
    if any(type(location.get(k)) is not int or location[k] < 1 for k in ('page', 'table', 'row', 'column')):
        return None
    if location.get('part') != page_part(location['page']):
        return None
    i, j = location['row'] - 1, location['column'] - 1
    if i >= len(rows) or j >= len(rows[i]):
        return None
    cell = rows[i][j]
    if (cell.get('verified') and cell['bbox'] == location.get('bbox')
            and cell['text'].strip() == str(text or '').strip()):
        return cell
    return None


def measurement_matches(evidence, value, record, unit):
    """A matching numeric string alone cannot prove its field, unit or owner."""
    proof = evidence.get('pdf_measurement')
    if not proof or evidence.get('status') != 'original_cell_match':
        return False
    return (proof['sample_no'] == record.get('sample_no')
            and (proof['well'] is None or proof['well'] == record.get('well'))
            and proof['header'].strip() == str(value.get('raw_name') or '').strip()
            and unit_token(proof['unit']) == unit_token(unit)
            and (not value.get('unit') or unit_token(proof['unit']) == unit_token(value['unit']))
            and evidence['text'].strip() == str(value.get('raw_value')).strip())
