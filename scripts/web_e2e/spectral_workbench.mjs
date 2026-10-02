/* Real-browser integration of the read-only spectral workbench. Fixture event
 * counts verify integration; they do not imply agreement with vendor exports. */
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { apiGet, canvasHasPixels, loadDataset, screenshot, selectView, waitForApi } from './helpers.mjs';

const sum = values => values.reduce((total, value) => total + value, 0);
const terminal = value => ['succeeded', 'failed', 'cancelled'].includes(value.status);
const save = (context, name, data) => writeFileSync(join(context.config.outputDir, `${name}.json`), `${JSON.stringify(data, null, 2)}\n`);
const closeTo = (actual, expected, tolerance = 1e-10) => assert.ok(Math.abs(actual - expected) <= tolerance * Math.max(1, Math.abs(expected)), `${actual} != ${expected}`);

async function postFromUI(context, path, selector) {
  const { page, config } = context;
  const pending = page.waitForResponse(response => new URL(response.url()).pathname === path && response.request().method() === 'POST');
  const [response] = await Promise.all([pending, page.locator(selector).click()]);
  assert.ok(response.ok(), `${path}: HTTP ${response.status()} ${await response.text()}`);
  const body = await response.json();
  if (!body.job_id) return body;
  const job = await waitForApi(page, `/api/jobs/${body.job_id}`, terminal, config.timeout);
  assert.equal(job.status, 'succeeded', JSON.stringify(job));
  return job;
}

async function openTools(page) {
  await selectView(page, 'spectrum');
  await page.locator('.ctl-spectral-tools').click();
  await page.locator('.spectral-tools-modal').waitFor();
  await page.waitForFunction(() => document.querySelector('.st-refresh-context')?.disabled === false);
}

async function calculate(context, formula) {
  await context.page.locator('.st-formula').fill(formula);
  const result = await postFromUI(context, '/api/spectral-tools/formula', '.st-formula-submit');
  await context.page.locator('.st-formula-results:not([hidden])').waitFor();
  return result;
}

async function setLanguage(page, language) {
  if (await page.locator('html').getAttribute('lang') !== (language === 'zh' ? 'zh-CN' : 'en')) {
    await page.locator('#btn-lang').click();
  }
}

async function assertModalLayoutAndFocus(page, selector) {
  const modal = page.locator(selector);
  const bounds = await modal.boundingBox();
  const viewport = page.viewportSize();
  assert.ok(bounds && bounds.x >= -1 && bounds.x + bounds.width <= viewport.width + 1, JSON.stringify(bounds));
  assert.ok(bounds.y >= -1 && bounds.y + bounds.height <= viewport.height + 1, JSON.stringify(bounds));
  assert.equal(await modal.evaluate(element => element.scrollWidth > element.clientWidth + 1), false, 'dialog has horizontal overflow');
  const focusable = `${selector} button, ${selector} input, ${selector} select, ${selector} summary`;
  // The table-overflow observer may insert controls on the next animation
  // frame. Hold node identities: positional indices become stale when those
  // buttons appear, causing a middle input to be tested as the last control.
  const handles = await page.locator(focusable).elementHandles();
  try {
    const enabled = [];
    for (const handle of handles) {
      if (await handle.evaluate(element => !element.disabled && element.getClientRects().length > 0)) enabled.push(handle);
    }
    assert.ok(enabled.length >= 2);
    const first = enabled[0], last = enabled.at(-1);
    await last.focus();
    assert.equal(await last.evaluate(element => element === document.activeElement), true, 'the boundary test must start on the actual last control');
    await page.keyboard.press('Tab');
    assert.equal(await first.evaluate(element => element === document.activeElement), true, 'Tab must remain in dialog');
    await page.keyboard.press('Shift+Tab');
    assert.equal(await last.evaluate(element => element === document.activeElement), true, 'Shift+Tab must remain in dialog');
  } finally { await Promise.all(handles.map(handle => handle.dispose())); }
}

async function download(context, selector, filename) {
  const pending = context.page.waitForEvent('download');
  const [result] = await Promise.all([pending, context.page.locator(selector).click()]);
  const path = join(context.config.outputDir, filename);
  await result.saveAs(path);
  return readFileSync(path, 'utf8');
}

export async function spectral_tools(context) {
  const { page, config, check } = context;
  await check('formula calculator uses neutral mass, bounded theory and explicit source-independent evidence', async () => {
    const dataset = await apiGet(page, '/api/dataset');
    await openTools(page);
    const result = await calculate(context, 'C2H5OH');
    assert.deepEqual(result.composition, { C: 2, H: 6, O: 1 });
    closeTo(result.exact_mass, 46.04186481295, 1e-8);
    assert.equal(result.mass_convention, 'neutral_monoisotopic');
    assert.equal(result.mass_unit, 'u');
    assert.ok(result.markers.length >= 1 && result.markers.length <= 9);
    assert.ok(result.markers.every(marker => Number.isFinite(marker.mass) && Number.isFinite(marker.relative_intensity) && marker.relative_intensity >= 0));
    assert.equal(result.isotope_limits.max_delta_da, 2.2);
    assert.ok(result.provenance && result.operation_record && result.warnings.length);
    if (!dataset) {
      assert.equal(await page.locator('.st-overlay').isDisabled(), true);
      assert.equal(await page.locator('.st-match-submit').isDisabled(), true);
    }
    save(context, 'formula-neutral-evidence', { verified_without_dataset: dataset === null, result });
    await page.locator('.st-close').click();
  });
  await loadDataset(context, config.raw);
  const originalSpectrum = await apiGet(page, '/api/spectrum?max_points=1000000');
  const originalPeaks = await apiGet(page, '/api/peaks');
  await openTools(page);
  await check('invalid formulas fail visibly and the calculator recovers without changing data', async () => {
    await page.locator('.st-formula').fill('C0H2');
    const pending = page.waitForResponse(response => new URL(response.url()).pathname === '/api/spectral-tools/formula' && response.request().method() === 'POST');
    const [response] = await Promise.all([pending, page.locator('.st-formula-submit').click()]);
    assert.equal(response.status(), 400);
    await page.locator('.st-formula-status.st-error').waitFor();
    for (const formula of ['C999999999999', 'C2H6O+', '(CH2)3', 'Xx2', 'C'.repeat(161)]) {
      const rejected = await page.request.post('/api/spectral-tools/formula', { data: { formula, min_relative_intensity: .01 } });
      assert.ok([400, 422].includes(rejected.status()), `${formula}: expected bounded validation error, got ${rejected.status()}`);
    }
    await calculate(context, 'C2H5OH');
    assert.deepEqual(await apiGet(page, '/api/spectrum?max_points=1000000'), originalSpectrum);
    assert.deepEqual(await apiGet(page, '/api/peaks'), originalPeaks);
  });
  await check('theoretical overlay requires an explicit click and clears independently of measured spectrum', async () => {
    assert.equal(await page.locator('.spectrum-reference-hint').isVisible(), false);
    await page.locator('.st-overlay').click();
    await page.locator('.spectral-tools-modal').waitFor({ state: 'hidden' });
    await page.locator('.spectrum-reference-hint').waitFor();
    assert.ok((await page.locator('.spectrum-reference-hint').textContent()).includes('C2H5OH'));
    await canvasHasPixels(page, '.chart-box canvas');
    assert.deepEqual(await apiGet(page, '/api/spectrum?max_points=1000000'), originalSpectrum);
    assert.deepEqual(await apiGet(page, '/api/peaks'), originalPeaks);
    await screenshot(context, 'spectral-overlay-desktop');
    await page.locator('.ctl-clear-reference').click();
    assert.equal(await page.locator('.spectrum-reference-hint').isVisible(), false);
  });
  await check('reference matching uses the real library and exposes candidate or explicit unavailable evidence', async () => {
    await openTools(page);
    const source = await apiGet(page, '/api/spectral-tools/context');
    assert.equal(source.compound_supported, true, JSON.stringify(source.compound_reason));
    await page.locator('.st-top-n').fill('3');
    const job = await postFromUI(context, '/api/spectral-tools/compound', '.st-match-submit');
    await page.locator('.st-compound-results:not([hidden])').waitFor({ timeout: config.timeout });
    const result = await apiGet(page, '/api/spectral-tools/compound/latest');
    assert.equal(result.result_id, job.result.result_id);
    assert.equal(result.generation, source.generation);
    assert.ok(['matched', 'no_matches', 'library_unavailable'].includes(result.status));
    assert.ok(result.library && result.provenance && result.operation_record);
    assert.ok(result.matches.length <= 3);
    closeTo(result.source.total_counts, sum(originalSpectrum.intensity));
    assert.equal(result.source.n_bins, originalSpectrum.mass.length);
    if (result.status === 'matched') {
      assert.ok(result.matches.length > 0);
      assert.equal(await page.locator('.st-candidate').count(), result.matches.length);
      for (const candidate of result.matches) {
        assert.ok(candidate.identifier && candidate.path && Number.isFinite(candidate.score));
        assert.ok(Number.isInteger(candidate.matched_peak_count) && candidate.matched_peak_count > 0);
      }
    } else {
      assert.deepEqual(result.matches, []);
      assert.ok((await page.locator('.st-match-status').textContent()).trim().length > 0);
    }
    assert.deepEqual(await apiGet(page, '/api/spectrum?max_points=1000000'), originalSpectrum);
    assert.deepEqual(await apiGet(page, '/api/peaks'), originalPeaks);
    save(context, 'compound-real-library', result);
    await screenshot(context, 'spectral-compound-desktop');
    await page.locator('.st-close').click();
  });
  await check('spectral tools fit English and Chinese at desktop and mobile widths with trapped focus', async () => {
    for (const language of ['en', 'zh']) {
      await setLanguage(page, language);
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        await openTools(page);
        await calculate(context, 'C2H5OH');
        await assertModalLayoutAndFocus(page, '.spectral-tools-modal');
        await screenshot(context, `spectral-tools-${language}-${width}`);
        await page.keyboard.press('Escape');
        await page.locator('.spectral-tools-modal').waitFor({ state: 'hidden' });
        assert.equal(await page.locator('.ctl-spectral-tools').evaluate(element => element === document.activeElement), true);
      }
      await page.setViewportSize({ width: 1440, height: 900 });
    }
  });
  await check('loading a new dataset removes theoretical overlays', async () => {
    await openTools(page);
    await calculate(context, 'C2H5OH');
    await page.locator('.st-overlay').click();
    await page.locator('.spectrum-reference-hint').waitFor();
    await loadDataset(context, config.raw);
    await selectView(page, 'spectrum');
    assert.equal(await page.locator('.spectrum-reference-hint').isVisible(), false);
  });
}

async function openSubspectra(page) {
  await selectView(page, 'spectrum');
  await page.locator('.ctl-subspectra').click();
  await page.locator('.subspectra-modal').waitFor();
  await page.waitForFunction(() => document.querySelector('.subs-submit')?.disabled === false);
}

async function derive(context) {
  const job = await postFromUI(context, '/api/subspectra/derive', '.subs-submit');
  await context.page.locator('.subs-results:not([hidden])').waitFor();
  const params = new URLSearchParams({ result_id: job.result.result_id, max_points: '1000000' });
  return apiGet(context.page, `/api/subspectra/latest?${params}`);
}

function verifyCSV(csv, result) {
  const [header, ...rows] = csv.trim().split(/\r?\n/);
  assert.equal(header, `m_z,${result.unit}`);
  assert.equal(rows.length, result.n_points);
  rows.forEach((row, index) => {
    const pair = row.split(',').map(Number);
    assert.deepEqual(pair, [result.mass[index], result.intensity[index]]);
  });
}

// Count encoded fixture ion records directly, independently of the production
// reader, histogram and derived-spectrum reduction. These bytes use a documented
// fixed synthetic layout; never apply this fixture oracle to measured RAW files.
function fixtureROICount(path, evidence, cycle, roi) {
  assert.ok(evidence && evidence.countsPerCycle && evidence.size === 16, 'this exact-count case requires the generated 16 × 16 PHI fixture');
  const bytes = readFileSync(path);
  let selected = 0, frame = 0, ions = 0;
  for (let offset = 20000; offset + 8 <= bytes.length; offset += 8) {
    const first = bytes.readUInt32LE(offset), second = bytes.readUInt32LE(offset + 4);
    if (second === 0x40000000 && first === 0x80000000) { frame += 1; offset += 16; continue; }
    assert.equal(first >>> 26, 0x20);
    const x = second & 0x7ff, y = (second >>> 11) & 0x7ff;
    ions += 1;
    if ((cycle === null || cycle === frame) && x >= roi.x0 && x < roi.x1 && y >= roi.y0 && y < roi.y1) selected += 1;
  }
  assert.equal(ions, sum(evidence.countsPerCycle));
  return selected;
}

export async function subspectra(context) {
  const { page, config, check, fixtureEvidence } = context;
  await loadDataset(context, config.depthRaw);
  let originalSpectrum = await apiGet(page, '/api/spectrum?max_points=1000000');
  let originalPeaks = await apiGet(page, '/api/peaks');
  const source = await apiGet(page, '/api/subspectra/context');
  assert.equal(source.display.supported, true);
  let cropped, summed, averaged;
  await openSubspectra(page);
  await check('streamed depth spectrum supports display crops and explains why dense ROI/cycle reduction is unavailable', async () => {
    assert.equal(source.dense.supported, false);
    assert.equal(source.dense.reason, 'dense_required');
    await page.locator('.subs-source-select').selectOption('dense');
    assert.equal(await page.locator('.subs-submit').isDisabled(), true);
    assert.ok((await page.locator('.subs-status').textContent()).trim().length > 0);
    save(context, 'subspectrum-streamed-context', source);
    await page.locator('.subs-source-select').selectOption('display');
  });
  await check('display crop preserves exact current calibrated bins, full CSV and audit evidence', async () => {
    await page.locator('.subs-mass-mode').selectOption('custom');
    await page.locator('.subs-mass-lo').fill('11');
    await page.locator('.subs-mass-hi').fill('30');
    cropped = await derive(context);
    const indices = originalSpectrum.mass.flatMap((mass, index) => mass >= 11 && mass <= 30 ? [index] : []);
    assert.deepEqual(cropped.mass, indices.map(index => originalSpectrum.mass[index]));
    assert.deepEqual(cropped.intensity, indices.map(index => originalSpectrum.intensity[index]));
    assert.equal(cropped.unit, 'counts');
    assert.equal(cropped.parameters.source, 'display');
    assert.equal(cropped.provenance.source_modified, false);
    closeTo(cropped.evidence.selected_counts, sum(cropped.intensity));
    await canvasHasPixels(page, '.subs-chart canvas');
    verifyCSV(await download(context, '.subs-download-csv', 'subspectrum-display.csv'), cropped);
    const audit = JSON.parse(await download(context, '.subs-download-audit', 'subspectrum-display-audit.json'));
    assert.equal(audit.result_id, cropped.result_id);
    assert.equal(audit.schema, 'tof-sims-studio-subspectrum-v1');
    assert.equal(audit.operation.operation_key, 'spectrum_spawn');
    assert.deepEqual(audit.evidence, cropped.evidence);
    assert.ok(!Object.hasOwn(audit, 'mass') && !Object.hasOwn(audit, 'intensity'));
    const preview = await apiGet(page, `/api/subspectra/latest?result_id=${encodeURIComponent(cropped.result_id)}&max_points=10`);
    assert.equal(preview.decimated, true);
    assert.equal(preview.n_points, cropped.n_points);
    assert.ok(preview.mass.length < cropped.mass.length);
    assert.deepEqual(await apiGet(page, '/api/spectrum?max_points=1000000'), originalSpectrum);
    assert.deepEqual(await apiGet(page, '/api/peaks'), originalPeaks);
    save(context, 'subspectrum-display', { ...cropped, mass: undefined, intensity: undefined });
    await screenshot(context, 'subspectrum-display-desktop');
    await page.locator('.subs-close').click();
  });
  // The production PHI loader deliberately streams the Length_(s) depth
  // fixture. Exercise the actual surface cube here; multi-cycle numerical
  // reductions are separately covered by the pipeline/API Python tests.
  await loadDataset(context, config.raw);
  originalSpectrum = await apiGet(page, '/api/spectrum?max_points=1000000');
  originalPeaks = await apiGet(page, '/api/peaks');
  assert.equal((await apiGet(page, '/api/subspectra/context')).dense.supported, true);
  await openSubspectra(page);
  const roi = { x0: 2, x1: 9, y0: 3, y1: 11 }, cycle = 0;
  await check('dense cycle zero and half-open ROI sum match independently counted fixture events', async () => {
    await page.locator('.subs-source-select').selectOption('dense');
    await page.locator('.subs-cycle-mode').selectOption('single');
    await page.locator('.subs-cycle').fill(String(cycle));
    await page.locator('.subs-spatial-mode').selectOption('roi');
    for (const [field, value] of Object.entries(roi)) await page.locator(`.subs-${field}`).fill(String(value));
    summed = await derive(context);
    const expected = fixtureROICount(config.raw, fixtureEvidence[config.raw], cycle, roi);
    assert.equal(summed.evidence.selected_counts, expected);
    assert.equal(sum(summed.intensity), expected);
    assert.equal(summed.evidence.selected_pixels, 56);
    assert.equal(summed.evidence.selected_cycles, 1);
    assert.deepEqual(summed.parameters.roi, roi);
    assert.equal(summed.parameters.cycle, cycle);
    assert.equal(summed.parameters.roi_bounds, 'right_and_bottom_exclusive');
    assert.equal(summed.provenance.axis_kind, 'original_mass_axis');
    assert.equal(summed.provenance.dense_axis_calibrated, false);
    assert.equal(summed.provenance.calibration, null);
    assert.equal(summed.unit, 'counts');
    save(context, 'subspectrum-dense-sum', { expected_count_from_fixture_bytes: expected, result: summed });
    const stale = await page.request.get(`/api/subspectra/export.csv?result_id=${encodeURIComponent(cropped.result_id)}`);
    assert.equal(stale.status(), 409, 'a prior generation id must never export the current result');
  });
  await check('dense mean preserves fractional bins with the pixel-cycle denominator and round-trip CSV', async () => {
    await page.locator('.subs-aggregation').selectOption('mean');
    averaged = await derive(context);
    const replaced = await page.request.get(`/api/subspectra/export.csv?result_id=${encodeURIComponent(summed.result_id)}`);
    assert.equal(replaced.status(), 409, 'replaced result must never export the newer samples under the old id');
    assert.deepEqual(averaged.mass, summed.mass);
    assert.deepEqual(averaged.intensity, summed.intensity.map(value => value / 56));
    assert.equal(averaged.unit, 'counts_per_pixel_cycle');
    assert.ok(averaged.intensity.some(value => value > 0 && value < 1));
    assert.equal(averaged.evidence.selected_counts, summed.evidence.selected_counts);
    closeTo(averaged.evidence.intensity_sum, summed.evidence.selected_counts / 56);
    verifyCSV(await download(context, '.subs-download-csv', 'subspectrum-dense-mean.csv'), averaged);
    await page.locator('.subs-log').check();
    await canvasHasPixels(page, '.subs-chart canvas');
    await screenshot(context, 'subspectrum-mean-log-desktop');
    await page.locator('.subs-log').uncheck();
    assert.deepEqual(await apiGet(page, '/api/spectrum?max_points=1000000'), originalSpectrum);
    assert.deepEqual(await apiGet(page, '/api/peaks'), originalPeaks);
    save(context, 'subspectrum-dense-mean', averaged);
    await page.locator('.subs-close').click();
  });
  await check('sub-spectrum results fit English and Chinese at desktop and mobile widths with trapped focus', async () => {
    for (const language of ['en', 'zh']) {
      await setLanguage(page, language);
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
        await openSubspectra(page);
        await page.locator('.subs-source-select').selectOption('dense');
        await page.locator('.subs-aggregation').selectOption('mean');
        const result = await derive(context);
        const fixture = fixtureEvidence[config.raw];
        assert.equal(result.evidence.selected_cycles, fixture.cycles);
        assert.equal(result.evidence.selected_pixels, fixture.size ** 2);
        assert.equal(result.evidence.selected_counts, sum(fixture.countsPerCycle));
        closeTo(result.evidence.intensity_sum, sum(fixture.countsPerCycle) / (fixture.cycles * fixture.size ** 2));
        await assertModalLayoutAndFocus(page, '.subspectra-modal');
        await screenshot(context, `subspectra-${language}-${width}`);
        await page.keyboard.press('Escape');
        await page.locator('.subspectra-modal').waitFor({ state: 'hidden' });
        assert.equal(await page.locator('.ctl-subspectra').evaluate(element => element === document.activeElement), true);
      }
      await page.setViewportSize({ width: 1440, height: 900 });
    }
  });
  await check('new dataset generation invalidates all prior derived-spectrum reads and exports', async () => {
    const previous = await apiGet(page, '/api/subspectra/latest');
    await loadDataset(context, config.raw);
    for (const suffix of ['latest', 'export.csv', 'audit.json']) {
      const response = await page.request.get(`/api/subspectra/${suffix}?result_id=${encodeURIComponent(previous.result_id)}`);
      assert.equal(response.status(), 404, `${suffix}: old source result remained accessible`);
    }
    await selectView(page, 'spectrum');
    assert.equal(await page.locator('.subspectra-modal').count(), 0);
  });
}
