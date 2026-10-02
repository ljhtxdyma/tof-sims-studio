/* Request lifetimes are independent of transport cancellation: even an already
 * completed response must prove it still belongs to the visible dataset. */
export class RequestScope {
  constructor(getIdentity = () => null) {
    this.getIdentity = getIdentity;
    this.controller = new AbortController();
  }
  capture() {
    const controller = this.controller;
    const identity = this.getIdentity();
    return {
      signal: controller.signal,
      current: () => !controller.signal.aborted
        && controller === this.controller && identity === this.getIdentity(),
    };
  }
  renew() {
    this.controller.abort();
    this.controller = new AbortController();
    return this.capture();
  }
  dispose() { this.controller.abort(); }
}

export function abortError() { return new DOMException('Aborted', 'AbortError'); }

const activityRecords = new Map();
const activityObservers = new Set();
const activityTerminal = new Set(['succeeded', 'failed', 'cancelled']);
let activitySequence = 0;

function activitySnapshot() {
  return Object.freeze([...activityRecords.values()].map((record) => Object.freeze({ ...record })));
}

function publishActivity() {
  const snapshot = activitySnapshot();
  for (const observer of [...activityObservers]) {
    try { observer(snapshot); } catch { /* Presentation must never interrupt a job. */ }
  }
}

/** Shared, bounded presentation state. No server result or dataset is retained. */
export function subscribeJobActivity(observer) {
  activityObservers.add(observer);
  try { observer(activitySnapshot()); } catch { /* Isolate presentation failures. */ }
  return () => activityObservers.delete(observer);
}

/** Register before submitting a job; finish only after its terminal record arrives. */
export function beginJobActivity(kind = 'analysis', { cancel } = {}) {
  const id = `activity-${++activitySequence}`;
  const record = {
    id, kind, status: 'submitting', progress: null, message: '', error: '',
    startedAt: Date.now(), updatedAt: Date.now(), finishedAt: null,
    cancel: null, dismiss: null,
  };
  const live = () => activityRecords.get(id) === record;
  const close = () => { if (activityRecords.delete(id)) publishActivity(); };
  const update = (progress = {}) => {
    if (!live() || activityTerminal.has(record.status)) return;
    if (record.status !== 'cancelling') {
      record.status = ['submitting', 'queued', 'running', 'cancelling'].includes(progress.status)
        ? progress.status : 'running';
      if (Object.hasOwn(progress, 'progress')) {
        record.progress = Number.isFinite(progress.progress)
          ? Math.max(0, Math.min(1, progress.progress)) : null;
      }
      if (typeof progress.message === 'string') record.message = progress.message;
    }
    record.updatedAt = Date.now();
    publishActivity();
  };
  const finish = (result, error) => {
    if (!live() || activityTerminal.has(record.status)) return;
    const status = typeof result === 'string' ? result : result?.status;
    record.status = result?.result?.stale ? 'cancelled' : activityTerminal.has(status) ? status : 'failed';
    record.error = String(error?.message ?? error ?? result?.error ?? '');
    record.finishedAt = record.updatedAt = Date.now();
    record.cancel = null;
    if (record.status === 'succeeded') record.progress = 1;
    // Keep a small dismissible history without retaining unbounded job closures.
    const completed = [...activityRecords.values()].filter((item) => activityTerminal.has(item.status));
    while (completed.length > 4) activityRecords.delete(completed.shift().id);
    publishActivity();
  };
  let cancellation = null;
  if (typeof cancel === 'function') record.cancel = () => {
    if (!live() || activityTerminal.has(record.status)) return Promise.resolve();
    if (cancellation) return cancellation;
    update({ status: 'cancelling' });
    cancellation = Promise.resolve().then(cancel).catch((error) => finish('failed', error));
    return cancellation;
  };
  record.dismiss = () => { if (activityTerminal.has(record.status)) close(); };
  activityRecords.set(id, record);
  publishActivity();
  return { id, update, finish, close };
}

/** Include submission, computation, payload download and view preparation. */
export async function withJobActivity(kind, ticket, work) {
  if (!ticket.current()) return null;
  const activity = beginJobActivity(kind);
  const abandon = () => activity.close();
  ticket.signal?.addEventListener('abort', abandon, { once: true });
  try {
    const result = await work(activity);
    if (ticket.current()) activity.finish('succeeded'); else activity.close();
    return result;
  } catch (error) {
    if (!ticket.current() || error.name === 'AbortError') activity.close();
    else activity.finish('failed', error);
    throw error;
  } finally {
    ticket.signal?.removeEventListener('abort', abandon);
    if (!ticket.current()) activity.close();
  }
}

export async function scopedJob(api, create, ticket, onProgress, { kind = 'analysis', activity: owner } = {}) {
  if (!ticket.current()) return null;
  const activity = owner || beginJobActivity(kind);
  let jobId = null;
  const abandon = () => activity.close();
  ticket.signal?.addEventListener('abort', abandon, { once: true });
  try {
    ({ job_id: jobId } = await create());
    if (!ticket.current()) { activity.close(); return null; }
    activity.update({ status: 'queued' });
    const job = await api.watchJob(jobId, {
      signal: ticket.signal,
      onProgress: (progress) => {
        if (ticket.current()) { activity.update(progress); onProgress?.(progress); }
        else activity.close();
      },
    });
    if (!ticket.current()) { activity.close(); return null; }
    if (!owner || job.status !== 'succeeded' || job.result?.stale) activity.finish(job);
    return job;
  } catch (error) {
    if (!ticket.current() || error.name === 'AbortError') activity.close();
    else activity.finish('failed', error);
    throw error;
  } finally {
    ticket.signal?.removeEventListener('abort', abandon);
    if (!ticket.current()) {
      activity.close();
      if (jobId) api.cancelJob(jobId).catch(() => {});
    }
  }
}

/** Reserve synchronously, release in finally, and never publish superseded work. */
export class JobController {
  constructor({ api, store, onBusy = () => {}, onProgress = () => {}, onError = () => {} }) {
    Object.assign(this, { api, store, onBusy, onProgress, onError });
    this.active = null;
  }
  async run(kind, create) {
    if (this.active) return null;
    const token = { id: null, kind, cancelled: false, controller: new AbortController() };
    this.active = token;
    token.activity = beginJobActivity(kind, { cancel: () => this.cancel() });
    this.store.set({ activeJob: token });
    this.onBusy(true);
    try {
      const { job_id: jobId } = await create();
      token.id = jobId;
      if (token.cancelled) {
        await this.api.cancelJob(jobId).catch((error) => token.activity.finish('failed', error));
        token.activity.finish('cancelled');
        return null;
      }
      this.store.set({ activeJob: token });
      token.activity.update({ status: 'queued' });
      const job = await this.api.watchJob(jobId, {
        signal: token.controller.signal,
        onProgress: (p) => {
          if (this.active === token && !token.cancelled) { token.activity.update(p); this.onProgress(p); }
        },
      });
      token.activity.finish(token.cancelled ? 'cancelled' : job);
      return token.cancelled ? null : job;
    } catch (error) {
      token.activity.finish(token.cancelled || error.name === 'AbortError' ? 'cancelled' : 'failed',
        token.cancelled || error.name === 'AbortError' ? undefined : error);
      if (!token.cancelled && error.name !== 'AbortError') this.onError(error);
      return null;
    } finally {
      if (this.active === token) {
        this.active = null;
        this.store.set({ activeJob: null });
        this.onBusy(false);
      }
    }
  }
  async cancel() {
    const token = this.active;
    if (!token) return;
    if (token.cancelled) return token.cancellation;
    token.cancelled = true;
    token.activity.update({ status: 'cancelling' });
    // A pending POST must return its id before cancellation: aborting it can
    // leave a submitted server mutation untracked.
    if (token.id) {
      token.cancellation = (async () => {
        try { await this.api.cancelJob(token.id); }
        catch (error) { token.activity.finish('failed', error); throw error; }
        finally { token.controller.abort(); }
      })();
      return token.cancellation;
    }
  }
}

/** Coalesce queued opens, while preserving request order at the server. */
export class LatestIntent {
  constructor() { this.version = 0; this.tail = Promise.resolve(); }
  run(work) {
    const version = ++this.version;
    const current = () => version === this.version;
    const result = this.tail.catch(() => {}).then(() => current() ? work(current) : null);
    this.tail = result.catch(() => {});
    return result;
  }
}
