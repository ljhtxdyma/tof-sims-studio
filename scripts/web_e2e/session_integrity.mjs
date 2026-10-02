/* Session snapshots and recovery through real Edge controls. Synthetic RAW is
 * real parser/analysis evidence; every transport/terminal fault is named below. */
import assert from 'node:assert/strict';
import { randomUUID, createHash } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { apiGet, canvasHasPixels, idle, loadDataset, openPath, screenshot, selectView, volumeSignalPixels, waitForApi } from './helpers.mjs';

const isSession = (response) => new URL(response.url()).pathname === '/api/session';

async function browserState(page) {
  return page.evaluate(async () => {
    const { store } = await import('/js/store.js');
    return { sessionId: store.sessionId, generation: store.sessionGeneration,
      synchronized: store.sessionSynchronized, revision: store.datasetRevision,
      dataset: store.dataset, annotation: store.annotation,
      spectrumPresent: store.spectrum !== null, selectedPeak: store.selectedPeak,
      selectedPeaks: store.selectedPeaks, report: store.report, view: store.view };
  });
}

async function waitSnapshot(page, snapshot) {
  await page.waitForFunction(async ({ session_id, generation, annotation }) => {
    const { store } = await import('/js/store.js');
    return store.sessionSynchronized && store.sessionId === session_id
      && store.sessionGeneration === generation
      && JSON.stringify(store.annotation) === JSON.stringify(annotation);
  }, { session_id: snapshot.session_id, generation: snapshot.generation, annotation: snapshot.annotation });
}

async function syncEvent(page, persisted = false) {
  const response = page.waitForResponse(isSession);
  await page.evaluate((persisted) => window.dispatchEvent(persisted
    ? new PageTransitionEvent('pageshow', { persisted: true }) : new Event('focus')), persisted);
  return (await response).json();
}

async function directOpen(page, path, timeout) {
  const response = await page.request.post('/api/open', { data: { path } });
  assert.equal(response.status(), 200, await response.text());
  const { job_id: id } = await response.json();
  const job = await waitForApi(page, `/api/jobs/${id}`,
    (value) => ['succeeded', 'failed', 'cancelled'].includes(value.status), timeout);
  assert.equal(job.status, 'succeeded', JSON.stringify(job));
  return apiGet(page, '/api/session');
}

function observeWrites(page) {
  const requests = [];
  const listener = (request) => {
    if (request.method() !== 'GET' && new URL(request.url()).pathname.startsWith('/api/')) {
      requests.push({ path: new URL(request.url()).pathname, method: request.method(), body: request.postDataJSON() });
    }
  };
  page.on('request', listener);
  return { requests, stop: () => page.off('request', listener) };
}

async function imageFingerprint(page) {
  const data = await page.locator('.img-box canvas').evaluate((canvas) => canvas.toDataURL());
  return createHash('sha256').update(data).digest('hex');
}

async function drawRoi(page) {
  const box = await page.locator('.img-box canvas').boundingBox();
  assert.ok(box && box.width > 240 && box.height > 60);
  const side = Math.min(box.width - 220, box.height - 20);
  await page.mouse.move(box.x + 8 + side * .2, box.y + 8 + side * .2);
  await page.mouse.down();
  await page.mouse.move(box.x + 8 + side * .65, box.y + 8 + side * .65, { steps: 6 });
  await page.mouse.up();
  await page.waitForFunction(() => document.querySelector('.roi-table tr')?.cells[0]?.textContent === 'ROI');
  const values = await page.locator('.roi-table').innerText();
  assert.match(values, /\(\d+,\d+\)–\(\d+,\d+\)/);
  return values;
}

// One controlled terminal or running job. Further submissions use the real
// backend so Retry must demonstrably recover actual image/depth/volume data.
async function injectFirstJob(page, endpoint, kind, status, result = null, { holdRetry = false } = {}) {
  const id = `session-integrity-${randomUUID()}`;
  const evidence = { injection: 'first submission only; controlled job + SSE outage', endpoint,
    id, status, submissions: [], cancellationRequests: 0, polls: 0, events: 0 };
  let releaseRetry, observeRetry;
  const retryGate = new Promise((resolve) => { releaseRetry = resolve; });
  const retryObserved = new Promise((resolve) => { observeRetry = resolve; });
  const submit = async (route) => {
    evidence.submissions.push(route.request().postDataJSON());
    if (evidence.submissions.length === 1) await route.fulfill({ json: { job_id: id } });
    else {
      observeRetry();
      if (holdRetry) await retryGate;
      await route.continue();
    }
  };
  const jobRoute = async (route) => {
    if (route.request().url().endsWith('/cancel')) {
      evidence.cancellationRequests++;
      evidence.status = 'cancelled';
      return route.fulfill({ json: { cancelled: true } });
    }
    if (route.request().url().endsWith('/events')) {
      evidence.events++;
      return route.fulfill({ status: 503, body: 'Injected SSE outage for controlled session recovery job' });
    }
    evidence.polls++;
    return route.fulfill({ json: { id, kind, status: evidence.status, progress: .2,
      message: 'Injected session recovery job', result,
      error: evidence.status === 'failed' ? 'Injected initial summary failure' : null } });
  };
  await page.route(`**${endpoint}`, submit);
  await page.route(`**/api/jobs/${id}**`, jobRoute);
  return { evidence, releaseRetry, retryObserved, dispose: async () => {
    releaseRetry();
    await page.unroute(`**${endpoint}`, submit);
    await page.unroute(`**/api/jobs/${id}**`, jobRoute);
  } };
}

export async function session_integrity(context) {
  const { page, config, check } = context;
  const evidence = { synthetic_input_scope: 'Integration evidence, not vendor scientific parity', checks: {} };
  const save = () => writeFileSync(join(config.outputDir, 'session-integrity-evidence.json'), `${JSON.stringify(evidence, null, 2)}\n`);
  try {
    await loadDataset(context, config.raw);
    await check('session snapshot is coherent, API responses are no-store, and stale identity cannot mutate analysis', async () => {
      const snapshot = await apiGet(page, '/api/session');
      assert.equal(snapshot.session_id, snapshot.dataset.session_id);
      assert.equal(snapshot.generation, snapshot.dataset.generation);
      assert.deepEqual(snapshot.dataset, await apiGet(page, '/api/dataset'));
      assert.deepEqual(snapshot.annotation, await apiGet(page, '/api/peaks'));
      assert.ok(snapshot.spectrum && snapshot.annotation.peaks.length > 0);
      const headers = {};
      for (const path of ['/api/session', '/api/dataset', '/api/peaks', '/api/not-a-real-endpoint']) {
        const response = await page.request.get(path);
        assert.equal(response.status(), path.endsWith('not-a-real-endpoint') ? 404 : 200);
        headers[path] = response.headers()['cache-control'];
        assert.match(headers[path] || '', /\bno-store\b/);
      }
      const rejected = [];
      for (const endpoint of ['/api/annotate', '/api/report']) {
        const response = await page.request.post(endpoint, { data: {
          expected_session_id: `${snapshot.session_id}-stale`, expected_generation: snapshot.generation,
          expected_source_path: snapshot.dataset.source_path,
        } });
        assert.equal(response.status(), 409, `${endpoint}: ${await response.text()}`);
        assert.match(response.headers()['cache-control'] || '', /\bno-store\b/);
        rejected.push({ endpoint, status: response.status(), body: await response.json() });
      }
      assert.deepEqual(await apiGet(page, '/api/session'), snapshot);
      evidence.checks.snapshot = { identity: snapshot.dataset, headers, rejected };
    });

    await check('boot adopts an unannotated session without analysis; explicit Open submits exactly one matching annotation', async () => {
      const snapshot = await directOpen(page, config.raw, config.timeout);
      assert.equal(snapshot.annotation, null);
      const writes = observeWrites(page);
      const sessionReads = [];
      const observeSession = (response) => { if (isSession(response)) sessionReads.push(response.json()); };
      page.on('response', observeSession);
      try {
        await page.reload({ waitUntil: 'domcontentloaded' });
        await waitSnapshot(page, snapshot);
        await idle(page, config.timeout);
        assert.equal((await browserState(page)).spectrumPresent, true);
        assert.deepEqual(writes.requests, [], 'boot must not create any scientific job');
        await loadDataset(context, config.raw);
        const requests = writes.requests.filter((request) => request.path === '/api/annotate');
        assert.equal(requests.length, 1);
        const current = await apiGet(page, '/api/session');
        const reads = await Promise.all(sessionReads);
        const opened = reads.find((read) => read.generation !== snapshot.generation && read.annotation === null);
        assert.ok(opened?.dataset, 'explicit Open must publish its own unannotated snapshot before annotation');
        assert.equal(requests[0].body.expected_session_id, current.session_id);
        assert.equal(requests[0].body.expected_generation, opened.generation);
        assert.equal(requests[0].body.expected_source_path, current.dataset.source_path);
        assert.equal(requests[0].body.expected_session_id, opened.session_id);
        assert.equal(requests[0].body.expected_source_path, opened.dataset.source_path);
        evidence.checks.boot = { unannotated_identity: snapshot.dataset, opened_identity: opened.dataset,
          annotated_identity: current.dataset, explicit_annotation: requests[0] };
      } finally { writes.stop(); page.off('response', observeSession); }
    });

    await check('same-session focus and persisted pageshow retain selected peaks, ROI and rendered pixels (injected browser lifecycle events)', async () => {
      await selectView(page, 'peaks');
      await page.locator('.peaks-table-wrap tbody tr').nth(1).click();
      await page.locator('.act-image').click();
      await page.waitForFunction(() => Boolean(document.querySelector('.img-label')?.textContent.trim())
        && !document.querySelector('.img-box .img-empty'));
      await canvasHasPixels(page, '.img-box canvas');
      const roi = await drawRoi(page);
      const before = await browserState(page);
      const pixels = await imageFingerprint(page);
      const writes = observeWrites(page);
      try {
        for (const persisted of [false, true]) {
          const snapshot = await syncEvent(page, persisted);
          await waitSnapshot(page, snapshot);
          assert.deepEqual(await browserState(page), before);
          assert.equal(await page.locator('.roi-table').innerText(), roi);
          assert.equal(await imageFingerprint(page), pixels);
        }
        assert.deepEqual(writes.requests, []);
        evidence.checks.retention = { injection: 'window focus and persisted PageTransitionEvent',
          dataset_revision: before.revision, selected_peak: before.selectedPeak, roi, canvas_sha256: pixels };
        await screenshot(context, 'session-same-identity-roi');
      } finally { writes.stop(); }
    });

    await check('two actual browser pages adopt the new coherent session on native tab focus and discard old selection', async () => {
      // Playwright normally emulates focus on every page, suppressing actual
      // blur/focus from bringToFront. Disable only that test-driver emulation;
      // require trusted browser events instead of dispatching a synthetic one.
      const primaryCDP = await page.context().newCDPSession(page);
      await primaryCDP.send('Emulation.setFocusEmulationEnabled', { enabled: false });
      await page.evaluate(() => {
        window.__sessionFocusEvents = [];
        window.__sessionFocusListener = (event) => window.__sessionFocusEvents.push({ type: event.type, trusted: event.isTrusted });
        window.addEventListener('focus', window.__sessionFocusListener);
        window.addEventListener('blur', window.__sessionFocusListener);
      });
      const second = await page.context().newPage();
      const secondaryCDP = await page.context().newCDPSession(second);
      await secondaryCDP.send('Emulation.setFocusEmulationEnabled', { enabled: false });
      const errors = [];
      second.on('pageerror', (error) => errors.push(error.message));
      const writes = observeWrites(page);
      try {
        await second.goto(config.baseURL, { waitUntil: 'domcontentloaded' });
        await waitSnapshot(second, await apiGet(page, '/api/session'));
        await second.bringToFront();
        await loadDataset({ ...context, page: second }, config.depthRaw);
        const snapshot = await apiGet(page, '/api/session');
        assert.equal(await page.evaluate(() => document.hasFocus()), false);
        assert.notEqual((await browserState(page)).generation, snapshot.generation);
        const restored = page.waitForResponse(isSession);
        await page.bringToFront();
        await restored;
        await waitSnapshot(page, snapshot);
        const actual = await browserState(page);
        assert.deepEqual(actual.dataset, snapshot.dataset);
        assert.deepEqual(actual.annotation, snapshot.annotation);
        assert.equal(actual.selectedPeak, null);
        assert.deepEqual(actual.selectedPeaks, []);
        assert.deepEqual(writes.requests.filter((request) => ['/api/annotate', '/api/report', '/api/open'].includes(request.path)), []);
        assert.deepEqual(errors, []);
        const focusEvents = await page.evaluate(() => window.__sessionFocusEvents);
        assert.ok(focusEvents.some((event) => event.type === 'focus' && event.trusted));
        evidence.checks.two_pages = { restored_identity: snapshot.dataset, secondary_page_errors: errors,
          focus_emulation: 'disabled for native tab switching', browser_focus_events: focusEvents };
        await screenshot(context, 'session-two-page-focus');
      } finally {
        writes.stop();
        await page.evaluate(() => {
          window.removeEventListener('focus', window.__sessionFocusListener);
          window.removeEventListener('blur', window.__sessionFocusListener);
          delete window.__sessionFocusEvents; delete window.__sessionFocusListener;
        });
        await primaryCDP.send('Emulation.setFocusEmulationEnabled', { enabled: true });
        await primaryCDP.detach();
        await secondaryCDP.detach();
        await second.close();
      }
    });

    await check('snapshot failure keeps recovery visible and report disabled until one read-only retry finishes (injected 503 and delayed snapshot)', async () => {
      const before = await apiGet(page, '/api/session');
      let release;
      let requests = 0;
      const gate = new Promise((resolve) => { release = resolve; });
      const fault = async (route) => {
        requests++;
        if (requests === 1) return route.fulfill({ status: 503, json: { detail: 'Injected session snapshot outage' } });
        await gate;
        return route.continue();
      };
      const writes = observeWrites(page);
      await page.route('**/api/session', fault);
      try {
        await syncEvent(page);
        await page.locator('#connection-notice').waitFor({ state: 'visible' });
        assert.equal(await page.locator('#btn-report').isDisabled(), true);
        assert.equal((await browserState(page)).synchronized, false);
        assert.deepEqual((await browserState(page)).dataset, before.dataset);
        await page.locator('#btn-reconnect').click();
        await page.waitForFunction(() => document.querySelector('#btn-reconnect')?.disabled);
        assert.equal(await page.locator('#connection-notice').isVisible(), true);
        assert.equal((await browserState(page)).synchronized, false);
        assert.doesNotMatch(await page.locator('#status-message').innerText(), /Connection restored|连接已恢复/i);
        await page.locator('#btn-reconnect').evaluate((button) => button.click());
        release();
        await page.locator('#connection-notice').waitFor({ state: 'hidden' });
        await waitSnapshot(page, before);
        assert.equal(requests, 2, 'disabled recovery button must not start duplicate requests');
        assert.equal(await page.locator('#btn-report').isDisabled(), false);
        assert.deepEqual(writes.requests, []);
        assert.deepEqual(await apiGet(page, '/api/session'), before);
        evidence.checks.snapshot_retry = { injection: '503 then gated real snapshot', requests, mutated: false };
      } finally { release(); writes.stop(); await page.unroute('**/api/session', fault); }
    });

    await check('an empty replacement session clears old science and report actions without false analysis success (injected empty server snapshot)', async () => {
      await idle(page, config.timeout);
      const oldTerminalFeedback = await page.locator('#job-feedback .activity-succeeded, #job-feedback .activity-failed, #job-feedback .activity-cancelled')
        .allTextContents();
      assert.ok(oldTerminalFeedback.length > 0, 'the replacement must clear an actual prior terminal result banner');
      const empty = { session_id: `empty-${randomUUID()}`, generation: 0, dataset: null, spectrum: null, annotation: null };
      const fault = (route) => route.fulfill({ json: empty });
      const writes = observeWrites(page);
      await page.route('**/api/session', fault);
      try {
        await syncEvent(page, true);
        await waitSnapshot(page, empty);
        const state = await browserState(page);
        assert.equal(state.dataset, null);
        assert.equal(state.annotation, null);
        assert.equal(state.spectrumPresent, false);
        assert.equal(state.selectedPeak, null);
        assert.deepEqual(state.selectedPeaks, []);
        assert.equal(state.report, null);
        await page.locator('#boot-empty').waitFor();
        assert.equal(await page.locator('#btn-report').isDisabled(), true);
        assert.equal(await page.locator('#report-ready').isVisible(), false);
        assert.equal(await page.locator('#job-feedback').isVisible(), false, 'an empty session must not offer an old task result');
        assert.equal(await page.locator('#job-feedback .activity-row').count(), 0, 'old terminal feedback must be removed');
        assert.deepEqual(writes.requests, []);
        evidence.checks.empty = { injection: 'replacement empty session snapshot + persisted pageshow', state,
          removed_terminal_feedback: oldTerminalFeedback };
        await screenshot(context, 'session-empty-replacement');
      } finally { writes.stop(); await page.unroute('**/api/session', fault); }
      await syncEvent(page);
      await waitSnapshot(page, await apiGet(page, '/api/session'));
    });

    await check('stale successful Open result cannot annotate another dataset and displays a warning (injected mismatched Open job identity)', async () => {
      // Test the shell warning without a mounted image view starting an
      // independent projection as the replacement dataset is published.
      await selectView(page, 'spectrum');
      await idle(page, config.timeout);
      await page.waitForFunction(() => !document.querySelector('#toast-root .toast'), null, { timeout: 10000 });
      const snapshot = await directOpen(page, config.depthRaw, config.timeout);
      assert.equal(snapshot.annotation, null);
      const mismatch = { ...snapshot.dataset, generation: snapshot.generation - 1, source_path: config.raw };
      const fault = await injectFirstJob(page, '/api/open', 'open', 'succeeded', mismatch);
      const writes = observeWrites(page);
      try {
        await openPath(page, config.raw);
        await waitSnapshot(page, snapshot);
        await idle(page, config.timeout);
        await page.locator('.toast.warn').last().waitFor();
        assert.equal(await page.locator('.toast.ok').count(), 0, 'mismatched Open must never announce success');
        const openSuccessLabel = await page.evaluate(async () => {
          const { t } = await import('/js/i18n.js');
          return `${t('activity.kind.open')} · ${t('activity.succeeded')}`;
        });
        const successBanners = await page.locator('#job-feedback .activity-succeeded .activity-title').allTextContents();
        assert.equal(successBanners.includes(openSuccessLabel), false, 'mismatched Open must not publish a success result banner');
        const warning = await page.evaluate(async () => (await import('/js/i18n.js')).t('connection.open.changed'));
        assert.equal(await page.locator('#status-message').innerText(), warning);
        assert.ok((await page.locator('.toast.warn').last().innerText()).includes(warning));
        assert.equal((await browserState(page)).annotation, null);
        assert.equal(writes.requests.filter((request) => request.path === '/api/annotate').length, 0);
        assert.deepEqual(await apiGet(page, '/api/session'), snapshot);
        evidence.checks.stale_open = { ...fault.evidence, retained_identity: snapshot.dataset,
          status: await page.locator('#status-message').innerText(), success_banners: successBanners };
        // Preserve warning pixels instead of waiting for this deliberately long toast to disappear.
        await page.screenshot({ path: join(config.outputDir, 'session-stale-open-warning.png'), fullPage: true, animations: 'disabled' });
      } finally { writes.stop(); await fault.dispose(); }
    });

    await verifyLocalRecovery(context, evidence);
  } finally { save(); }
}

async function verifyLocalRecovery(context, evidence) {
  const { page, config, check } = context;
  await loadDataset(context, config.depthRaw);
  await check('Images keyboard Cancel and Retry retain focus on the image region and retry actual rendering (injected running projection job)', async () => {
    const fault = await injectFirstJob(page, '/api/images', 'images', 'running');
    try {
      await selectView(page, 'images');
      await page.locator('.img-cancel').waitFor();
      await page.locator('.img-cancel').focus();
      await page.keyboard.press('Enter');
      await page.locator('.img-retry').waitFor();
      assert.equal(await page.locator('.img-box').evaluate((element) => element === document.activeElement), true);
      await screenshot(context, 'session-image-cancelled');
      await page.locator('.img-retry').focus();
      await page.keyboard.press('Enter');
      assert.equal(await page.locator('.img-box').evaluate((element) => element === document.activeElement), true);
      await page.waitForFunction(() => Boolean(document.querySelector('.img-label')?.textContent.trim())
        && !document.querySelector('.img-box .img-empty'), null, { timeout: config.timeout });
      await canvasHasPixels(page, '.img-box canvas');
      assert.equal(fault.evidence.submissions.length, 2);
      assert.equal(fault.evidence.cancellationRequests, 1);
      evidence.checks.image_recovery = fault.evidence;
      await screenshot(context, 'session-image-retry');
    } finally { await fault.dispose(); }
  });

  await check('Profiles initial summary failure offers keyboard Retry and cannot duplicate the pending summary (injected failed summary job)', async () => {
    const fault = await injectFirstJob(page, '/api/depth', 'depth', 'failed', null, { holdRetry: true });
    try {
      await selectView(page, 'profiles');
      await page.locator('.btn-summary-retry').waitFor();
      assert.match(await page.locator('.depth-status').innerText(), /Injected initial summary failure/);
      await screenshot(context, 'session-depth-summary-failed');
      await page.locator('.btn-summary-retry').focus();
      await page.keyboard.press('Enter');
      await fault.retryObserved;
      assert.equal(await page.locator('.btn-summary-retry').isDisabled(), true);
      assert.equal(await page.locator('.depth-status').evaluate((element) => element === document.activeElement), true);
      await page.locator('.btn-summary-retry').evaluate((button) => button.click());
      assert.equal(fault.evidence.submissions.length, 2);
      fault.releaseRetry();
      await page.waitForFunction(async () => (await import('/js/store.js')).store.depthSummary?.depthMeta?.cycles > 0,
        null, { timeout: config.timeout });
      await page.locator('.summary-error').waitFor({ state: 'hidden' });
      assert.equal(fault.evidence.submissions.length, 2);
      assert.equal(await page.locator('.btn-summary-retry').isVisible(), false);
      assert.doesNotMatch(await page.locator('.depth-status').innerText(), /Injected initial summary failure/);
      evidence.checks.depth_recovery = fault.evidence;
      await screenshot(context, 'session-depth-summary-retry');
    } finally { await fault.dispose(); }
  });

  await check('Volume cancelled preparation offers Retry and submits the current integration window before rendering (injected cancelled volume job)', async () => {
    const fault = await injectFirstJob(page, '/api/volume', 'volume', 'cancelled');
    try {
      await selectView(page, '3d');
      await page.locator('.vol-retry').waitFor();
      assert.match(await page.locator('.vol-status').innerText(), /cancel|取消/i);
      await screenshot(context, 'session-volume-cancelled');
      await page.locator('.vol-retry').focus();
      await page.keyboard.press('Enter');
      assert.equal(await page.locator('.vol-box canvas').evaluate((element) => element === document.activeElement), true);
      await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.phase === 'done'
        && document.querySelector('.vol-box')?.dataset.renderPending === 'false'
        && document.querySelector('.vol-retry')?.hidden, null, { timeout: config.timeout });
      assert.equal(fault.evidence.submissions.length, 2);
      assert.deepEqual(fault.evidence.submissions[1], fault.evidence.submissions[0]);
      const payload = await apiGet(page, '/api/volume-payload');
      assert.ok(payload);
      const signalPixels = await volumeSignalPixels(page);
      assert.ok(signalPixels > 50, `actual recovered volume signal: ${signalPixels} pixels`);
      evidence.checks.volume_recovery = { ...fault.evidence, signal_pixels: signalPixels };
      await screenshot(context, 'session-volume-cancel-retry');
    } finally { await fault.dispose(); }
  });
}
