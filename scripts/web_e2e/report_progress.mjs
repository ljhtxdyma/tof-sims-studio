import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { apiGet, idle, screenshot } from './helpers.mjs';

// This controls only report transport on the dedicated test page. The next
// report check restores the actual API and generates a real HTML package.
export async function verifyReportProgress(context) {
  const { page, config, check } = context;
  await check('report stages translate while elapsed time advances and language changes retain the pending job (injected transport)', async () => {
    const before = await apiGet(page, '/api/peaks');
    const initialLanguage = await page.evaluate(async () => (await import('/js/i18n.js')).lang());
    const id = `report-progress-${randomUUID()}`;
    await page.evaluate(async (jobId) => {
      const { api } = await import('/js/api.js');
      const original = { report: api.report, watchJob: api.watchJob };
      const fixture = { original, submissions: 0, jobId, api };
      window.__reportProgress = fixture;
      api.report = async () => { fixture.submissions++; return { job_id: jobId }; };
      api.watchJob = (requestedId, options = {}) => {
        if (requestedId !== jobId) return original.watchJob.call(api, requestedId, options);
        return new Promise((resolve, reject) => {
          fixture.update = (message, progress) => options.onProgress?.({ status: 'running', message, progress });
          fixture.resolve = resolve;
          options.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
          fixture.update('report.annotation', .3);
        });
      };
    }, id);
    try {
      await page.locator('#btn-report').click();
      await page.waitForFunction(() => typeof window.__reportProgress?.update === 'function');
      const stages = ['report.qc', 'report.preparing', 'report.source_hash', 'report.spectrum', 'report.annotation',
        'report.ion_images', 'report.figures', 'report.volumes', 'report.pca', 'report.kmeans', 'report.metadata',
        'report.reference', 'report.provenance', 'report.pdf', 'report.pptx', 'report.html', 'report.publishing'];
      const legacy = ['Running auto analysis...', 'Packaging report...'];
      for (const language of ['zh', 'en']) {
        await page.evaluate(async (next) => {
          (await import('/js/i18n.js')).setLang(next);
          window.dispatchEvent(new Event('tss:langchange'));
        }, language);
        for (const message of [...stages, ...legacy]) {
          await page.evaluate((stage) => window.__reportProgress.update(stage, .42), message);
          const detail = await page.locator('#job-feedback .activity-detail').innerText();
          const status = await page.locator('#status-message').innerText();
          assert.match(detail, language === 'zh' ? /按阶段估算.*并非剩余时间预测.*已用时/ : /estimated by stage.*not a prediction of time remaining.*elapsed time/);
          assert.ok(!detail.startsWith(message), `stage is localized: ${language} ${message}`);
          assert.ok(!/report\.(?:qc|preparing|source_hash|spectrum|annotation|ion_images|figures|volumes|pca|kmeans|metadata|reference|provenance|pdf|pptx|html|publishing)/.test(status));
          assert.match(status, /42%$/);
          assert.equal(await page.locator('#job-feedback .activity-track').getAttribute('aria-valuenow'), '42');
        }
        // No new backend event is needed to retranslate the retained stage.
        await page.evaluate(() => window.__reportProgress.update('report.annotation', .3));
        await page.locator('#btn-lang').click();
        assert.match(await page.locator('#status-message').innerText(), language === 'zh'
          ? /^Calibration and peak candidate analysis · 30%$/ : /^校准与候选峰分析 · 30%$/);
        assert.equal(await page.evaluate(() => window.__reportProgress.submissions), 1);
        assert.equal(await page.locator('#progress-pct').innerText(), '30%');
      }
      const elapsed = await page.locator('#job-feedback .activity-time').innerText();
      await page.waitForFunction((previous) => document.querySelector('#job-feedback .activity-time')?.textContent !== previous, elapsed);
      assert.equal(await page.locator('#status-spinner').isVisible(), true);
      await page.evaluate(() => window.__reportProgress.update('Packaging report... diagnostic: keep this original detail', .97));
      assert.equal(await page.locator('#status-message').innerText(), 'Packaging report... diagnostic: keep this original detail · 97%');
      await page.setViewportSize({ width: 390, height: 844 });
      for (const language of ['zh', 'en']) {
        await page.evaluate(async (next) => {
          (await import('/js/i18n.js')).setLang(next); window.dispatchEvent(new Event('tss:langchange'));
          window.__reportProgress.update('report.ion_images', .58);
        }, language);
        const bounds = await page.locator('#job-feedback').boundingBox();
        assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 391);
        await screenshot(context, `report-progress-controlled-${language}-390`);
      }
      await page.evaluate(() => window.__reportProgress.resolve({ status: 'cancelled', result: null }));
      await idle(page, config.timeout);
      assert.equal(await page.locator('#progress-wrap').isVisible(), false);
      assert.deepEqual(await apiGet(page, '/api/peaks'), before);
    } finally {
      await page.evaluate(async (language) => {
        const fixture = window.__reportProgress;
        fixture?.resolve?.({ status: 'cancelled', result: null });
        if (fixture) Object.assign(fixture.api, fixture.original);
        delete window.__reportProgress;
        (await import('/js/i18n.js')).setLang(language);
        window.dispatchEvent(new Event('tss:langchange'));
      }, initialLanguage);
      await page.setViewportSize({ width: 1440, height: 900 });
    }
  });
}
