/* Real control/pointer regressions for completed scientific presentations. */
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { apiGet, canvasHasPixels, screenshot, selectView, waitForApi, waitForQuiescentDataset } from './helpers.mjs';

async function imageSettled(page, timeout) {
  await page.waitForFunction(() => Boolean(document.querySelector('.img-label')?.textContent.trim())
    && !document.querySelector('.img-box .img-empty'), null, { timeout });
  await canvasHasPixels(page, '.img-box canvas');
  // Include the first paint and the observer-driven resize of a newly mounted
  // canvas, without using a delay or changing the suite's existing timeouts.
  await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
}

async function canvasFingerprint(page) {
  return page.locator('.img-box canvas').evaluate(async (canvas) => {
    const bytes = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    return { width: canvas.width, height: canvas.height,
      sha256: [...new Uint8Array(digest)].map((value) => value.toString(16).padStart(2, '0')).join('') };
  });
}

async function comparableImagePixels(page, expected, history, action, timeout) {
  const before = await canvasFingerprint(page);
  const viewportBefore = page.viewportSize();
  assert.equal(before.width, expected.width, 'navigation must keep the image-stage width');
  if (before.height !== expected.height) {
    // Translated text can legitimately change the space available to the plot.
    // Compare actual paint at identical geometry via an ordinary window resize,
    // rather than accepting unequal pixel hashes or replacing the renderer.
    const dpr = await page.evaluate(() => window.devicePixelRatio || 1);
    const height = Math.round(viewportBefore.height + (expected.height - before.height) / dpr);
    assert.ok(height > 0);
    await page.setViewportSize({ width: viewportBefore.width, height });
    await imageSettled(page, timeout);
  }
  const after = await canvasFingerprint(page);
  history.push({ action, viewport_before: viewportBefore, canvas_before: before,
    viewport_after: page.viewportSize(), canvas_after: after });
  assert.equal(after.width, expected.width, 'the comparison uses exactly the original canvas width');
  assert.equal(after.height, expected.height, 'the comparison uses exactly the original canvas height');
  return after;
}

async function roiValues(page) {
  return page.locator('.roi-table').evaluate((table) => [...table.rows]
    .filter((row) => row.cells.length === 2).map((row) => row.cells[1].textContent));
}

async function imageEvidence(page) {
  const evidence = JSON.parse(await page.locator('.img-projection-evidence pre').textContent());
  assert.ok(evidence.length > 0 && evidence.every((entry) => entry.result_id),
    'the fixture must render original RAW projections with identifiable results');
  const results = {};
  for (const resultId of new Set(evidence.map((entry) => entry.result_id))) {
    const result = await apiGet(page, `/api/images/${encodeURIComponent(resultId)}`);
    const payloads = [...Object.values(result.images || {}), ...(result.tic ? [result.tic] : [])];
    assert.ok(payloads.length > 0);
    for (const payload of payloads) {
      assert.equal(payload.counts.length, payload.width * payload.height);
      assert.ok(payload.counts.every((count) => Number.isSafeInteger(count) && count >= 0));
      assert.equal(payload.counts.reduce((sum, count) => sum + count, 0), payload.stats.sum);
    }
    results[resultId] = result;
  }
  return { evidence, results };
}

async function drawImageRoi(page, evidence) {
  const payload = Object.values(evidence.results)[0];
  const image = Object.values(payload.images || {})[0] || payload.tic;
  const box = await page.locator('.img-box canvas').boundingBox();
  assert.ok(box && box.width > 240 && box.height > 60);
  // Leave generous room for the measured legend; both endpoints remain inside
  // the actual image for rectangular as well as square fixtures.
  const scale = Math.min((box.width - 220) / image.width, (box.height - 20) / image.height);
  const from = { x: box.x + 8 + image.width * scale * .2, y: box.y + 8 + image.height * scale * .2 };
  const to = { x: box.x + 8 + image.width * scale * .65, y: box.y + 8 + image.height * scale * .65 };
  const before = await canvasFingerprint(page);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(to.x, to.y, { steps: 6 });
  await page.mouse.up();
  await page.waitForFunction(() => document.querySelector('.roi-table tr')?.cells[0]?.textContent === 'ROI');
  const values = await roiValues(page);
  assert.match(values[0], /^\(\d+,\d+\)–\(\d+,\d+\)$/);
  assert.ok(Number(values[1]) > 0, 'the actual drag must select source pixels');
  const after = await canvasFingerprint(page);
  assert.notEqual(after.sha256, before.sha256, 'the completed ROI must change actual rendered pixels');
  return { values, pixels: after };
}

async function remountImage(page, action, timeout) {
  const previous = await page.locator('.img-box canvas').elementHandle();
  assert.ok(previous);
  try {
    if (action === 'language') await page.locator('#btn-lang').click();
    else {
      await selectView(page, 'qc');
      await page.locator('.qc-body .qc-table').first().waitFor();
      assert.equal(await previous.evaluate((canvas) => canvas.isConnected), false);
      await selectView(page, 'images');
    }
    await page.waitForFunction((canvas) => !canvas.isConnected, previous);
    await imageSettled(page, timeout);
  } finally { await previous.dispose(); }
}

async function closeUnsubmittedMultivariate(page, closeAction) {
  const submitted = [];
  const observe = (request) => {
    if (new URL(request.url()).pathname === '/api/multivariate' && request.method() === 'POST') submitted.push(request);
  };
  page.on('request', observe);
  try {
    await page.locator('.btn-multivariate').click();
    await page.locator('.multivariate-modal').waitFor({ state: 'visible' });
    if (closeAction === 'Escape') await page.locator('.multivariate-modal .mv-close').press('Escape');
    else await page.locator('.multivariate-modal .mv-close').click();
    await page.locator('.multivariate-modal').waitFor({ state: 'hidden' });
    assert.equal(submitted.length, 0, 'inspecting and closing the dialog must not run multivariate analysis');
  } finally { page.off('request', observe); }
}

async function heightLimitedImageGeometry(page, image) {
  const box = await page.locator('.img-box canvas').boundingBox();
  const size = await page.locator('.img-box canvas').evaluate((canvas) => ({
    width: canvas.parentElement.clientWidth, height: canvas.parentElement.clientHeight,
  }));
  assert.ok(box && box.height > 24);
  // This fixture deliberately leaves more than the measured legend needs, so
  // image scale follows canvas height and does not require renderer internals.
  assert.ok((size.height - 12) / image.height < (size.width - 220) / image.width,
    'the pointer regression must use a demonstrably height-limited image');
  return { ...box, clientWidth: size.width, clientHeight: size.height, scale: (size.height - 12) / image.height };
}

async function observedPointer(page, canvas, type) {
  // Confirm the listener is installed before dispatching a native mouse event.
  // A Promise-returning evaluate can otherwise still be finding the element
  // when the event arrives, and miss it without any evaluation deadline.
  const observation = await canvas.evaluateHandle((element, eventType) => {
    const state = { element, eventType, result: null };
    state.listener = (event) => {
      const box = element.getBoundingClientRect();
      state.result = { clientX: event.clientX, clientY: event.clientY,
        offsetX: event.offsetX, offsetY: event.offsetY,
        box: { x: box.x, y: box.y, width: box.width, height: box.height } };
    };
    element.addEventListener(eventType, state.listener, { once: true });
    return state;
  }, type);
  return {
    async wait() {
      const result = await page.waitForFunction((state) => state.result, observation, { timeout: 15000 });
      try { return await result.jsonValue(); } finally { await result.dispose(); }
    },
    async dispose() {
      try {
        await observation.evaluate((state) => state.element.removeEventListener(state.eventType, state.listener));
      } finally { await observation.dispose(); }
    },
  };
}

function independentlySummarizeRoi(image, start, end) {
  const bounds = {
    x0: Math.max(0, Math.floor(Math.min(start.x, end.x))),
    y0: Math.max(0, Math.floor(Math.min(start.y, end.y))),
    x1: Math.min(image.width - 1, Math.ceil(Math.max(start.x, end.x))),
    y1: Math.min(image.height - 1, Math.ceil(Math.max(start.y, end.y))),
  };
  const counts = image.counts.filter((_, index) => {
    const x = index % image.width, y = Math.floor(index / image.width);
    return x >= bounds.x0 && x <= bounds.x1 && y >= bounds.y0 && y <= bounds.y1;
  }).sort((a, b) => a - b);
  const sum = counts.reduce((total, value) => total + value, 0), mean = sum / counts.length;
  return { ...bounds, pixels: counts.length, sum, mean, min: counts[0], max: counts.at(-1),
    median: (counts[Math.floor((counts.length - 1) / 2)] + counts[Math.floor(counts.length / 2)]) / 2,
    std: Math.sqrt(counts.reduce((total, value) => total + (value - mean) ** 2, 0) / counts.length) };
}

export async function verifyImageViewRetention(context) {
  const { page, config, check } = context;
  const initialLanguage = await page.locator('html').getAttribute('lang');
  const initialViewport = page.viewportSize();
  const originalColormap = await page.locator('.sel-cmap').inputValue();
  const retainedColormap = originalColormap === 'viridis' ? 'gray' : 'viridis';
  const submitted = [];
  const observe = (request) => {
    if (new URL(request.url()).pathname === '/api/images' && request.method() === 'POST') submitted.push(request);
  };
  const evidence = {};
  try {
    await check('single-image colormap and actually drawn ROI survive unsubmitted dialog Close, QC and language remounts without RAW recomputation', async () => {
      await page.locator('input[name="img-mode"][value="single"]').check();
      await imageSettled(page, config.timeout);
      const beforeColormap = await canvasFingerprint(page);
      await page.locator('.sel-cmap').selectOption(retainedColormap);
      assert.notEqual((await canvasFingerprint(page)).sha256, beforeColormap.sha256,
        'changing the visible colormap must change the rendered palette');
      const baseline = await imageEvidence(page);
      const roi = await drawImageRoi(page, baseline);
      const label = await page.locator('.img-label').textContent();
      page.on('request', observe);
      await closeUnsubmittedMultivariate(page, 'Close');
      assert.equal(await page.locator('.sel-cmap').inputValue(), retainedColormap);
      assert.equal(await page.locator('.img-label').textContent(), label);
      assert.deepEqual(await roiValues(page), roi.values);
      assert.deepEqual(await canvasFingerprint(page), roi.pixels);
      assert.deepEqual(await imageEvidence(page), baseline);
      assert.equal(submitted.length, 0);
      const geometry = [];
      for (const action of ['qc', 'language']) {
        await remountImage(page, action, config.timeout);
        assert.equal(await page.locator('input[name="img-mode"][value="single"]').isChecked(), true);
        assert.equal(await page.locator('.sel-cmap').inputValue(), retainedColormap);
        assert.equal(await page.locator('.img-label').textContent(), label);
        assert.deepEqual(await roiValues(page), roi.values, 'ROI source bounds and numerical statistics are retained');
        const pixels = await comparableImagePixels(page, roi.pixels, geometry, action, config.timeout);
        evidence.single = { ...baseline, roi, colormap: retainedColormap, geometry };
        writeFileSync(join(config.outputDir, 'image-view-retention.json'), `${JSON.stringify(evidence, null, 2)}\n`);
        assert.deepEqual(pixels, roi.pixels, 'the ROI outline and palette are actually repainted');
        assert.deepEqual(await imageEvidence(page), baseline, 'original two-dimensional payload counts remain exact');
        assert.equal(submitted.length, 0, 'completed view remount must not submit a new RAW projection');
        await screenshot(context, `image-single-retained-${action}`);
      }
      page.off('request', observe);
      evidence.single = { ...baseline, roi, colormap: retainedColormap, geometry };
    });
    await check('custom RGB channels and actually drawn per-channel ROI survive unsubmitted dialog Escape, language and QC remounts without RAW recomputation', async () => {
      await page.locator('input[name="img-mode"][value="rgb"]').check();
      await imageSettled(page, config.timeout);
      const originalChannels = await page.locator('.rgb-rows select').evaluateAll((selects) => selects.map((select) => select.value));
      assert.equal(new Set(originalChannels.filter(Boolean)).size, 3, 'the selected fixture peaks must populate three distinct channels');
      const channels = [originalChannels[1], originalChannels[2], originalChannels[0]];
      for (const [index, channel] of ['r', 'g', 'b'].entries()) {
        await page.locator(`.rgb-${channel}`).selectOption(channels[index]);
        await imageSettled(page, config.timeout);
      }
      const baseline = await imageEvidence(page);
      const roi = await drawImageRoi(page, baseline);
      assert.equal(await page.locator('.roi-channel').count(), 3, 'all populated RGB channels report their own source statistics');
      page.on('request', observe);
      await closeUnsubmittedMultivariate(page, 'Escape');
      assert.deepEqual(await page.locator('.rgb-rows select').evaluateAll((selects) => selects.map((select) => select.value)), channels);
      assert.equal(await page.locator('.sel-cmap').inputValue(), retainedColormap);
      assert.deepEqual(await roiValues(page), roi.values);
      assert.deepEqual(await canvasFingerprint(page), roi.pixels);
      assert.deepEqual(await imageEvidence(page), baseline);
      assert.equal(submitted.length, 0);
      const geometry = [];
      for (const action of ['language', 'qc']) {
        await remountImage(page, action, config.timeout);
        assert.equal(await page.locator('input[name="img-mode"][value="rgb"]').isChecked(), true);
        assert.equal(await page.locator('.img-label').textContent(), 'RGB');
        assert.deepEqual(await page.locator('.rgb-rows select').evaluateAll((selects) => selects.map((select) => select.value)), channels);
        assert.equal(await page.locator('.sel-cmap').inputValue(), retainedColormap);
        assert.equal(await page.locator('.roi-channel').count(), 3);
        assert.deepEqual(await roiValues(page), roi.values);
        const pixels = await comparableImagePixels(page, roi.pixels, geometry, action, config.timeout);
        evidence.rgb = { ...baseline, channels, roi, colormap: retainedColormap, geometry };
        writeFileSync(join(config.outputDir, 'image-view-retention.json'), `${JSON.stringify(evidence, null, 2)}\n`);
        assert.deepEqual(pixels, roi.pixels, 'the RGB ROI must remain visible, not only in its table');
        assert.deepEqual(await imageEvidence(page), baseline);
        assert.equal(submitted.length, 0);
        await screenshot(context, `image-rgb-retained-${action}`);
      }
      page.off('request', observe);
      evidence.rgb = { ...baseline, channels, roi, colormap: retainedColormap, geometry };
      writeFileSync(join(config.outputDir, 'image-view-retention.json'), `${JSON.stringify(evidence, null, 2)}\n`);
    });
    await check('a real held-pointer ROI keeps its source start across viewport resize and reports exact original-payload counts', async () => {
      await page.locator('input[name="img-mode"][value="single"]').check();
      await imageSettled(page, config.timeout);
      const baseline = await imageEvidence(page);
      const result = Object.values(baseline.results)[0];
      const image = Object.values(result.images || {})[0] || result.tic;
      const viewport = page.viewportSize(), initialBox = await page.locator('.img-box canvas').boundingBox();
      const targetHeight = Math.min(200, Math.floor((initialBox.width - 220) * image.height / image.width) - 60);
      assert.ok(targetHeight > 40);
      await page.setViewportSize({ width: viewport.width, height: Math.round(viewport.height + targetHeight - initialBox.height) });
      await imageSettled(page, config.timeout);
      const before = await heightLimitedImageGeometry(page, image);
      const canvas = page.locator('.img-box canvas');
      const requestedStart = { x: Math.min(10.001, image.width * .3), y: Math.min(10.001, image.height * .3) };
      page.on('request', observe);
      const downObservation = await observedPointer(page, canvas, 'pointerdown');
      let upObservation, held = false;
      try {
        await page.mouse.move(before.x + 8 + requestedStart.x * before.scale,
          before.y + 8 + requestedStart.y * before.scale);
        await page.mouse.down(); held = true;
        const down = await downObservation.wait();
        assert.ok(Math.abs(down.offsetX - (down.clientX - down.box.x)) < 1e-6);
        assert.ok(Math.abs(down.offsetY - (down.clientY - down.box.y)) < 1e-6);
        const start = { x: (down.clientX - down.box.x - 8) / before.scale,
          y: (down.clientY - down.box.y - 8) / before.scale };
        assert.ok(Math.floor(start.x) >= 1 && Math.floor(start.y) >= 1);
        // Choose an actual height increase that makes the old screen-coordinate
        // start cross an integer source-pixel boundary, even after mouse rounding.
        const nextScale = Math.max(start.x * before.scale / (Math.floor(start.x) - .2),
          start.y * before.scale / (Math.floor(start.y) - .2));
        const heldViewport = page.viewportSize();
        const grow = Math.max(2, Math.ceil((nextScale - before.scale) * image.height));
        await page.setViewportSize({ width: heldViewport.width, height: heldViewport.height + grow });
        await imageSettled(page, config.timeout);
        const after = await heightLimitedImageGeometry(page, image);
        assert.ok(after.scale > before.scale);
        const legacyStart = { x: (down.offsetX - 8) / after.scale, y: (down.offsetY - 8) / after.scale };
        assert.ok(Math.floor(legacyStart.x) !== Math.floor(start.x) || Math.floor(legacyStart.y) !== Math.floor(start.y),
          'the regression must expose the previous screen-coordinate start drift');
        upObservation = await observedPointer(page, canvas, 'pointerup');
        await page.mouse.move(after.x + 8 + image.width * .7 * after.scale,
          after.y + 8 + image.height * .7 * after.scale, { steps: 6 });
        await page.mouse.up(); held = false;
        const up = await upObservation.wait();
        assert.ok(Math.abs(up.offsetX - (up.clientX - up.box.x)) < 1e-6);
        assert.ok(Math.abs(up.offsetY - (up.clientY - up.box.y)) < 1e-6);
        const end = { x: (up.clientX - up.box.x - 8) / after.scale,
          y: (up.clientY - up.box.y - 8) / after.scale };
        const expected = independentlySummarizeRoi(image, start, end);
        const values = await roiValues(page);
        assert.equal(values[0], `(${expected.x0},${expected.y0})–(${expected.x1},${expected.y1})`);
        assert.equal(Number(values[1]), expected.pixels);
        assert.equal(Number(values[2].replace(/[,\s]/g, '')), expected.sum);
        assert.deepEqual(values.slice(3), [expected.mean.toFixed(2), expected.median.toFixed(2),
          expected.std.toFixed(2), String(expected.min), String(expected.max)]);
        assert.deepEqual(await imageEvidence(page), baseline);
        assert.equal(submitted.length, 0, 'a presentation resize must not recompute RAW projections');
        evidence.held_pointer_resize = { baseline, before, after, down, up, start, end, legacyStart, expected,
          actual: values, pixels: await canvasFingerprint(page) };
        writeFileSync(join(config.outputDir, 'image-view-retention.json'), `${JSON.stringify(evidence, null, 2)}\n`);
        await screenshot(context, 'image-roi-held-pointer-resize');
      } finally {
        try { if (held) await page.mouse.up(); }
        finally {
          page.off('request', observe);
          await downObservation.dispose();
          if (upObservation) await upObservation.dispose();
        }
      }
    });
  } finally {
    page.off('request', observe);
    // Restore using the same visible controls as the researcher, with no direct
    // store mutation or replacement of the actual API transport.
    await page.setViewportSize(initialViewport);
    if (await page.locator('html').getAttribute('lang') !== initialLanguage) await page.locator('#btn-lang').click();
    await imageSettled(page, config.timeout);
    await page.locator('input[name="img-mode"][value="single"]').check();
    await imageSettled(page, config.timeout);
    await page.locator('.sel-cmap').selectOption(originalColormap);
  }
}

async function submitQuickWindow(page, config, mass, half) {
  await page.locator('.quick-mass').fill(String(mass));
  if (half !== undefined) await page.locator('.quick-half').fill(String(half));
  const submitted = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/depth/curves'
    && response.request().method() === 'POST', { timeout: config.timeout });
  await page.locator('.btn-add').click();
  const response = await submitted;
  assert.equal(response.ok(), true, `depth submission: HTTP ${response.status()}`);
  const windows = response.request().postDataJSON().windows;
  assert.equal(windows.length, 1, 'only the explicitly entered window is submitted');
  const body = await response.json();
  if (body.job_id) {
    const job = await waitForApi(page, `/api/jobs/${encodeURIComponent(body.job_id)}`,
      (value) => ['succeeded', 'failed', 'cancelled'].includes(value.status), config.timeout);
    assert.equal(job.status, 'succeeded', job.error || 'the exact-window task must complete successfully');
  }
  await page.waitForFunction(async (bounds) => {
    const { store } = await import('/js/store.js');
    return store.depthSummary?.curves.some((curve) => curve.window[0] === bounds[0] && curve.window[1] === bounds[1]);
  }, [windows[0].lo, windows[0].hi], { timeout: config.timeout });
  const payload = await apiGet(page, '/api/depth/window-curves');
  assert.deepEqual(payload.windows[windows[0].label], [windows[0].lo, windows[0].hi]);
  // Wait for the exact curve this submission posted instead of reading the
  // store immediately: the bounds-based wait above can be satisfied by an
  // unrelated curve on slow machines, and quickLabel() derives the window
  // label from annotation state that may still be settling after load.
  let displayed;
  try {
    displayed = await page.waitForFunction(async (label) => {
      const { store } = await import('/js/store.js');
      return store.depthSummary?.curves.find((curve) => curve.label === label) ?? false;
    }, windows[0].label, { timeout: config.timeout }).then((handle) => handle.jsonValue());
  } catch {
    const storeCurves = await page.evaluate(async () => {
      const { store } = await import('/js/store.js');
      return (store.depthSummary?.curves || []).map((curve) => ({ label: curve.label, window: curve.window }));
    });
    throw new Error(`depth curve ${JSON.stringify(windows[0])} never reached the store; store has ${JSON.stringify(storeCurves)}`);
  }
  if (!displayed || !displayed.payload) {
    const storeDump = await page.evaluate(async () => {
      const { store } = await import('/js/store.js');
      return (store.depthSummary?.curves || []).map((curve) => ({
        label: curve.label,
        window: curve.window,
        keys: Object.keys(curve),
      }));
    });
    throw new Error(
      `depth curve ${JSON.stringify(windows[0])} resolved to ${JSON.stringify(displayed).slice(0, 300)}; ` +
      `store curves: ${JSON.stringify(storeDump).slice(0, 800)}`);
  }
  assert.deepEqual(displayed.payload.intensity, payload.curves[windows[0].label].map((value) => value - (payload.display_offset || 0)));
  return { windows, payload, displayed };
}

export async function verifyQuickHalfRetention(context) {
  const { page, config, check } = context;
  await check('accepted quick depth half-width survives a real remount and controls the next exact integration window', async () => {
    // A late post-annotation dataset republication remounts this view and
    // resets the quick inputs mid-check on slow runners (observed posting the
    // default half-width instead of the filled one); start only once the
    // dataset generation is stable.
    await waitForQuiescentDataset(page, config);
    await selectView(page, 'profiles');
    const originalHalf = await page.locator('.quick-half').inputValue();
    assert.equal(Number(originalHalf), .25, 'a new dataset starts with the valid default half-width');
    assert.equal(await page.locator('.curve-table-wrap tbody tr').count(), 0, 'this regression runs before peak selection');
    const submitted = [];
    const observe = (request) => {
      if (new URL(request.url()).pathname === '/api/depth/curves' && request.method() === 'POST') submitted.push(request);
    };
    try {
      const first = await submitQuickWindow(page, config, 69, .05);
      assert.deepEqual([first.windows[0].lo, first.windows[0].hi], [68.95, 69.05]);
      page.on('request', observe);
      await selectView(page, 'qc');
      await page.locator('.qc-body .qc-table').first().waitFor();
      await selectView(page, 'profiles');
      await page.locator('.curve-table-wrap tbody tr').first().waitFor();
      assert.equal(Number(await page.locator('.quick-half').inputValue()), .05);
      assert.equal(submitted.length, 0, 'a completed depth view must not recompute on return');
      assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), first.payload);
      assert.deepEqual(await page.evaluate(async () => (await import('/js/store.js')).store.depthSummary.curves), [first.displayed]);
      // Enter only the next mass: the retained visible half-width must drive
      // both the actual POST bounds and the counts accepted into the plot.
      const second = await submitQuickWindow(page, config, 70);
      assert.deepEqual([second.windows[0].lo, second.windows[0].hi], [69.95, 70.05]);
      assert.equal(submitted.length, 1);
      assert.equal(await page.locator('.curve-table-wrap tbody tr').count(), 2);
      await screenshot(context, 'depth-half-width-retained');
      writeFileSync(join(config.outputDir, 'depth-half-width-retention.json'), `${JSON.stringify({ first, second }, null, 2)}\n`);
    } finally {
      page.off('request', observe);
      await page.locator('.btn-clear').click();
      // A valid UI submission restores the committed default, then clear keeps
      // the subsequent existing selected-peak and invalid-input cases isolated.
      await submitQuickWindow(page, config, 69, Number(originalHalf));
      await page.locator('.btn-clear').click();
      assert.equal(Number(await page.locator('.quick-half').inputValue()), Number(originalHalf));
      assert.equal(await page.locator('.curve-table-wrap tbody tr').count(), 0);
    }
  });
}
