/* Real pointer/control regressions for display-only scientific viewports. */
import assert from 'node:assert/strict';
import { apiGet, screenshot, selectView } from './helpers.mjs';

async function depthViewport(page) {
  return page.locator('.depth-box canvas').evaluate((canvas) => ({
    x: JSON.parse(canvas.dataset.xRange), y: JSON.parse(canvas.dataset.yRange),
    unit: canvas.dataset.xUnit, scale: canvas.dataset.yScale,
  }));
}

function near(actual, expected, label) {
  assert.ok(Math.abs(actual - expected) <= 1e-7 * Math.max(1, Math.abs(expected)),
    `${label}: ${actual} != ${expected}`);
}

async function settledVolume(page, timeout = 30000) {
  await page.waitForFunction(() => {
    const data = document.querySelector('.vol-box')?.dataset;
    return data?.phase === 'done' && data.renderPending === 'false' && Number(data.renderedFrames) > 0;
  }, null, { timeout });
  return page.locator('.vol-box').evaluate((box) => ({ ...box.dataset }));
}

async function volumeImage(page, selector = '.vol-box canvas') {
  await settledVolume(page);
  return page.locator(selector).screenshot();
}

export async function verifyDepthAxes(context) {
  const { page, check } = context;
  const countsBefore = await apiGet(page, '/api/depth/window-curves');
  await page.locator('.axis-x-unit').selectOption('cycle');
  const full = await depthViewport(page);
  const span = full.x[1] - full.x[0];
  const manual = [full.x[0] + span * 0.2, full.x[0] + span * 0.8];
  const yMax = Math.max(10, ...Object.values(countsBefore.curves).flat()) * 2;
  await check('depth axes accept explicit ranges and reject reversed bounds', async () => {
    await page.locator('.axis-x-min').fill(String(manual[0]));
    await page.locator('.axis-x-max').fill(String(manual[1]));
    await page.locator('.axis-y-min').fill('1');
    await page.locator('.axis-y-max').fill(String(yMax));
    await page.setViewportSize({ width: 1100, height: 900 });
    await page.locator('.depth-box canvas').screenshot();
    near(Number(await page.locator('.axis-x-min').inputValue()), manual[0], 'Resize preserves unfocused X-min draft');
    near(Number(await page.locator('.axis-x-max').inputValue()), manual[1], 'Resize preserves unfocused X-max draft');
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator('.btn-axis-apply').click();
    const applied = await depthViewport(page);
    near(applied.x[0], manual[0], 'X minimum'); near(applied.x[1], manual[1], 'X maximum');
    assert.deepEqual(applied.y, [1, yMax]);
    await page.locator('.axis-x-min').fill(String(manual[1] + 1));
    await page.locator('.btn-axis-apply').click();
    assert.deepEqual(await depthViewport(page), applied);
    assert.ok((await page.locator('.axis-feedback').textContent()).trim());
    await page.locator('.axis-x-min').fill(String(manual[0]));
    await page.locator('.btn-axis-apply').click();
    await screenshot(context, 'depth-axis-manual');
  });
  await check('ordinary depth wheel zooms both axes and reverses without changing counts', async () => {
    const box = await page.locator('.depth-box canvas').boundingBox();
    const before = await depthViewport(page);
    const x = box.x + 66 + (box.width - 82) * 0.4;
    const y = box.y + 16 + (box.height - 52) * 0.45;
    await page.mouse.move(x, y);
    await page.mouse.wheel(0, -120);
    await page.waitForFunction((original) => {
      const data = document.querySelector('.depth-box canvas').dataset;
      return data.xRange !== JSON.stringify(original.x) && data.yRange !== JSON.stringify(original.y);
    }, before);
    const zoomed = await depthViewport(page);
    assert.ok(zoomed.x[1] - zoomed.x[0] < before.x[1] - before.x[0]);
    assert.ok(zoomed.y[1] / zoomed.y[0] < before.y[1] / before.y[0]);
    await page.mouse.wheel(0, 120);
    await page.waitForFunction((width) => {
      const range = JSON.parse(document.querySelector('.depth-box canvas').dataset.xRange);
      return range[1] - range[0] > width;
    }, zoomed.x[1] - zoomed.x[0]);
    const restored = await depthViewport(page);
    for (const axis of ['x', 'y']) for (let i = 0; i < 2; i++) near(restored[axis][i], before[axis][i], `Reverse ${axis} bound ${i}`);
    assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), countsBefore);
    await screenshot(context, 'depth-wheel-no-modifier');
  });
  await check('ordinary depth wheel over each axis margin changes only that axis', async () => {
    const box = await page.locator('.depth-box canvas').boundingBox();
    for (const [label, axis, x, y] of [
      ['left', 'y', 30, box.height * 0.5], ['right', 'y', box.width - 8, box.height * 0.5],
      ['top', 'x', box.width * 0.5, 8], ['bottom', 'x', box.width * 0.5, box.height - 15],
    ]) {
      const before = await depthViewport(page);
      await page.mouse.move(box.x + x, box.y + y);
      await page.mouse.wheel(0, -120);
      await page.waitForFunction(({ axis, original }) => {
        const data = document.querySelector('.depth-box canvas').dataset;
        return data[`${axis}Range`] !== JSON.stringify(original);
      }, { axis, original: before[axis] });
      const after = await depthViewport(page);
      assert.deepEqual(after[axis === 'x' ? 'y' : 'x'], before[axis === 'x' ? 'y' : 'x'], `${label} margin isolates ${axis}`);
      if (axis === 'x') assert.ok(after.x[1] - after.x[0] < before.x[1] - before.x[0]);
      else assert.ok(after.y[1] / after.y[0] < before.y[1] / before.y[0]);
    }
    assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), countsBefore);
    await screenshot(context, 'depth-wheel-axis-margins');
  });
  await check('depth zoom, pan and reset change the viewport without changing counts', async () => {
    const canvas = page.locator('.depth-box canvas');
    const box = await canvas.boundingBox();
    const before = await depthViewport(page);
    await page.mouse.move(box.x + box.width * 0.55, box.y + box.height * 0.5);
    await page.keyboard.down('Shift');
    await page.mouse.wheel(0, -150);
    await page.keyboard.up('Shift');
    await page.waitForFunction((width) => {
      const range = JSON.parse(document.querySelector('.depth-box canvas').dataset.xRange);
      return range[1] - range[0] < width;
    }, before.x[1] - before.x[0]);
    const zoomed = await depthViewport(page);
    assert.deepEqual(zoomed.y, before.y);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.65, box.y + box.height * 0.5, { steps: 6 });
    await page.mouse.up();
    const panned = await depthViewport(page);
    assert.notDeepEqual(panned.x, zoomed.x);
    near(panned.x[1] - panned.x[0], zoomed.x[1] - zoomed.x[0], 'Pan preserves width');
    await canvas.dblclick({ position: { x: box.width * 0.5, y: box.height * 0.5 } });
    assert.deepEqual((await depthViewport(page)).x, full.x);
    assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), countsBefore);
  });
  await check('depth units and returning to the view preserve the selected cycle interval', async () => {
    await page.locator('.axis-x-min').fill(String(manual[0]));
    await page.locator('.axis-x-max').fill(String(manual[1]));
    await page.locator('.btn-axis-apply').click();
    await page.locator('.rate-input').fill('2');
    await page.locator('.rate-input').press('Tab');
    await page.locator('.axis-x-unit').selectOption('depth');
    const depth = await depthViewport(page);
    const factor = countsBefore.sputter_interval_s * 2;
    assert.ok(factor > 0);
    near(depth.x[0], manual[0] * factor, 'Depth minimum');
    near(depth.x[1], manual[1] * factor, 'Depth maximum');
    assert.equal(depth.unit, 'depth');
    await selectView(page, 'qc'); await selectView(page, 'profiles');
    const restored = await depthViewport(page);
    assert.deepEqual(restored.x, depth.x);
    assert.equal(restored.unit, 'depth');
    await page.locator('.ctl-log').uncheck();
    assert.equal((await depthViewport(page)).scale, 'linear');
    await page.locator('.ctl-log').check();
    assert.equal((await depthViewport(page)).scale, 'log');
    assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), countsBefore);
    await screenshot(context, 'depth-axis-units');
    await page.locator('.btn-axis-reset').click();
  });
}

export async function verifyVolumeWorkspace(context) {
  const { page, check } = context;
  const payload = await apiGet(page, '/api/volume-payload');
  const state = () => page.locator('.vol-box').evaluate((box) => ({ ...box.dataset }));
  await check('volume opens with an upward cycle axis and balanced desktop controls and stage', async () => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator('.vol-reset').click();
    await settledVolume(page, context.config.timeout);
    const layout = await page.evaluate(() => {
      const sidebar = document.querySelector('.volume-sidebar').getBoundingClientRect();
      const stage = document.querySelector('.volume-stage').getBoundingClientRect();
      const overlay = document.querySelector('.vol-axis-overlay');
      const origin = overlay.querySelector('circle');
      const z = [...overlay.querySelectorAll('text')].find((label) => label.textContent === 'Z (cycle)');
      return { sidebar: sidebar.width, stage: stage.width, originY: Number(origin.getAttribute('cy')),
        zY: z ? Number(z.getAttribute('y')) : null };
    });
    assert.ok(layout.sidebar / layout.stage >= 0.9 && layout.sidebar / layout.stage <= 1.1, JSON.stringify(layout));
    assert.ok(layout.zY !== null && layout.zY < layout.originY, `Z cycle axis must point up: ${JSON.stringify(layout)}`);
    await screenshot(context, 'volume-balanced-z-up');
  });
  await check('volume controls alter appearance while preserving original voxel data', async () => {
    await page.locator('input[name="vol-mode"][value="0"]').check();
    const original = await volumeImage(page);
    await page.locator('.vol-colormap').selectOption('viridis');
    assert.notDeepEqual(await volumeImage(page), original);
    await page.locator('.vol-visible').uncheck();
    assert.equal((await state()).visible, 'false');
    const hidden = await volumeImage(page);
    await page.locator('.vol-visible').check();
    assert.notDeepEqual(await volumeImage(page), hidden);
    assert.equal((await state()).visible, 'true');
    const gamma = page.locator('.vol-gamma');
    const beforeGamma = await volumeImage(page);
    if (await gamma.getAttribute('type') === 'range') await gamma.press('End');
    else { await gamma.fill('1'); await gamma.press('Tab'); }
    near(Number((await state()).gamma), Number(await gamma.inputValue()), 'Volume gamma');
    assert.notDeepEqual(await volumeImage(page), beforeGamma, 'Gamma changes actual rendered pixels at the default contrast');
    await page.locator('.vol-colormap').selectOption('inferno');
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await settledVolume(page);
    await screenshot(context, 'volume-layer-controls');
  });
  await check('contrast input changes the completed image before focus leaves the field', async () => {
    const before = await settledVolume(page);
    const original = await volumeImage(page);
    const maximum = page.locator('.vol-contrast-max');
    // Raising the upper limit also changes a binary 0/1-count volume; lowering
    // it would leave every nonzero sample saturated and correctly look identical.
    const nextMaximum = Number(before.contrastMax) * 2;
    await maximum.fill(String(nextMaximum));
    near(Number((await state()).contrastMax), nextMaximum, 'Contrast applies on input');
    assert.equal(await maximum.evaluate((input) => document.activeElement === input), true);
    const rendered = await settledVolume(page);
    assert.ok(Number(rendered.renderedFrames) > Number(before.renderedFrames));
    assert.notDeepEqual(await volumeImage(page), original, 'Contrast input must change rendered pixels');
    assert.equal(await maximum.evaluate((input) => document.activeElement === input), true, 'No blur or Tab was needed');
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await screenshot(context, 'volume-live-contrast');
    await page.locator('.vol-contrast-reset').click();
  });
  if (Number((await state()).maxVoxel) === 1) {
    await check('binary volume explains full-range gamma invariance and restores useful display headroom', async () => {
      await page.locator('.vol-contrast-reset').click();
      near(Number((await state()).contrastMax), 1, 'Full raw count range');
      assert.ok((await page.locator('.vol-transfer-note').textContent()).trim());
      assert.equal(await page.locator('.vol-contrast-headroom').isVisible(), true);
      await page.locator('.vol-gamma').press('Home');
      const lowGamma = await volumeImage(page);
      await page.locator('.vol-gamma').press('End');
      assert.deepEqual(await volumeImage(page), lowGamma, 'Gamma preserves exact 0 and 1 endpoints');
      await page.locator('.vol-contrast-headroom').click();
      near(Number((await state()).contrastMax), 2, 'Display headroom');
      const highGamma = await volumeImage(page);
      await page.locator('.vol-gamma').press('Home');
      assert.notDeepEqual(await volumeImage(page), highGamma, 'Headroom makes gamma visibly useful');
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    });
  }
  await check('volume standard views, pan, zoom and fit use one camera state', async () => {
    await page.locator('[data-vol-view="xy"]').click();
    assert.equal((await state()).view, 'xy');
    await page.locator('[data-vol-view="xz"]').click();
    assert.equal((await state()).view, 'xz');
    await page.locator('[data-vol-view="yz"]').click();
    assert.equal((await state()).view, 'yz');
    await page.locator('[data-vol-view="iso"]').click();
    const original = await state();
    await page.locator('.vol-zoom-in').click();
    assert.notEqual((await state()).cameraZoom, original.cameraZoom);
    const box = await page.locator('.vol-box canvas').boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.keyboard.down('Shift'); await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 55, box.y + box.height / 2 + 30, { steps: 6 });
    await page.mouse.up(); await page.keyboard.up('Shift');
    const panned = await state();
    assert.ok(Number(panned.cameraPanX) !== 0 || Number(panned.cameraPanY) !== 0);
    await page.locator('.vol-reset').click();
    const reset = await state();
    near(Number(reset.cameraPanX), 0, 'Reset pan X'); near(Number(reset.cameraPanY), 0, 'Reset pan Y');
    near(Number(reset.cameraZoom), Number(original.cameraZoom), 'Fit zoom');
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await settledVolume(page);
    await screenshot(context, 'volume-fit');
  });
  await check('volume pitch passes both poles and roll responds to its slider and Alt-drag', async () => {
    const canvas = page.locator('.vol-box canvas');
    await page.locator('.vol-reset').click();
    const initial = await settledVolume(page);
    const original = await volumeImage(page);
    await canvas.focus();
    for (let i = 0; i < 48; i++) await page.keyboard.press('ArrowDown');
    const rotated = await settledVolume(page);
    assert.ok(Number(rotated.cameraPitch) - Number(initial.cameraPitch) > Math.PI,
      'Pitch must continue beyond a hemisphere without a fixed pole clamp');
    assert.notDeepEqual(await volumeImage(page), original);
    await page.locator('.vol-roll').press('ArrowRight');
    const slider = await settledVolume(page);
    assert.notEqual(slider.cameraRoll, rotated.cameraRoll);
    near(Number(slider.cameraRoll), Number(await page.locator('.vol-roll').inputValue()) * Math.PI / 180, 'Roll slider angle');
    const beforeDragImage = await volumeImage(page);
    const box = await canvas.boundingBox();
    await page.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.5);
    await page.keyboard.down('Alt');
    try {
      await page.mouse.down();
      await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.5, { steps: 6 });
      await page.mouse.up();
    } finally { await page.keyboard.up('Alt'); }
    const rolled = await settledVolume(page);
    assert.notEqual(rolled.cameraRoll, slider.cameraRoll);
    near(Number(rolled.cameraYaw), Number(slider.cameraYaw), 'Alt-drag keeps yaw');
    near(Number(rolled.cameraPitch), Number(slider.cameraPitch), 'Alt-drag keeps pitch');
    assert.notDeepEqual(await volumeImage(page), beforeDragImage);
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await screenshot(context, 'volume-free-pitch-roll');
    await page.locator('.vol-reset').click();
  });
  await check('sampled-layer clipping changes the image and resets without changing source voxels', async () => {
    assert.ok(payload.shape[0] > 1, 'Depth fixture must contain multiple sampled layers');
    const start = page.locator('.vol-clip-start'), end = page.locator('.vol-clip-end');
    for (const control of [start, end]) {
      assert.equal(await control.getAttribute('min'), '1');
      assert.equal(Number(await control.getAttribute('max')), payload.shape[0]);
    }
    await page.locator('.vol-clip-reset').click();
    const original = await volumeImage(page);
    await end.press('Home');
    assert.equal((await state()).cycleClip, '1,1');
    assert.notDeepEqual(await volumeImage(page), original, 'Clipping to one sampled layer must change the image');
    await start.press('ArrowRight');
    assert.equal((await state()).cycleClip, '2,2', 'Crossing an endpoint preserves an ordered nonempty interval');
    await end.press('End');
    assert.equal((await state()).cycleClip, `2,${payload.shape[0]}`);
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await settledVolume(page);
    await screenshot(context, 'volume-cycle-clipping');
    await page.locator('.vol-clip-reset').click();
    assert.equal((await state()).cycleClip, `1,${payload.shape[0]}`);
    assert.deepEqual(await volumeImage(page), original, 'Reset restores the full-layer image');
  });
  await check('bounds, axes and render resolution change the displayed view without altering data', async () => {
    const boundsImage = await volumeImage(page);
    await page.locator('.vol-bounds').uncheck();
    assert.equal((await state()).showBounds, 'false');
    assert.notDeepEqual(await volumeImage(page), boundsImage);
    await page.locator('.vol-bounds').check();
    const axesImage = await volumeImage(page, '.vol-box');
    await page.locator('.vol-axes').uncheck();
    assert.equal((await state()).showAxes, 'false');
    assert.equal(await page.locator('.vol-axis-overlay').isVisible(), false);
    assert.notDeepEqual(await volumeImage(page, '.vol-box'), axesImage);
    await page.locator('.vol-axes').check();
    assert.equal(await page.locator('.vol-axis-overlay').isVisible(), true);
    const bitmaps = [];
    for (const resolution of ['0.5', '1', '2']) {
      const beforeFrames = Number((await settledVolume(page)).renderedFrames);
      await page.locator('.vol-resolution').selectOption(resolution);
      const rendered = await settledVolume(page);
      assert.equal(rendered.resolution, resolution);
      assert.ok(Number(rendered.renderedFrames) > beforeFrames);
      const bitmap = await page.locator('.vol-box canvas').evaluate((canvas) => ({
        width: canvas.width, height: canvas.height, cssWidth: canvas.clientWidth, cssHeight: canvas.clientHeight,
        dpr: Math.min(window.devicePixelRatio || 1, 2),
      }));
      assert.equal(bitmap.width, Math.round(bitmap.cssWidth * bitmap.dpr * Number(resolution)));
      assert.equal(bitmap.height, Math.round(bitmap.cssHeight * bitmap.dpr * Number(resolution)));
      bitmaps.push(bitmap);
    }
    assert.ok(bitmaps[0].width < bitmaps[1].width && bitmaps[1].width < bitmaps[2].width);
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await screenshot(context, 'volume-render-quality');
    await page.locator('.vol-resolution').selectOption('1');
  });
  await check('volume language and view changes preserve controls without recomputing data', async () => {
    await page.locator('[data-vol-view="xz"]').click();
    await page.locator('.vol-zoom-in').click();
    await page.locator('.vol-colormap').selectOption('viridis');
    await page.locator('.vol-gamma').press('ArrowRight');
    await page.locator('.vol-opacity').press('ArrowLeft');
    await page.locator('.vol-depth-scale').press('ArrowRight');
    await page.locator('.vol-roll').press('ArrowRight');
    await page.locator('.vol-clip-start').press('ArrowRight');
    await page.locator('.vol-bounds').uncheck();
    await page.locator('.vol-axes').uncheck();
    await page.locator('.vol-resolution').selectOption('0.5');
    const upper = Number((await state()).contrastMax);
    await page.locator('.vol-contrast-max').fill(String(upper / 2));
    await page.locator('.vol-contrast-max').press('Tab');
    const keys = ['cameraYaw', 'cameraPitch', 'cameraRoll', 'cameraZoom', 'cameraPanX', 'cameraPanY', 'view',
      'contrastMin', 'contrastMax', 'gamma', 'opacity', 'visible', 'depthScale', 'mode', 'threshold', 'colormap',
      'cycleClip', 'showBounds', 'showAxes', 'resolution'];
    const settings = async () => {
      const current = await state();
      return Object.fromEntries(keys.map((key) => [key, current[key]]));
    };
    const expected = await settings();
    const expectedImage = await volumeImage(page);
    const requests = [];
    const observe = (request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/volume') requests.push(request.url());
    };
    page.on('request', observe);
    try {
      for (let i = 0; i < 2; i++) {
        await page.locator('#btn-lang').click();
        await settledVolume(page);
        assert.deepEqual(await settings(), expected);
      }
      await selectView(page, 'qc'); await selectView(page, '3d');
      await settledVolume(page);
      assert.deepEqual(await settings(), expected);
      assert.deepEqual(await volumeImage(page), expectedImage, 'Remount redraws the same cached presentation');
      assert.equal(requests.length, 0, 'display-only remounts must reuse the completed volume');
      assert.equal(await page.locator('.vol-colormap').inputValue(), 'viridis');
      near(Number(await page.locator('.vol-gamma').inputValue()), Number(expected.gamma), 'Restored gamma control');
      near(Number(await page.locator('.vol-contrast-max').inputValue()), upper / 2, 'Restored contrast control');
      near(Number(await page.locator('.vol-roll').inputValue()), Number(expected.cameraRoll) * 180 / Math.PI, 'Restored roll control');
      assert.equal(await page.locator('.vol-clip-start').inputValue(), expected.cycleClip.split(',')[0]);
      assert.equal(await page.locator('.vol-clip-end').inputValue(), expected.cycleClip.split(',')[1]);
      assert.equal(await page.locator('.vol-bounds').isChecked(), false);
      assert.equal(await page.locator('.vol-axes').isChecked(), false);
      assert.equal(await page.locator('.vol-resolution').inputValue(), expected.resolution);
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    } finally {
      page.off('request', observe);
    }
    await page.locator('.vol-reset').click();
    await page.locator('.vol-contrast-reset').click();
    await page.locator('.vol-colormap').selectOption('inferno');
    await page.locator('.vol-opacity').press('End');
    await page.locator('.vol-clip-reset').click();
    await page.locator('.vol-bounds').check();
    await page.locator('.vol-axes').check();
    await page.locator('.vol-resolution').selectOption('1');
  });
  await check('depth and volume controls remain usable on a narrow bilingual page', async () => {
    const initialLang = await page.locator('html').getAttribute('lang');
    try {
      for (const language of ['zh', 'en']) {
        const current = await page.locator('html').getAttribute('lang');
        if (!current.startsWith(language)) await page.locator('#btn-lang').click();
        await page.setViewportSize({ width: 390, height: 844 });
        for (const view of ['3d', 'profiles']) {
          await selectView(page, view);
          await page.locator(view === '3d' ? '.vol-box canvas' : '.depth-box canvas').waitFor();
          if (view === '3d') {
            await settledVolume(page, context.config.timeout);
          }
          const layout = await page.evaluate((view) => {
            const el = document.querySelector(view === '3d' ? '.vol-box' : '.depth-box');
            const rect = el.getBoundingClientRect();
            return { width: rect.width, height: rect.height, viewport: innerWidth,
              documentWidth: document.documentElement.scrollWidth };
          }, view);
          assert.ok(layout.width > 200 && layout.height >= 250, JSON.stringify(layout));
          assert.ok(layout.documentWidth <= layout.viewport + 1, JSON.stringify(layout));
          await screenshot(context, `${view}-controls-${language}-390`);
        }
      }
    } finally {
      await page.setViewportSize({ width: 1440, height: 900 });
      const current = await page.locator('html').getAttribute('lang');
      if (current !== initialLang) await page.locator('#btn-lang').click();
      await selectView(page, '3d');
      await settledVolume(page, context.config.timeout);
    }
  });
}
