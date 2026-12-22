"""Single-record changes via the real APIs. Requires an explicitly isolated MySQL database."""
import csv
import hashlib
import io
import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import api
from app.config import get_settings
from app.db import session_scope
from app.jobs import persist_result
from app.models import FieldValue, RecordCorrection, Report, Task
from app.record_corrections import installed
from tests.test_catalog_stats import field, reports as catalog_reports
from tests.test_numeric_quality import sample as numeric_samples

pytestmark = pytest.mark.mysql

client = TestClient(api.app)


def checked(response):
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def two_samples(monkeypatch, catalog_reports):
    database = os.environ.get('ROCK_REPORT_QA_DATABASE', '')
    assert database.startswith('rock_report_numeric_qa_')
    assert get_settings()['mysql']['database'] == database
    monkeypatch.setattr(api, 'recover_tasks', lambda: None)
    report_id, task_id, result = catalog_reports('row_edit', [field('2')])
    result['records'].append({'id': 'b', 'sample_no': 'B', 'fields': [field('1')], 'details': []})
    persist_result(report_id, task_id, result)
    try:
        yield report_id, task_id, result
    finally:
        with session_scope() as session:
            if installed(session):
                session.execute(delete(RecordCorrection).where(RecordCorrection.report_id == report_id))


def rows(report_type, **options):
    return checked(client.post('/api/query', json={'report_type': report_type, 'compact': True, **options}))['items']


def csv_rows(report_type):
    response = client.post('/api/export', json={'report_type': report_type})
    assert response.status_code == 200, response.text
    return list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))


def form(record_id):
    return checked(client.get(f'/api/records/{record_id}/edit'))


def patch(record_id, version, **changes):
    return client.patch(f'/api/records/{record_id}', json={'version': version, 'changes': changes})


def test_saved_changes_filter_sort_export_and_keep_source_after_reparse(two_samples):
    report_id, task_id, result = two_samples
    kind = result['report_type']
    a, b = rows(kind)
    record_id = a['id']
    with session_scope() as session:
        source = session.get(Report, report_id)
        original = Path(source.stored_path)
        digest = source.file_hash
        raw = session.execute(select(FieldValue.raw_value, FieldValue.numeric_value).where(
            FieldValue.record_id == record_id, FieldValue.field_key == 'true_density')).one()
    editor = form(record_id)
    checked(patch(record_id, editor['version'], true_density=0.5, well='核验井'))
    assert patch(record_id, editor['version'], well='覆盖他人修改').status_code == 409
    assert client.delete(f'/api/records/{record_id}', params={'version': editor['version']}).status_code == 409

    for round_no in range(2):
        if round_no:
            persist_result(report_id, task_id, result)
        ordered = rows(kind, sort_by='true_density')
        assert [r['id'] for r in ordered] == [record_id, b['id']]
        assert float(ordered[0]['values']['true_density']) == 0.5 and ordered[0]['well'] == '核验井'
        assert 'true_density' not in ordered[0].get('display_values', {})
        assert ordered[1]['values']['true_density'] == 1
        hits = rows(kind, filters=[{'field': 'true_density', 'op': 'lt', 'value': 1}])
        assert [r['id'] for r in hits] == [record_id]
        assert not rows(kind, filters=[{'field': 'true_density', 'op': 'eq', 'value': 2}])
        assert checked(client.get(f'/api/records/{record_id}'))['well'] == '核验井'
        report = checked(client.get(f'/api/reports/{report_id}'))
        assert next(r for r in report['records'] if r['id'] == record_id)['well'] == '核验井'
        saved_field = next(f for f in form(record_id)['fields'] if f['key'] == 'true_density')
        assert float(saved_field['original_value']) == 2 and float(saved_field['value']) == 0.5
        exported = csv_rows(kind)
        col = next(i for i, label in enumerate(exported[0]) if label.startswith('真密度'))
        exported_values = {r[2]: float(r[col]) for r in exported[1:]}
        assert exported_values == {record_id: 0.5, b['id']: 1}
    with session_scope() as session:
        assert session.execute(select(FieldValue.raw_value, FieldValue.numeric_value).where(
            FieldValue.record_id == record_id, FieldValue.field_key == 'true_density')).one() == raw
    assert hashlib.sha256(original.read_bytes()).hexdigest() == digest


def test_delete_only_one_row_across_reads_exports_and_reparse(two_samples):
    report_id, task_id, result = two_samples
    kind = result['report_type']
    a, b = rows(kind)
    url = f"/api/records/{a['id']}"
    with session_scope() as session:
        source = session.get(Report, report_id)
        original, digest = Path(source.stored_path), source.file_hash
    version = form(a['id'])['version']
    checked(client.delete(url, params={'version': version}))
    for round_no in range(2):
        if round_no:
            persist_result(report_id, task_id, result)
        assert [r['id'] for r in rows(kind)] == [b['id']]
        assert client.get(url).status_code == 404 and client.get(url + '/edit').status_code == 404
        report = checked(client.get(f'/api/reports/{report_id}'))
        assert [r['id'] for r in report['records']] == [b['id']]
        assert report['report']['record_count'] == 1
        assert [r[2] for r in csv_rows(kind)[1:]] == [b['id']]
        assert checked(client.get(f"/api/records/{b['id']}"))['sample_no'] == 'B'
    assert hashlib.sha256(original.read_bytes()).hexdigest() == digest


def test_invalid_and_busy_mutations_are_atomic(two_samples):
    report_id, task_id, result = two_samples
    a, _ = rows(result['report_type'])
    record_id, original_well = a['id'], a['well']
    version = form(record_id)['version']
    for changes in ({'well': '不得部分保存', 'true_density': '非数值'},
                    {'report_id': 'other'}, {'true_density': 'inf'}):
        assert patch(record_id, version, **changes).status_code == 422
    with session_scope() as session:
        session.get(Task, task_id).status = 'processing'
    try:
        assert patch(record_id, version, well='正在处理').status_code == 409
        assert client.delete(f'/api/records/{record_id}', params={'version': version}).status_code == 409
    finally:
        with session_scope() as session:
            session.get(Task, task_id).status = 'success'
    assert checked(client.get(f'/api/records/{record_id}'))['well'] == original_well
    assert form(record_id)['version'] == version


def test_only_one_concurrent_editor_wins(two_samples):
    _, _, result = two_samples
    record_id = rows(result['report_type'])[0]['id']
    version = form(record_id)['version']
    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(lambda well: patch(record_id, version, well=well), ['核验甲井', '核验乙井']))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert checked(client.get(f'/api/records/{record_id}'))['well'] in ('核验甲井', '核验乙井')


def test_undo_restores_same_id_edits_and_count(two_samples):
    report_id, _, result = two_samples
    kind = result['report_type']
    a, b = rows(kind)
    url = f"/api/records/{a['id']}"
    checked(patch(a['id'], form(a['id'])['version'], well='撤销核验井'))
    removed = checked(client.delete(url, params={'version': form(a['id'])['version']}))
    assert client.post(url + '/restore', json={'version': '旧版本'}).status_code == 409
    assert [r['id'] for r in rows(kind)] == [b['id']]
    checked(client.post(url + '/restore', json={'version': removed['version']}))
    assert [(r['id'], r['well']) for r in rows(kind)] == [(a['id'], '撤销核验井'), (b['id'], b['well'])]
    assert [r[2] for r in csv_rows(kind)[1:]] == [a['id'], b['id']]
    assert checked(client.get(f'/api/reports/{report_id}'))['report']['record_count'] == 2


@pytest.mark.parametrize('changed', ['sample', 'source'])
def test_reparse_does_not_apply_corrections_to_changed_evidence(two_samples, changed):
    report_id, task_id, result = two_samples
    kind = result['report_type']
    a, b = rows(kind)
    checked(patch(a['id'], form(a['id'])['version'], true_density='0.123456789012345'))
    different = deepcopy(result)
    if changed == 'sample':
        different['records'][0]['sample_no'] = '另一份样品'
    else:
        different['document']['blocks'][0]['text'] += ' 同一来源编号下的文字已变化'
    with pytest.raises(ValueError):
        persist_result(report_id, task_id, different)
    after = rows(kind)
    assert [r['id'] for r in after] == [a['id'], b['id']]
    assert after[0]['sample_no'] == 'A' and str(after[0]['values']['true_density']) == '0.123456789012345'


def test_clearing_an_identity_correction_restores_original_empty(two_samples):
    _, _, result = two_samples
    record_id = rows(result['report_type'])[0]['id']
    original = next(f for f in form(record_id)['fields'] if f['key'] == 'well')['original_value']
    assert original in (None, '')
    checked(patch(record_id, form(record_id)['version'], well='补录的井号'))
    checked(patch(record_id, form(record_id)['version'], well=None))
    assert next(f for f in form(record_id)['fields'] if f['key'] == 'well')['value'] == original
    empty = rows(result['report_type'], filters=[{'field': 'well', 'op': 'is_empty'}])
    assert record_id in {r['id'] for r in empty}


def test_adjacent_high_precision_corrections_sort_and_match_separately(two_samples):
    _, _, result = two_samples
    kind = result['report_type']
    a, b = rows(kind)
    higher, lower = '1.12345678901234567892', '1.12345678901234567891'
    for row, value in [(a, higher), (b, lower)]:
        checked(patch(row['id'], form(row['id'])['version'], true_density=value))
    assert [r['id'] for r in rows(kind, sort_by='true_density')] == [b['id'], a['id']]
    matched = rows(kind, filters=[{'field': 'true_density', 'op': 'eq', 'value': higher}])
    assert [r['id'] for r in matched] == [a['id']]


def test_unique_range_can_be_corrected_without_changing_its_source(numeric_samples, request):
    report_id, kind = numeric_samples
    def cleanup():
        with session_scope() as session:
            if installed(session):
                session.execute(delete(RecordCorrection).where(RecordCorrection.report_id == report_id))
    request.addfinalizer(cleanup)
    record_id = next(r['id'] for r in rows(kind) if r['sample_no'] == 'RANGE')
    editor = form(record_id)
    metric = next(f for f in editor['fields'] if f['key'] == 'true_density')
    assert metric['kind'] == 'range'
    assert patch(record_id, editor['version'], true_density={'min': 4, 'max': 2}).status_code == 422
    checked(patch(record_id, editor['version'], true_density={'min': '2.30', 'max': '2.45'}))
    def matches(low, high):
        return rows(kind, filters=[{'field': 'true_density', 'op': 'between', 'value': [low, high]}])
    assert [r['id'] for r in matches(2.35, 2.4)] == [record_id]
    assert record_id not in [r['id'] for r in matches(1.15, 1.18)]
    assert form(record_id)['version'] != editor['version']
    with session_scope() as session:
        assert session.scalar(select(FieldValue.raw_value).where(
            FieldValue.record_id == record_id, FieldValue.field_key == 'true_density')) == '1.1~1.8'
