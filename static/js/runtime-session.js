// Browser leases for a server explicitly owned by run.py. No business API calls.
export function createRuntimeSession({
  fetch: fetcher = globalThis.fetch?.bind(globalThis),
  navigator: navigatorObject = globalThis.navigator,
  window: windowObject = globalThis.window,
  document: documentObject = globalThis.document,
  crypto: cryptoObject = globalThis.crypto,
  setTimeout: schedule = globalThis.setTimeout,
  clearTimeout: unschedule = globalThis.clearTimeout,
  heartbeatMs = 5000,
  retryMs = 30000,
  timeoutMs = 5000
} = {}) {
  const clientId = cryptoObject?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  let session = null, sequence = 0, timer = null, started = false, active = true, released = false, busy = false;
  let pendingAbort = null, pulseAfterPending = false;

  function queue(delay) {
    unschedule(timer);
    if (started && active) timer = schedule(pulse, delay);
  }
  async function read(url, init = {}) {
    const abort = new AbortController();
    pendingAbort = abort;
    const timeout = schedule(() => abort.abort(), timeoutMs);
    try {
      return await fetcher(url, { cache: 'no-store', credentials: 'same-origin', ...init, signal: abort.signal });
    } finally {
      unschedule(timeout);
      if (pendingAbort === abort) pendingAbort = null;
    }
  }
  function payload() {
    return { session_id: session.session_id, token: session.token, client_id: clientId, sequence: ++sequence };
  }
  async function pulse() {
    if (!started || !active || busy || !fetcher) return;
    busy = true;
    let delay = heartbeatMs;
    try {
      if (!session) {
        const response = await read('/api/runtime');
        if (!response.ok) throw new Error('Runtime discovery unavailable');
        const value = await response.json();
        if (!started || !active) return;
        if (!value.enabled || !value.session_id || !value.token || value.draining) {
          delay = retryMs;
          return;
        }
        session = { session_id: value.session_id, token: value.token };
      }
      if (!started || !active) return;
      const response = await read('/api/runtime/heartbeat', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload())
      });
      if (!response.ok) throw new Error('Runtime heartbeat unavailable');
    } catch {
      // Rediscover after an outage: never carry a prior process's token into a
      // new session, and do not interrupt the user's work with repeated toasts.
      session = null;
      delay = retryMs;
    } finally {
      busy = false;
      const nextDelay = pulseAfterPending ? 0 : delay;
      pulseAfterPending = false;
      queue(nextDelay);
    }
  }
  function release() {
    active = false;
    pulseAfterPending = false;
    unschedule(timer);
    if (released || !session) return;
    released = true;
    const body = JSON.stringify(payload());
    // Sequence prevents a delayed heartbeat from resurrecting this closed page.
    try {
      if (navigatorObject?.sendBeacon?.('/api/runtime/release', new Blob([body], { type: 'application/json' }))) return;
    } catch {}
    try {
      Promise.resolve(fetcher('/api/runtime/release', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
        credentials: 'same-origin', keepalive: true, cache: 'no-store'
      })).catch(() => {});
    } catch {}
  }
  function resume() {
    if (!started) return;
    active = true;
    released = false;
    unschedule(timer);
    if (busy) pulseAfterPending = true;
    else void pulse();
  }
  function visible() {
    if (documentObject?.visibilityState === 'visible') resume();
  }
  function start() {
    if (started) return;
    started = true;
    active = true;
    released = false;
    windowObject?.addEventListener('pagehide', release);
    windowObject?.addEventListener('pageshow', resume);
    documentObject?.addEventListener('visibilitychange', visible);
    void pulse();
  }
  function stop() {
    if (!started) return;
    release();
    started = false;
    unschedule(timer);
    pendingAbort?.abort();
    windowObject?.removeEventListener('pagehide', release);
    windowObject?.removeEventListener('pageshow', resume);
    documentObject?.removeEventListener('visibilitychange', visible);
  }
  return { start, stop };
}
