"""Compact query correctness and cache invalidation, only in explicit QA MySQL."""
import csv
import hashlib
import io
import json
import os
import uuid
from types import SimpleNamespace
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import api
from app.config import get_settings
from app.db import session_scope
from app.jobs import persist_result
from app.measurement_display import converted_expression, source_display
from app.models import Report
from tests.test_numeric_quality import sample
from tests.test_catalog_stats import reports as catalog_reports, field
from tests.test_report_deletion import document_bytes

client = TestClient(api.app)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, request):
    if request.node.get_closest_marker('mysql') is None:
        return
    database = os.environ.get('ROCK_REPORT_QA_DATABASE', '')
    assert database.startswith('rock_report_numeric_qa_'), 'Explicit isolated QA DB required'
    assert get_settings()['mysql']['database'] == database
    monkeypatch.setattr(api, 'recover_tasks', lambda: None)


def post(body):
    response = client.post('/api/query', json=body)
    assert response.status_code == 200, response.text
    return response.json()


def fields(kind='', known=None):
    params = {'compact': True, 'report_type': kind}
    if known is not None:
        params['known_version'] = known
    response = client.get('/api/fields', params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.mysql
def test_multivalue_order_is_identical_across_query_paths_and_csv(catalog_reports):
    _, _, report = catalog_reports('ordered', [field(raw) for raw in ['2', '0', '2', '1']])
    body = {'report_type': report['report_type']}
    for compact in (True, False):
        data = post({**body, 'compact': compact})
        assert data['items'][0]['values']['true_density'] == [2, 0, 1]
    exported = client.post('/api/export', json=body)
    assert exported.status_code == 200
    header, record = list(csv.reader(io.StringIO(exported.content.decode('utf-8-sig'))))
    assert json.loads(record[header.index('真密度 (g/cm³)')]) == [2, 0, 1]


@pytest.mark.parametrize('projected', [True, False])
@pytest.mark.mysql
def test_depth_with_only_a_printed_unit_is_empty(catalog_reports, monkeypatch, projected):
    if not projected:
        monkeypatch.setattr(api, 'ensure_projection', lambda *args, **kwargs: False)
    blank = dict(key='depth', label='深度', raw_name='深度', raw_value='m', value='m',
                 value_type='text', unit='m', source_id='s')
    _, _, report = catalog_reports('blank_depth', [blank])
    body = {'report_type': report['report_type'], 'filters': [{'field': 'depth', 'op': 'is_empty'}]}
    for compact in (True, False):
        data = post({**body, 'compact': compact})
        assert data['total'] == 1 and data['items'][0]['values']['depth'] is None
    response = client.post('/api/export', json=body)
    assert response.status_code == 200
    header, record = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
    assert record[next(i for i, name in enumerate(header) if name == '深度' or name.startswith('深度 ('))] == ''


@pytest.mark.parametrize('projected', [True, False])
@pytest.mark.mysql
def test_file_name_filters_report_records_and_complete_csv(catalog_reports, monkeypatch, projected):
    first, task, data = catalog_reports('filename', [field('2')])
    data['records'].append(dict(data['records'][0], id='b', sample_no='B'))
    persist_result(first, task, data)
    second, _, _ = catalog_reports('same_name', [field('1')])
    other, _, _ = catalog_reports('similar_name', [field('1')])
    keyword = uuid.uuid4().hex + '%_'
    name = keyword + '合成报告.docx'
    with session_scope() as session:
        for report_id in (first, second):
            session.get(Report, report_id).file_name = name
        session.get(Report, other).file_name = keyword[:-2] + 'AB合成报告.docx'
    if not projected:
        monkeypatch.setattr(api, 'ensure_projection', lambda *args, **kwargs: False)

    condition = {'field': 'file_name', 'op': 'contains', 'value': keyword}
    for compact in (False, True):
        catalog = client.get('/api/fields', params={'report_type': data['report_type'], 'compact': compact}).json()
        assert [f['key'] for f in catalog['items'][:2]] == ['sample_no', 'file_name']
        entry = catalog['items'][1]
        assert entry['label'] == '报告名称' and entry['group'] == 'common' and entry['common_priority']
        assert entry['search_only'] and entry['supported_ops'] == ['contains', 'eq']
        assert '文件名' in entry['aliases']
        hits = post({'filters': [condition], 'compact': compact})
        assert hits['total'] == 3 and {r['report_id'] for r in hits['items']} == {first, second}
        assert 'file_name' not in [c['key'] for c in hits['columns']]
        assert post({'filters': [dict(condition, op='eq')], 'compact': compact})['total'] == 0
        assert post({'filters': [dict(condition, op='eq', value=name.upper())], 'compact': compact})['total'] == 0

    exact = dict(condition, op='eq', value=name)
    scoped = {'report_type': data['report_type'], 'filters': [exact], 'page_size': 1, 'page': 2}
    page = post(scoped)
    assert page['total'] == 2 and [r['sample_no'] for r in page['items']] == ['B']
    combined = post({**scoped, 'page': 1, 'filters': [exact, {'field': 'sample_no', 'op': 'eq', 'value': 'A'}]})
    assert combined['total'] == 1 and combined['items'][0]['report_id'] == first
    export = client.post('/api/export', json=scoped)
    assert export.status_code == 200
    header, *rows = csv.reader(io.StringIO(export.content.decode('utf-8-sig')))
    assert header[0] == '报告文件' and '报告名称' not in header
    assert [row[0] for row in rows] == [name, name]
    for invalid in (dict(exact, op='gt'), dict(exact, op='is_empty'), dict(exact, value='')):
        assert client.post('/api/query', json={'filters': [invalid]}).status_code == 422


@pytest.mark.parametrize('extra', [
    {}, {'sort_by': 'true_density', 'sort_order': 'desc'},
    {'page': 2, 'page_size': 2},
    {'filters': [{'field': 'true_density', 'op': 'eq', 'value': 0}]},
    {'filters': [{'field': 'true_density', 'op': 'gt', 'value': 1}]},
    {'filters': [{'field': 'true_density', 'op': 'between', 'value': [1.5, 1.6]}]},
    {'filters': [{'field': 'true_density', 'op': 'is_empty'}]},
    {'filters': [{'field': 'original_text', 'op': 'contains', 'value': '明确标识'}]},
])
@pytest.mark.mysql
def test_compact_keeps_legacy_ids_values_columns_filters_sort_and_pagination(sample, extra):
    body = {'report_type': sample[1], 'page_size': 100, **extra}
    ordinary = post(body)
    compact = post({**body, 'compact': True})
    assert compact['total'] == ordinary['total']
    assert compact['page'] == ordinary['page'] and compact['page_size'] == ordinary['page_size']
    assert [r['id'] for r in compact['items']] == [r['id'] for r in ordinary['items']]
    assert [r['values'] for r in compact['items']] == [r['values'] for r in ordinary['items']]
    wanted = ('key', 'label', 'unit', 'value_type')
    assert [{k: c.get(k) for k in wanted} for c in compact['columns']] == [
        {k: c.get(k) for k in wanted} for c in ordinary['columns']]
    assert not {'quality_scopes', 'numeric_quality', 'match_notes'} & compact.keys()
    assert all(not {'fields', 'details', 'payload', 'raw_values', 'field_quality'} & r.keys()
               for r in compact['items'])


@pytest.mark.mysql
def test_compact_omits_unused_statistics_but_keeps_detail_and_export(sample, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Compact UI must not calculate hidden quality statistics')
    import app.query_quality as quality
    import app.catalog_stats as statistics
    monkeypatch.setattr(api, 'exclusions', forbidden)
    monkeypatch.setattr(quality, 'summary', forbidden)
    monkeypatch.setattr(statistics, 'statistics', forbidden)
    catalog = fields(sample[1])
    assert catalog['items'] and 'statistics' not in catalog and 'review_items' not in catalog
    data = post({'report_type': sample[1], 'compact': True, 'page_size': 100})
    normal = next(r for r in data['items'] if r['sample_no'] == 'NORMAL')
    detail = client.get('/api/records/' + normal['id'])
    assert detail.status_code == 200 and detail.json()['fields']
    exported = client.post('/api/export', json={'report_type': sample[1], 'compact': True})
    assert exported.status_code == 200 and exported.content.startswith(b'\xef\xbb\xbf')


@pytest.mark.parametrize('raw,unit,factor,normalized,kind,expected', [
    ('1.30', 'g/cm³', '1', '1.3', 'number', '1.30'),
    (0, '', '1', '0.0', 'number', '0'),
    ('1.200e-4', 'mD', '1.0', '0.00012', 'number', '1.200e-4'),
    ('0.004560', 'mD', '1.0', '0.00456', 'number', '0.004560'),
    ('-1.250 ~ -0.500 cm', 'cm', '10', '{"min":-12.5,"max":-5.0}', 'range', {'min':'-12.50','max':'-5.00'}),
    ('1.12345678901234567890123456789012345', 'cm', '10', '11.234567890123458',
     'number', '11.2345678901234567890123456789012345'),
    ('1.30 MPa', 'mD', '1', '1.3', 'number', None),
    ('P=1.30 (MPa)', 'MPa', '1', '1.3', 'number', '1.30'),
    ('P=1.30 (MPa)', 'mD', '1', '1.3', 'number', None),
    ('1.38', 'mD', '1', '1.3', 'number', None),
    ('<0.0001', 'mD', '1', '0.0001', 'number', None),
    ('2 500', 'm', '1', '2500', 'number', None),
])
def test_source_display_precision(raw,unit,factor,normalized,kind,expected):
    row = SimpleNamespace(source_text=raw,source_unit=unit,source_factor=factor,
                          text_value=normalized,value_type=kind)
    assert source_display(row) == expected


@pytest.mark.parametrize('text,label,source,target,factor,expected', [
    ('<  2.50', '孔径', 'µm', 'mm', '.001', '<  0.00250'),
    ('>=0.00', '粒级', 'μm', 'mm', .001, '>=0.00000'),
    ('～10', '孔径', 'μm', 'mm', .001, '～0.010'),
    ('5.0 * 3.50', '大小μm', 'μm', 'mm', .001, '0.0050 * 0.00350'),
    ('2×3', '尺寸', 'cm', 'mm', 10, '20×30'),
    ('≥-2.50', '深度', 'cm', 'm', .01, '≥-0.0250'),
    ('5*3', '编号', 'µm', 'mm', .001, '5*3'),
    ('5×3', '大小', 'kPa', 'MPa', .001, '5×3'),
    ('<2.50', '孔径', 'µm', 'MPa', .001, '<2.50'),
    ('<2.50', '孔径', 'µm', 'mm', 1, '<2.50'),
    ('<2.50', '孔径', '', 'mm', .001, '<2.50'),
    ('< 2.50 (估计值)', '孔径', 'µm', 'mm', .001, '< 2.50 (估计值)'),
    ('5*3*1', '大小', 'µm', 'mm', .001, '5*3*1'),
])
def test_converted_expression_requires_explicit_units_and_an_unambiguous_literal(text,label,source,target,factor,expected):
    assert converted_expression(text,label,target,source,factor) == expected


@pytest.mark.mysql
def test_text_limits_use_displayed_unit_in_query_csv_filters_and_sort(catalog_reports):
    rid, task, data = catalog_reports('text_units', [field('2')])
    document = Document()
    table = document.add_table(rows=1, cols=2)
    for cell, label in zip(table.rows[0].cells, ('分级', '孔径')):
        cell.text = label
    data['records'] = []
    blocks = []
    for row_index, (name, unit, limit, measured) in enumerate((
        ('A', 'μm', '<  2.50', '<  2.50'), ('B', 'mm', '<  0.02', '0.02')), 2):
        cells = table.add_row().cells
        values = []
        for col, (label, token) in enumerate((('分级', limit), ('孔径', measured)), 1):
            cells[col-1].text = token
            source_id = f'{name}{col}'
            blocks.append(dict(id=source_id,kind='cell',text=token,location=dict(table=1,row=row_index,column=col)))
            values.append(dict(key=f'qa_unit_{col}',label=label,raw_name=label,raw_value=token,
                               value=token if '<' in token else float(token),value_type='text' if '<' in token else 'number',
                               unit=unit,source_id=source_id))
        data['records'].append(dict(id=name,sample_no=name,fields=values))
    with session_scope() as session:
        report = session.get(Report, rid)
        path = Path(report.stored_path)
        document.save(path)
        report.file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    data['document']['blocks'] = blocks
    persist_result(rid, task, data)
    body = dict(report_type=data['report_type'])
    catalog = {c['label']: c for c in post(body)['columns']}
    key = catalog['分级']['key']
    mixed = catalog['孔径']['key']
    for compact in (True, False):
        ordered = post(dict(body, compact=compact, sort_by=key))['items']
        assert [(r['sample_no'], r['values'][key]) for r in ordered] == [('A','<  0.00250'),('B','<  0.02')]
        assert ordered[0]['values'][mixed] == '<  0.00250'
    for op, token, expected in [('contains','00250',1),('eq','<  0.00250',1),('eq','<  2.50',0),('is_empty',None,0)]:
        filtered = dict(body,filters=[dict(field=key,op=op,value=token)])
        assert post(filtered)['total'] == expected
        exported = client.post('/api/export',json=filtered)
        assert exported.status_code == 200
        header, *rows = csv.reader(io.StringIO(exported.content.decode('utf-8-sig')))
        assert len(rows) == expected
        if rows:
            assert rows[0][header.index('分级 (mm)')] == '<  0.00250'
    assert post(dict(body,filters=[dict(field=mixed,op='lt',value=1)]))['total'] == 1
    assert post(dict(body,filters=[dict(field=mixed,op='eq',value=.00250)]))['total'] == 0


@pytest.mark.mysql
def test_compact_display_values_only_describe_qualified_measurements(sample):
    items = post({'report_type':sample[1], 'compact':True, 'page_size':100})['items']
    rows = {r['sample_no']:r for r in items}
    assert rows['ZERO']['display_values']['true_density'] == '0'
    assert rows['RANGE']['display_values']['true_density'] == {'min':'1.1','max':'1.8'}
    for name in ('REVERSED','SPACE','MISSING','UNIT'):
        assert 'true_density' not in rows[name].get('display_values', {})
    assert all('sample_no' not in r.get('display_values', {}) for r in items)


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.mysql
def test_one_projection_validation_per_query_request(sample, monkeypatch, compact):
    original = api.ensure_projection
    calls = []
    def observed(session):
        calls.append(1)
        return original(session)
    monkeypatch.setattr(api, 'ensure_projection', observed)
    post({'report_type': sample[1], 'compact': compact,
          'filters': [{'field': 'true_density', 'op': 'gt', 'value': 1},
                      {'field': 'true_density', 'op': 'lt', 'value': 3}]})
    assert len(calls) == 1


@pytest.mark.mysql
def test_known_version_and_reparse_invalidate_catalog(catalog_reports):
    rid, tid, result = catalog_reports('speed', [field('2')])
    first = fields(result['report_type'])
    assert first['not_modified'] is False and first['items']
    unchanged = fields(result['report_type'], first['version'])
    assert unchanged == {'not_modified': True, 'version': first['version']}
    result['records'][0]['fields'].append(field('1', 'mD', 'initial_permeability', '初始渗透率'))
    persist_result(rid, tid, result)
    updated = fields(result['report_type'], first['version'])
    assert updated['not_modified'] is False and updated['version'] != first['version']
    assert 'initial_permeability' in {f['key'] for f in updated['items']}


@pytest.mark.mysql
def test_upload_delete_and_identical_reupload_change_version_and_never_restore_old_id():
    token = 'qa_query_speed_' + uuid.uuid4().hex
    content = document_bytes(token)
    ids = []
    try:
        before = fields()
        response = client.post('/api/reports', files={'file': (token + '.docx', content,
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document')})
        assert response.status_code == 200, response.text
        old_id = response.json()['report']['id']; ids.append(old_id)
        uploaded = fields(known=before['version'])
        assert uploaded['not_modified'] is False and uploaded['version'] != before['version']
        response = client.delete('/api/reports/' + old_id)
        assert response.status_code == 200, response.text
        deleted = fields(known=uploaded['version'])
        assert deleted['not_modified'] is False and deleted['version'] != uploaded['version']
        assert client.get('/api/reports', params={'search': token}).json()['total'] == 0
        assert client.get('/api/reports/' + old_id).status_code == 404
        response = client.post('/api/reports', files={'file': (token + '.docx', content,
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document')})
        assert response.status_code == 200, response.text
        new = response.json(); ids.append(new['report']['id'])
        assert not new['duplicate'] and new['report']['id'] != old_id
        reuploaded = fields(known=deleted['version'])
        assert reuploaded['not_modified'] is False and reuploaded['version'] != deleted['version']
        assert {r['id'] for r in client.get('/api/reports', params={'search': token}).json()['items']} == {new['report']['id']}
    finally:
        for rid in ids:
            assert client.delete('/api/reports/' + rid).status_code in (200, 404)


@pytest.mark.mysql
def test_legacy_layout_never_borrows_cross_request_catalogue_or_not_modified(catalog_reports, monkeypatch):
    rid, tid, result = catalog_reports('legacy_speed', [field('2')])
    monkeypatch.setattr(api, 'ensure_projection', lambda session: False)
    def forbidden(*args, **kwargs):
        raise AssertionError('Legacy-layout reads cannot borrow projected catalogue snapshots')
    monkeypatch.setattr(api, 'get_catalogue', forbidden)
    monkeypatch.setattr(api, 'put_catalogue', forbidden)
    first = fields(result['report_type'])
    assert first['items'] and first['not_modified'] is False
    repeated = fields(result['report_type'], first['version'])
    assert repeated['not_modified'] is False and repeated['items']
