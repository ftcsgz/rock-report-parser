"""One foreground desktop run; tab leases never change business data or MySQL services."""
from __future__ import annotations

import hmac
import re
import secrets
import threading
import time
from urllib.parse import urlsplit


class RuntimeSession:
    def __init__(self, *, clock=time.monotonic, close_grace=12.0, lease_seconds=120.0, startup_grace=60.0):
        self._clock = clock
        self.close_grace = close_grace
        self.lease_seconds = lease_seconds
        self.startup_grace = startup_grace
        self._lock = threading.RLock()
        self.disable()

    def disable(self):
        with self._lock:
            self.enabled = False
            self.session_id = self.token = self.origin = ''
            self._draining = False
            self._clients = {}
            self._empty_since = self._browser_exit_since = None

    def configure(self, origin):
        parsed = urlsplit(origin)
        if (parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}
                or parsed.username or parsed.password or parsed.path not in {'', '/'}
                or parsed.query or parsed.fragment):
            raise ValueError('桌面会话仅支持本机HTTP地址。')
        with self._lock:
            self.disable()
            self.enabled = True
            self.origin = origin.rstrip('/')
            self.session_id = secrets.token_hex(16)
            self.token = secrets.token_urlsafe(32)

    @property
    def draining(self):
        with self._lock:
            return self._draining

    @property
    def has_page_activity(self):
        with self._lock:
            return bool(self._clients)

    def snapshot(self):
        with self._lock:
            if not self.enabled:
                return {'enabled': False}
            return {'enabled': True, 'session_id': self.session_id, 'token': self.token,
                    'draining': self._draining}

    def authenticate(self, session_id, token):
        with self._lock:
            return (self.enabled and isinstance(session_id, str) and isinstance(token, str)
                    and session_id.isascii() and token.isascii()
                    and hmac.compare_digest(session_id, self.session_id)
                    and hmac.compare_digest(token, self.token))

    def _event(self, session_id, token, client_id, sequence, active):
        with self._lock:
            if (not self.authenticate(session_id, token) or self._draining
                    or not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', client_id)
                    or isinstance(sequence, bool) or not isinstance(sequence, int) or not 0 <= sequence <= 2**53 - 1):
                return False
            previous = self._clients.get(client_id)
            # Keep release tombstones: an older heartbeat cannot reopen a
            # closed document. BFCache restore sends a higher sequence.
            if previous is not None and sequence <= previous['sequence']:
                return True
            now = self._clock()
            self._clients[client_id] = {'sequence': sequence, 'active': active, 'seen': now}
            if any(client['active'] for client in self._clients.values()):
                self._empty_since = None
            elif self._empty_since is None:
                self._empty_since = now
            return True

    def heartbeat(self, session_id, token, client_id, sequence=0):
        return self._event(session_id, token, client_id, sequence, True)

    def release(self, session_id, token, client_id, sequence=0):
        return self._event(session_id, token, client_id, sequence, False)

    def should_close(self, *, browser_exited=False):
        with self._lock:
            if not self.enabled or self._draining:
                return False
            now = self._clock()
            active = [client for client in self._clients.values() if client['active']]
            if browser_exited is None:
                # Manual-open mode has no browser process to own or inspect.
                # Wait indefinitely before the user first clicks the URL.
                if not self._clients:
                    return False
                if active:
                    # We do not own the user's browser and cannot distinguish
                    # a sleeping tab from a crash. Only an explicit release
                    # may close this mode; do not interrupt an open sleepy tab.
                    return False
                return self._empty_since is not None and now - self._empty_since >= self.close_grace
            if not browser_exited:
                self._browser_exit_since = None
                # A running owned browser protects background/sleeping tabs
                # from timer throttling. Explicit final release can exit.
                return not active and self._empty_since is not None and now - self._empty_since >= self.close_grace
            if self._browser_exit_since is None:
                self._browser_exit_since = now
            if not self._clients:
                # Even a fresh profile's launcher can hand off. Allow the
                # actual document to establish a lease before treating this
                # as a failed launch, rather than guessing from its PID.
                return now - self._browser_exit_since >= self.startup_grace
            if any(now - client['seen'] < self.lease_seconds for client in active):
                return False
            since = self._empty_since if self._empty_since is not None else self._browser_exit_since
            return now - since >= self.close_grace

    def begin_shutdown(self):
        with self._lock:
            if not self.enabled or self._draining:
                return False
            self._draining = True
            return True


runtime = RuntimeSession()
