// Reuse field metadata while every page visit verifies its server version.
// A cancelled consumer does not cancel another consumer of the same request.
const clone = value => structuredClone(value);
const cancelled = () => new DOMException('Request cancelled', 'AbortError');

export function createFieldCache(fetcher, { maxEntries = 12, ttl = 300000, now = Date.now } = {}) {
  const cache = new Map(), pending = new Map();
  let generation = 0;

  function peek(key = '') {
    const entry = cache.get(key);
    if (!entry) return null;
    if (now() - entry.time >= ttl) { cache.delete(key); return null; }
    cache.delete(key);
    cache.set(key, entry);
    return clone(entry.data);
  }

  function load(key = '', { signal, fetch = fetcher } = {}) {
    if (signal?.aborted) return Promise.reject(cancelled());
    let entry = pending.get(key);
    if (!entry) {
      entry = { controller: new AbortController(), consumers: new Set(), generation, cached: peek(key) };
      pending.set(key, entry);
      entry.promise = Promise.resolve().then(() => {
        if (entry.controller.signal.aborted) throw cancelled();
        return fetch(key, { signal: entry.controller.signal, knownVersion: entry.cached?.version });
      }).then(data => {
        if (entry.controller.signal.aborted || entry.generation !== generation || pending.get(key) !== entry) throw cancelled();
        if (!data || typeof data !== 'object') throw new Error('字段数据暂不可用，请重试。');
        if (data.not_modified) {
          if (!entry.cached || data.version !== entry.cached.version) throw new Error('字段版本校验未完成，请重试。');
          data = entry.cached;
        }
        if (!Array.isArray(data.items) || !Array.isArray(data.report_types)) throw new Error('字段数据暂不可用，请重试。');
        cache.delete(key);
        cache.set(key, { data: clone(data), time: now() });
        while (cache.size > maxEntries) cache.delete(cache.keys().next().value);
        return data;
      }).finally(() => { if (pending.get(key) === entry) pending.delete(key); });
    }
    return new Promise((resolve, reject) => {
      let active = true;
      function finish() {
        if (!active) return false;
        active = false;
        signal?.removeEventListener('abort', abort);
        entry.consumers.delete(abort);
        return true;
      }
      function abort() {
        if (!finish()) return;
        reject(cancelled());
        if (!entry.consumers.size) {
          entry.controller.abort();
          if (pending.get(key) === entry) pending.delete(key);
        }
      }
      entry.consumers.add(abort);
      signal?.addEventListener('abort', abort, { once: true });
      entry.promise.then(data => {
        if (finish()) resolve(clone(data));
      }, error => { if (finish()) reject(error); });
    });
  }

  function invalidate() {
    generation++;
    cache.clear();
    for (const entry of pending.values()) {
      for (const abort of [...entry.consumers]) abort();
      entry.controller.abort();
    }
    pending.clear();
  }
  return { peek, load, invalidate };
}
