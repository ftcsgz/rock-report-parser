"""Generated report fixtures, including format errors and sample ownership."""
import zipfile

import pytest
from docx import Document

from app.parsing import ReportParser


def fields(record):
    return {field['key']: field for field in record['fields']}


@pytest.mark.parametrize("reverse", [False, True], ids=["renamed", "reordered"])
def test_density_ownership_does_not_depend_on_name_or_column_order(tmp_path, reverse):
    doc = Document()
    doc.add_paragraph("合成密度检测报告")
    rows = [
        ("样品编号", "井号", "真密度(g/cm3)", "视密度(g/cm3)"),
        ("QA-A", "QA井", "1.25", "1.15"),
        ("QA-B", "QA井", "1.52", "1.32"),
    ]
    table = doc.add_table(rows=0, cols=len(rows[0]))
    for row in rows:
        for cell, text in zip(table.add_row().cells, reversed(row) if reverse else row):
            cell.text = text
    document = tmp_path / "unrelated-file-name.docx"
    doc.save(document)
    records = ReportParser().parse(document, tmp_path / "out")["records"]
    assert len(records) == 2
    for record, (sample, well, true_density, apparent_density) in zip(records, rows[1:]):
        assert record["sample_no"] == sample and record["well"] == well
        assert fields(record)["true_density"]["value"] == float(true_density)
        assert fields(record)["apparent_density"]["value"] == float(apparent_density)


def test_text_pdf_table_and_page_source(tmp_path):
    import fitz
    pdf=fitz.open();page=pdf.new_page();page.insert_text((40,40),'合成格式测试：煤岩真密度、视密度检测报告',fontname='china-s',fontsize=12)
    cells=[['样品编号','井号','深度(m)','真密度(g/cm3)'],['TEST-A','TEST-WELL','100.5','1.36'],['TEST-B','TEST-WELL','102.5','1.52']]
    for r,row in enumerate(cells):
        for c,text in enumerate(row):
            rect=fitz.Rect(40+c*125,70+r*35,40+(c+1)*125,70+(r+1)*35);page.draw_rect(rect);page.insert_text((rect.x0+4,rect.y0+20),text,fontname='china-s',fontsize=10)
    path=tmp_path/'synthetic-format-test.pdf';pdf.save(path);pdf.close()
    data=ReportParser().parse(path,tmp_path/'out')
    assert len(data['records'])==2
    assert fields(data['records'][0])['true_density']['value']==1.36
    assert all('page' in b['location'] for b in data['document']['blocks'])

def test_unreadable_docx_and_scan_pdf_fail_explicitly(tmp_path):
    bad=tmp_path/'bad.docx';bad.write_bytes(b'not a document')
    with pytest.raises(zipfile.BadZipFile):ReportParser().parse(bad,tmp_path/'out')
    import fitz
    pdf=fitz.open();pdf.new_page();scan=tmp_path/'no-text.pdf';pdf.save(scan);pdf.close()
    with pytest.raises(ValueError,match='OCR'):ReportParser().parse(scan,tmp_path/'scanout')


@pytest.mark.parametrize('sample_no,depth,expected_issue', [
    ('SYNTHETIC-1', '100.0～110.0', None),
    (None, None, 'no_records'),
    ('SYNTHETIC-1', '110.0～100.0', 'reversed_range'),
])
def test_generic_extraction_keeps_only_specific_issues(tmp_path, sample_no, depth, expected_issue):
    doc = Document()
    doc.add_paragraph('合成格式测试报告')
    if sample_no:
        doc.add_paragraph(f'样品编号：{sample_no}；深度(m)：{depth}')
    else:
        doc.add_paragraph('明确标识的合成夹具，没有样品或检测编号。')
    path = tmp_path / 'synthetic-generic.docx'
    doc.save(path)

    data = ReportParser().parse(path, tmp_path / 'out')
    assert data['report_type'] == '合成格式测试报告'
    assert all(issue['code'] != 'generic_extraction_review' for issue in data['issues'])
    assert [record['sample_no'] for record in data['records']] == ([sample_no] if sample_no else [])
    assert [issue['code'] for issue in data['issues']] == ([expected_issue] if expected_issue else [])
    assert data['status'] == ('partial' if expected_issue else 'success')
    if depth:
        field = fields(data['records'][0])['depth']
        assert field['raw_value'] == depth
        source_ids = {block['id'] for block in data['document']['blocks']}
        assert field['source_id'] in source_ids
        if expected_issue:
            issue = data['issues'][0]
            assert issue['record_id'] == data['records'][0]['id']
            assert issue['source_id'] == field['source_id']
            assert field['value'] == {'min': 110.0, 'max': 100.0}
