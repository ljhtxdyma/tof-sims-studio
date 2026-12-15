import assert from 'node:assert/strict';
import { basename, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

export const VIEW_LABELS = {
  spectrum: /^(Spectrum|谱图)$/, peaks: /^(Peaks|峰表)$/, images: /^(Images|成像)$/,
  profiles: /^(Profiles|深度)$/, '3d': /^(3D|三维)$/, qc: /^QC$/,
  compare: /^(Compare|对比)$/, system: /^(System|系统)$/,
};

export async function selectView(page, name) {
  await page.getByRole('tab', { name: VIEW_LABELS[name] }).click();
}

export async function apiGet(page, path) {
  const response = await page.request.get(path);
  if (!response.ok()) assert.fail(`${path}: HTTP ${response.status()} ${await response.text()}`);
  return response.json();
}

export async function waitForApi(page, path, predicate, timeout, interval = 100) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    const response = await page.request.get(path);
    if (response.ok()) {
      last = await response.json();
      if (await predicate(last)) return last;
    } else {
      assert.equal(response.status(), 404, `${path}: unexpected HTTP ${response.status()}`);
      last = await response.text();
    }
    await delay(interval);
  }
  assert.fail(`${path}: expected API state was not reached in ${timeout}ms; last=${JSON.stringify(last)}`);
}

export async function idle(page, timeout) {
  await page.locator('#progress-wrap').waitFor({ state: 'hidden', timeout });
}

// Annotation (and other post-load work) can republish the dataset one beat
// after /api/peaks and the CAL chip already look finished. A republication
// remounts views and resets inputs mid-interaction on slow machines. Wait
// until the dataset generation is stable across two spaced reads.
export async function waitForQuiescentDataset(page, config) {
  const deadline = Date.now() + config.timeout;
  let last = null;
  for (;;) {
    const current = await apiGet(page, '/api/dataset');
    if (last !== null && current?.generation === last?.generation) return current;
    last = current;
    if (Date.now() > deadline) {
      assert.fail(`/api/dataset generation never stabilized; last=${JSON.stringify(current).slice(0, 200)}`);
    }
    await page.waitForTimeout(400);
  }
}

export async function openPath(page, path) {
  await page.locator('#btn-open').click();
  await page.locator('.open-path').fill(path);
  await page.locator('.modal .open-go').click();
}

export async function loadDataset(context, path, { annotate = true, requireAppliedCalibration = true } = {}) {
  const { page, config } = context;
  const before = await apiGet(page, '/api/dataset');
  // The metadata table belongs to Spectrum. Every case can start from the
  // view left by its predecessor (including Peaks after cancellation).
  await selectView(page, 'spectrum');
  const annotationSubmitted = annotate ? page.waitForResponse((response) =>
    new URL(response.url()).pathname === '/api/annotate' && response.request().method() === 'POST',
  { timeout: config.timeout }) : null;
  // Observe both promises immediately: a failed click must not leave the
  // response waiter to reject later as an unhandled rejection.
  const [response] = await Promise.all([annotationSubmitted, openPath(page, path)]);
  if (response) {
    assert.ok(response.ok(), `annotation submission failed: HTTP ${response.status()}`);
  }
  await page.waitForFunction(({ name }) => {
    const text = document.querySelector('.dataset-kv')?.textContent || '';
    return text.includes(name) && document.querySelector('#progress-wrap')?.hidden;
  }, { name: basename(path) }, { timeout: config.timeout });
  // DOM labels can be identical on reload; the server generation must change.
  await waitForApi(page, '/api/dataset', (dataset) => dataset && dataset.generation !== (before?.generation ?? null), config.timeout);
  if (annotate) {
    await selectView(page, 'peaks');
    await page.locator('.peaks-table-wrap tbody tr').first().waitFor({ timeout: config.timeout });
    // Synthetic calibration cases require an applied fit. Real negative-ion
    // samples can correctly reject an unreliable fit and still finish valid
    // annotation; their callers retain that status as scientific evidence.
    if (requireAppliedCalibration) {
      await page.waitForFunction(() => document.querySelector('#chip-cal')?.textContent.startsWith('CAL'),
        null, { timeout: config.timeout });
    }
    await idle(page, config.timeout);
  }
  const dataset = await apiGet(page, '/api/dataset');
  assert.equal(dataset.name, basename(path));
  return dataset;
}

export async function selectThreePeaks(page) {
  await selectView(page, 'peaks');
  const rows = page.locator('.peaks-table-wrap tbody tr');
  assert.ok(await rows.count() >= 3, 'fixture needs at least three peaks');
  for (let index = 0; index < 3; index += 1) await rows.nth(index).click();
  await page.waitForFunction(() => /3/.test(document.querySelector('.sel-count')?.textContent || ''));
  assert.equal(await page.locator('.peak-actions button').count(), 3);
}

export async function screenshot(context, name) {
  // Capture the settled view, without notifications from a preceding case
  // obscuring the plot (including the deliberately invalid-path error).
  await context.page.waitForFunction(() => !document.querySelector('#toast-root .toast'),
    null, { timeout: 10000 });
  await context.page.screenshot({ path: join(context.config.outputDir, `${name}.png`), fullPage: true, animations: 'disabled' });
}

export async function canvasHasPixels(page, selector) {
  await page.locator(selector).waitFor();
  await page.waitForFunction((selector) => {
    const canvas = document.querySelector(selector);
    if (!canvas) return false;
    if (canvas.width < 10 || canvas.height < 10) return false;
    const ctx = canvas.getContext('2d');
    const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
    const colors = new Set();
    for (let index = 0; index < pixels.length; index += 16) {
      colors.add(`${pixels[index]},${pixels[index + 1]},${pixels[index + 2]},${pixels[index + 3]}`);
      if (colors.size > 10) return true;
    }
    return false;
  }, selector);
  return true;
}

export async function volumeSignalPixels(page) {
  await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.renderPending === 'false');
  // Inspect a browser screenshot, not WebGL's optionally discarded backing
  // buffer. Warm raycast signal is distinct from the blue-white background
  // and magenta wireframe; an empty box must not count as rendered volume.
  const png = await page.locator('.vol-box canvas').screenshot();
  return page.evaluate(async (base64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${base64}`;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = img.width; canvas.height = img.height;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img, 0, 0);
    const pixels = ctx.getImageData(0, 0, img.width, img.height).data;
    let signal = 0;
    for (let index = 0; index < pixels.length; index += 4) {
      if (pixels[index] > pixels[index + 2] + 10) signal += 1;
    }
    return signal;
  }, png.toString('base64'));
}
