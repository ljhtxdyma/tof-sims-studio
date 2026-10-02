/* Delayed GPU completion is injected only in this isolated test page. Actual
 * drawing and the server volume stay real; the delay is never product code. */
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { apiGet, screenshot, selectView } from './helpers.mjs';

export async function verifyRenderFeedback(context) {
  const { page, check } = context;
  const ready = () => page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.renderPending === 'false');
  await ready();
  const payload = await apiGet(page, '/api/volume-payload');
  await check('actual 3D orientation labels remain in bounds and do not overlap in axial and rolled views', async () => {
    const measurements = [];
    const inspect = async (view) => {
      await ready();
      assert.equal(await page.locator('.vol-axis-overlay').isVisible(), true);
      assert.equal(await page.locator('.vol-box').getAttribute('data-view'),
        view === 'free-roll' ? 'free' : view === 'xy-final' ? 'xy' : view);
      const boxes = await page.locator('.vol-axis-overlay text').evaluateAll((texts) => texts.map((text) => {
        const { x, y, width, height } = text.getBBox();
        return { label: text.textContent, x, y, width, height };
      }));
      assert.deepEqual(boxes.map(({ label }) => label), ['X', 'Y', 'Z (cycle)']);
      for (const box of boxes) {
        assert.ok(box.width > 0 && box.height > 0, JSON.stringify({ view, box }));
        assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= 170 && box.y + box.height <= 116,
          JSON.stringify({ view, box }));
      }
      for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i], b = boxes[j];
        assert.ok(a.x + a.width <= b.x || b.x + b.width <= a.x
          || a.y + a.height <= b.y || b.y + b.height <= a.y, JSON.stringify({ view, a, b }));
      }
      measurements.push({ view, boxes });
    };
    for (const view of ['iso', 'xy', 'xz', 'yz']) {
      await page.locator(`[data-vol-view="${view}"]`).click(); await inspect(view);
    }
    await page.locator('.vol-roll').press('Home');
    await page.locator('.vol-roll').press('ArrowRight'); await inspect('free-roll');
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await screenshot(context, 'volume-axis-labels-free-roll');
    await page.locator('[data-vol-view="xy"]').click(); await inspect('xy-final');
    await screenshot(context, 'volume-axis-labels-xy');
    await page.locator('[data-vol-view="iso"]').click(); await ready();
    writeFileSync(join(context.config.outputDir, 'volume-axis-labels.json'), `${JSON.stringify(measurements, null, 2)}\n`);
  });
  await check('slow GPU updates are visible, coalesced and complete at the newest parameter', async () => {
    await page.evaluate(() => {
      const original = WebGL2RenderingContext.prototype.clientWaitSync;
      let hold = true;
      WebGL2RenderingContext.prototype.clientWaitSync = function (...args) {
        return hold ? this.TIMEOUT_EXPIRED : original.apply(this, args);
      };
      window.releaseRenderProbe = () => { hold = false; };
      window.restoreRenderProbe = () => {
        WebGL2RenderingContext.prototype.clientWaitSync = original;
        delete window.releaseRenderProbe; delete window.restoreRenderProbe;
      };
    });
    try {
      const gamma = page.locator('.vol-gamma');
      await gamma.press('Home'); await gamma.press('ArrowRight');
      await page.locator('.vol-render-status.is-slow').waitFor({ state: 'visible' });
      const before = await page.locator('.vol-box').getAttribute('data-rendered-frames');
      for (let i = 0; i < 8; i++) await gamma.press('ArrowRight');
      assert.equal(await page.locator('.vol-box').getAttribute('data-rendered-frames'), before,
        'no queued frames may claim completion while GPU fence is pending');
      assert.equal(await page.locator('.vol-box').getAttribute('aria-busy'), 'true');
      assert.match(await page.locator('.vol-render-status').innerText(), /显卡|GPU/);
      await screenshot(context, 'volume-render-delayed');
      const latest = await gamma.inputValue();
      await page.evaluate(() => window.releaseRenderProbe());
      await ready();
      assert.equal(await page.locator('.vol-box').getAttribute('data-gamma'), latest);
      assert.ok(Number(await page.locator('.vol-box').getAttribute('data-rendered-frames')) > Number(before));
      assert.equal(await page.locator('.vol-render-status').isVisible(), false);
      assert.equal(await page.locator('.vol-box').getAttribute('aria-busy'), 'false');
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    } finally {
      await page.evaluate(() => window.restoreRenderProbe?.());
    }
  });
  await check('leaving a busy GPU view releases waiting state and returns with valid real data', async () => {
    await page.evaluate(() => {
      const original = WebGL2RenderingContext.prototype.clientWaitSync;
      WebGL2RenderingContext.prototype.clientWaitSync = function () { return this.TIMEOUT_EXPIRED; };
      window.restoreRenderProbe = () => {
        WebGL2RenderingContext.prototype.clientWaitSync = original; delete window.restoreRenderProbe;
      };
    });
    try {
      await page.locator('.vol-gamma').press('ArrowRight');
      await page.locator('.vol-render-status.is-slow').waitFor({ state: 'visible' });
      await selectView(page, 'qc');
      assert.equal(await page.locator('.vol-render-status').count(), 0);
    } finally {
      await page.evaluate(() => window.restoreRenderProbe?.());
    }
    await selectView(page, '3d'); await ready();
    assert.equal(await page.locator('.vol-box').getAttribute('data-phase'), 'done');
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
  });
  await check('GPU failure offers a working retry at lower resolution with the same payload', async () => {
    await page.evaluate(() => {
      const original = WebGL2RenderingContext.prototype.clientWaitSync;
      WebGL2RenderingContext.prototype.clientWaitSync = function () { return this.WAIT_FAILED; };
      window.restoreRenderProbe = () => {
        WebGL2RenderingContext.prototype.clientWaitSync = original; delete window.restoreRenderProbe;
      };
    });
    try {
      await page.locator('.vol-gamma').press('ArrowRight');
      await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.phase === 'error');
      await page.locator('.vol-retry').waitFor({ state: 'visible' });
      await screenshot(context, 'volume-render-failure');
    } finally { await page.evaluate(() => window.restoreRenderProbe?.()); }
    await page.locator('.vol-resolution').selectOption('0.5');
    await page.locator('.vol-retry').click(); await ready();
    assert.equal(await page.locator('.vol-box').getAttribute('data-phase'), 'done');
    assert.equal(await page.locator('.vol-box').getAttribute('data-resolution'), '0.5');
    assert.equal(await page.locator('.vol-retry').isVisible(), false);
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await page.locator('.vol-resolution').selectOption('1'); await ready();
  });
  await check('an unfinished GPU fence times out visibly and retries without a new volume job', async () => {
    const volumeRequests = [];
    const recordRequest = (request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/volume') volumeRequests.push(request.url());
    };
    page.on('request', recordRequest);
    await page.evaluate(() => {
      const original = WebGL2RenderingContext.prototype.clientWaitSync;
      WebGL2RenderingContext.prototype.clientWaitSync = function () { return this.TIMEOUT_EXPIRED; };
      window.restoreRenderProbe = () => {
        WebGL2RenderingContext.prototype.clientWaitSync = original; delete window.restoreRenderProbe;
      };
    });
    try {
      const started = Date.now();
      await page.locator('.vol-gamma').press('ArrowRight');
      const gamma = await page.locator('.vol-gamma').inputValue();
      await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.phase === 'error',
        null, { timeout: 22000 });
      assert.ok(Date.now() - started >= 14000, 'exercise the actual 15-second deadline, without reducing it');
      assert.equal(await page.locator('.vol-box').getAttribute('aria-busy'), 'false');
      assert.equal(await page.locator('.vol-render-status').isVisible(), false);
      assert.match(await page.locator('.vol-status').innerText(), /等待显卡完成超时|Timed out waiting for the GPU/);
      assert.equal(await page.locator('.vol-retry').isVisible(), true);
      assert.equal(await page.locator('.vol-gamma').inputValue(), gamma);
      assert.match(await page.locator('.vol-zoom-label').innerText(), /缩放|Zoom/);
      await screenshot(context, 'volume-render-timeout');
      // Exercise the real shell's language-driven unmount/mount. Changing only
      // i18n in the store misses the resource teardown and lost-state defect.
      await page.locator('.vol-resolution').selectOption('0.5');
      const originalLanguage = await page.locator('#btn-lang').innerText();
      await page.locator('#btn-lang').click();
      assert.equal(await page.locator('.vol-box').getAttribute('data-phase'), 'error');
      assert.equal(await page.locator('.vol-gamma').inputValue(), gamma);
      assert.equal(await page.locator('.vol-resolution').inputValue(), '0.5');
      assert.equal(await page.locator('.vol-box').getAttribute('aria-busy'), 'false');
      assert.match(await page.locator('.vol-status').innerText(), /等待显卡完成超时|Timed out waiting for the GPU/);
      assert.equal(volumeRequests.length, 0, 'language remount must not recompute RAW or silently retry');
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
      await screenshot(context, 'volume-timeout-retained-on-language-change');
      await page.locator('#btn-lang').click();
      assert.equal(await page.locator('#btn-lang').innerText(), originalLanguage);
      assert.equal(await page.locator('.vol-box').getAttribute('data-phase'), 'error');
      assert.equal(await page.locator('.vol-gamma').inputValue(), gamma);
      await page.evaluate(() => window.restoreRenderProbe());
      await page.locator('.vol-retry').click(); await ready();
      assert.equal(await page.locator('.vol-box').getAttribute('data-phase'), 'done');
      assert.equal(await page.locator('.vol-box').getAttribute('data-gamma'), gamma);
      assert.equal(await page.locator('.vol-box').getAttribute('data-resolution'), '0.5');
      assert.equal(await page.locator('.vol-retry').isVisible(), false);
      assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
      assert.equal(volumeRequests.length, 0, 'display-only recovery must not recompute RAW');
      await page.locator('.vol-resolution').selectOption('1'); await ready();
    } finally {
      await page.evaluate(() => window.restoreRenderProbe?.());
      page.off('request', recordRequest);
    }
  });
}
