import { abortError } from './async-state.js';
import { t } from './i18n.js';

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);

/** SSE is an optimization. A watchdog always recovers a silent/closed stream;
 * polling failures are bounded, and every timer/listener is cleaned up. */
export function watchJob(jobId, {
  readJob, onProgress, signal, EventSourceImpl = globalThis.EventSource,
  pollMs = 300, retryMs = 800, requestTimeoutMs = 10_000,
  streamTimeoutMs = 15_000, maxFailures = 5,
} = {}) {
  return new Promise((resolve, reject) => {
    let settled = false, source = null, timer = null, requestTimer = null;
    let failures = 0, polling = false, request = null;
    const cleanup = () => {
      clearTimeout(timer); clearTimeout(requestTimer);
      source?.close(); source = null;
      request?.abort(); request = null;
      signal?.removeEventListener('abort', abort);
    };
    const finish = (job, error) => {
      if (settled) return;
      settled = true;
      cleanup();
      if (error) reject(error); else resolve(job);
    };
    const abort = () => finish(null, abortError());
    const progress = (payload) => { if (!settled && onProgress) onProgress(payload); };
    const schedule = (delay) => { clearTimeout(timer); timer = setTimeout(poll, delay); };
    const fallback = () => { if (settled) return; source?.close(); source = null; schedule(0); };
    async function poll() {
      if (settled || polling) return;
      polling = true;
      request = new AbortController();
      try {
        const timeout = new Promise((_, fail) => {
          requestTimer = setTimeout(() => {
            request?.abort();
            fail(Object.assign(new Error(t('error.job.timeout')), { code: 'job_timeout' }));
          }, requestTimeoutMs);
        });
        const job = await Promise.race([readJob(jobId, { signal: request.signal }), timeout]);
        if (settled) return;
        failures = 0;
        if (TERMINAL.has(job?.status)) { finish(job); return; }
        progress({ event: 'progress', progress: job?.progress, message: job?.message });
        schedule(pollMs);
      } catch (error) {
        if (settled) return;
        if (++failures >= maxFailures) { finish(null, error); return; }
        schedule(retryMs);
      } finally {
        clearTimeout(requestTimer); requestTimer = null;
        request = null; polling = false;
      }
    }
    if (signal?.aborted) { abort(); return; }
    signal?.addEventListener('abort', abort, { once: true });
    if (typeof EventSourceImpl === 'function') {
      try {
        source = new EventSourceImpl(`/api/jobs/${jobId}/events`);
        source.onmessage = (event) => {
          if (settled || !source) return;
          let payload;
          try { payload = JSON.parse(event.data); } catch { return; }
          if (payload.event === 'progress') progress(payload);
          if (TERMINAL.has(payload.event)) fallback();
        };
        source.onerror = fallback;
        // Deliberately not reset by progress: periodically confirm status even
        // if an intermediary keeps replaying old events.
        timer = setTimeout(fallback, streamTimeoutMs);
      } catch { fallback(); }
    } else schedule(0);
  });
}
