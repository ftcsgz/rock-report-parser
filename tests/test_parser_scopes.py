"""Sample and experiment scopes in generated Word reports."""
import re

from app.parsing import ReportParser


def field(record, fragment):
    return next(f for f in record['fields'] if fragment in re.sub(r'\s+', '', f['raw_name']))


def test_unknown_scientific_labels_and_actual_ka_values_stay_open(tmp_path):
    from docx import Document
    doc = Document()
    doc.add_paragraph('合成材料检测报告')
    doc.add_paragraph('样品编号：SYN-1')
    doc.add_paragraph('Ka：0.54321mD')
    doc.add_paragraph('注：Ka：合成样本的演示渗透率；Ki：对照样本的演示渗透率')
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = '未收录专业指数'
    table.cell(0, 1).text = '87.0'
    table.cell(1, 0).text = '陌生矿物形态'
    table.cell(1, 1).text = '片状'
    path = tmp_path / 'unknown.docx'
    doc.save(path)
    result = ReportParser().parse(path, tmp_path / 'out')
    r = result['records'][0]
    assert field(r, 'Ka')['raw_value'] == '0.54321mD'
    assert field(r, '未收录专业指数')['raw_value'] == '87.0'
    assert field(r, '陌生矿物形态')['raw_value'] == '片状'
    assert any(g['role'] == 'symbol' for g in r['content_groups'])


def test_main_card_rule_is_structural_and_repeated_identity_is_not_an_instance(tmp_path):
    from docx import Document
    doc = Document()
    for condition, result in [('12.0', '43.00'), ('18.0', '35.00')]:
        card = doc.add_table(rows=1, cols=1)
        card.cell(0, 0).text = '合成试验报告'
        for label, value in [('样品编号', 'ARBITRARY-X'), ('检测编号', 'TEST-ONE'), ('围压(MPa)', condition), ('陌生测量值(MPa)', result), ('温度(℃)', '25')]:
            cells = card.add_row().cells
            cells[0].text = label + '：' + value
        continuation = doc.add_table(rows=2, cols=2)
        continuation.cell(0, 0).merge(continuation.cell(0, 1)).text = '合成试验报告（续页）'
        continuation.cell(1, 0).text = '样品编号'
        continuation.cell(1, 1).text = 'ARBITRARY-X'
    path = tmp_path / 'random-name.docx'
    doc.save(path)
    result = ReportParser().parse(path, tmp_path / 'out')
    assert len(result['records']) == 2
    assert [field(r, '围压')['raw_value'] for r in result['records']] == ['12.0', '18.0']
    assert len({r['sample_group']['key'] for r in result['records']}) == 1


def test_known_sample_heading_requires_whole_identifier():
    from app.parsing.sections import explicit_record_heading
    records = [{'id': 'r1', 'sample_no': 'QA-7/2', 'well': 'QA井'}, {'id': 'r2', 'sample_no': 'QA-7/20', 'well': 'QA井'}]
    assert explicit_record_heading('QA井QA-7/20样品试验结果', records)['id'] == 'r2'
    assert explicit_record_heading('其他井QA-7/20样品试验结果', records) is None
    assert explicit_record_heading('QA-7/20与QA-7/2两样品试验结果', records) is None


def test_repeated_sample_label_does_not_swallow_following_values(tmp_path):
    from docx import Document
    doc = Document()
    doc.add_paragraph('合成试验报告')
    doc.add_paragraph('样品编号：A-1')
    doc.add_paragraph('样品编号：A-1 井深：123.40')
    path = tmp_path / 'repeated-identity.docx'
    doc.save(path)
    result = ReportParser().parse(path, tmp_path / 'out')
    assert len(result['records']) == 1
    record = result['records'][0]
    assert field(record, '井深')['raw_value'] == '123.40'
    assert len([f for f in record['fields'] if f['key'] == 'sample_no']) == 2


def test_unassigned_original_table_remains_accessible_without_invented_owner(tmp_path):
    from docx import Document
    doc = Document()
    doc.add_paragraph('合成实验报告')
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = '实验压力', '观察现象'
    table.cell(1, 0).text, table.cell(1, 1).text = '25.00', '未注明样品归属'
    path = tmp_path / 'unassigned.docx'
    doc.save(path)
    result = ReportParser().parse(path, tmp_path / 'out')
    assert result['records'] == []
    source = next(b for b in result['document']['blocks'] if b['kind'] == 'table')
    groups = [g for g in result['content_groups'] if source['id'] in g['source_ids']]
    assert groups and all(g.get('record_id') is None and g['scope'] == 'report' for g in groups)


def test_long_inline_parameter_cards_keep_filled_values_and_skip_unit_only_slots(tmp_path):
    from docx import Document
    from app.parsing.sections import implicit_measurement
    doc = Document()
    doc.add_paragraph('合成检测报告')
    doc.add_paragraph('样品编号：PARAM-X')
    table = doc.add_table(rows=6, cols=2)
    values = [('初始加载压力  12.00 MPa', '初始温度  35.0 ℃'),
              ('稳定压力：13.00 MPa', '保持温度：36.0 ℃'),
              ('其他条件：干燥', '反应介质：氮气'),
              ('实验日期 2025-03-26', '未知专业参数：8.00'),
              ('占位压力： MPa', '容器容量 cm3'), ('空白条件：', '未填状态：')]
    for row, cells in zip(values, table.rows):
        for text, cell in zip(row, cells.cells):cell.text = text
    path = tmp_path / 'parameter-form.docx'; doc.save(path)
    result = ReportParser().parse(path, tmp_path / 'out')
    record = result['records'][0]
    assert field(record, '初始加载压力')['raw_value'] == '12.00 MPa'
    assert field(record, '稳定压力')['raw_value'] == '13.00 MPa'
    assert field(record, '未知专业参数')['raw_value'] == '8.00'
    assert field(record, '实验日期')['value_type'] == 'date'
    assert implicit_measurement('容器容量 cm3') is None
    assert implicit_measurement('原始生产气油比 m3/m3') is None
