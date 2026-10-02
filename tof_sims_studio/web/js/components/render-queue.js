/* Keep at most one GPU frame in flight. Repeated input replaces pending work,
 * so a slow renderer catches up to the latest controls instead of replaying them. */
export class RenderQueue {
  constructor({ draw, onState, onError, requestFrame = (fn) => globalThis.requestAnimationFrame(fn),
    cancelFrame = (id) => globalThis.cancelAnimationFrame(id), now = () => performance.now(), timeoutMs = 15000 }) {
    Object.assign(this, { draw, onState, onError, requestFrame, cancelFrame, now, timeoutMs });
    this.frame = null; this.fence = null; this.dirty = false; this.pending = false;
    this.fenceStarted = null;
    this.disposed = false; this.completed = 0;
  }
  request() {
    if (this.disposed) return;
    this.dirty = true;
    if (!this.pending) { this.pending = true; this.started = this.now(); }
    this.notify(); this.schedule();
  }
  notify() {
    this.onState({ pending: this.pending, elapsed: Math.max(0, this.now() - (this.started ?? this.now())), completed: this.completed });
  }
  schedule() {
    if (this.frame === null) this.frame = this.requestFrame(() => this.tick());
  }
  tick() {
    this.frame = null;
    if (this.disposed) return;
    try {
      if (this.fence) {
        if (!this.fence.ready()) {
          if (this.now() - this.fenceStarted >= this.timeoutMs) {
            // Stop observing this frame; deleting a fence does not cancel GPU work.
            throw Object.assign(new Error('GPU frame completion timed out.'), { code: 'RENDER_TIMEOUT' });
          }
          this.notify(); this.schedule(); return;
        }
        this.fence.dispose(); this.fence = null; this.fenceStarted = null; this.completed++; this.started = this.now();
      }
      if (this.dirty) {
        this.dirty = false;
        this.fence = this.draw() || null;
        this.fenceStarted = this.fence ? this.now() : null;
        if (!this.fence) this.completed++;
      }
      this.pending = Boolean(this.fence || this.dirty);
      this.notify();
      if (this.pending) this.schedule();
    } catch (error) {
      this.reset(); this.onError(error);
    }
  }
  reset() {
    if (this.frame !== null) this.cancelFrame(this.frame);
    this.frame = null; this.fence?.dispose(); this.fence = null;
    this.fenceStarted = null;
    this.dirty = false; this.pending = false; this.notify();
  }
  dispose() { this.reset(); this.disposed = true; }
}
