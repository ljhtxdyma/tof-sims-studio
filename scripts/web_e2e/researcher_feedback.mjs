import assert from 'node:assert/strict';
import { screenshot } from './helpers.mjs';

// Controlled UI states, separate from the real RAW scientific checks.
export async function verifyJobFeedback(context) {
  const { page, check } = context;
  await check('prominent feedback handles concurrent tasks, 100% nonterminal and narrow layout', async () => {
    try {
      await page.evaluate(async () => {
        const { beginJobActivity } = await import('/js/async-state.js');
        window.__feedbackChecks = [beginJobActivity('depth'), beginJobActivity('volume')];
        window.__feedbackChecks[0].update({ status: 'running', progress: .42, message: 'Streaming cycles...' });
        window.__feedbackChecks[1].update({ status: 'running', progress: 1 });
      });
      assert.equal(await page.locator('#job-feedback .activity-row').count(), 2);
      assert.match(await page.locator('#job-feedback').innerText(), /42%/);
      assert.match(await page.locator('#job-feedback').innerText(), /正在整理结果|Finalizing/);
      const top = await page.locator('#job-feedback').boundingBox(), chart = await page.locator('#view-host').boundingBox();
      assert.ok(top.height >= 60 && top.y + top.height <= chart.y + 1, 'banner participates in layout without obscuring charts');
      await screenshot(context, 'feedback-controlled-wide');
      await page.setViewportSize({ width: 390, height: 844 });
      assert.ok(await page.locator('#job-feedback').isVisible());
      const bounds = await page.locator('#job-feedback').boundingBox();
      assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 391);
      await screenshot(context, 'feedback-controlled-narrow');
      await page.evaluate(() => window.__feedbackChecks.forEach((activity) => activity.finish('succeeded')));
      await page.locator('#job-feedback .activity-action').click();
      assert.equal(await page.locator('#job-feedback').isVisible(), false);
    } finally {
      await page.evaluate(() => { window.__feedbackChecks?.forEach((activity) => activity.close()); delete window.__feedbackChecks; });
      await page.setViewportSize({ width: 1440, height: 900 });
    }
  });
}
