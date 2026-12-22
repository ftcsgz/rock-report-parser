"""Local Word and table regression cases. All reports in this module are synthetic."""
from docx import Document
import pytest

from app.parsing import ReportParser
from app.parsing.extract import extract


DENSITY = [
    ['样品编号', '井号', '真密度(g/cm3)', '视密度(g/cm3)'],
    ['QA-A', 'QA井', '1.25', '1.15'],
    ['QA-B', 'QA井', '1.52', '1.32'],
]
POROSITY = [
    ['样品编号', '井号', '孔隙度(%)', '渗透率(mD)'],
    ['QA-C', 'QA井', '16.70', '8.40'],
    ['QA-D', 'QA井', '0.00', '2.10'],
]


def parse(tmp_path, *tables, card=False):
    document = Document()
    document.add_paragraph('合成岩心检测报告')
    if card:
        document.add_paragraph('样品编号：QA-1')
    for rows in tables:
        table = document.add_table(rows=0, cols=len(rows[0]))
        for data in rows:
            for cell, value in zip(table.add_row().cells, data):
                cell.text = value
    path = tmp_path / 'fixture.docx'
    document.save(path)
    return ReportParser().parse(path, tmp_path / 'out')


def metrics(parsed):
    return [(r['sample_no'], f['label'], f['value'], f['unit'])
            for r in parsed['records'] for f in r['fields'] if f['value_type'] == 'number']


def test_switch_metrics_preserves_source_rows_and_zero(tmp_path):
    combined = parse(tmp_path, DENSITY + POROSITY)
    separate = parse(tmp_path, DENSITY, POROSITY)
    assert metrics(combined) == metrics(separate)
    assert metrics(combined)[-4:] == [
        ('QA-C', '孔隙度', 16.70, '%'), ('QA-C', '渗透率', 8.40, 'mD'),
        ('QA-D', '孔隙度', 0.00, '%'), ('QA-D', '渗透率', 2.10, 'mD')]
    blocks = {b['id']: b for b in combined['document']['blocks']}
    for index, record in enumerate(combined['records']):
        for column, field in enumerate(record['fields'], 1):
            original = blocks[field['source_id']]
            assert original['text'] == field['raw_value']
            assert original['location']['table'] == 1
            assert original['location']['row'] == (2, 3, 5, 6)[index]
            assert original['location']['column'] == column


def test_repeated_page_heading_and_reordered_columns(tmp_path):
    page = [['渗透率(mD)', '孔隙度(%)', '样品编号', '井号'], ['2.10', '0', 'QA-D', 'QA井']]
    data = parse(tmp_path, DENSITY[:2] + [DENSITY[0], DENSITY[2]] + page)
    assert [r['sample_no'] for r in data['records']] == ['QA-A', 'QA-B', 'QA-D']
    assert metrics(data)[-2:] == [('QA-D', '渗透率', 2.10, 'mD'), ('QA-D', '孔隙度', 0., '%')]


@pytest.mark.parametrize('well, count', [('QA井', 1), ('QB井', 2)])
def test_reused_identifier_keeps_well_and_all_readings(tmp_path, well, count):
    data = parse(tmp_path, DENSITY[:2] + [POROSITY[0], ['QA-A', well, '8.00', '2.52']])
    assert len(data['records']) == count
    assert len({r['id'] for r in data['records']}) == count
    assert metrics(data)[-2:] == [('QA-A', '孔隙度', 8., '%'), ('QA-A', '渗透率', 2.52, 'mD')]
    assert data['records'][-1]['well'] == well
    if count == 2:
        assert all(not r['details'] for r in data['records'])


def test_separate_unit_rows_rebuilt_on_change(tmp_path):
    data = parse(tmp_path, [
        ['样品编号', '井号', '真密度', '视密度'], ['', '', 'g/cm3', 'g/cm3'], DENSITY[1],
        ['样品编号', '井号', '孔隙度', '渗透率'], ['', '', '%', 'mD'], POROSITY[1]])
    assert metrics(data) == [('QA-A', '真密度', 1.25, 'g/cm³'), ('QA-A', '视密度', 1.15, 'g/cm³'),
                             ('QA-C', '孔隙度', 16.7, '%'), ('QA-C', '渗透率', 8.4, 'mD')]


def test_lost_identity_does_not_reuse_sample_or_old_metrics(tmp_path):
    data = parse(tmp_path, DENSITY[:2] + [['序号', '测点号', '孔隙度(%)', '渗透率(mD)'],
                                         ['1', '2', '8', '4']])
    assert [r['sample_no'] for r in data['records']] == ['QA-A']
    assert any(i['code'] == 'unresolved_table_section' for i in data['issues'])
    assert any(b['text'] == '8' for b in data['document']['blocks'])


def test_summaries_and_later_header_at_a_caption_anchor(tmp_path):
    data = parse(tmp_path, [
        ['序号', '测点宽度μm', '测点数', '频率%'], ['1', '2.50', '4', '50'],
        ['测点总数', '8', '最大值μm', '6.24'],
        ['组号', '数量', '比例%', '深度(m)'], ['1', '4', '10', '2400']], card=True)
    table = next(b for b in data['document']['blocks'] if b['kind'] == 'table')
    anchor = table['rows'][3][0]['id']
    output = extract(data['document'], [{'id': 'chart', 'source_id': anchor, 'kind': 'image',
                                         'caption_source_id': anchor, 'caption': '组号'}])
    details = output['records'][0]['details']
    assert [[f['label'] for f in d['fields']] for d in details] == [
        ['序号', '测点宽度', '测点数', '频率'], ['测点总数', '最大值'], ['组号', '数量', '比例', '深度']]
    assert details[1]['fields'][0]['source_id'] == table['rows'][2][1]['id']
    assert details[1]['fields'][1]['value'] == 6.24


def test_wide_distribution_and_local_group_headers(tmp_path):
    data = parse(tmp_path, [
        ['序号', '粒径区间', '面积频率'], ['', 'φ值', '累积%'], ['1', '0', '55'],
        ['粒级分布', '粗砂0＜φ≤1', '细砂2＜φ≤3'], ['', '33.5%', '66.5%'],
        ['第一组，%', '第二组，%', '第三组，%'], ['类型甲', '类型乙', '类型丙'], ['0', '60', '40']], card=True)
    details = data['records'][0]['details']
    assert len(details) == 3
    assert details[1]['fields'][2]['raw_name'] == '细砂2＜φ≤3'
    assert details[1]['fields'][2]['value'] == 66.5
    assert details[2]['fields'][1]['raw_name'] == '第二组，% / 类型乙'
    assert details[2]['fields'][1]['unit'] == '%'


def test_formula_and_missing_values_are_data(tmp_path):
    data = parse(tmp_path, [['组分名称', '化学式', '浓度%'], ['甲烷', 'CH4', '60'],
                            ['乙烷', 'C2H6', '/'], ['水', 'H2O', '40']], card=True)
    details = data['records'][0]['details']
    assert len(details) == 3
    assert details[1]['fields'][-1]['value'] is None
    assert details[2]['fields'][-1]['raw_name'] == '浓度%'


def test_statistic_labels_belong_to_numeric_cells(tmp_path):
    document = Document()
    document.add_paragraph('合成岩心检测报告')
    table = document.add_table(rows=3, cols=6)
    for index, row in enumerate([['样品编号', 'S-1', '井号', 'QA井', '层位', 'S1'],
                                 ['孔隙半径μm', '最大值', '2.50', '喉道半径μm', '最大值', '1.25'],
                                 ['', '最小值', '0.10', '', '最小值', '0']]):
        for cell, value in zip(table.rows[index].cells, row):
            cell.text = value
    for col in (0, 3):
        table.cell(1, col).merge(table.cell(2, col))
    path = tmp_path / 'stats.docx'
    document.save(path)
    parsed = ReportParser().parse(path, tmp_path / 'out')
    fields = [f for f in parsed['records'][0]['fields'] if 'header_source_ids' in f]
    assert [(f['raw_name'], f['value']) for f in fields] == [
        ('孔隙半径μm / 最大值', 2.50), ('喉道半径μm / 最大值', 1.25),
        ('孔隙半径μm / 最小值', 0.10), ('喉道半径μm / 最小值', 0)]
    assert all(f['unit'] in ('µm', 'μm') for f in fields)
    sources = {b['id']: b for b in parsed['document']['blocks']}
    assert all(sources[f['source_id']]['text'] == f['raw_value'] for f in fields)
    assert fields[0]['header_source_ids'][0] == fields[2]['header_source_ids'][0]


def test_metadata_cards_not_cut_at_testing_id(tmp_path):
    data = parse(tmp_path, [['检测编号', 'T-1', '样品状态', '干燥'],
                            ['样品编号', 'QA-1', '水密度(g/cm3)', '1.005'],
                            ['井号', 'QA井', '测量温度(℃)', '25']])
    assert len(data['records']) == 1
    assert data['records'][0]['sample_no'] == 'QA-1'


def test_symbol_placeholders_and_empty_dates_are_not_measurements():
    from app.parsing.extract import inline_pairs
    assert inline_pairs('取芯方向 45[w:sym font=Symbol char=F0B0]、90[w:sym font=Symbol char=F0B0]', 's') == []
    assert inline_pairs('签发日期：  年  月   日', 's') == []
    assert inline_pairs('签发日期：2026年 1月 2日', 's')[0]['value_type'] == 'date'


@pytest.mark.parametrize('text,label,unit', [
    ('检测项目Test Items', '检测项目TestItems', ''),
    ('Systems', 'Systems', ''),
    ('Ka\nmD', 'Ka', 'mD'),
    ('Duration ms', 'Duration', 'ms'),
    ('Time s', 'Time', 's'),
    ('时长ms', '时长', 'ms'),
    ('T2ms', 'T2', 'ms'),
    ('Pressure(MPa)', 'Pressure', 'MPa'),
    ('Radius/μm', 'Radius', 'μm'),
])
def test_unit_suffix_has_a_boundary(text, label, unit):
    from app.field_units import split_heading
    found, actual = split_heading(text)
    assert found == label
    assert actual.replace('µ', 'μ') == unit


def project(rows, row, column, name, unit='', raw=None):
    from app.field_quality import normalize_one
    table = [[dict(text=text, row=i, column=j, colspan=1) for j, text in enumerate(line, 1)]
             for i, line in enumerate(rows, 1)]
    source = rows[row - 1][column - 1]
    cache = {'tables': {'t': table}, 'evidence': {'p|s': {
        'status': 'original_cell_match', 'location': {'row': row, 'column': column},
        'table_ref': 't', 'text': source}}}
    value = {'id': 1, 'field_key': 'qa', 'raw_name': name, 'raw_value': source if raw is None else raw,
             'value_type': 'number', 'unit': unit, 'source_id': 's'}
    return normalize_one(value, {'id': 'r', 'report_id': 'p', 'record_type': '实验'},
                         {'report_type': '合成'}, {'label': name}, cache)


def test_known_fields_must_match_the_local_header_and_column():
    table = DENSITY + POROSITY
    assert project(table, 2, 3, '真密度(g/cm3)', 'g/cm³')['value_status'] == 'valid'
    assert project(table, 2, 4, '真密度(g/cm3)', 'g/cm³')['value_status'] == 'interpretation_unresolved'
    assert project(table, 5, 3, '真密度(g/cm3)', 'g/cm³')['value_status'] == 'interpretation_unresolved'
    second = project(table, 5, 3, '孔隙度(%)', '%')
    assert second['value_status'] == 'valid'
    assert '孔隙度' in second['evidence']['header_context']
    assert '真密度' not in second['evidence']['header_context']


def test_separate_unit_rows_belong_only_to_their_own_segment():
    rows = [['样品编号', '测点压力', '测点宽度'], ['', 'MPa', 'mm'], ['A', '2', '30'],
            ['样品编号', '测点压力', '测点宽度'], ['', 'kPa', 'cm'], ['B', '2', '30'],
            ['样品编号', '测点压力', '测点宽度'], ['C', '2', '30']]
    assert project(rows, 3, 2, '测点压力')['numeric_value'] == 2
    assert project(rows, 6, 2, '测点压力')['numeric_value'] == pytest.approx(.002)
    assert project(rows, 6, 3, '测点宽度')['numeric_value'] == 300
    assert project(rows, 6, 2, '测点压力', 'MPa')['value_status'] == 'unit_unresolved'
    assert project(rows, 8, 2, '测点压力', 'MPa')['value_status'] == 'unit_unresolved'


def test_local_headers_and_statistical_rows_cannot_verify_each_other():
    rows = [['序号', '测点数', '测点宽度μm', '面积频率%'], ['1', '2', '2.50', '40'],
            ['测点总数', '8', '最大值μm', '6.24']]
    assert project(rows, 3, 2, '测点总数')['value_status'] == 'valid'
    assert project(rows, 3, 2, '测点数')['value_status'] == 'interpretation_unresolved'
    assert project(rows, 3, 4, '面积频率%', '%')['value_status'] == 'interpretation_unresolved'


def test_inline_measurements_need_a_complete_matching_pair():
    rows = [['D5 = 2.10', '测点压力  12.00 MPa', 'D5 = 2 10']]
    assert project(rows, 1, 1, 'D5', raw='2.10')['value_status'] == 'valid'
    assert project(rows, 1, 2, '测点压力', 'MPa', '12.00 MPa')['value_status'] == 'valid'
    assert project(rows, 1, 3, 'D5', raw='210')['value_status'] == 'interpretation_unresolved'


def test_short_child_label_remains_distinct_from_parent(tmp_path):
    data = parse(tmp_path, [['石英类', '长石类'], ['石英', '斜长石'], ['50', '50']], card=True)
    fields = data['records'][0]['details'][0]['fields']
    assert [f['raw_name'] for f in fields] == ['石英类 / 石英', '长石类 / 斜长石']


def test_unmapped_mass_per_volume_is_not_dimensionless():
    rows = [['序号', '重质含量,g/m³'], ['1', '2.00']]
    result = project(rows, 2, 2, '重质含量,g/m³')
    assert result['value_status'] == 'unit_unresolved'
    assert result['unit'] == 'g/m3'


def test_stored_units_in_a_single_layout_with_text_limits():
    rows = [['分级', '孔径'], ['<  2.50', '<  2.50'], ['<  0.02', '0.02']]
    result = project(rows, 3, 2, '孔径', 'mm')
    assert result['value_status'] == 'valid'
    assert result['unit'] == 'mm'
    assert result['numeric_value'] == .02
