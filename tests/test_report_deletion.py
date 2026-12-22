"""Deletion/re-upload boundaries using explicit synthetic data in isolated MySQL."""
from __future__ import annotations

import base64
import copy
import csv
import hashlib
import io
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.models import (Asset, Detail, FieldDefinition,
                        FieldValue, Issue, IssueReview, QueryFieldValue, Record,
                        RecordCorrection, Report, Source, Task)
from app.record_corrections import installed as has_record_corrections

pytestmark = pytest.mark.mysql

REPORT_CHILDREN = (Task, Source, Asset, Issue, IssueReview)
RESTORE_ORDER = (Report, Task, Record, Detail, FieldValue, Source, Asset,
                 Issue, IssueReview, QueryFieldValue, RecordCorrection)


def document_bytes(token):
    doc = Document()
    doc.add_paragraph('明确合成夹具：煤岩真密度、视密度检测报告 ' + token)
    table = doc.add_table(rows=1, cols=4)
    for cell, text in zip(table.rows[0].cells, ['样品编号', '井号', '真密度(g/cm3)', '视密度(g/cm3)']):
        cell.text = text
    for cell, text in zip(table.add_row().cells, [token, 'QA井', '1.25', '1.15']):
        cell.text = text
    stream = io.BytesIO()
    doc.save(stream)
    return stream.getvalue()


@pytest.fixture
def graph(monkeypatch):
    database = os.environ.get('ROCK_REPORT_QA_DATABASE', '')
    if not database.startswith('rock_report_numeric_qa_'):
        pytest.skip('Deletion tests require an explicitly isolated MySQL database.')
    from app import api, jobs
    from app.config import DATA_DIR, get_settings
    from app.db import check_database, session_scope
    assert get_settings()['mysql']['database'] == database
    if not check_database()['connected']:
        pytest.skip('Explicit QA MySQL database is unavailable.')
    # Exercise actual API/query/projection paths without recovering unrelated work.
    for module in (api, jobs):
        monkeypatch.setattr(module, "recover_tasks", lambda: None)
    monkeypatch.setattr(jobs, '_shutdown_requested', threading.Event())
    monkeypatch.setattr(jobs, '_worker_connection', None)
    client = TestClient(api.app)
    token = 'qa_delete_' + uuid.uuid4().hex
    kind = token + '_明确合成报告'
    ids = []

    def upload(content, name):
        response = client.post('/api/reports', files={'file': (name, content,
                               'application/vnd.openxmlformats-officedocument.wordprocessingml.document')})
        assert response.status_code == 200, response.text
        body = response.json()
        if body['report']['id'] not in ids:
            ids.append(body['report']['id'])
        return body

    contents = document_bytes(token)
    first = upload(contents, token + '.docx')['report']['id']
    other = upload(document_bytes(token + '_other'), token + '_other.docx')['report']['id']
    metric_key = token + '_metric'
    records, task_ids = {}, {}
    for rid in (first, other):
        task_id = str(uuid.uuid4())
        with session_scope() as session:
            session.add(Task(id=task_id, report_id=rid, status='processing', stage='明确合成夹具'))
        image = DATA_DIR / 'parsed' / rid / 'synthetic-delete-test' / 'image.png'
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l9sAAAAASUVORK5CYII='))
        result = {'report_type': kind, 'status': 'success', 'summaries': ['明确合成摘要'],
            'document': {'blocks': [{'id': 's1', 'kind': 'paragraph', 'text': '明确合成原文 ' + token,
                                     'location': {'paragraph': 1}}]},
            'records': [{'id': 'r1', 'sample_no': token, 'well': 'QA井', 'stratum': 'QA层',
                'fields': [{'key': metric_key, 'label': '真密度', 'raw_name': '真密度',
                            'raw_value': '1.25', 'value': 1.25, 'value_type': 'number',
                            'unit': 'g/cm³', 'source_id': 's1'}],
                'details': [{'id': 'd1', 'label': '明确合成明细', 'fields': [{'key': token + '_detail',
                    'label': '观察描述', 'value': '明确合成观察', 'raw_value': '明确合成观察',
                    'value_type': 'text', 'source_id': 's1'}]}]}],
            'assets': [{'id': 'a1', 'kind': 'image', 'caption': '明确合成图片', 'path': str(image),
                        'record_ids': ['r1'], 'source_id': 's1'}], 'issues': [{'code': 'metadata_difference',
                        'message': '明确合成问题', 'source_id': 's1', 'record_id': 'r1'}]}
        jobs.persist_result(rid, task_id, result)
        with session_scope() as session:
            record = session.scalar(select(Record).where(Record.report_id == rid))
            issue = session.scalar(select(Issue).where(Issue.report_id == rid))
            records[rid] = record.id
            session.add(IssueReview(report_id=rid, fingerprint='e' * 64, issue_id=issue.id,
                        decision='original_confirmed', snapshot={'message': '明确合成人工历史'}))
        task_ids[rid] = task_id
    try:
        yield {'client': client, 'ids': ids, 'id': first, 'other': other, 'token': token,
               'kind': kind, 'contents': contents, 'records': records, 'tasks': task_ids,
               'data_dir': DATA_DIR, 'upload': upload, 'metric_key': metric_key}
    finally:
        # UUID-scoped cleanup only; preserved disk evidence is not recursively removed.
        with session_scope() as session:
            record_ids = list(session.scalars(select(Record.id).where(Record.report_id.in_(ids))))
            session.execute(delete(QueryFieldValue).where(QueryFieldValue.record_id.in_(record_ids)))
            session.execute(delete(FieldValue).where(FieldValue.record_id.in_(record_ids)))
            session.execute(delete(Detail).where(Detail.record_id.in_(record_ids)))
            session.execute(delete(Record).where(Record.report_id.in_(ids)))
            for model in REPORT_CHILDREN:
                session.execute(delete(model).where(model.report_id.in_(ids)))
            if has_record_corrections(session):
                session.execute(delete(RecordCorrection).where(RecordCorrection.report_id.in_(ids)))
            session.execute(delete(Report).where(Report.id.in_(ids)))
            # Definitions created by the real parser may be shared; keep them.


def archive_path(graph):
    paths = list((graph['data_dir'] / 'deleted_reports').glob(graph['id'] + '-*'))
    complete = [path for path in paths if (path / 'manifest.json').exists()]
    assert len(complete) == 1
    return complete[0]


def report_rows(report_id):
    from app.db import session_scope
    result = {}
    with session_scope() as session:
        record_ids = list(session.scalars(select(Record.id).where(Record.report_id == report_id)))
        for model in RESTORE_ORDER:
            if model is RecordCorrection and not has_record_corrections(session):
                continue
            table = model.__table__
            condition = model.id == report_id if model is Report else (
                model.record_id.in_(record_ids) if model in (Detail, FieldValue, QueryFieldValue)
                else model.report_id == report_id)
            rows = session.execute(select(table).where(condition).order_by(*table.primary_key.columns)).mappings()
            result[table.name] = [dict(row) for row in rows]
    return result


def test_delete_removes_all_search_query_and_old_urls_then_reupload_gets_new_id(graph):
    client, rid, other = graph['client'], graph['id'], graph['other']
    record_id, other_record = graph['records'][rid], graph['records'][other]
    protected = report_rows(other)
    removed = report_rows(rid)
    before = client.get('/api/health').json()['counts']
    with __import__('app.db', fromlist=['session_scope']).session_scope() as session:
        definitions = {key: session.get(FieldDefinition, key).label for key in (graph['metric_key'], graph['token'] + '_detail')}
    response = client.delete('/api/reports/' + rid)
    assert response.status_code == 200, response.text
    assert response.json()['deleted'] and response.json()['report_id'] == rid
    assert all(not rows for rows in report_rows(rid).values())
    assert report_rows(other) == protected
    from app.db import session_scope
    with session_scope() as session:
        assert {key: session.get(FieldDefinition, key).label for key in definitions} == definitions
    for params in ({'search': graph['token']}, {'report_type': graph['kind']}, {'page_size': 100}):
        response = client.get('/api/reports', params=params)
        assert response.status_code == 200
        assert rid not in {item['id'] for item in response.json()['items']}
    query = {'report_type': graph['kind'], 'filters': [{'field': 'sample_no', 'op': 'eq', 'value': graph['token']}], 'page_size': 100}
    data = client.post('/api/query', json=query)
    assert data.status_code == 200, data.text
    assert {item['report_id'] for item in data.json()['items']} == {other}
    exported = client.post('/api/export', json=query)
    assert exported.status_code == 200
    assert rid not in exported.text and record_id not in exported.text
    related = client.get('/api/records/' + other_record + '/related').json()
    assert rid not in {item['report_id'] for item in related['items']}
    for path in (f'/api/reports/{rid}', f'/api/reports/{rid}/original', f'/api/reports/{rid}/sources/s1',
                 f'/api/reports/{rid}/assets/a1', f'/api/tasks/{graph["tasks"][rid]}',
                 f'/api/records/{record_id}', f'/api/records/{record_id}/related'):
        assert client.get(path).status_code == 404, path
    assert client.post(f'/api/reports/{rid}/parse', json={}).status_code == 404
    issue_id = removed['issues'][0]['id']
    assert client.post(f'/api/reports/{rid}/issues/{issue_id}/review',
                       json={'fingerprint': 'e' * 64, 'decision': 'pending'}).status_code == 404
    counts = client.get('/api/health').json()['counts']
    assert counts == {key: before[key] - 1 for key in ('reports', 'records', 'assets')}
    assert client.delete('/api/reports/' + rid).status_code == 404
    uploaded = graph['upload'](graph['contents'], graph['token'] + '.docx')
    assert not uploaded['duplicate'] and uploaded['report']['id'] not in (rid, other)
    new_id = uploaded['report']['id']
    listed = client.get('/api/reports', params={'search': graph['token']}).json()['items']
    assert new_id in {item['id'] for item in listed} and rid not in {item['id'] for item in listed}
    # Actual DOCX rule parsing, executed synchronously for this owned QA fixture.
    from app import jobs
    task = client.post(f'/api/reports/{new_id}/parse', json={})
    assert task.status_code == 200, task.text
    jobs.run_task(task.json()['task_id'])
    finished = client.get('/api/tasks/' + task.json()['task_id']).json()
    assert finished['status'] in ('success', 'partial'), finished
    detail = client.get('/api/reports/' + new_id).json()
    assert detail['report']['display_status'] == 'success' and detail['records']
    assert client.get('/api/reports/' + rid).status_code == 404


def test_archive_restores_all_rows_and_preserves_original_files(graph):
    record_id = graph['records'][graph['id']]
    form = graph['client'].get(f'/api/records/{record_id}/edit')
    assert form.status_code == 200, form.text
    edit = graph['client'].patch(f'/api/records/{record_id}', json={
        'version': form.json()['version'], 'changes': {'well': '修正后的井号'}})
    assert edit.status_code == 200, edit.text
    before = report_rows(graph['id'])
    assert all(before[name] for name in before), before.keys()
    response = graph['client'].delete('/api/reports/' + graph['id'])
    assert response.status_code == 200, response.text
    path = archive_path(graph)
    manifest = json.loads((path / 'manifest.json').read_text(encoding='utf8'))
    raw = (path / 'database.json').read_bytes()
    database = json.loads(raw)
    assert database['report_id'] == graph['id']
    assert set(before).issubset(database['tables'])
    for name, rows in before.items():
        assert len(database['tables'][name]) == len(rows), name
    assert hashlib.sha256(raw).hexdigest() in json.dumps(manifest)
    copied = [entry for entry in manifest['files'] if entry.get('backup')]
    assert copied
    for entry in copied:
        backup = (path / entry['backup']).resolve()
        assert backup.is_relative_to(path.resolve())
        data = backup.read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry['sha256']
        original = graph['data_dir'] / entry['source']
        assert original.read_bytes() == data
    def decode(value):
        if isinstance(value, list): return [decode(item) for item in value]
        if not isinstance(value, dict): return value
        if set(value) == {'__datetime__'}: return datetime.fromisoformat(value['__datetime__'])
        if set(value) == {'__decimal__'}: return Decimal(value['__decimal__'])
        if set(value) == {'__bytes__'}: return base64.b64decode(value['__bytes__'])
        return {key: decode(item) for key, item in value.items()}
    from app.db import session_scope
    with session_scope() as session:
        for model in RESTORE_ORDER:
            rows = decode(database['tables'][model.__tablename__])
            if rows: session.execute(model.__table__.insert(), rows)
    assert report_rows(graph['id']) == before
    assert graph['client'].get('/api/reports/' + graph['id']).status_code == 200


@pytest.mark.parametrize('scope,status', [('report', 'queued'), ('report', 'processing'),
    ('task', 'queued'), ('task', 'processing')])
def test_active_task_or_report_cannot_be_deleted(graph, scope, status):
    from app.db import session_scope
    with session_scope() as session:
        if scope == 'report': row = session.get(Report, graph['id'])
        else: row = session.get(Task, graph['tasks'][graph['id']])
        row.status = status
    before = report_rows(graph['id'])
    response = graph['client'].delete('/api/reports/' + graph['id'])
    assert response.status_code == 409, response.text
    assert report_rows(graph['id']) == before
    assert not list((graph['data_dir'] / 'deleted_reports').glob(graph['id'] + '-*'))


def test_archive_failure_rolls_back_and_does_not_expose_paths(graph, monkeypatch):
    from app import report_deletion
    before = report_rows(graph['id'])
    def fail(*args, **kwargs): raise OSError('PRIVATE_LOCAL_PATH_must_not_leak')
    monkeypatch.setattr(report_deletion, '_archive_report', fail)
    response = graph['client'].delete('/api/reports/' + graph['id'])
    assert response.status_code == 503, response.text
    assert 'PRIVATE_LOCAL_PATH' not in response.text
    assert report_rows(graph['id']) == before


def test_missing_original_is_recorded_while_database_and_existing_assets_are_preserved(graph):
    from app.db import session_scope
    missing = graph['data_dir'] / 'uploads' / (str(uuid.uuid4()) + '.docx')
    assert not missing.exists()
    with session_scope() as session:
        session.get(Report, graph['id']).stored_path = str(missing)
    response = graph['client'].delete('/api/reports/' + graph['id'])
    assert response.status_code == 200, response.text
    archive = archive_path(graph)
    manifest = json.loads((archive / 'manifest.json').read_text(encoding='utf8'))
    assert any(item.get('role') == 'original' and item['state'] == 'missing' for item in manifest['files'])
    assert any(item.get('backup') for item in manifest['files'])
    assert json.loads((archive / 'database.json').read_text(encoding='utf8'))['tables']['reports']
    assert all(not rows for rows in report_rows(graph['id']).values())


def test_outside_managed_storage_is_rejected_without_deleting_any_database_rows(graph):
    from app.db import session_scope
    with session_scope() as session:
        session.get(Report, graph['id']).stored_path = str(graph['data_dir'].parent / 'outside-managed-test.docx')
    before = report_rows(graph['id'])
    response = graph['client'].delete('/api/reports/' + graph['id'])
    assert response.status_code == 503, response.text
    assert 'outside-managed-test' not in response.text
    assert report_rows(graph['id']) == before


def test_delete_holds_report_lock_until_commit_and_enqueue_cannot_resurrect_it(graph, monkeypatch):
    from app import jobs, report_deletion
    original_archive = report_deletion._archive_report
    entered, release = threading.Event(), threading.Event()
    def pause_archive(*args, **kwargs):
        entered.set()
        assert release.wait(8)
        return original_archive(*args, **kwargs)
    monkeypatch.setattr(report_deletion, '_archive_report', pause_archive)
    with ThreadPoolExecutor(max_workers=2) as pool:
        deleting = pool.submit(graph['client'].delete, '/api/reports/' + graph['id'])
        assert entered.wait(5)
        enqueue = pool.submit(jobs.enqueue, graph['id'])
        try:
            time.sleep(0.15)
            assert not enqueue.done(), 'Enqueue must wait for the same locked report.'
        finally:
            release.set()
        assert deleting.result(timeout=8).status_code == 200
        with pytest.raises(LookupError): enqueue.result(timeout=8)
    assert all(not rows for rows in report_rows(graph['id']).values())


def test_zero_field_deletion_does_not_reuse_another_process_catalog_cache(graph):
    from app import catalog_stats
    from app.db import session_scope
    uploaded = graph['upload'](document_bytes(graph['token'] + '_zero'), graph['token'] + '_zero.docx')
    rid = uploaded['report']['id']
    with session_scope() as session:
        catalog_stats.statistics(session, [], graph['kind'])
    old_cache = copy.deepcopy(catalog_stats._cache)
    for value in old_cache.values(): value['deleted_report_marker'] = rid
    response = graph['client'].delete('/api/reports/' + rid)
    assert response.status_code == 200, response.text
    catalog_stats._cache.update(old_cache)
    with session_scope() as session:
        result = catalog_stats.statistics(session, [], graph['kind'])
    assert 'deleted_report_marker' not in result
