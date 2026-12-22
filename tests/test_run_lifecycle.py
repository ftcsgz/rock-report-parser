"""Startup guards never start MySQL, a worker, or a browser on failure."""
import socket
import threading

import pytest
import run


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


@pytest.fixture
def startup(monkeypatch):
    from app import config, db
    import uvicorn
    monkeypatch.setattr(config, 'get_settings', lambda: {'server': {'host': '127.0.0.1', 'port': 8000}})
    monkeypatch.setattr(run, 'health', lambda url: None)
    def forbidden(*args, **kwargs):
        raise AssertionError('A failed startup must not construct a server or submit work')
    monkeypatch.setattr(uvicorn, 'Server', forbidden)
    return db, monkeypatch, forbidden


def test_database_unavailable_is_clear_and_does_not_start_service(startup, capsys):
    db, monkeypatch, _ = startup
    monkeypatch.setattr(db, 'check_database', lambda: {'connected': False, 'message': 'MySQL服务未运行'})
    assert run.main(['--no-browser', '--port', str(free_port())]) == 1
    message = capsys.readouterr().out
    assert '网站未启动' in message and '手动启动' in message


def test_repeated_start_is_rejected_without_touching_existing_server(startup, capsys):
    db, monkeypatch, forbidden = startup
    monkeypatch.setattr(run, 'health', lambda url: {'app': 'rock_report_app'})
    monkeypatch.setattr(db, 'check_database', forbidden)
    assert run.main(['--no-browser']) == 1
    assert '未接管原进程' in capsys.readouterr().out


def test_other_port_owner_is_not_terminated(startup, capsys):
    db, monkeypatch, forbidden = startup
    monkeypatch.setattr(db, 'check_database', forbidden)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        assert run.main(['--no-browser', '--port', str(listener.getsockname()[1])]) == 1
    assert '已被占用' in capsys.readouterr().out


def test_lifespan_startup_failure_does_not_report_success(startup, capsys):
    db, monkeypatch, _ = startup
    import uvicorn
    class FailedServer:
        started = False
        should_exit = True
        def __init__(self, config):
            pass
        def run(self):
            return None
    monkeypatch.setattr(db, 'check_database', lambda: {'connected': True})
    monkeypatch.setattr(uvicorn, 'Server', FailedServer)
    assert run.main(['--no-browser', '--port', str(free_port())]) == 1
    assert '未能完成启动' in capsys.readouterr().out


def test_default_prints_url_and_persists_without_browser_or_page_shutdown(startup, capsys):
    db, monkeypatch, forbidden = startup
    import uvicorn
    from app import desktop_browser
    from app.runtime_lifecycle import runtime
    class ForegroundServer:
        started = True
        should_exit = False
        def __init__(self, config):
            pass
        def run(self):
            assert not runtime.enabled
    monkeypatch.setattr(db, 'check_database', lambda: {'connected': True})
    monkeypatch.setattr(uvicorn, 'Server', ForegroundServer)
    monkeypatch.setattr(desktop_browser, 'find_edge', forbidden)
    monkeypatch.setattr(desktop_browser, 'DesktopBrowser', forbidden)
    monkeypatch.setattr(runtime, 'configure', forbidden)
    monkeypatch.setattr(runtime, 'should_close', forbidden)
    assert run.main(['--port', str(free_port())]) == 0
    output = capsys.readouterr().out
    assert 'http://127.0.0.1:' in output
    assert '服务会持续运行，关闭网页后可再次点击网址' in output
    assert '网站窗口已打开' not in output


def test_page_shutdown_requires_explicit_opt_in(startup, capsys):
    db, monkeypatch, forbidden = startup
    import uvicorn
    from app import desktop_browser
    from app.runtime_lifecycle import runtime
    monitoring = threading.Event()
    def observe_manual_mode(*, browser_exited):
        assert browser_exited is None
        monitoring.set()
        return False
    class ForegroundServer:
        started = True
        should_exit = False
        def __init__(self, config):
            pass
        def run(self):
            assert runtime.enabled
            assert monitoring.wait(3)
    monkeypatch.setattr(db, 'check_database', lambda: {'connected': True})
    monkeypatch.setattr(uvicorn, 'Server', ForegroundServer)
    monkeypatch.setattr(desktop_browser, 'find_edge', forbidden)
    monkeypatch.setattr(desktop_browser, 'DesktopBrowser', forbidden)
    monkeypatch.setattr(runtime, 'should_close', observe_manual_mode)
    assert run.main(['--exit-on-close', '--port', str(free_port())]) == 0
    assert '已显式启用关页退出' in capsys.readouterr().out


@pytest.mark.parametrize('port', ['0', '65536'])
def test_invalid_port_does_not_check_or_start_database(startup, port):
    db, monkeypatch, forbidden = startup
    monkeypatch.setattr(db, 'check_database', forbidden)
    assert run.main(['--no-browser', '--port', port]) == 1
