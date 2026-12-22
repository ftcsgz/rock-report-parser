"""An isolated Edge app window owned by this run, never the user's normal Edge profile."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def find_edge():
    for base in (os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)'),
                 os.environ.get('PROGRAMFILES', r'C:\Program Files')):
        candidate = Path(base) / 'Microsoft/Edge/Application/msedge.exe'
        if candidate.is_file():
            return candidate
    return None


class DesktopBrowser:
    def __init__(self, executable, url, session_id, data_dir, *, headless=False):
        self.executable, self.url, self.session_id = Path(executable), url, session_id
        self.base = (Path(data_dir) / 'browser_sessions').resolve()
        self.headless = headless
        self.profile = self.process = None

    def start(self):
        self.base.mkdir(parents=True, exist_ok=True)
        self.profile = Path(tempfile.mkdtemp(prefix='edge-', dir=self.base)).resolve()
        command = [str(self.executable), '--user-data-dir=' + str(self.profile),
                   '--no-first-run', '--no-default-browser-check', '--disable-background-mode']
        if self.headless:
            command.extend(['--headless=new', '--disable-gpu',
                            '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', self.url])
        else:
            command.append('--app=' + self.url)
        self.process = subprocess.Popen(command)
        metadata = {'session_id': self.session_id, 'parent_pid': os.getpid(), 'browser_pid': self.process.pid,
                    'url': self.url, 'headless': self.headless}
        (self.profile / 'session-owner.json').write_text(json.dumps(metadata), encoding='utf-8')
        if self.headless:
            print('TEST_BROWSER_SESSION=' + str(self.profile), flush=True)

    def exited(self):
        return self.process is not None and self.process.poll() is not None

    def close(self):
        # A launcher can forward to another Edge process. Its exit alone does
        # not prove this profile is unused; preserve files in that case.
        if self.process is not None and self.process.poll() is not None:
            return
        if self.process is not None and self.process.poll() is None:
            # The process handle identifies our unique profile. Never taskkill
            # a shared browser or enumerate the user's normal tabs.
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                return
        if self.profile is None:
            return
        try:
            marker = self.profile / 'session-owner.json'
            owned = json.loads(marker.read_text(encoding='utf-8'))
            if (self.profile.parent == self.base and self.profile.name.startswith('edge-')
                    and owned.get('session_id') == self.session_id and owned.get('parent_pid') == os.getpid()):
                shutil.rmtree(self.profile)
        except (OSError, ValueError):
            # Locked generated files are retained, never replaced by a broad
            # cleanup of other profiles or previously used directories.
            pass
