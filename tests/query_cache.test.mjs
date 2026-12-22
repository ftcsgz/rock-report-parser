import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createFieldCache } from '../static/js/query-cache.js';
import { request, watchTask, state } from '../static/js/common.js';

const tick = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const fields = (version, key = 'sample_no') => ({ version, items: [{ key, label: key }], report_types: ['测试'] });

test('cached fields render immediately while a conditional response verifies the version', async () => {
  const calls = [];
  const cache = createFieldCache(async (type, options) => {
    calls.push({ type, ...options });
    return calls.length === 1 ? fields('v1') : { not_modified: true, version: 'v1' };
  });
  const first = await cache.load('测试');
  first.items[0].label = 'consumer mutation';
  assert.equal(cache.peek('测试').items[0].label, 'sample_no');
  assert.equal(calls.length, 1);
  const verified = await cache.load('测试');
  assert.equal(verified.items[0].key, 'sample_no');
  assert.equal(calls[1].knownVersion, 'v1');
});

test('parallel consumers share one request and one cancelled page cannot abort the other', async () => {
  const wait = deferred(); let count = 0, signal;
  const cache = createFieldCache((type, options) => { count++; signal = options.signal; return wait.promise; });
  const leaving = new AbortController();
  const first = cache.load('测试', { signal: leaving.signal });
  const second = cache.load('测试');
  await tick();
  leaving.abort();
  await assert.rejects(first, { name: 'AbortError' });
  assert.equal(signal.aborted, false);
  wait.resolve(fields('v1'));
  assert.equal((await second).version, 'v1');
  assert.equal(count, 1);
});

test('a page joins the in-flight preload and can use the normal reader after it fails', async () => {
  const prefetch = deferred();
  let normalLoads = 0;
  const cache = createFieldCache(async () => {
    normalLoads++;
    return fields('current');
  });
  const warmup = cache.load('', { fetch: () => prefetch.promise });
  const joined = cache.load('');
  await tick();
  assert.equal(normalLoads, 0);
  prefetch.reject(new Error('projection not ready'));
  await assert.rejects(warmup, /projection not ready/);
  await assert.rejects(joined, /projection not ready/);
  assert.equal((await cache.load('')).version, 'current');
  assert.equal(normalLoads, 1);
});

test('all consumers leaving aborts transport and an ignored late response cannot populate cache', async () => {
  const wait = deferred(); let transport;
  const cache = createFieldCache((type, { signal }) => { transport = signal; return wait.promise; });
  const controller = new AbortController();
  const load = cache.load('测试', { signal: controller.signal });
  await tick(); controller.abort();
  await assert.rejects(load, { name: 'AbortError' });
  assert.equal(transport.aborted, true);
  wait.resolve(fields('late'));
  await tick();
  assert.equal(cache.peek('测试'), null);
});

test('data invalidation rejects pending readers immediately and cannot overwrite a newer generation', async () => {
  const old = deferred(); let count = 0;
  const cache = createFieldCache(() => ++count === 1 ? old.promise : Promise.resolve(fields('new')));
  const pending = cache.load('测试');
  await tick(); cache.invalidate();
  await assert.rejects(pending, { name: 'AbortError' });
  assert.equal((await cache.load('测试')).version, 'new');
  old.resolve(fields('old'));
  await tick();
  assert.equal(cache.peek('测试').version, 'new');
});

test('expired entries and evicted report types cannot be used for conditional verification', async () => {
  let clock = 0; const known = [];
  const cache = createFieldCache(async (type, { knownVersion }) => { known.push(knownVersion); return fields(type); },
    { maxEntries: 1, ttl: 10, now: () => clock });
  await cache.load('A'); await cache.load('B');
  assert.equal(cache.peek('A'), null);
  clock = 11;
  assert.equal(cache.peek('B'), null);
  await cache.load('B');
  assert.deepEqual(known, [undefined, undefined, undefined]);
});

test('a mismatched not-modified reply never certifies old field metadata', async () => {
  let count = 0;
  const cache = createFieldCache(async () => ++count === 1 ? fields('v1') : { not_modified: true, version: 'v2' });
  await cache.load('测试');
  await assert.rejects(cache.load('测试'), /字段版本校验/);
  assert.equal(cache.peek('测试').version, 'v1');
});

function mockWindow(t, responder) {
  const previous = globalThis.window;
  const browser = new EventTarget();
  browser.axios = responder;
  globalThis.window = browser;
  t.after(() => { if (previous === undefined) delete globalThis.window; else globalThis.window = previous; });
  let events = 0;
  browser.addEventListener('query-data-changed', () => { events++; });
  return () => events;
}

test('read-only query/export posts do not invalidate field caches or cause a refresh loop', async t => {
  const events = mockWindow(t, async () => ({ data: {} }));
  const revision = state.queryDataRevision;
  for (const path of ['/api/query', '/api/export', '/api/export/comparison', '/api/query/quality', '/api/query/problems', '/api/runtime/heartbeat', '/api/runtime/release'])
    await request('post', path, {});
  assert.equal(events(), 0);
  assert.equal(state.queryDataRevision, revision);
});

test('successful data changes and parse completion invalidate fields, failures and cancellation do not', async t => {
  const events = mockWindow(t, async config => {
    if (config.url === '/failure') throw new Error('offline');
    if (config.url === '/cancel') throw Object.assign(new Error('cancelled'), { code: 'ERR_CANCELED' });
    return { data: config.url.startsWith('/api/tasks/') ? { status: 'success' } : {} };
  });
  await request('post', '/api/reports', {});
  await request('delete', '/api/reports/old');
  await request('post', '/api/reports/new/parse', {});
  assert.equal(events(), 3);
  await assert.rejects(request('delete', '/failure'));
  await assert.rejects(request('post', '/cancel'));
  assert.equal(events(), 3);
  const updates = [];
  await watchTask('parse', task => updates.push(task.status));
  assert.deepEqual(updates, ['success']);
  assert.equal(events(), 4);
});

test('aborting task polling is quiet and forwards the same AbortSignal', async t => {
  const controller = new AbortController(); let observed;
  const events = mockWindow(t, config => {
    observed = config.signal;
    return new Promise((resolve, reject) => config.signal.addEventListener('abort', () => reject(new DOMException('cancelled', 'AbortError')), { once: true }));
  });
  const updates = [];
  const watch = watchTask('parse', task => updates.push(task), { signal: controller.signal });
  controller.abort();
  await watch;
  assert.equal(observed, controller.signal);
  assert.deepEqual(updates, []);
  assert.equal(events(), 0);
});
