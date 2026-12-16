/* Real manual-calibration API/UI regression. All anchors in the dialog refer
 * to the original RAW header scale. This uses generated data by default. */
import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { apiGet, idle, loadDataset, screenshot, selectView, waitForApi } from './helpers.mjs';

export async function calibration(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.raw);
  const before = await apiGet(page, '/api/dataset');
  const beforePeaks = await apiGet(page, '/api/peaks');
  let exported;
  await check('manual calibration dialog exposes editable original-axis references', async () => {
    await selectView(page, 'spectrum');
    await page.locator('#btn-calibration').click();
    await page.locator('.cal-rows tr').first().waitFor();
    await page.waitForFunction(() => !document.querySelector('[data-cal-preview]')?.disabled);
    assert.ok(await page.locator('.cal-rows tr').count() >= 2);
    assert.ok(await page.locator('[data-cal-apply]').isDisabled());
  });
  await check('invalid reference is rejected without enabling Apply', async () => {
    const input = page.locator('.cal-rows input[data-field="exact_mass"]').first();
    const original = await input.inputValue();
    await input.fill('0');
    await page.locator('[data-cal-preview]').click();
    await page.locator('.cal-status.cal-error').waitFor();
    assert.ok(await page.locator('[data-cal-apply]').isDisabled());
    assert.deepEqual(await apiGet(page, '/api/dataset'), before);
    await input.fill(original);
  });
  await check('preview reports residuals and does not mutate the active calibration', async () => {
    await page.locator('[data-cal-preview]').click();
    await page.waitForFunction(() => !document.querySelector('.cal-preview')?.hidden
      || document.querySelector('.cal-status.cal-error')?.textContent, null, { timeout: config.timeout });
    assert.equal(await page.locator('.cal-status.cal-error').count(), 0,
      await page.locator('.cal-status').textContent());
    await page.waitForFunction(() => !document.querySelector('[data-cal-apply]')?.disabled);
    assert.ok(await page.locator('.cal-residuals tbody tr').count() >= 2);
    assert.deepEqual(await apiGet(page, '/api/dataset'), before);
    assert.deepEqual(await apiGet(page, '/api/peaks'), beforePeaks);
    await screenshot(context, 'calibration-preview');
    // Reference inputs and fit evidence can exceed a short dialog. Capture
    // the scrollable lower section too, including warnings before Apply.
    await page.locator('.cal-preview').evaluate((element) => element.scrollIntoView({ block: 'end' }));
    await screenshot(context, 'calibration-preview-residuals');
  });
  await check('reference list exports and imports without applying a fit', async () => {
    const pending = page.waitForEvent('download');
    const [download] = await Promise.all([pending, page.locator('[data-cal-export]').click()]);
    const path = join(config.outputDir, 'calibration-references.json');
    await download.saveAs(path);
    exported = JSON.parse(await readFile(path, 'utf8'));
    assert.equal(exported.schema_version, 1);
    assert.ok(exported.references.length >= 2);
    await page.locator('[data-cal-import]').setInputFiles(path);
    await page.waitForFunction(() => document.querySelector('.cal-preview')?.hidden
      && !document.querySelector('[data-cal-preview]')?.disabled);
    assert.equal(await page.locator('.cal-rows tr').count(), exported.references.length);
    assert.ok(await page.locator('[data-cal-apply]').isDisabled());
    assert.deepEqual(await apiGet(page, '/api/peaks'), beforePeaks);
    await page.locator('[data-cal-preview]').click();
    await page.waitForFunction(() => !document.querySelector('[data-cal-apply]')?.disabled);
  });
  await check('explicit Apply publishes manual calibration and refreshes QC', async () => {
    await page.locator('[data-cal-apply]').click();
    await page.locator('.calibration-modal').waitFor({ state: 'hidden', timeout: config.timeout });
    await waitForApi(page, '/api/peaks', (peaks) => peaks.calibration?.source === 'manual', config.timeout);
    const applied = await apiGet(page, '/api/peaks');
    assert.equal(applied.calibration.status, 'applied');
    assert.ok(applied.calibration.matched_locks.every((lock) => Number.isFinite(lock.fit_residual_ppm)));
    assert.notEqual((await apiGet(page, '/api/dataset')).generation, before.generation);
    await selectView(page, 'qc');
    await page.locator('.qc-body table').first().waitFor();
    await screenshot(context, 'calibration-applied-qc');
  });
  await check('page reload preserves the applied manual calibration and generation', async () => {
    const beforeReload = await apiGet(page, '/api/dataset');
    const manualPeaks = await apiGet(page, '/api/peaks');
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelector('#btn-calibration')?.disabled === false,
      null, { timeout: config.timeout });
    await screenshot(context, 'calibration-reload');
    assert.equal((await apiGet(page, '/api/dataset')).generation, beforeReload.generation);
    const afterReload = await apiGet(page, '/api/peaks');
    assert.equal(afterReload.calibration.source, 'manual');
    assert.deepEqual(afterReload, manualPeaks);
  });
  await check('Restore returns the previous calibration', async () => {
    await selectView(page, 'spectrum');
    await page.locator('#btn-calibration').click();
    await page.waitForFunction(() => !document.querySelector('[data-cal-reset]')?.disabled);
    await page.locator('[data-cal-reset]').click();
    await page.locator('.calibration-modal').waitFor({ state: 'hidden', timeout: config.timeout });
    await page.waitForFunction(async () => {
      const response = await fetch('/api/peaks');
      return response.ok && (await response.json()).calibration?.source !== 'manual';
    }, null, { timeout: config.timeout });
    const restored = await apiGet(page, '/api/peaks');
    assert.deepEqual(restored.calibration, beforePeaks.calibration);
  });
  await check('curation survives Apply, Restore and reload with undo, audit and a reviewed report', async () => {
    await selectView(page, 'peaks');
    await page.waitForFunction(() => document.querySelector('.peak-add')?.disabled === false);
    const rows = page.locator('.peaks-table-wrap tbody tr');
    await rows.first().click();
    const displayedMass = Number(await rows.first().locator('td').first().textContent());
    const baseline = await apiGet(page, '/api/peaks');
    const peak = baseline.peaks.reduce((a, b) =>
      Math.abs(b.mass - displayedMass) < Math.abs(a.mass - displayedMass) ? b : a);
    const label = 'Restored reviewed peak';
    const bounds = [peak.mass - .003, peak.mass + .004];
    await page.locator('.peak-edit').click();
    await page.locator('.peak-field-label').fill(label);
    await page.locator('.peak-field-lo').fill(String(bounds[0]));
    await page.locator('.peak-field-hi').fill(String(bounds[1]));
    await page.locator('.peak-edit-save').click();
    await page.locator('.peak-edit-form').waitFor({ state: 'hidden' });
    // The form also closes on unrelated dataset/annotation store events, so a
    // hidden form does not prove the save reached the server. Wait for the
    // audit to reflect the mutation, then wait for the edited peak list itself
    // before capturing the baseline for later comparisons.
    const audit = await waitForApi(page, '/api/peaks/edit-state',
      value => value.can_undo && value.audit_count > 0, config.timeout);
    const edited = await waitForApi(page, '/api/peaks',
      value => value.peaks.find(row => row.peak_id === peak.peak_id)?.ion_label === label,
      config.timeout);
    await selectView(page, 'spectrum');
    await page.locator('#btn-calibration').click();
    await page.waitForFunction(() => document.querySelector('[data-cal-preview]')?.disabled === false);
    await page.locator('[data-cal-preview]').click();
    await page.waitForFunction(() => document.querySelector('[data-cal-apply]')?.disabled === false);
    await page.locator('[data-cal-apply]').click();
    await page.locator('.calibration-modal').waitFor({ state: 'hidden', timeout: config.timeout });
    await waitForApi(page, '/api/peaks', value => value.calibration?.source === 'manual', config.timeout);
    await page.waitForFunction(() => document.querySelector('#btn-calibration')?.disabled === false);
    // The dialog closes itself when a dataset republication moves datasetRevision
    // (stale-dialog protection). After Apply, the re-detected annotation can
    // republish the dataset late on slow machines — after this reopen — and the
    // auto-close then detaches the Restore button mid-click. Reopen and retry
    // within bounds; every attempt still clicks the real, enabled button.
    let restoreClicked = false;
    for (let attempt = 0; attempt < 5 && !restoreClicked; attempt++) {
      await page.locator('#btn-calibration').click();
      await page.locator('.calibration-modal').waitFor({ state: 'visible', timeout: config.timeout });
      const resetEnabled = await page.waitForFunction(() => {
        const button = document.querySelector('[data-cal-reset]');
        return !!button && button.disabled === false;
      }, null, { timeout: config.timeout }).then(() => true).catch(() => false);
      if (!resetEnabled) continue;
      try {
        await page.locator('[data-cal-reset]').click({ timeout: 10000 });
        restoreClicked = true;
      } catch {
        // Dialog auto-closed mid-click (late dataset publication); reopen above.
      }
    }
    assert.ok(restoreClicked, 'restore click survived late dataset republications');
    await page.locator('.calibration-modal').waitFor({ state: 'hidden', timeout: config.timeout });
    const restored = await waitForApi(page, '/api/peaks',
      value => value.generation > edited.generation && value.calibration?.source !== 'manual', config.timeout);
    assert.deepEqual(restored.peaks, edited.peaks);
    const restoredAudit = await apiGet(page, '/api/peaks/edit-state');
    assert.deepEqual(restoredAudit.history, audit.history);
    assert.ok(restoredAudit.can_undo);
    assert.notEqual(restoredAudit.revision, audit.revision);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForFunction(() => document.querySelector('#btn-calibration')?.disabled === false,
      null, { timeout: config.timeout });
    await selectView(page, 'peaks');
    await rows.filter({ hasText: label }).waitFor();
    assert.deepEqual(await apiGet(page, '/api/peaks'), restored);
    assert.deepEqual((await apiGet(page, '/api/peaks/edit-state')).history, audit.history);
    assert.equal(await page.locator('.peak-undo').isDisabled(), false);
    await screenshot(context, 'calibration-curation-restored');
    const [response] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/report' && r.request().method() === 'POST'),
      page.locator('#btn-report').click(),
    ]);
    assert.ok(response.ok());
    const jobId = (await response.json()).job_id;
    const job = await waitForApi(page, `/api/jobs/${jobId}`,
      value => ['succeeded', 'failed', 'cancelled'].includes(value.status), config.timeout);
    assert.equal(job.status, 'succeeded', JSON.stringify(job));
    assert.equal(job.result.stale, false);
    const base = job.result.report_url.replace(/report\.html$/, '');
    const manifest = await apiGet(page, `${base}manifest.json`);
    const saved = await apiGet(page, `${base}tables/peak_list.json`);
    const history = await apiGet(page, `${base}metadata/operation_history.json`);
    assert.equal(manifest.pipeline_version, 'reviewed_peak_spectrum_v1');
    assert.deepEqual(saved.peaks, edited.peaks);
    assert.ok(audit.history.every(entry => history.some(row => row.record_id === entry.record_id)));
    await idle(page, config.timeout);
    await page.locator('.peak-undo').click();
    await waitForApi(page, '/api/peaks', value => value.edit_state.can_redo, config.timeout);
    assert.deepEqual((await apiGet(page, '/api/peaks')).peaks, baseline.peaks);
    await page.locator('.peak-redo').click();
    const redone = await waitForApi(page, '/api/peaks',
      value => value.peaks.find(row => row.peak_id === peak.peak_id)?.ion_label === label, config.timeout);
    assert.deepEqual(redone.peaks, edited.peaks);
    await writeFile(join(config.outputDir, 'calibration-curation-restore.json'),
      `${JSON.stringify({ baseline, edited, restored, audit, restoredAudit, job, manifest, saved, history, redone }, null, 2)}\n`);
    await screenshot(context, 'calibration-curation-redone');
  });
}
