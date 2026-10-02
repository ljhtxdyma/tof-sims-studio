import assert from 'node:assert/strict';
import { join, basename } from 'node:path';
import { randomUUID } from 'node:crypto';
import { apiGet, canvasHasPixels, idle, loadDataset, openPath, screenshot, selectThreePeaks, selectView, volumeSignalPixels } from './helpers.mjs';

export async function shell(context) {
  const { page, check } = context;
  await check('seven navigation tabs render', async () => {
    assert.equal(await page.locator('#view-tabs .view-tab').count(), 7);
  });
  await check('navigation keyboard keeps focus and one tab stop with a named panel', async () => {
    const first = page.locator('#view-tabs .view-tab').first();
    await first.focus(); await first.press('ArrowRight');
    assert.equal(await page.locator('#view-tab-peaks').getAttribute('aria-selected'), 'true');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'view-tab-peaks');
    assert.equal(await page.locator('#view-host').getAttribute('aria-labelledby'), 'view-tab-peaks');
    await page.locator('#view-tab-peaks').press('End');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'view-tab-system');
    await page.locator('#view-tab-system').press('Home');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'view-tab-spectrum');
    assert.equal(await page.locator('#view-tabs [tabindex="0"]').count(), 1);
  });
  const dataset = await apiGet(page, '/api/dataset');
  if (!dataset) {
    await check('empty introduction contains five steps', async () => {
      assert.equal(await page.locator('.intro-step').count(), 5);
    });
  }
  await check('English language persists through reload', async () => {
    if (!/Open Data/.test(await page.locator('#btn-open').textContent())) await page.locator('#btn-lang').click();
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => /Open Data/.test(document.querySelector('#btn-open')?.textContent || ''));
    assert.match(await page.locator('#btn-open').textContent(), /Open Data/);
  });
  await check('Chinese language renders after switching back', async () => {
    await page.locator('#btn-lang').click();
    assert.match(await page.locator('#btn-open').textContent(), /打开/);
  });
  await check('unreadable-folder warning details can be opened with the keyboard (injected metadata failure)', async () => {
    const listing = (route) => route.fulfill({ json: { path: 'E:/controlled-folder', parent: null, dirs: [], files: [],
      skipped_count: 1, warnings: [{ name: 'moved.raw', code: 'not_found', message: 'Controlled metadata failure' }] } });
    await page.route('**/api/fs**', listing);
    try {
      await page.locator('#btn-open').click();
      await page.locator('.fs-warning').waitFor();
      assert.match(await page.locator('.fs-warning').innerText(), /未能读取|could not be read/);
      const summary = page.locator('.fs-warning summary');
      await summary.press('Enter');
      assert.equal(await page.locator('.fs-warning details').getAttribute('open'), '');
      assert.match(await page.locator('.fs-warning li').innerText(), /moved.raw/);
      await screenshot(context, 'open-unreadable-details');
      await page.keyboard.press('Escape');
      await page.getByRole('dialog').waitFor({ state: 'hidden' });
    } finally { await page.unroute('**/api/fs**', listing); }
  });
  await screenshot(context, 'shell');
  await (await import('./researcher_feedback.mjs')).verifyJobFeedback(context);
}

export async function edge(context) {
  const { page, config, check } = context;
  await check('disconnected service has persistent read-only reconnect and preserves published analysis', async () => {
    const before = await apiGet(page, '/api/peaks').catch(() => null);
    const unavailable = (route) => route.abort('failed');
    await page.route('**/api/session', unavailable);
    try {
      await page.reload({ waitUntil: 'domcontentloaded' });
      await page.locator('#connection-notice').waitFor({ state: 'visible' });
      await screenshot(context, 'connection-retry');
    } finally { await page.unroute('**/api/session', unavailable); }
    await page.locator('#btn-reconnect').click();
    await page.locator('#connection-notice').waitFor({ state: 'hidden' });
    assert.deepEqual(await apiGet(page, '/api/peaks').catch(() => null), before);
  });
  await loadDataset(context, config.raw);
  await check('bad path reports failure and preserves active dataset', async () => {
    const before = await apiGet(page, '/api/dataset');
    await openPath(page, join(config.outputDir, `missing-${randomUUID()}.raw`));
    await page.locator('.toast.error').first().waitFor();
    assert.match(await page.locator('.toast.error').first().textContent(), /失败|failed/i);
    await idle(page, config.timeout);
    assert.deepEqual(await apiGet(page, '/api/dataset'), before);
  });
  await check('recent successful file remains available', async () => {
    await page.locator('#btn-open').click();
    await page.locator('.modal-recent .fs-row').first().waitFor();
    assert.match(await page.locator('.modal-recent').textContent(), new RegExp(basename(config.raw).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    await page.keyboard.press('Escape');
  });
  await check('pending real directory reply preserves the focused address before typing or paste', async () => {
    const before = await apiGet(page, '/api/peaks');
    let release, ready;
    const responseGate = new Promise((resolve) => { release = resolve; });
    const responseReady = new Promise((resolve) => { ready = resolve; });
    const delayedListing = async (route) => {
      const response = await route.fetch();
      ready();
      await responseGate;
      await route.fulfill({ response });
    };
    await page.route('**/api/fs', delayedListing);
    try {
      await page.locator('#btn-open').click();
      await responseReady;
      const address = page.locator('.fs-location');
      await address.focus();
      assert.equal(await address.inputValue(), '');
      release();
      await page.waitForFunction(() => document.querySelector('.fs-browser-list')?.getAttribute('aria-busy') === 'false');
      assert.equal(await address.inputValue(), '', 'late initial directory response must not insert a prefix into the focused input');
      await address.fill(config.outputDir);
      assert.equal(await address.inputValue(), config.outputDir);
      await page.locator('.fs-location-go').click();
      await page.waitForFunction((path) => document.querySelector('.fs-crumb')?.textContent === path
        && document.querySelector('.fs-browser-list')?.getAttribute('aria-busy') === 'false', config.outputDir);
      assert.equal(await address.inputValue(), config.outputDir);
      await screenshot(context, 'open-folder-focused-response');
      assert.equal(await address.evaluate((element) => document.activeElement === element), true,
        'disabling Go during navigation must retain keyboard focus inside the dialog');
      await page.keyboard.press('Escape');
      await page.getByRole('dialog').waitFor({ state: 'hidden' });
      assert.deepEqual(await apiGet(page, '/api/peaks'), before);
    } finally {
      release();
      await page.unroute('**/api/fs', delayedListing);
      if (await page.getByRole('dialog').count()) {
        await page.locator('[data-close]').click();
        await page.getByRole('dialog').waitFor({ state: 'hidden' });
      }
    }
  });
  await check('folder address and local search preserve the loaded analysis', async () => {
    const before = await apiGet(page, '/api/peaks');
    await page.locator('#btn-open').click();
    await page.locator('.fs-location').fill(config.outputDir);
    await page.locator('.fs-location-go').click();
    await page.waitForFunction((path) => document.querySelector('.fs-location')?.value === path
      && document.querySelector('.fs-list')?.getAttribute('aria-busy') === 'false', config.outputDir);
    const expected = await apiGet(page, `/api/fs?path=${encodeURIComponent(config.outputDir)}`);
    assert.equal(await page.locator('.fs-browser-list button').count(), expected.dirs.length + expected.files.filter((file) => file.supported).length);
    await page.locator('.fs-search').fill(`no-such-item-${randomUUID()}`);
    await page.locator('.fs-empty').waitFor();
    assert.match(await page.locator('.fs-empty').textContent(), /没有匹配|No matching/);
    await screenshot(context, 'open-folder-search');
    await page.locator('.fs-search').press('Escape');
    assert.equal(await page.getByRole('dialog').count(), 1, 'first Escape clears a search');
    assert.equal(await page.locator('.fs-search').inputValue(), '');
    await page.locator('.fs-search').press('Escape');
    await page.getByRole('dialog').waitFor({ state: 'hidden' });
    assert.deepEqual(await apiGet(page, '/api/peaks'), before);
  });
  await check('cancel button and SSE polling fallback (injected job transport)', async () => {
    const id = `e2e-${randomUUID()}`;
    let cancelled = false;
    let polls = 0;
    let eventRequests = 0;
    const job = () => ({ id, kind: 'annotate', status: cancelled ? 'cancelled' : 'running',
      progress: 0.2, message: 'E2E controlled transport fixture', result: null, error: null });
    const annotateRoute = async (route) => route.fulfill({ json: { job_id: id } });
    const jobRoute = async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname.endsWith('/cancel')) {
        assert.equal(route.request().method(), 'POST');
        cancelled = true;
        return route.fulfill({ json: { cancelled: true } });
      }
      if (url.pathname.endsWith('/events')) {
        eventRequests += 1;
        return route.fulfill({ status: 503, body: 'Intentional SSE outage for fallback coverage' });
      }
      polls += 1;
      return route.fulfill({ json: job() });
    };
    await page.route('**/api/annotate', annotateRoute);
    await page.route(`**/api/jobs/${id}**`, jobRoute);
    try {
      await openPath(page, config.raw);
      await page.waitForFunction(() => /E2E controlled transport fixture/.test(document.querySelector('#status-message')?.textContent || ''));
      await page.locator('#btn-cancel-job').click();
      await idle(page, config.timeout);
      assert.ok(cancelled, 'UI must send cancellation request');
      assert.ok(eventRequests > 0 && polls > 0, 'SSE outage must be followed by job polling');
      assert.match(await page.locator('#status-message').textContent(), /取消|cancel/i);
      assert.equal((await apiGet(page, '/api/dataset')).name, basename(config.raw));
      await screenshot(context, 'edge-cancel');
    } finally {
      await page.unroute('**/api/annotate', annotateRoute);
      await page.unroute(`**/api/jobs/${id}**`, jobRoute);
    }
  });
}

export async function surface(context) {
  const { page, config, check } = context;
  const dataset = await loadDataset(context, config.raw);
  assert.equal(dataset.is_depth_profile, false, '--raw must be a surface/single-cycle RAW; use --depth-raw for depth data');
  await check('real annotation produces peaks and calibration evidence', async () => {
    const annotation = await apiGet(page, '/api/peaks');
    assert.ok(annotation.peaks.length >= 3);
    assert.ok(annotation.calibration.matched_locks.length >= 3);
    const fixture = context.fixtureEvidence?.[config.raw];
    if (fixture) assert.equal(annotation.total_counts, fixture.countsPerCycle.reduce((sum, count) => sum + count, 0));
  });
  await check('multiple selected peaks keep the table active', async () => {
    await selectThreePeaks(page);
    assert.equal(await page.locator('.peaks-table-wrap').count(), 1);
    await screenshot(context, 'surface-peaks');
  });
  await check('peak search and selected-only filter retain selection and scientific records', async () => {
    const before = await apiGet(page, '/api/peaks');
    const selected = await page.locator('.peaks-table-wrap input[type="checkbox"]:checked').count();
    assert.ok(selected >= 3);
    await page.locator('.peak-search').fill('not-a-real-species');
    await page.locator('.peak-filter-empty').waitFor({ state: 'visible' });
    assert.equal(await page.evaluate(() => document.activeElement.className), 'peak-search');
    await page.locator('.peak-filter-clear').click();
    assert.equal(await page.locator('.peaks-table-wrap input[type="checkbox"]:checked').count(), selected);
    await page.locator('.peak-filter-selected').check();
    assert.equal(await page.locator('.peaks-table-wrap tbody tr:visible').count(), selected);
    await page.locator('.peak-filter-clear').click();
    assert.deepEqual(await apiGet(page, '/api/peaks'), before);
    await screenshot(context, 'peak-workbench');
  });
  await check('AI suggestion dialog keyboard access (injected availability, no model request)', async () => {
    await page.route('**/api/llm/status', (route) => route.fulfill({ json: { server_running: true, model: 'controlled-accessibility-fixture' } }));
    try {
      await page.locator('.btn-llm').click();
      const dialog = page.getByRole('dialog');
      await dialog.waitFor();
      assert.equal(await dialog.getAttribute('aria-modal'), 'true');
      for (let i = 0; i < 12; i++) {
        await page.keyboard.press('Tab');
        assert.ok(await dialog.evaluate((el) => el.contains(document.activeElement)));
      }
      await page.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
      assert.equal(await page.evaluate(() => document.activeElement.className), 'tb-btn tb-small btn-llm');
    } finally {
      await page.unroute('**/api/llm/status');
      if (await page.getByRole('dialog').count()) await page.keyboard.press('Escape');
    }
  });
  await check('spectrum go-to mass changes the rendered range', async () => {
    await selectView(page, 'spectrum');
    const totalBefore = await page.locator('#status-total').textContent();
    assert.ok(totalBefore.trim(), 'dataset total is visible before zoom');
    await page.locator('.ctl-goto').fill('69');
    await page.locator('.ctl-goto').press('Enter');
    await page.waitForFunction((fullSpan) => {
      const range = document.querySelector('.chart-box canvas')?.getAttribute('data-x-range');
      const [lo, hi] = (range || '').split(',').map(Number);
      return lo < 69 && hi > 69 && hi - lo < fullSpan * 0.12;
    }, dataset.mass_range_amu[1] - dataset.mass_range_amu[0]);
    assert.ok(await canvasHasPixels(page, '.chart-box canvas'));
    assert.equal(await page.locator('#status-total').textContent(), totalBefore,
      'zooming must preserve the full dataset total');
    await screenshot(context, 'surface-spectrum');
  });
  await check('selected ion image and RGB overlay render', async () => {
    await selectView(page, 'peaks');
    await page.locator('.act-image').click();
    await page.waitForFunction(() => {
      const text = document.querySelector('.img-label')?.textContent || '';
      return text.trim().length > 0 && !text.includes('TIC');
    });
    await page.locator('input[name="img-mode"][value="rgb"]').check();
    await page.waitForFunction(() => document.querySelector('.img-label')?.textContent === 'RGB');
    assert.ok(await canvasHasPixels(page, '.img-box canvas'));
    await screenshot(context, 'surface-rgb');
    await page.locator('input[name="img-mode"][value="single"]').check();
    await page.waitForFunction(() => {
      const label = document.querySelector('.img-label')?.textContent;
      return label && label !== 'RGB';
    });
  });
  await check('image ROI drag produces numeric statistics', async () => {
    const box = await page.locator('.img-box canvas').boundingBox();
    assert.ok(box && box.width > 0 && box.height > 0);
    const cx = box.x + box.width / 2; const cy = box.y + box.height / 2;
    const radius = Math.min(box.width, box.height) / 6;
    await page.mouse.move(cx - radius, cy - radius);
    await page.mouse.down();
    await page.mouse.move(cx + radius, cy + radius, { steps: 6 });
    await page.mouse.up();
    await page.waitForFunction(() => /Mean|Sum|均值|总和/.test(document.querySelector('.roi-table')?.textContent || ''));
    const stats = await page.locator('.roi-table').evaluate((table) => Object.fromEntries(
      [...table.rows].map((row) => [row.cells[0].textContent, row.cells[1].textContent])));
    const names = (await page.locator('html').getAttribute('lang')).startsWith('zh')
      ? ['像素数', '总和', '平均值', '中位数', '标准差', '最小值', '最大值']
      : ['Pixels', 'Sum', 'Mean', 'Median', 'Std', 'Min', 'Max'];
    for (const name of names) {
      const value = stats[name];
      assert.ok(value?.trim() && Number.isFinite(Number(value.replace(/,/g, ''))), `${name} must be finite: ${value}`);
    }
    assert.ok(Number(stats[names[0]]) > 0, 'ROI must select pixels');
    assert.ok(Number(stats[names[1]].replace(/,/g, '')) > 0, 'fixture ROI must include ion counts');
    await screenshot(context, 'surface-roi');
  });
  await (await import('./image_view_retention.mjs')).verifyImageViewRetention(context);
  await check('single-cycle depth and volume views explain their requirements', async () => {
    await selectView(page, 'profiles');
    assert.match(await page.locator('.depth-status').textContent(), /多周期|multi.cycle|Depth Profile/i);
    await selectView(page, '3d');
    assert.match(await page.locator('.vol-status').textContent(), /多周期|multi.cycle|Depth Profile/i);
  });
  await check('QC and system tables render evidence', async () => {
    await selectView(page, 'qc');
    await page.locator('.qc-body .qc-table').first().waitFor();
    assert.ok(await page.locator('.qc-body .qc-table').first().locator('tbody tr').count() >= 3);
    await screenshot(context, 'surface-qc');
    await selectView(page, 'system');
    await page.locator('.sys-caps tbody tr').first().waitFor();
    assert.ok(await page.locator('.sys-caps tbody tr').count() >= 8);
  });
}

export async function depth(context) {
  const { page, config, check } = context;
  const { verifyDepthAxes, verifyVolumeWorkspace } = await import('./depth_volume_controls.mjs');
  const dataset = await loadDataset(context, config.depthRaw);
  assert.equal(dataset.is_depth_profile, true, '--depth-raw must contain multiple depth cycles');
  await (await import('./image_view_retention.mjs')).verifyQuickHalfRetention(context);
  await selectThreePeaks(page);
  await check('selected peaks produce multiple exact depth curves', async () => {
    await selectView(page, 'profiles');
    await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length >= 3,
      null, { timeout: config.timeout });
    const result = await apiGet(page, '/api/depth/window-curves');
    assert.ok(Object.keys(result.curves).length >= 3);
    const displayCurves = await page.evaluate(async () => {
      const { store } = await import('/js/store.js');
      return Object.fromEntries(store.depthSummary.curves.map((curve) => [curve.label, curve.payload.intensity]));
    });
    for (const [label, values] of Object.entries(displayCurves)) {
      assert.deepEqual(values, result.curves[label].map((count) => count - (result.display_offset || 0)),
        'displayed counts must remove only the explicitly published historical offset');
    }
    const fixture = context.fixtureEvidence?.[config.depthRaw];
    if (fixture) assert.deepEqual(result.tic, fixture.countsPerCycle);
    assert.ok(await canvasHasPixels(page, '.depth-box canvas'));
    await screenshot(context, 'depth-curves');
  });
  await check('invalid depth parameters remain visible without submitting or replacing curves', async () => {
    const before = await apiGet(page, '/api/depth/window-curves');
    const viewport = () => page.locator('.depth-box canvas').evaluate((canvas) => ({ ...canvas.dataset }));
    const initialViewport = await viewport();
    const rows = await page.locator('.curve-table-wrap').innerText();
    const submitted = [];
    const observe = (request) => {
      if (new URL(request.url()).pathname === '/api/depth/curves' && request.method() === 'POST') submitted.push(request);
    };
    page.on('request', observe);
    try {
      assert.equal(await page.locator('.quick-half').evaluate((input) => input.checkValidity()), true,
        'the default 0.25 half-width must be valid in the real browser');
      await page.locator('.quick-mass').fill('69');
      await page.locator('.quick-half').fill('-0.2');
      await page.locator('.btn-add').click();
      await page.locator('.quick-input-error').waitFor();
      assert.equal(await page.locator('.quick-half').getAttribute('aria-invalid'), 'true');
      assert.equal(await page.locator('.quick-half').inputValue(), '-0.2');
      assert.equal(await page.locator('.quick-mass').inputValue(), '69');
      await page.locator('.rate-input').fill('-1');
      await page.locator('.rate-input').press('Tab');
      await page.locator('.rate-input-error').waitFor();
      assert.equal(await page.locator('.rate-input').getAttribute('aria-invalid'), 'true');
      assert.equal(await page.locator('.rate-input').inputValue(), '-1');
      assert.deepEqual(await viewport(), initialViewport);
      assert.equal(await page.locator('.curve-table-wrap').innerText(), rows);
      assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), before);
      assert.equal(submitted.length, 0);
      await screenshot(context, 'depth-invalid-inputs');
    } finally { page.off('request', observe); }
    // Return through the normal view lifecycle to clear the test drafts.
    await selectView(page, 'qc'); await selectView(page, 'profiles');
  });
  await verifyDepthAxes(context);
  await check('bounded curve batches retain partial-failure evidence and retry only failed windows (injected first request failure)', async () => {
    const batches = [];
    await page.route('**/api/depth/curves', async (route) => {
      const windows = route.request().postDataJSON().windows;
      batches.push(windows.map((window) => window.label));
      if (batches.length === 1) await route.fulfill({ status: 503, json: { detail: 'Controlled batch failure' } });
      else await route.continue();
    });
    try {
      await page.locator('.btn-clear').click();
      await page.evaluate(async () => {
        const { store } = await import('/js/store.js');
        store.set({ llmWindows: Array.from({ length: 149 }, (_, i) => ({ label: `batch-${i}`, lo: 26.5, hi: 27.5 })) });
      });
      await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length === 21,
        null, { timeout: config.timeout });
      assert.equal(await page.locator('.curve-error').isVisible(), true);
      assert.match(await page.locator('.curve-error').innerText(), /128/);
      assert.match(await page.locator('.depth-status').innerText(), /部分|Some/);
      await screenshot(context, 'depth-partial-failure');
      await page.locator('.btn-curve-retry').click();
      await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length === 149,
        null, { timeout: config.timeout });
      assert.equal(await page.locator('.curve-error').isVisible(), false);
      assert.deepEqual(batches.map((batch) => batch.length), [128, 21, 128]);
      assert.deepEqual(batches[2], batches[0]);
    } finally {
      await page.unroute('**/api/depth/curves');
      await page.locator('.btn-clear').click();
    }
  });
  await check('3D payload and MIP/ISO rendering modes complete', async () => {
    await selectView(page, '3d');
    await page.waitForFunction(() => /体数据已就绪|Volume data ready/.test(document.querySelector('.vol-status')?.textContent || '')
      && document.querySelector('.vol-render-status')?.hidden,
      null, { timeout: config.timeout });
    const payload = await apiGet(page, '/api/volume-payload');
    const sampledCycles = Math.min(dataset.n_cycles, 120);
    assert.equal(payload.shape[0], sampledCycles, 'volume uses at most 120 sampled source cycles');
    assert.equal(payload.cycle_indices.length, sampledCycles);
    assert.equal(payload.cycle_indices[0], 0);
    assert.equal(payload.cycle_indices.at(-1), dataset.n_cycles - 1);
    for (const [index, cycle] of payload.cycle_indices.entries()) {
      assert.ok(Number.isInteger(cycle) && cycle >= 0 && cycle < dataset.n_cycles);
      if (index > 0) assert.ok(cycle > payload.cycle_indices[index - 1]);
      if (dataset.n_cycles <= 120) assert.equal(cycle, index);
    }
    const displayed = await page.locator('.vol-box').evaluate((box) => ({ ...box.dataset }));
    assert.deepEqual(displayed.shape.split(',').map(Number), payload.shape);
    assert.equal(displayed.axisUnits, 'pixel,pixel,sampled cycle');
    assert.ok(payload.data_b64?.length > 0 || payload.data?.length > 0, 'volume contains encoded voxel data');
    const glState = await page.locator('.vol-box canvas').evaluate((canvas) => {
      const gl = canvas.getContext('webgl2');
      return { width: canvas.width, height: canvas.height, error: gl?.getError(), lost: gl?.isContextLost() };
    });
    assert.ok(glState.width > 0 && glState.height > 0 && !glState.lost && glState.error === 0);
    assert.ok(await volumeSignalPixels(page) >= 16, 'MIP screenshot must contain volume signal, beyond the empty bounding box');
    await screenshot(context, 'depth-mip');
    await page.locator('input[name="vol-mode"][value="1"]').check();
    assert.ok(await volumeSignalPixels(page) >= 16, 'ISO screenshot must contain volume signal, beyond the empty bounding box');
    await screenshot(context, 'depth-iso');
  });
  await verifyVolumeWorkspace(context);
  await (await import('./volume_sparse_render.mjs')).verifySparseVolume(context);
  await (await import('./volume_render_feedback.mjs')).verifyRenderFeedback(context);
}

export async function report(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.raw);
  await (await import('./report_progress.mjs')).verifyReportProgress(context);
  await check('real report job generates and serves HTML', async () => {
    await page.locator('#btn-report').click();
    await page.waitForFunction(() => /报告已生成|Report generated/.test(document.querySelector('#status-message')?.textContent || ''),
      null, { timeout: config.timeout });
    const payload = await apiGet(page, '/api/report/latest');
    assert.ok(payload.report_url);
    const response = await page.request.get(payload.report_url);
    assert.equal(response.status(), 200);
    assert.match(await response.text(), /<html|<!doctype html/i);
    assert.equal(await page.locator('#report-ready').isVisible(), true);
    assert.equal(await page.locator('#report-ready').getAttribute('href'), payload.report_url);
    // A click can open the report before its acknowledgement times out. Keep
    // the handle as soon as the popup arrives so that failure cannot leave a
    // background report interfering with subsequent independent workflows.
    const reportPages = new Set();
    const rememberReportPage = (openedPage) => reportPages.add(openedPage);
    page.on('popup', rememberReportPage);
    try {
      const [reportPage] = await Promise.all([
        page.waitForEvent('popup'),
        page.locator('#report-ready').click(),
      ]);
      await reportPage.waitForLoadState('domcontentloaded');
      assert.ok((await reportPage.locator('body').innerText()).trim().length > 100);
    } finally {
      page.off('popup', rememberReportPage);
      await Promise.all([...reportPages].map((reportPage) => reportPage.close()));
    }
    await screenshot(context, 'report-ready');
  });
}
