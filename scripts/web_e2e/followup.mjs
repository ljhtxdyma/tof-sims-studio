import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { apiGet, loadDataset, screenshot, selectView, waitForApi } from './helpers.mjs';

export async function curation(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.raw);
  const initial = await apiGet(page, '/api/peaks');
  const spectrum = await apiGet(page, '/api/spectrum');
  const rows = page.locator('.peaks-table-wrap tbody tr');
  await rows.first().click();
  const firstMass = Number(await rows.first().locator('td').first().textContent());
  const peak = initial.peaks.reduce((a, b) => Math.abs(b.mass - firstMass) < Math.abs(a.mass - firstMass) ? b : a);
  const currentPeak = async () => (await apiGet(page, '/api/peaks')).peaks.find(p => p.peak_id === peak.peak_id);
  const label = 'Reviewed <C> & evidence';
  const window = [peak.mass - .003, peak.mass + .004];

  await check('edit label/window, undo and redo preserve original spectrum', async () => {
    await page.locator('.peak-edit').click();
    await page.locator('.peak-field-label').fill(label);
    await page.locator('.peak-field-lo').fill(String(window[0]));
    await page.locator('.peak-field-hi').fill(String(window[1]));
    await page.locator('.peak-edit-save').click();
    await page.locator('.peak-edit-form').waitFor({ state: 'hidden' });
    // A hidden form can also come from an unrelated dataset/annotation store
    // event that closed it while the save request was still in flight; wait
    // for the server to publish the edited label before reading the peak.
    await waitForApi(page, '/api/peaks',
      p => p.peaks.find(row => row.peak_id === peak.peak_id)?.ion_label === label, 10000);
    let result = await currentPeak();
    assert.equal(result.ion_label, label);
    assert.deepEqual([result.lo_mass, result.hi_mass], window);
    await page.locator('.peak-undo').click();
    await waitForApi(page, '/api/peaks', p => p.edit_state.can_redo, 10000);
    assert.deepEqual(await currentPeak(), peak);
    await page.locator('.peak-redo').click();
    await waitForApi(page, '/api/peaks', p => !p.edit_state.can_redo, 10000);
    assert.equal((await currentPeak()).ion_label, label);
    assert.deepEqual(await apiGet(page, '/api/spectrum'), spectrum);
  });
  await check('invalid formula stays in editor and does not mutate the list', async () => {
    const before = await apiGet(page, '/api/peaks');
    await page.locator('.peak-edit').click();
    await page.locator('.peak-field-formula').fill('Impossible999');
    await page.locator('.peak-edit-save').click();
    await page.waitForFunction(() => !!document.querySelector('.peak-edit-error')?.textContent);
    assert.deepEqual(await apiGet(page, '/api/peaks'), before);
    await page.locator('.peak-edit-close').click();
  });
  await check('flag and explicit review are retained with audit records', async () => {
    const before = (await apiGet(page, '/api/peaks')).edit_state.audit_count;
    await page.locator('.peak-flag').click();
    await waitForApi(page, '/api/peaks', p => p.edit_state.audit_count === before + 1, 10000);
    await page.locator('.peak-review').click();
    await waitForApi(page, '/api/peaks', p => p.edit_state.audit_count === before + 2, 10000);
    const downloadPromise = page.waitForEvent('download');
    await page.locator('.peak-audit').click();
    const download = await downloadPromise;
    const path = join(config.outputDir, 'peak-edit-audit.json');
    await download.saveAs(path);
    const audit = JSON.parse(readFileSync(path, 'utf8'));
    assert.equal(audit.audit_count, before + 2);
    assert.ok(audit.history.every(entry => entry.provenance.actor === 'human'));
    assert.equal(audit.history.at(-1).operation_key, 'peak_review');
  });
  await check('manual peak add, delete and undo work through the visible controls', async () => {
    await page.locator('.peak-add').click();
    await page.locator('.peak-field-mass').fill(String(peak.mass + .0123));
    await page.locator('.peak-field-label').fill('Manual test peak');
    await page.locator('.peak-edit-save').click();
    await page.locator('.peak-edit-form').waitFor({ state: 'hidden' });
    let list = await waitForApi(page, '/api/peaks',
      p => p.peaks.length === initial.peaks.length + 1
        && p.peaks.some(row => row.ion_label === 'Manual test peak'), 10000);
    assert.equal(list.peaks.length, initial.peaks.length + 1);
    const added = list.peaks.find(p => p.ion_label === 'Manual test peak');
    assert.equal(added.intensity, 0);
    await page.locator('.peaks-table-wrap tbody tr').filter({ hasText: 'Manual test peak' }).click();
    await page.locator('.peak-delete').click();
    await waitForApi(page, '/api/peaks', p => p.peaks.length === initial.peaks.length, 10000);
    await page.locator('.peak-undo').click();
    list = await waitForApi(page, '/api/peaks', p => p.peaks.length === initial.peaks.length + 1, 10000);
    assert.deepEqual(list.peaks.find(p => p.peak_id === added.peak_id), added);
    assert.deepEqual(await apiGet(page, '/api/spectrum'), spectrum);
  });
  await screenshot(context, 'curation-desktop');
  await check('reviewed report preserves edits and source evidence', async () => {
    const responsePromise = page.waitForResponse(r => new URL(r.url()).pathname === '/api/report' && r.request().method() === 'POST');
    await page.locator('#btn-report').click();
    const response = await responsePromise;
    assert.ok(response.ok());
    const jobId = (await response.json()).job_id;
    const job = await waitForApi(page, `/api/jobs/${jobId}`, p => ['succeeded', 'failed', 'cancelled'].includes(p.status), config.timeout);
    assert.equal(job.status, 'succeeded', JSON.stringify(job));
    const base = job.result.report_url.replace(/report\.html$/, '');
    const manifest = await apiGet(page, `${base}manifest.json`);
    const saved = await apiGet(page, `${base}tables/peak_list.json`);
    assert.equal(manifest.pipeline_version, 'reviewed_peak_spectrum_v1');
    assert.equal(saved.peaks.find(p => p.peak_id === peak.peak_id).ion_label, label);
    assert.deepEqual(saved.peaks, (await apiGet(page, '/api/peaks')).peaks);
    writeFileSync(join(config.outputDir, 'reviewed-report.json'), JSON.stringify({ job, manifest, peak_list: saved }, null, 2));
  });
  await check('peak editor fits English and Chinese at 390 pixels', async () => {
    await selectView(page, 'peaks');
    await page.setViewportSize({ width: 390, height: 844 });
    for (let index = 0; index < 2; index++) {
      await page.locator('.peak-add').click();
      await page.locator('.peak-edit-form').waitFor();
      const box = await page.getByRole('dialog').boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= 391);
      await screenshot(context, `curation-mobile-${index}`);
      await page.locator('.peak-edit-close').click();
      await page.locator('#btn-lang').click();
    }
    await page.setViewportSize({ width: 1440, height: 900 });
  });
}

export async function multivariate(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.raw);
  const spectrum = await apiGet(page, '/api/spectrum');
  const beforePeaks = await apiGet(page, '/api/peaks');
  const tic = await apiGet(page, '/api/ion-image?mode=tic');
  await selectView(page, 'images');
  for (const algorithm of ['pca', 'kmeans', 'mcr']) {
    await check(`${algorithm}: real dense fit, image selection and quantitative evidence`, async () => {
      await page.locator('.btn-multivariate').click();
      await page.locator('.mv-algorithm').selectOption(algorithm);
      await page.locator('.mv-count').fill('3');
      await page.locator('.mv-run').click();
      await page.locator('.multivariate-modal').waitFor({ state: 'hidden', timeout: config.timeout });
      const result = await apiGet(page, '/api/multivariate/latest');
      assert.equal(result.algorithm, algorithm);
      assert.equal(result.images.length, 3);
      assert.equal(result.summary.total_counts, tic.stats.sum);
      assert.ok(result.images.every(image => image.counts.length === image.width * image.height && image.counts.every(Number.isFinite)));
      await page.locator('.mv-image-select').selectOption('1');
      await page.locator('.mv-audit summary').click();
      assert.ok((await page.locator('.mv-audit pre').textContent()).includes('provenance'));
      writeFileSync(join(config.outputDir, `multivariate-${algorithm}.json`), JSON.stringify(result, null, 2));
      await screenshot(context, `multivariate-${algorithm}`);
      assert.deepEqual(await apiGet(page, '/api/spectrum'), spectrum);
      assert.deepEqual(await apiGet(page, '/api/peaks'), beforePeaks);
    });
  }
  await check('multivariate controls fit both languages at 390 pixels', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    for (let index = 0; index < 2; index++) {
      await page.locator('.btn-multivariate').click();
      const box = await page.getByRole('dialog').boundingBox();
      assert.ok(box.x >= 0 && box.x + box.width <= 391);
      await screenshot(context, `multivariate-mobile-${index}`);
      await page.locator('.mv-close').click();
      await page.locator('#btn-lang').click();
    }
    await page.setViewportSize({ width: 1440, height: 900 });
  });
}

export async function candidate_review(context) {
  const { page, config, check } = context;
  assert.equal(config.llmMode, 'live', 'candidate_review requires --llm-mode live; it makes an actual local model request');
  await loadDataset(context, config.raw);
  const initial = await apiGet(page, '/api/peaks');
  const spectrum = await apiGet(page, '/api/spectrum');
  await page.locator('.peaks-table-wrap tbody tr').first().click();
  await page.locator('.candidate-review').click();
  await page.locator('.candidate-review-submit').waitFor();
  await check('actual local model reviews selected candidates without changing assignments', async () => {
    await page.locator('.candidate-review-desc').fill('Synthetic PHI RAW integration fixture with C, O, Na, Al, Si, K and Ga masses. Assess only the provided candidates; state uncertainty.');
    const responsePromise = page.waitForResponse(r => new URL(r.url()).pathname === '/api/llm/review' && r.request().method() === 'POST');
    await page.locator('.candidate-review-submit').click({ timeout: config.timeout });
    const response = await responsePromise;
    assert.ok(response.ok());
    const jobId = (await response.json()).job_id;
    const job = await waitForApi(page, `/api/jobs/${jobId}`, p => ['succeeded', 'failed', 'cancelled'].includes(p.status), config.timeout, 300);
    assert.equal(job.status, 'succeeded', JSON.stringify(job));
    assert.ok(job.result.reviews.length >= 1);
    await page.locator('.candidate-review-results:not([hidden])').waitFor();
    assert.ok((await page.locator('.candidate-review-results').textContent()).length > 20);
    assert.deepEqual(await apiGet(page, '/api/peaks'), initial);
    assert.deepEqual(await apiGet(page, '/api/spectrum'), spectrum);
    writeFileSync(join(config.outputDir, 'candidate-review-live.json'), JSON.stringify({ provenance: 'actual-local-model', job }, null, 2));
    await screenshot(context, 'candidate-review-live-desktop');
    await page.setViewportSize({ width: 390, height: 844 });
    await screenshot(context, 'candidate-review-live-mobile');
  });
  await check('review advice requires explicit manual editor navigation', async () => {
    await page.locator('.candidate-review-edit').first().click();
    await page.locator('.peak-edit-form').waitFor();
    assert.deepEqual(await apiGet(page, '/api/peaks'), initial);
    await page.locator('.peak-edit-close').click();
    await page.setViewportSize({ width: 1440, height: 900 });
  });
}
