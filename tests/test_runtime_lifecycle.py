"""Desktop lifetime is memory-only; fake clocks avoid sleeps or business writes."""
import pytest

from app.runtime_lifecycle import RuntimeSession


@pytest.fixture
def session():
    now = [100.0]
    value = RuntimeSession(clock=lambda: now[0], close_grace=12, lease_seconds=120)
    value.configure('http://127.0.0.1:8000')
    return value, now


def event(value, action, client, sequence):
    return getattr(value, action)(value.session_id, value.token, client, sequence)


def test_disabled_service_has_no_browser_control_or_tokens():
    value = RuntimeSession()
    assert value.snapshot() == {'enabled': False}
    assert not value.heartbeat('', '', 'tab', 1)
    assert not value.should_close(browser_exited=True)
    assert not value.begin_shutdown() and not value.draining


def test_final_release_waits_grace_and_refresh_cancels_shutdown(session):
    value, now = session
    assert event(value, 'heartbeat', 'old-document', 1)
    assert event(value, 'release', 'old-document', 2)
    now[0] += 11
    assert not value.should_close()
    assert event(value, 'heartbeat', 'new-document', 1)
    now[0] += 60
    assert not value.should_close()
    assert event(value, 'release', 'new-document', 2)
    now[0] += 12
    assert value.should_close()


def test_closing_one_of_two_tabs_keeps_server_and_bfcache_can_resume(session):
    value, now = session
    for client in ('tab-a', 'tab-b'):
        assert event(value, 'heartbeat', client, 1)
    assert event(value, 'release', 'tab-a', 2)
    now[0] += 20
    assert not value.should_close()
    assert event(value, 'release', 'tab-b', 2)
    assert event(value, 'heartbeat', 'tab-a', 3)
    now[0] += 20
    assert not value.should_close()


def test_release_tombstone_blocks_late_or_duplicate_heartbeat(session):
    value, now = session
    assert event(value, 'release', 'tab-a', 4)
    assert event(value, 'heartbeat', 'tab-a', 3)
    assert event(value, 'heartbeat', 'tab-a', 4)
    now[0] += 12
    assert value.should_close()


def test_sleeping_or_throttled_owned_browser_does_not_expire(session):
    value, now = session
    event(value, 'heartbeat', 'tab', 1)
    now[0] += 3600
    assert not value.should_close(browser_exited=False)
    assert not value.should_close(browser_exited=True)
    now[0] += 12
    assert value.should_close(browser_exited=True)


def test_owned_browser_exit_without_page_start_has_bounded_grace(session):
    value, now = session
    assert not value.should_close(browser_exited=True)
    now[0] += 12
    assert not value.should_close(browser_exited=True)
    now[0] += 48
    assert value.should_close(browser_exited=True)


def test_manual_open_waits_indefinitely_until_user_opens_a_page(session):
    value, now = session
    now[0] += 86400
    assert not value.should_close(browser_exited=None)
    assert not value.has_page_activity


def test_manual_open_refresh_and_final_close_preserve_same_lifecycle(session):
    value, now = session
    event(value, 'heartbeat', 'clicked-page', 1)
    event(value, 'release', 'clicked-page', 2)
    now[0] += 8
    assert not value.should_close(browser_exited=None)
    event(value, 'heartbeat', 'refreshed-page', 1)
    now[0] += 8
    assert not value.should_close(browser_exited=None)
    event(value, 'release', 'refreshed-page', 2)
    now[0] += 12
    assert value.should_close(browser_exited=None)


def test_manual_open_sleeping_tab_without_release_keeps_service_running(session):
    value, now = session
    event(value, 'heartbeat', 'sleeping-page', 1)
    now[0] += 86400
    assert not value.should_close(browser_exited=None)
    event(value, 'release', 'sleeping-page', 2)
    now[0] += 12
    assert value.should_close(browser_exited=None)


def test_unexpected_browser_exit_keeps_a_recent_other_tab(session):
    value, now = session
    event(value, 'heartbeat', 'normal-tab', 1)
    assert not value.should_close(browser_exited=True)
    now[0] += 100
    event(value, 'heartbeat', 'normal-tab', 2)
    assert not value.should_close(browser_exited=True)
    event(value, 'release', 'normal-tab', 3)
    now[0] += 12
    assert value.should_close(browser_exited=True)


def test_invalid_credentials_and_payload_cannot_request_shutdown(session):
    value, now = session
    for token in ('wrong', '中文', None):
        assert not value.release(value.session_id, token, 'tab', 1)
    for client, sequence in (('', 1), ('../x', 1), ('tab', -1), ('tab', True), ('tab', 2**53)):
        assert not value.heartbeat(value.session_id, value.token, client, sequence)
    now[0] += 20
    assert not value.should_close()
    assert not value.draining


def test_drain_is_idempotent_and_no_new_lease_can_reopen_run(session):
    value, _ = session
    assert value.begin_shutdown()
    assert not value.begin_shutdown()
    assert value.snapshot()['draining']
    assert not event(value, 'heartbeat', 'late-tab', 1)
    previous = value.token
    value.configure('http://127.0.0.1:8013')
    assert not value.draining and value.token != previous
    assert not value.authenticate(value.session_id, previous)


@pytest.mark.parametrize('origin', ['https://127.0.0.1:8000', 'http://example.invalid', 'http://127.0.0.1/x', 'http://test-user@localhost'])
def test_runtime_origin_is_loopback_only(origin):
    with pytest.raises(ValueError):
        RuntimeSession().configure(origin)
