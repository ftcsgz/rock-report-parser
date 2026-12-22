import test from 'node:test';
import assert from 'node:assert/strict';
import { createRuntimeSession } from '../static/js/runtime-session.js';
import { state, refreshHealth } from '../static/js/common.js';

const flush = async () => { for (let n = 0; n < 15; n++) await Promise.resolve(); };
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const response = (data = {}, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => data });

class Events {
  listeners = new Map();
  visibilityState = 'visible';
  addEventListener(name, handler) { if (!this.listeners.has(name)) this.listeners.set(name, new Set()); this.listeners.get(name).add(handler); }
  removeEventListener(name, handler) { this.listeners.get(name)?.delete(handler); }
  emit(name) { for (const handler of this.listeners.get(name) || []) handler(); }
}

function harness(handler, { beaconAccepted = true, id = 'document-a' } = {}) {
  let nextTimer = 0;
  const timers = new Map(), requests = [], beacons = [], window = new Events(), document = new Events();
  const session = createRuntimeSession({
    fetch: async (url, init = {}) => { requests.push({ url, init }); return handler(url, init); },
    navigator: { sendBeacon: (url, body) => { beacons.push({ url, body }); return beaconAccepted; } },
    window, document, crypto: { randomUUID: () => id },
    setTimeout: (callback, delay) => { timers.set(++nextTimer, { callback, delay }); return nextTimer; },
    clearTimeout: timer => timers.delete(timer)
  });
  async function tick(delay) {
    const timer = [...timers].find(([, value]) => value.delay === delay);
    assert(timer, `Expected a ${delay}ms timer`);
    timers.delete(timer[0]); timer[1].callback(); await flush();
  }
  return { session, timers, requests, beacons, window, document, tick };
}
const mockToken = index => `fixture-${index}`;
const enabled = { enabled: true, session_id: 'managed-session', token: mockToken(0) };

test('managed pages discover and renew only runtime endpoints using a per-document identity', async () => {
  const h = harness(url => response(url === '/api/runtime' ? enabled : {}));
  h.session.start(); h.session.start(); await flush();
  assert.deepEqual(h.requests.map(item => item.url), ['/api/runtime', '/api/runtime/heartbeat']);
  const first = JSON.parse(h.requests[1].init.body);
  assert.deepEqual(first, { session_id: enabled.session_id, token: enabled.token, client_id: 'document-a', sequence: 1 });
  assert.equal(h.requests[0].init.cache, 'no-store');
  assert.equal(h.requests[1].init.credentials, 'same-origin');
  await h.tick(5000);
  assert.equal(JSON.parse(h.requests.at(-1).init.body).sequence, 2);
  h.session.stop();
});

test('an ordinary non-managed server never receives heartbeat or release writes', async () => {
  const h = harness(() => response({ enabled: false }));
  h.session.start(); await flush();
  await h.tick(30000);
  h.window.emit('pagehide'); h.session.stop();
  assert.equal(h.requests.length, 2);
  assert(h.requests.every(item => item.url === '/api/runtime' && !item.init.method));
  assert.equal(h.beacons.length, 0);
});

test('pagehide releases one page and BFCache restore resumes it with a newer sequence', async () => {
  const h = harness(url => response(url === '/api/runtime' ? enabled : {}));
  h.session.start(); await flush();
  h.window.emit('pagehide'); h.window.emit('pagehide');
  assert.equal(h.beacons.length, 1);
  const released = JSON.parse(await h.beacons[0].body.text());
  assert.equal(h.beacons[0].url, '/api/runtime/release');
  assert.equal(h.beacons[0].body.type, 'application/json');
  assert.equal(released.sequence, 2);
  assert.equal(h.timers.size, 0);
  h.window.emit('pageshow'); await flush();
  assert.equal(JSON.parse(h.requests.at(-1).init.body).sequence, 3);
  assert.equal(JSON.parse(h.requests.at(-1).init.body).client_id, released.client_id);
  h.session.stop();
});

test('two documents in the same managed session retain independent identities', async () => {
  const first = harness(url => response(url === '/api/runtime' ? enabled : {}), { id: 'one' });
  const second = harness(url => response(url === '/api/runtime' ? enabled : {}), { id: 'two' });
  first.session.start(); second.session.start(); await flush();
  assert.notEqual(JSON.parse(first.requests[1].init.body).client_id, JSON.parse(second.requests[1].init.body).client_id);
  first.session.stop();
  assert.equal(second.beacons.length, 0);
  await second.tick(5000);
  assert.equal(JSON.parse(second.requests.at(-1).init.body).sequence, 2);
  second.session.stop();
});

test('release sequence supersedes an in-flight heartbeat and closed pages do not renew', async () => {
  const pending = deferred();
  const h = harness(url => url === '/api/runtime' ? response(enabled) : pending.promise);
  h.session.start(); await flush();
  const heartbeat = JSON.parse(h.requests[1].init.body);
  h.window.emit('pagehide');
  const released = JSON.parse(await h.beacons[0].body.text());
  assert(released.sequence > heartbeat.sequence);
  pending.resolve(response()); await flush();
  assert.equal(h.timers.size, 0);
  assert.equal(h.requests.length, 2);
  h.session.stop();
});

test('restoring a page during an in-flight heartbeat renews immediately after it settles without overlap', async () => {
  const pending = deferred(); let heartbeats = 0;
  const h = harness(url => url === '/api/runtime' ? response(enabled) : ++heartbeats === 1 ? pending.promise : response());
  h.session.start(); await flush();
  h.window.emit('pagehide'); h.window.emit('pageshow');
  assert.equal(h.requests.length, 2);
  pending.resolve(response()); await flush();
  await h.tick(0);
  assert.equal(JSON.parse(h.requests.at(-1).init.body).sequence, 3);
  assert.equal(h.requests.length, 3);
  h.session.stop();
});

test('beacon refusal falls back to a small authenticated keepalive request', async () => {
  const h = harness(url => response(url === '/api/runtime' ? enabled : {}), { beaconAccepted: false });
  h.session.start(); await flush();
  h.window.emit('pagehide'); await flush();
  const released = h.requests.at(-1);
  assert.equal(released.url, '/api/runtime/release');
  assert.equal(released.init.keepalive, true);
  assert.equal(released.init.headers['Content-Type'], 'application/json');
  assert.equal(JSON.parse(released.init.body).sequence, 2);
  h.session.stop();
});

test('an authentication failure quietly rediscovers the next process instead of replaying its old token', async () => {
  let discovery = 0, heartbeats = 0;
  const h = harness(url => url === '/api/runtime'
    ? response({ ...enabled, session_id: `session-${++discovery}`, token: mockToken(discovery) })
    : response({}, ++heartbeats === 1 ? 403 : 200));
  h.session.start(); await flush();
  assert.equal(JSON.parse(h.requests[1].init.body).token, 'fixture-1');
  await h.tick(30000);
  assert.equal(h.requests[2].url, '/api/runtime');
  assert.equal(JSON.parse(h.requests[3].init.body).token, 'fixture-2');
  assert.equal(JSON.parse(h.requests[3].init.body).session_id, 'session-2');
  h.session.stop();
});

test('network outages retry quietly and stopping removes listeners and pending timers', async () => {
  const h = harness(() => { throw new Error('offline'); });
  h.session.start(); await flush();
  assert.equal(h.requests.length, 1);
  assert([...h.timers.values()].some(timer => timer.delay === 30000));
  h.session.stop();
  h.window.emit('pageshow'); h.document.emit('visibilitychange'); await flush();
  assert.equal(h.requests.length, 1);
  assert.equal(h.timers.size, 0);
  assert.equal(h.beacons.length, 0);
});

function fakeUi(axios) {
  const previous = { window: globalThis.window, document: globalThis.document };
  const nodes = new Map(['#sidebar-dot', '#sidebar-status'].map(id => [id, { className: '', textContent: '', classList: { toggle() {} } }]));
  globalThis.window = { axios };
  globalThis.document = { querySelector: id => nodes.get(id) };
  return { nodes, restore: () => { globalThis.window = previous.window; globalThis.document = previous.document; } };
}
const health = connected => ({ database: { configured: true, connected } });

test('a delayed connected response cannot repaint a newer disconnected database state', async () => {
  const first = deferred(), second = deferred(); let count = 0;
  const ui = fakeUi(() => (++count === 1 ? first : second).promise);
  try {
    const older = refreshHealth(), newer = refreshHealth();
    second.resolve({ data: health(false) }); await newer;
    first.resolve({ data: health(true) }); await older;
    assert.equal(state.health.database.connected, false);
    assert.equal(ui.nodes.get('#sidebar-status').textContent, 'MySQL 未连接');
    assert.equal(ui.nodes.get('#sidebar-dot').className, 'status-dot blocked');
    assert.equal(count, 2);
  } finally { ui.restore(); }
});

test('a stale failed health request cannot clear a newer successful connection', async () => {
  const first = deferred(), second = deferred(); let count = 0;
  const ui = fakeUi(() => (++count === 1 ? first : second).promise);
  try {
    const older = refreshHealth(), newer = refreshHealth();
    second.resolve({ data: health(true) }); await newer;
    first.reject(new Error('older outage')); await older;
    assert.equal(state.health.database.connected, true);
    assert.equal(state.healthError, null);
    assert.equal(ui.nodes.get('#sidebar-status').textContent, 'MySQL 已连接');
  } finally { ui.restore(); }
});

test('a genuine backend outage clears the green connection indicator', async () => {
  const ui = fakeUi(async () => { throw new Error('Network Error'); });
  try {
    state.health = health(true);
    await refreshHealth();
    assert.equal(state.health, null);
    assert.equal(ui.nodes.get('#sidebar-status').textContent, '服务未连接');
    assert.equal(ui.nodes.get('#sidebar-dot').className, 'status-dot blocked');
  } finally { ui.restore(); }
});
