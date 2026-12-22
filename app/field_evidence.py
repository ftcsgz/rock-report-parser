"""Read original DOCX XML, verified DOC conversion copies and text-layer PDF cells."""
from __future__ import annotations
import re, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from app.parsing.readers import NS, W, text_of, file_hash
from app import pdf_evidence

def compact(value): return re.sub(r'\s+', '', str(value or '')).replace('％','%')

def read_original(path, conversion=None):
    original = Path(path)
    actual = original
    provenance = {'original_path':str(original), 'original_sha256':file_hash(original), 'converted':False}
    if original.suffix.lower()=='.pdf':
        tables,cells=pdf_evidence.read_tables(original)
        return {'provenance':provenance,'cells':cells,'tables':tables,'paragraphs':set(),'format':'pdf'}
    if original.suffix.lower()=='.doc':
        conversion = conversion or {}
        if conversion.get('source_sha256') != provenance['original_sha256']:
            raise ValueError('DOC conversion provenance mismatch')
        actual = Path(conversion['path']); provenance.update(converted=True, conversion_path=str(actual), conversion_sha256=file_hash(actual))
    tables = {}; cells = {}; table_count = 0; paragraphs = []
    with zipfile.ZipFile(actual) as archive:
        parts=['word/document.xml']+sorted(n for n in archive.namelist() if n.startswith(('word/header','word/footer')) and n.endswith('.xml'))
        for part in parts:
            root=ET.fromstring(archive.read(part))
            paragraphs.extend(text_of(p) for p in root.iter(W+'p'))
            def walk(container):
                nonlocal table_count
                for child in container:
                    if child.tag != W+'tbl': continue
                    table_count += 1; number=table_count; rows=[]
                    for ri,tr in enumerate(child.findall('w:tr',NS),1):
                        row=[]; col=1; before=tr.find('w:trPr/w:gridBefore',NS)
                        if before is not None: col+=int(before.get(W+'val','0'))
                        for tc in tr.findall('w:tc',NS):
                            span=tc.find('w:tcPr/w:gridSpan',NS); width=int(span.get(W+'val','1')) if span is not None else 1
                            text='\n'.join(text_of(p) for p in tc.findall('w:p',NS)).strip()
                            cell={'text':text,'row':ri,'column':col,'colspan':width}; row.append(cell)
                            merge=tc.find('w:tcPr/w:vMerge',NS)
                            if merge is not None: cell['vertical_merge']=merge.get(W+'val','continue')
                            cells[(part,number,ri,col)]=text
                            for nested in tc.findall('w:tbl',NS):
                                holder=ET.Element('holder');holder.append(nested);walk(holder)
                            col+=width
                        rows.append(row)
                    tables[(part,number)]=rows
            body=root.find('w:body',NS);walk(body if body is not None else root)
    return {'provenance':provenance,'cells':cells,'tables':tables,'paragraphs':set(map(compact,paragraphs))}

def verify_source(original, location, text):
    if not original: return 'original_unavailable'
    if original.get('format')=='pdf':
        rows=original['tables'].get((pdf_evidence.page_part(location.get('page')),location.get('table')),[])
        if not rows: return 'original_location_unresolved'
        cell=pdf_evidence.matching_cell(rows,location,text)
        return 'original_cell_match' if cell else 'original_cell_mismatch'
    if location.get('table') and location.get('row') and location.get('column'):
        actual=original['cells'].get((location.get('part','word/document.xml'),location['table'],location['row'],location['column']))
        return 'original_cell_match' if actual is not None and compact(actual)==compact(text) else 'original_cell_mismatch'
    if compact(text) in original['paragraphs']: return 'original_paragraph_match'
    return 'original_location_unresolved'
