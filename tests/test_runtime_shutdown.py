"""Local worker drain and runtime control checks; no business DB access."""
from __future__ import annotations

import asyncio
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import jobs


@pytest.fixture
def worker(monkeypatch):
    module = jobs
    event = threading.Event()
    monkeypatch.setattr(module, '_shutdown_requested', event)
    monkeypatch.setattr(module, '_scheduled', set())
    monkeypatch.setattr(module, '_poller_thread', None)
    monkeypatch.setattr(module, '_worker_connection', None)
    return module


def forbidden_database(*args, **kwargs):
    pytest.fail('Drained workers must not touch the database or start another task')


def test_workers_do_not_claim_or_recover_queued_work_while_draining(worker, monkeypatch):
    worker.begin_shutdown()
    monkeypatch.setattr(worker, 'check_database', forbidden_database)
    monkeypatch.setattr(worker, 'session_scope', forbidden_database)
    monkeypatch.setattr(worker, 'executor', SimpleNamespace(submit=forbidden_database))
    worker.recover_tasks()
    worker.schedule('queued')
    worker.run_task('queued')
    assert worker.acquire_worker_ownership() is False
    with pytest.raises(worker.QueueStopping):
        worker.enqueue('report')
    assert worker._scheduled == set()


def test_workers_finish_running_work_and_cancel_unclaimed_future(worker, monkeypatch):
    pool = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(worker, 'executor', pool)
    monkeypatch.setattr(worker, 'session_scope', forbidden_database)
    entered, finish, completed = threading.Event(), threading.Event(), threading.Event()

    def current_work():
        entered.set()
        assert finish.wait(5)
        completed.set()

    current = pool.submit(current_work)
    assert entered.wait(2)
    queued = pool.submit(worker.run_task, 'not-claimed')
    failures = []

    def drain():
        try:
            worker.shutdown_workers()
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=drain)
    thread.start()
    assert worker._shutdown_requested.wait(2)
    assert thread.is_alive(), 'Shutdown must wait for the currently running transaction'
    finish.set()
    thread.join(5)
    assert not thread.is_alive() and not failures
    assert completed.is_set() and current.done()
    assert queued.cancelled() or queued.done()
    with pytest.raises(RuntimeError):
        pool.submit(lambda: None)


def test_workers_release_their_named_lock_only_after_poller_and_active_jobs(worker, monkeypatch):
    events = []
    monkeypatch.setattr(worker, '_poller_thread', SimpleNamespace(join=lambda: events.append('poller')))
    monkeypatch.setattr(worker, 'executor',
                        SimpleNamespace(shutdown=lambda **kwargs: events.append(('executor', kwargs))))
    connection = SimpleNamespace(exec_driver_sql=lambda sql, params: events.append(('release', sql, params)),
                                 close=lambda: events.append('close'), invalidate=lambda: events.append('invalidate'))
    monkeypatch.setattr(worker, '_worker_connection', connection)
    monkeypatch.setattr(worker, 'get_engine', lambda: SimpleNamespace(url=SimpleNamespace(database='qa_runtime')))
    worker.shutdown_workers()
    assert events[0] == 'poller'
    assert events[1] == ('executor', {'wait': True, 'cancel_futures': True})
    assert events[2][0:2] == ('release', 'SELECT RELEASE_LOCK(%s)')
    assert events[2][2][0].startswith('rock_report_')
    assert events[3:] == ['close']
    assert worker._worker_connection is None


def test_workers_can_restart_only_at_explicit_new_lifespan(worker, monkeypatch):
    worker.begin_shutdown()
    previous = object()
    monkeypatch.setattr(worker, 'executor', previous)
    monkeypatch.setattr(worker, '_recovered', True)
    monkeypatch.setattr(worker, '_poller_started', True)
    worker._scheduled.add('old')
    worker.prepare_workers()
    pool = worker.executor
    try:
        assert pool is not previous
        assert not worker._shutdown_requested.is_set()
        assert not worker._scheduled and not worker._recovered and not worker._poller_started
    finally:
        pool.shutdown(wait=True)


class RuntimeFixture:
    enabled = True
    draining = False
    origin = 'http://127.0.0.1:8000'
    session_id = 'session'

    def __init__(self):
        self.token = secrets.token_urlsafe(16)
        self.calls = []

    def snapshot(self):
        return {'enabled': self.enabled, 'session_id': self.session_id, 'token': self.token, 'draining': self.draining}

    def heartbeat(self, session_id, token, client_id, sequence=0):
        if (session_id, token) != (self.session_id, self.token):
            return False
        self.calls.append(('heartbeat', client_id, sequence))
        return True

    def release(self, session_id, token, client_id, sequence=0):
        if (session_id, token) != (self.session_id, self.token):
            return False
        self.calls.append(('release', client_id, sequence))
        return True


@pytest.fixture
def runtime_api(monkeypatch):
    from app import api
    runtime = RuntimeFixture()
    monkeypatch.setattr(api, 'runtime', runtime)
    monkeypatch.setattr(api, 'require_database', forbidden_database)
    return api, runtime, TestClient(api.app, base_url=runtime.origin)


def test_runtime_routes_do_not_need_database_and_forward_ordered_messages(runtime_api):
    api, runtime, client = runtime_api
    response = client.get('/api/runtime')
    assert response.status_code == 200 and response.json()['token'] == runtime.token
    assert response.headers['cache-control'] == 'no-store'
    for path, sequence in [('heartbeat', 1), ('release', 2)]:
        result = client.post('/api/runtime/' + path, json={
            'session_id': 'session', 'token': runtime.token, 'client_id': 'document-id', 'sequence': sequence},
            headers={'Origin': runtime.origin})
        assert result.status_code == 200
    assert runtime.calls == [('heartbeat', 'document-id', 1), ('release', 'document-id', 2)]


@pytest.mark.parametrize('headers', [
    {'Origin': 'https://foreign.invalid'}, {'Host': 'foreign.invalid:8000'}, {'Sec-Fetch-Site': 'cross-site'},
])
def test_runtime_rejects_cross_origin_or_rebound_hosts(runtime_api, headers):
    api, runtime, client = runtime_api
    assert client.get('/api/runtime', headers=headers).status_code == 403
    result = client.post('/api/runtime/release', headers=headers,
                         json={'session_id': 'session', 'token': runtime.token, 'client_id': 'document-id', 'sequence': 1})
    assert result.status_code == 403 and runtime.calls == []


def test_runtime_rejects_stale_token_and_invalid_client_without_database(runtime_api):
    api, runtime, client = runtime_api
    payload = {'session_id': 'session', 'token': 'wrong', 'client_id': 'document-id', 'sequence': 1}
    assert client.post('/api/runtime/heartbeat', json=payload).status_code == 403
    assert client.post('/api/runtime/release', json={**payload, 'client_id': '<invalid>'}).status_code == 422
    assert client.post('/api/runtime/release', json={**payload, 'sequence': -1}).status_code == 422
    assert client.post('/api/runtime/release', json={**payload, 'sequence': True}).status_code == 422
    assert client.post('/api/runtime/release', json={**payload, 'sequence': 2**53}).status_code == 422
    assert runtime.calls == []


def test_runtime_disabled_cannot_release_or_expose_a_run_token(runtime_api):
    api, runtime, client = runtime_api
    runtime.enabled = False
    assert client.get('/api/runtime').json() == {'enabled': False}
    result = client.post('/api/runtime/release', json={'session_id': 'session', 'token': runtime.token, 'client_id': 'document-id'})
    assert result.status_code == 409 and runtime.calls == []


def test_draining_blocks_business_writes_but_accepts_runtime_close_and_read_queries(runtime_api, monkeypatch):
    api, runtime, client = runtime_api
    runtime.draining = True
    assert client.post('/api/reports/anything/parse', json={}).status_code == 503
    assert client.post('/api/reports', json={}).status_code == 503
    def sentinel():
        raise HTTPException(418, 'Read query reached its normal database gate')
    monkeypatch.setattr(api, 'require_database', sentinel)
    assert client.post('/api/query', json={}).status_code == 418
    assert client.post('/api/export', json={}).status_code == 418
    result = client.post('/api/runtime/release', json={
        'session_id': 'session', 'token': runtime.token, 'client_id': 'document-id', 'sequence': 2})
    assert result.status_code == 200 and result.json()['draining']


def test_startup_failure_drains_parser_workers(monkeypatch):
    from app import api
    events = []
    monkeypatch.setattr(api, 'runtime', SimpleNamespace(begin_shutdown=lambda: events.append('runtime-stop')))
    monkeypatch.setattr(api.parser_workers, 'prepare_workers', lambda: events.append('parser-prepare'))
    monkeypatch.setattr(api.parser_workers, 'begin_shutdown', lambda: events.append('parser-stop'))
    monkeypatch.setattr(api.parser_workers, 'shutdown_workers', lambda: events.append('parser-finished'))
    def startup_failure():
        raise RuntimeError('controlled startup failure')
    monkeypatch.setattr(api, 'recover_tasks', startup_failure)
    async def start():
        async with api.lifespan(api.app):
            pytest.fail('Failed startup cannot enter application lifespan')
    with pytest.raises(RuntimeError, match='controlled startup failure'):
        asyncio.run(start())
    assert events == ['parser-prepare', 'runtime-stop', 'parser-stop', 'parser-finished']
