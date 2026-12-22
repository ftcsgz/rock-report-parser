"""A desktop run never shares or removes the user's ordinary browser profile."""
import json
import os

from app.desktop_browser import DesktopBrowser


class Process:
    pid = 12345
    def __init__(self):
        self.code = None
        self.terminated = False
    def poll(self):
        return self.code
    def terminate(self):
        self.terminated = True
        self.code = 0
    def wait(self, timeout):
        return self.code


def launch(monkeypatch, tmp_path, *, headless=False):
    commands = []
    process = Process()
    def spawn(command):
        commands.append(command)
        return process
    monkeypatch.setattr('app.desktop_browser.subprocess.Popen', spawn)
    browser = DesktopBrowser(tmp_path/'msedge.exe', 'http://127.0.0.1:8013', 'test-session', tmp_path, headless=headless)
    browser.start()
    return browser, process, commands[0]


def test_interactive_run_has_own_profile_and_keeps_normal_sandbox(monkeypatch, tmp_path):
    browser, process, command = launch(monkeypatch, tmp_path)
    assert '--app=http://127.0.0.1:8013' in command
    assert '--no-sandbox' not in command
    assert not any(arg.startswith('--remote-debugging-') for arg in command)
    assert '--user-data-dir='+str(browser.profile) in command
    metadata = json.loads((browser.profile/'session-owner.json').read_text())
    assert metadata['parent_pid'] == os.getpid() and metadata['browser_pid'] == process.pid
    assert 'token' not in metadata
    owned = browser.profile
    browser.close()
    assert process.terminated and not owned.exists()


def test_headless_acceptance_uses_normal_url_and_local_debugging(monkeypatch, tmp_path):
    browser, _, command = launch(monkeypatch, tmp_path, headless=True)
    assert not any(arg.startswith('--app=') for arg in command)
    assert command[-1] == 'http://127.0.0.1:8013'
    assert '--remote-debugging-address=127.0.0.1' in command
    browser.close()


def test_launcher_exit_does_not_delete_a_potentially_live_handoff_profile(monkeypatch, tmp_path):
    browser, process, _ = launch(monkeypatch, tmp_path)
    process.code = 0
    browser.close()
    assert not process.terminated and browser.profile.is_dir()


def test_cleanup_refuses_a_nonowned_or_outside_profile(monkeypatch, tmp_path):
    browser, _, _ = launch(monkeypatch, tmp_path)
    foreign = tmp_path/'unrelated-profile'
    foreign.mkdir()
    (foreign/'session-owner.json').write_text(json.dumps({'session_id': 'test-session','parent_pid':os.getpid()}))
    (foreign/'keep.txt').write_text('unrelated user data')
    browser.profile = foreign
    browser.close()
    assert (foreign/'keep.txt').read_text() == 'unrelated user data'
