/* API client + job watcher (SSE with polling fallback). */
import { watchJob } from './job-watch.js';
import { t } from './i18n.js';

// Every HTTP request is bounded, including the body read. Caller cancellation
// remains distinct from job cancellation on the server.
async function request(url, options = {}, asBlob = false) {
  const controller = new AbortController();
  let timedOut = false;
  const abort = () => controller.abort();
  if (options.signal?.aborted) abort();
  options.signal?.addEventListener('abort', abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; abort(); }, 30_000);
  try {
    // These endpoints describe the live local session. A cached success or
    // missing-result response can belong to a different dataset or process.
    const response = await fetch(url, { ...options, cache: 'no-store', signal: controller.signal });
    return await (asBlob && response.ok ? response.blob() : jsonOrThrow(response));
  } catch (error) {
    if (timedOut) throw Object.assign(new Error(t('error.request.timeout')), { code: 'request_timeout' });
    if (!controller.signal.aborted && error.name === 'TypeError') {
      throw Object.assign(new Error(t('error.network.unavailable')), { code: 'network_unavailable' });
    }
    throw error;
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', abort);
  }
}

async function jsonOrThrow(response) {
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = { raw: text }; }
  if (!response.ok) {
    const detail = (body && body.detail) || `${response.status} ${response.statusText}`;
    const message = Array.isArray(detail) ? detail.map(item => item.msg || String(item)).join('; ')
      : typeof detail === 'object' ? detail.message || JSON.stringify(detail) : detail;
    throw Object.assign(new Error(message), { status: response.status, code: detail?.code });
  }
  return body;
}

export const api = {
  async spectralToolsContext(options = {}) { return request('/api/spectral-tools/context', options); },
  async spectralFormula(body, options = {}) { return jsonPost('/api/spectral-tools/formula', body, options); },
  async compoundMatch(body) { return jsonPost('/api/spectral-tools/compound', body); },
  async compoundMatchResult(options = {}) { return request('/api/spectral-tools/compound/latest', options); },
  async subspectraContext(options = {}) { return request('/api/subspectra/context', options); },
  async deriveSubspectrum(body) { return jsonPost('/api/subspectra/derive', body); },
  async subspectrumResult(resultId, options = {}) {
    return request(`/api/subspectra/latest?${new URLSearchParams({ result_id: resultId, max_points: 4000 })}`, options);
  },
  async subspectrumDownload(resultId, kind, options = {}) {
    if (!['csv', 'audit'].includes(kind)) throw new Error('Unknown export kind');
    const route = kind === 'csv' ? 'export.csv' : 'audit.json';
    return request(`/api/subspectra/${route}?${new URLSearchParams({ result_id: resultId })}`, options, true);
  },
  async open(path) {
    return request('/api/open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    });
  },
  async dataset(options = {}) { return request('/api/dataset', options); },
  async session(options = {}) { return request('/api/session', options); },
  async spectrum(params = {}, options = {}) {
    const query = new URLSearchParams();
    if (params.x0 !== undefined && params.x0 !== null) query.set('x0', params.x0);
    if (params.x1 !== undefined && params.x1 !== null) query.set('x1', params.x1);
    query.set('max_points', params.max_points ?? 4000);
    return request(`/api/spectrum?${query}`, options);
  },
  async annotate(expected = {}) {
    return request('/api/annotate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(expected),
    });
  },
  async peaks(options = {}) { return request('/api/peaks', options); },
  async peakEditState(options = {}) { return request('/api/peaks/edit-state', options); },
  async editPeak(body, options = {}) { return jsonPost('/api/peaks/edit', body, options); },
  async undoPeakEdit(body, options = {}) { return jsonPost('/api/peaks/undo', body, options); },
  async redoPeakEdit(body, options = {}) { return jsonPost('/api/peaks/redo', body, options); },
  async multivariateContext(options = {}) { return request('/api/multivariate/context', options); },
  async multivariate(body) { return jsonPost('/api/multivariate', body); },
  async multivariateResult(options = {}) { return request('/api/multivariate/latest', options); },
  async comparisonContext(options = {}) { return request('/api/comparison/context', options); },
  async compareSamples(body, options = {}) { return jsonPost('/api/comparison', body, options); },
  async comparisonResult(resultId, options = {}) {
    const query = resultId ? `?${new URLSearchParams({ result_id: resultId })}` : '';
    return request(`/api/comparison/latest${query}`, options);
  },
  comparisonCsvUrl(resultId) {
    return `/api/comparison/export.csv?${new URLSearchParams({ result_id: resultId })}`;
  },
  async ionImage(params = {}, options = {}) {
    const query = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== null) query.set(k, v);
    }
    return request(`/api/ion-image?${query}`, options);
  },
  async projectImages(body) { return jsonPost('/api/images', body); },
  async projectedImages(resultId, options = {}) {
    return request(`/api/images/${encodeURIComponent(resultId)}`, options);
  },
  async depth() {
    return request('/api/depth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
  },
  async depthCurves(windows) {
    return request('/api/depth/curves', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ windows }),
    });
  },
  async depthWindowCurves(options = {}) { return request('/api/depth/window-curves', options); },
  async depthCurve(mass, lo = null, hi = null) {
    const query = new URLSearchParams({ mass });
    if (lo !== null && lo !== undefined) query.set('lo', lo);
    if (hi !== null && hi !== undefined) query.set('hi', hi);
    return request(`/api/depth/curve?${query}`);
  },
  async volume(mass, lo = null, hi = null) {
    const body = { mass };
    if (lo !== null && lo !== undefined) body.lo = lo;
    if (hi !== null && hi !== undefined) body.hi = hi;
    return request('/api/volume', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  },
  async volumePayload(options = {}) { return request('/api/volume-payload', options); },
  async capabilities(options = {}) { return request('/api/capabilities', options); },
  async plugins(options = {}) { return request('/api/plugins', options); },
  async report(expected = {}) {
    return request('/api/report', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(expected),
    });
  },
  async latestReport(options = {}) { return request('/api/report/latest', options); },
  async ionReport(body, options = {}) { return jsonPost('/api/ion-report', body, options); },
  async latestIonReport(options = {}) { return request('/api/ion-report/latest', options); },
  async cubeRenderDefaults(options = {}) { return request('/api/cube-render/defaults', options); },
  async cubeRender(body, options = {}) { return jsonPost('/api/cube-render', body, options); },
  async latestCubeRender(options = {}) { return request('/api/cube-render/latest', options); },
  async llmStatus(options = {}) { return request('/api/llm/status', options); },
  async llmSuggest(description) {
    return request('/api/llm/suggest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ description }),
    });
  },
  async llmReview(sample, peaks, generation) {
    return request('/api/llm/review', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sample, peaks, generation }),
    });
  },
  async shutdown() {
    return request('/api/shutdown', { method: 'POST' });
  },
  async job(id, options = {}) { return request(`/api/jobs/${id}`, options); },
  async cancelJob(id) { return request(`/api/jobs/${id}/cancel`, { method: 'POST' }); },
  async fs(path, options = {}) {
    const query = path ? `?path=${encodeURIComponent(path)}` : '';
    return request(`/api/fs${query}`, options);
  },

  async calibration(options = {}) { return request('/api/calibration', options); },
  async previewCalibration(body, options = {}) { return calibrationPost('preview', body, options); },
  async applyCalibration(body, options = {}) { return calibrationPost('apply', body, options); },
  async resetCalibration(body, options = {}) { return calibrationPost('reset', body, options); },
  async importCalibration(body, options = {}) { return calibrationPost('import', body, options); },
  watchJob(jobId, options = {}) {
    return watchJob(jobId, { ...options, readJob: (id, opts) => this.job(id, opts) });
  },
};

function jsonPost(url, body, options = {}) {
  return request(url, {
    ...options, method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

function calibrationPost(action, body, options) {
  return request(`/api/calibration/${action}`, {
    ...options, method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}
