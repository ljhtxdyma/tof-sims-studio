/* Central observable state. Views subscribe to topics they care about. */

import { readArray, safeWrite } from './storage.js';

const listeners = new Map();

export const store = {
  view: 'spectrum',
  dataset: null,          // DatasetInfo from /api/dataset
  sessionId: null,
  sessionGeneration: null,
  sessionSynchronized: false,
  datasetRevision: 0,     // changes on open intent as well as committed reload
  loadingDataset: false,
  spectrum: null,         // latest full-range spectrum payload
  annotation: null,       // /api/peaks payload (peaks + calibration + polarity)
  activeJob: null,        // {id, kind}
  selectedPeak: null,     // primary selection (last clicked)
  selectedPeaks: [],      // full multi-selection
  peakHistory: [],        // selections are meaningful only within this dataset
  depthSummary: null,     // cached DepthProfileSummary-derived payload
  volume: null,           // cached 3D volume payload
  report: null,           // latest report job result
  llmWindows: [],
  gotoMass: null,
  recent: readArray('tss.recent', (path) => typeof path === 'string' && !!path.trim()).slice(0, 8),

  on(topic, cb) {
    if (!listeners.has(topic)) listeners.set(topic, new Set());
    listeners.get(topic).add(cb);
    return () => listeners.get(topic).delete(cb);
  },
  emit(topic, payload) {
    const set = listeners.get(topic);
    if (set) for (const cb of set) cb(payload);
  },
  set(patch) {
    if (Object.hasOwn(patch, 'dataset')) {
      patch = {
        dataset: patch.dataset,
        spectrum: null, annotation: null, depthSummary: null, volume: null,
        report: null, selectedPeak: null, selectedPeaks: [], peakHistory: [],
        llmWindows: [], gotoMass: null, datasetRevision: this.datasetRevision + 1,
        ...patch,
      };
    }
    Object.assign(this, patch);
    for (const key of Object.keys(patch)) this.emit(key, this[key]);
    this.emit('change', patch);
  },
  pushPeak(peak) {
    if (!peak) return;
    const id = peak.peak_id ?? peak.mass;
    const next = [peak, ...this.peakHistory.filter((p) => (p.peak_id ?? p.mass) !== id)].slice(0, 12);
    this.peakHistory = next;
    this.emit('peakHistory', next);
  },
  pushRecent(path) {
    if (typeof path !== 'string' || !path.trim()) return;
    const next = [path, ...this.recent.filter((p) => p !== path)].slice(0, 8);
    this.recent = next;
    safeWrite('tss.recent', JSON.stringify(next));
    this.emit('recent', next);
  },
};
