/* Real WebGL screenshot regression: a single count must survive beside a
 * spatially separate 2000-count voxel (the previous normalized cutoff was .001).
 * Invoke only from the isolated E2E page after a real depth volume has loaded.
 */
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { apiGet, selectView } from './helpers.mjs';

const SHAPE = [2, 16, 16];
const WEAK = [4, 8, 0], BRIGHT = [11, 8, 1], EMPTY = [8, 4, 0]; // X,Y,Z
const ROUTE = /\/api\/volume-payload(?:\?.*)?$/;

function fixture(original, weakCount) {
  const bytes = Buffer.alloc(SHAPE.reduce((a, b) => a * b, 1) * 4);
  const index = ([x, y, z]) => (z * SHAPE[1] + y) * SHAPE[2] + x;
  bytes.writeUInt32LE(weakCount, index(WEAK) * 4);
  bytes.writeUInt32LE(2000, index(BRIGHT) * 4);
  return { mass: original.mass, tolerance: original.tolerance, source_window: original.source_window,
    integration_method: 'synthetic-render-regression', shape: SHAPE, dtype: 'uint32',
    data_b64: bytes.toString('base64'), cycle_indices: [0, 5], tic_by_cycle: [weakCount, 2000] };
}

async function waitForVolume(page, timeout, counts = null) {
  await page.waitForFunction((expected) => {
    const box = document.querySelector('.vol-box');
    return box?.dataset.phase === 'done' && box.dataset.renderPending === 'false'
      && (expected === null || box.dataset.totalCounts === String(expected));
  }, counts, { timeout });
}

async function configureXY(page) {
  await page.locator('input[name="vol-mode"][value="0"]').check();
  await page.locator('[data-vol-view="xy"]').click();
  await page.locator('.vol-colormap').selectOption('gray');
  // Exercise the actual range control, not an internal renderer hook.
  await page.locator('.vol-gamma').press('Home');
  await page.locator('.vol-gamma').press('ArrowRight');
  await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.gamma === '0.15');
}

async function rebuildIsolatedVolume(page) {
  await selectView(page, 'qc');
  // Invalidate only this test page's completed-render cache. Keep the selected
  // integration window and all server data untouched; revisions stay monotone.
  await page.evaluate(async () => {
    const { store } = await import('/js/store.js');
    store.set({ datasetRevision: store.datasetRevision + 1 });
  });
  await selectView(page, '3d');
}

async function screenshotPatches(page, path) {
  await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.renderPending === 'false');
  const png = await page.locator('.vol-box canvas').screenshot({ path });
  return page.evaluate(async ({ base64, shape, points }) => {
    const image = new Image(); image.src = `data:image/png;base64,${base64}`; await image.decode();
    const canvas = document.createElement('canvas'); canvas.width = image.width; canvas.height = image.height;
    const ctx = canvas.getContext('2d'); ctx.drawImage(image, 0, 0);
    const width = image.width, height = image.height, aspect = width / height;
    // Independent XY-fit formula locates voxel centres in the screenshot.
    const dimensions = [shape[2], shape[1], shape[0]], longest = Math.max(...dimensions);
    const size = dimensions.map((value) => value / longest);
    const halfHeight = Math.hypot(...size) * 0.5 * 1.18 / Math.min(aspect, 1);
    const pixelSize = width * size[0] / (shape[2] * 2 * halfHeight * aspect);
    const radius = Math.max(1, Math.min(4, Math.floor(pixelSize / 4)));
    const patches = Object.fromEntries(Object.entries(points).map(([label, [x, y]]) => {
      const worldX = ((x + 0.5) / shape[2] - 0.5) * size[0];
      const worldY = ((y + 0.5) / shape[1] - 0.5) * size[1];
      const px = Math.round(width * (0.5 + worldX / (2 * halfHeight * aspect)));
      const py = Math.round(height * (0.5 - worldY / (2 * halfHeight)));
      const values = ctx.getImageData(px - radius, py - radius, radius * 2 + 1, radius * 2 + 1).data;
      const mean = [0, 0, 0];
      for (let i = 0; i < values.length; i += 4) for (let c = 0; c < 3; c++) mean[c] += values[i + c];
      return [label, { x: px, y: py, radius, mean: mean.map((value) => value / (values.length / 4)) }];
    }));
    return { width, height, pixelSize, patches };
  }, { base64: png.toString('base64'), shape: SHAPE, points: { weak: WEAK, bright: BRIGHT, empty: EMPTY } });
}

export async function verifySparseVolume(context) {
  const { page, config, check } = context;
  await waitForVolume(page, config.timeout);
  const original = await apiGet(page, '/api/volume-payload');
  const signal = fixture(original, 1), baseline = fixture(original, 0);
  let injected = signal, intercepted = 0, registered = false;
  const evidence = { provenance: 'synthetic uint32 payload injected only in this isolated browser page',
    shape: SHAPE, weakCount: 1, brightCount: 2000, gamma: 0.15, colormap: 'gray', view: 'xy' };
  const handler = async (route) => {
    assert.equal(route.request().method(), 'GET'); intercepted++;
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(injected) });
  };
  await check('3D screenshot retains a one-count voxel beside a 2000-count voxel', async () => {
    try {
      await page.route(ROUTE, handler); registered = true;
      await rebuildIsolatedVolume(page);
      await waitForVolume(page, config.timeout, 2001); await configureXY(page);
      evidence.signal = await screenshotPatches(page, join(config.outputDir, 'volume-sparse-one-count.png'));
      // Cropping the first layer must not sample the adjacent excluded layer at
      // the shared nearest-filter boundary. This inspects actual WebGL pixels.
      await page.locator('.vol-clip-end').press('Home');
      evidence.cropped = await screenshotPatches(page, join(config.outputDir, 'volume-sparse-cycle-crop.png'));
      for (let channel = 0; channel < 3; channel++) {
        assert.ok(Math.abs(evidence.cropped.patches.bright.mean[channel] - evidence.cropped.patches.empty.mean[channel]) <= 2,
          'excluded bright cycle must be empty');
        assert.ok(Math.abs(evidence.cropped.patches.weak.mean[channel] - evidence.signal.patches.weak.mean[channel]) <= 2,
          'retained one-count cycle must remain visible');
      }
      await page.locator('.vol-clip-reset').click();
      // APIRequestContext bypasses page routes: this is the original server result.
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), original);

      injected = baseline;
      await rebuildIsolatedVolume(page);
      await waitForVolume(page, config.timeout, 2000); await configureXY(page);
      evidence.baseline = await screenshotPatches(page, join(config.outputDir, 'volume-sparse-zero-baseline.png'));
      assert.equal(intercepted, 2, 'both synthetic payloads reached the browser exactly once');
      assert.equal(evidence.signal.width, evidence.baseline.width);
      assert.equal(evidence.signal.height, evidence.baseline.height);
      assert.ok(evidence.signal.pixelSize >= 6, 'voxel patch needs enough screen pixels');
      for (let channel = 0; channel < 3; channel++) {
        const weak = evidence.signal.patches.weak.mean[channel];
        const zero = evidence.baseline.patches.weak.mean[channel];
        assert.ok(weak - zero >= 25, `weak voxel channel ${channel} must differ from empty baseline: ${weak} vs ${zero}`);
        const bright = evidence.signal.patches.bright.mean[channel];
        const brightBaseline = evidence.baseline.patches.bright.mean[channel];
        assert.ok(bright > 230 && Math.abs(bright - brightBaseline) <= 2, 'bright reference stays visible and unchanged');
        const empty = evidence.signal.patches.empty.mean[channel];
        assert.ok(Math.abs(empty - evidence.baseline.patches.empty.mean[channel]) <= 2, 'empty reference stays unchanged');
        assert.ok(Math.abs(zero - empty) <= 2, 'zero-count voxel has the same colour as empty space');
      }
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), original);
      evidence.passed = true;
    } finally {
      if (registered) await page.unroute(ROUTE, handler);
      // Restore genuine data in the test page, even if the screenshot assertion fails.
      await rebuildIsolatedVolume(page);
      await waitForVolume(page, config.timeout);
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), original);
      evidence.originalServerPayloadUnchanged = true;
      evidence.pageRouteRemoved = true;
      evidence.realVolumeRestored = true;
      await writeFile(join(config.outputDir, 'volume-sparse-render.json'), `${JSON.stringify(evidence, null, 2)}\n`);
    }
  });
}
