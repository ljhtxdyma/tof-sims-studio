/* Opt-in broader audits. These use a dedicated server and retain every input,
 * screenshot and API payload needed to distinguish findings from assumptions. */
import assert from 'node:assert/strict';
import { writeFileSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { apiGet, canvasHasPixels, idle, loadDataset, openPath, screenshot, selectThreePeaks, selectView, waitForApi } from './helpers.mjs';

async function setLanguage(page, lang) {
  const current = /Open Data/.test(await page.locator('#btn-open').textContent()) ? 'en' : 'zh';
  if (current !== lang) await page.locator('#btn-lang').click();
  assert.match(await page.locator('#btn-open').textContent(), lang === 'en' ? /Open Data/ : /打开/);
  assert.equal(await page.locator('html').getAttribute('lang'), lang === 'zh' ? 'zh-CN' : 'en');
}

async function layoutEvidence(page) {
  return page.evaluate(() => ({
    viewport: innerWidth, documentWidth: document.documentElement.scrollWidth,
    bodyWidth: document.body.scrollWidth,
    canvases: [...document.querySelectorAll('#view-host canvas')].map((canvas) => {
      const rect = canvas.getBoundingClientRect();
      return { width: rect.width, height: rect.height, backingWidth: canvas.width, backingHeight: canvas.height };
    }),
    horizontalContainers: [...document.querySelectorAll('#view-host .panel-body')]
      .filter((el) => el.scrollWidth > el.clientWidth + 2)
      .map((el) => ({ className: el.className, client: el.clientWidth, scroll: el.scrollWidth, overflowX: getComputedStyle(el).overflowX })),
  }));
}

async function tableColumnAccess(page, selector) {
  const region = page.locator(selector).first();
  await region.waitFor();
  await page.waitForFunction((selector) => !!document.querySelector(selector)?.id, selector);
  const id = await region.getAttribute('id');
  assert.match(id, /^[a-zA-Z0-9_-]+$/);
  const arrows = page.locator(`button.table-scroll-step[aria-controls="${id}"]`);
  assert.equal(await arrows.count(), 2);
  const before = await region.evaluate((el) => ({ maximum: el.scrollWidth - el.clientWidth, left: el.scrollLeft }));
  if (before.maximum <= 1) {
    assert.equal(await arrows.first().isVisible(), false);
    return;
  }
  assert.equal(await arrows.last().isVisible(), true);
  for (let step = 0; step < 30 && await arrows.last().isEnabled(); step++) {
    await arrows.last().focus(); await page.keyboard.press('Enter');
  }
  assert.equal(await arrows.last().isEnabled(), false);
  assert.ok(await region.evaluate((el) => el.scrollWidth - el.clientWidth - el.scrollLeft <= 1));
  assert.equal(await region.evaluate((el) => document.activeElement === el), true,
    'reaching the end preserves keyboard focus in the table');
  for (let step = 0; step < 30 && await arrows.first().isEnabled(); step++) {
    await arrows.first().focus(); await page.keyboard.press('Enter');
  }
  assert.equal(await arrows.first().isEnabled(), false);
  assert.ok(await region.evaluate((el) => el.scrollLeft <= 1));
  assert.equal(await region.evaluate((el) => document.activeElement === el), true);
}

export async function responsive(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.depthRaw);
  await selectThreePeaks(page);
  await selectView(page, 'profiles');
  await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length >= 3,
    null, { timeout: config.timeout });
  await page.locator('.rate-input').fill('0.2');
  await page.locator('.rate-input').press('Tab');
  await page.locator('.ctl-log').uncheck();
  const evidence = [];
  try {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      for (const lang of ['en', 'zh']) {
        await setLanguage(page, lang);
        if (width === 390) await check(`${width}px ${lang}: every navigation tab is initially visible`, async () => {
          const visible = await page.locator('#view-tabs').evaluate((nav) => {
            const area = nav.getBoundingClientRect();
            return [...nav.querySelectorAll('.view-tab')].every((tab) => {
              const rect = tab.getBoundingClientRect(); return rect.left >= area.left - 1 && rect.right <= area.right + 1;
            });
          });
          assert.equal(visible, true);
        });
        for (const view of ['spectrum', 'peaks', 'images', 'profiles', '3d', 'qc', 'compare', 'system']) {
          const name = `layout-${width}-${lang}-${view}`;
          try {
            await check(`${width}px ${lang} ${view}: visible view stays within document`, async () => {
              await selectView(page, view);
              if (view === '3d') await page.waitForFunction(() => /体数据已就绪|Volume data ready/.test(document.querySelector('.vol-status')?.textContent || '')
                && document.querySelector('.vol-render-status')?.hidden, null, { timeout: config.timeout });
              if (view === 'images') {
                await page.waitForFunction(() => /px/.test(document.querySelector('.img-info')?.textContent || ''), null, { timeout: config.timeout });
                assert.equal(await page.locator('.img-box .img-empty').count(), 0);
              }
              if (view === 'system') {
                await page.locator('.sys-caps tbody tr').first().waitFor();
                await page.locator('.sys-plugins tbody tr').first().waitFor();
                assert.deepEqual(await page.locator('.sys-caps th').allTextContents(), lang === 'zh'
                  ? ['阶段', '能力', '状态', '实现模块'] : ['Stage', 'Capability', 'Status', 'Module']);
                assert.match(await page.locator('.sys-caps').innerText(), lang === 'zh' ? /PHI RAW 读取与元数据提取.*已验证/s : /PHI RAW reader and metadata extraction.*Verified/s);
                assert.equal(await page.locator('.sys-plugins th').last().textContent(), lang === 'zh' ? '诊断原文' : 'Diagnostic (original)');
              }
              if (view === 'profiles') {
                await page.locator('.curve-table-wrap tbody tr').first().waitFor();
                assert.equal(await page.locator('.curve-table-wrap tbody tr').count(), 3);
                assert.equal(await page.locator('.rate-input').inputValue(), '0.2');
                assert.equal(await page.locator('.ctl-log').isChecked(), false);
                assert.match(await page.locator('.hint-strip').innerText(), lang === 'zh' ? /滚轮缩放.*双击复位/s : /Scroll to zoom.*double-click to reset/s);
              }
              if (width === 390 && ['peaks', 'qc', 'system'].includes(view)) {
                const science = await apiGet(page, '/api/peaks');
                await tableColumnAccess(page, view === 'peaks' ? '.peaks-table-wrap' : view === 'qc' ? '.qc-table-scroll' : '.sys-caps');
                assert.deepEqual(await apiGet(page, '/api/peaks'), science, 'column navigation preserves all scientific records');
              }
              const state = await layoutEvidence(page);
              evidence.push({ name, ...state });
              assert.ok(state.documentWidth <= width + 1, `document width ${state.documentWidth} > ${width}`);
              assert.ok(state.canvases.every((canvas) => canvas.width >= 20 && canvas.height >= 20), JSON.stringify(state.canvases));
              await screenshot(context, name);
            });
          } catch { await screenshot(context, `${name}-failure`).catch(() => {}); }
        }
        await check(`${width}px ${lang} open and calibration dialogs fit`, async () => {
          await page.locator('#btn-open').click();
          await page.locator('.open-path').waitFor();
          assert.ok((await layoutEvidence(page)).documentWidth <= width + 1);
          await screenshot(context, `layout-${width}-${lang}-open`);
          await page.keyboard.press('Escape');
          await selectView(page, 'spectrum');
          await page.locator('#btn-calibration').click();
          await page.locator('.cal-rows tr').first().waitFor();
          assert.ok((await layoutEvidence(page)).documentWidth <= width + 1);
          await screenshot(context, `layout-${width}-${lang}-calibration`);
          if (width === 390) {
            const science = await apiGet(page, '/api/peaks');
            await tableColumnAccess(page, '.cal-table-scroll');
            assert.deepEqual(await apiGet(page, '/api/peaks'), science);
          }
          await page.locator('[data-cal-close]').click();
        }).catch(async () => { await page.keyboard.press('Escape'); });
      }
    }
    await check('320px English navigation exposes all eight tabs without horizontal scrolling', async () => {
      await page.setViewportSize({ width: 320, height: 844 }); await setLanguage(page, 'en');
      const dimensions = await page.locator('#view-tabs').evaluate((el) => ({ client: el.clientWidth, scroll: el.scrollWidth }));
      assert.ok(dimensions.scroll <= dimensions.client + 1, JSON.stringify(dimensions));
      assert.equal(await page.locator('#view-tabs [role="tab"]').count(), 8);
      await screenshot(context, 'layout-320-en-navigation');
    });
  } finally {
    writeFileSync(join(config.outputDir, 'layout-metrics.json'), `${JSON.stringify(evidence, null, 2)}\n`);
    await page.setViewportSize({ width: 1440, height: 900 });
    await setLanguage(page, 'zh');
  }
}

export async function interactions(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.raw);
  await check('peak sorting is numerical, deselection is visible, double-click opens spectrum', async () => {
    await page.locator('th[data-sort="mass"]').click();
    await page.locator('th[data-sort="mass"]').click();
    const masses = await page.locator('.peaks-table-wrap tbody tr').evaluateAll((rows) => rows.map((row) => Number(row.cells[0].textContent)));
    assert.ok(masses.every((mass, index) => Number.isFinite(mass) && (!index || mass >= masses[index - 1])));
    await page.locator('.peaks-table-wrap tbody tr').first().click();
    assert.equal(await page.locator('.peaks-table-wrap tbody tr.sel').count(), 1);
    await page.locator('.peaks-table-wrap tbody tr').first().click();
    assert.equal(await page.locator('.peaks-table-wrap tbody tr.sel').count(), 0);
    await page.locator('.peaks-table-wrap tbody tr').first().dblclick();
    await page.locator('.dataset-kv').waitFor();
    const selection = await page.evaluate(async () => {
      const { store } = await import('/js/store.js');
      return { primary: store.selectedPeak?.mass, selected: store.selectedPeaks.map((peak) => peak.mass) };
    });
    assert.ok(selection.primary !== null && selection.primary !== undefined);
    assert.deepEqual(selection.selected, [selection.primary]);
    await page.waitForFunction(() => {
      const canvas = document.querySelector('.chart-box canvas');
      const bytes = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
      let warm = 0;
      for (let index = 0; index < bytes.length; index += 4) {
        if (bytes[index] > bytes[index + 1] + 30 && bytes[index] > bytes[index + 2] + 30) warm += 1;
      }
      return warm > 20;
    });
    await screenshot(context, 'interaction-dblclick-selection');
  });
  await check('spectrum wheel, pan, log, marks and Reset preserve the dataset total', async () => {
    const canvas = page.locator('.chart-box canvas');
    const fullRange = await canvas.getAttribute('data-x-range');
    const total = await page.locator('#status-total').textContent();
    const box = await canvas.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.wheel(0, -450);
    await page.waitForFunction((range) => document.querySelector('.chart-box canvas')?.getAttribute('data-x-range') !== range, fullRange);
    const zoomed = await canvas.getAttribute('data-x-range');
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 60, box.y + box.height / 2, { steps: 5 });
    await page.mouse.up();
    assert.notEqual(await canvas.getAttribute('data-x-range'), zoomed);
    await page.locator('.ctl-log').check();
    await page.locator('.ctl-marks').uncheck();
    assert.ok(await canvasHasPixels(page, '.chart-box canvas'));
    await page.locator('.ctl-reset').click();
    assert.equal(await canvas.getAttribute('data-x-range'), fullRange);
    assert.equal(await page.locator('#status-total').textContent(), total);
    await screenshot(context, 'interaction-spectrum-reset-log');
  });
  await check('selected peak sends its integration bounds and TIC can replace the ion image', async () => {
    await selectView(page, 'peaks');
    const row = page.locator('.peaks-table-wrap tbody tr').nth(2);
    const selectedMass = Number(await row.locator('td').first().textContent());
    await row.click();
    const annotation = await apiGet(page, '/api/peaks');
    const peak = annotation.peaks.find((p) => Math.abs(p.mass - selectedMass) < 0.00006);
    assert.ok(peak);
    const dataset = await apiGet(page, '/api/dataset');
    const half = Math.max(1.5 * (peak.fwhm_da || 0), 0.005);
    const apex = peak.apex_mass || peak.mass;
    const expected = peak.lo_mass != null && peak.hi_mass != null && peak.hi_mass > peak.lo_mass
      ? [peak.lo_mass, peak.hi_mass] : [apex - half, apex + half];
    const projections = [];
    async function captureImage(action, tic = false) {
      const raw = dataset.raw_image_supported === true;
      const pending = page.waitForResponse((response) => new URL(response.url()).pathname === (raw ? '/api/images' : '/api/ion-image')
        && response.request().method() === (raw ? 'POST' : 'GET'), { timeout: config.timeout });
      const [response] = await Promise.all([pending, action()]);
      assert.ok(response.ok());
      if (!raw) {
        const query = new URL(response.url()).searchParams;
        if (tic) assert.equal(query.get('mode'), 'tic');
        else {
          assert.ok(Math.abs(Number(query.get('lo')) - expected[0]) < 1e-9);
          assert.ok(Math.abs(Number(query.get('hi')) - expected[1]) < 1e-9);
        }
        const payload = await response.json();
        assert.equal(payload.width * payload.height, payload.counts.length);
        assert.equal(payload.counts.reduce((sum, value) => sum + value, 0), payload.stats.sum);
        projections.push({ route: '/api/ion-image', mode: tic ? 'tic' : 'window', query: Object.fromEntries(query), stats: payload.stats });
        return payload;
      }
      const request = response.request().postDataJSON();
      assert.equal(request.generation, dataset.generation);
      assert.equal(request.include_tic, tic);
      assert.equal(request.windows.length, tic ? 0 : 1);
      if (!tic) {
        assert.ok(Math.abs(request.windows[0].lo - expected[0]) < 1e-9);
        assert.ok(Math.abs(request.windows[0].hi - expected[1]) < 1e-9);
      }
      const submitted = await response.json();
      assert.ok(submitted.job_id);
      const job = await waitForApi(page, `/api/jobs/${submitted.job_id}`,
        (value) => ['succeeded', 'failed', 'cancelled'].includes(value.status), config.timeout);
      assert.equal(job.status, 'succeeded', JSON.stringify(job));
      const result = await apiGet(page, `/api/images/${job.result.result_id}`);
      assert.equal(result.result_id, job.result.result_id);
      assert.equal(result.generation, dataset.generation);
      assert.equal(result.provenance.sampled, false);
      assert.equal(result.provenance.aggregation, 'sum');
      assert.equal(result.provenance.n_cycles, dataset.n_cycles);
      const payload = tic ? result.tic : result.images[request.windows[0].label];
      assert.equal(payload.integration_method, 'inclusive_raw_event_mass_bounds');
      assert.equal(payload.width * payload.height, payload.counts.length);
      assert.ok(payload.counts.every((value) => Number.isSafeInteger(value) && value >= 0));
      assert.equal(payload.counts.reduce((sum, value) => sum + value, 0), payload.stats.sum);
      assert.equal(payload.counts_by_cycle.length, dataset.n_cycles);
      assert.equal(payload.counts_by_cycle.reduce((sum, value) => sum + value, 0), payload.raw_selected_counts);
      assert.ok(Number.isSafeInteger(payload.invalid_spatial_events) && payload.invalid_spatial_events >= 0);
      assert.equal(payload.stats.sum + payload.invalid_spatial_events, payload.raw_selected_counts);
      if (tic) assert.equal(payload.raw_selected_counts, annotation.total_counts);
      else {
        assert.deepEqual(result.provenance.integration.display_windows[request.windows[0].label], expected);
        assert.deepEqual(payload.source_window, result.provenance.integration.source_windows[request.windows[0].label]);
      }
      projections.push({ route: '/api/images', request, result_id: result.result_id, provenance: result.provenance,
        integration_method: payload.integration_method, source_window: payload.source_window, stats: payload.stats,
        raw_selected_counts: payload.raw_selected_counts, invalid_spatial_events: payload.invalid_spatial_events,
        counts_by_cycle: payload.counts_by_cycle });
      return payload;
    }
    const ion = await captureImage(() => page.locator('.act-image').click());
    assert.ok(ion.stats.sum > 0);
    await page.waitForFunction(() => Boolean(document.querySelector('.img-label')?.textContent.trim())
      && !document.querySelector('.img-empty') && !document.querySelector('.img-loading'));
    await page.locator('.sel-cmap').selectOption('viridis');
    const tic = await captureImage(() => page.locator('.btn-tic').click(), true);
    await page.waitForFunction(() => document.querySelector('.img-label')?.textContent === 'TIC');
    assert.ok(tic.stats.sum > 0 && tic.width * tic.height === tic.counts.length);
    writeFileSync(join(config.outputDir, 'interaction-image-window.json'), `${JSON.stringify({ dataset, expected, projections }, null, 2)}\n`);
    await screenshot(context, 'interaction-tic-viridis');
  });
  await loadDataset(context, config.depthRaw);
  await check('quick depth window changes replace same-label results and clear remains cleared', async () => {
    await selectView(page, 'profiles');
    const payloads = [];
    for (const half of [0.25, 0.5]) {
      await page.locator('.quick-mass').fill('69');
      await page.locator('.quick-half').fill(String(half));
      await page.locator('.btn-add').click();
      const payload = await waitForApi(page, '/api/depth/window-curves',
        (value) => Object.values(value.windows || {}).some((bounds) => bounds[0] === 69 - half && bounds[1] === 69 + half), config.timeout);
      payloads.push(payload);
      await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length === 1);
    }
    const narrow = Object.values(payloads[0].curves)[0];
    const wider = Object.values(payloads[1].curves)[0];
    assert.equal(wider.length, narrow.length);
    assert.ok(wider.every((count, index) => count >= narrow[index]));
    assert.equal(await page.locator('.curve-table-wrap tbody tr').count(), 1);
    await screenshot(context, 'interaction-depth-window-replaced');
    await page.locator('.btn-clear').click();
    await selectView(page, 'qc'); await selectView(page, 'profiles');
    assert.equal(await page.locator('.curve-table-wrap tbody tr').count(), 0);
    writeFileSync(join(config.outputDir, 'depth-window-replacement.json'), JSON.stringify(payloads, null, 2));
  });
  await check('3D camera orbit changes presentation while retaining voxel data', async () => {
    await selectView(page, '3d');
    await page.waitForFunction(() => /体数据已就绪|Volume data ready/.test(document.querySelector('.vol-status')?.textContent || '')
      && document.querySelector('.vol-render-status')?.hidden, null, { timeout: config.timeout });
    const payload = await apiGet(page, '/api/volume-payload');
    const canvas = page.locator('.vol-box canvas');
    const before = await canvas.screenshot();
    const box = await canvas.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2 + 100, box.y + box.height / 2 + 30, { steps: 8 });
    await page.mouse.up();
    await page.mouse.wheel(0, -150);
    assert.notDeepEqual(await canvas.screenshot(), before);
    assert.deepEqual(await apiGet(page, '/api/volume-payload'), payload);
    await screenshot(context, 'interaction-volume-camera');
  });
}

export async function llm(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.depthRaw);
  const before = await apiGet(page, '/api/peaks');
  const status = await apiGet(page, '/api/llm/status');
  writeFileSync(join(config.outputDir, 'llm-availability.json'), JSON.stringify(status, null, 2));
  if (config.llmMode === 'offline') {
    await check('LLM offline guidance does not alter deterministic results (injected availability)', async () => {
      const route = (request) => request.fulfill({ json: { server_running: false, models: [], model: null } });
      await page.route('**/api/llm/status', route);
      try {
        await selectView(page, 'peaks');
        await page.locator('.btn-llm').click();
        await page.locator('.toast.error').first().waitFor();
        const message = await page.locator('.toast.error').first().textContent();
        assert.match(message, /LM Studio|LLM/i);
        assert.equal(await page.locator('.llm-desc').count(), 0);
        assert.deepEqual(await apiGet(page, '/api/peaks'), before);
        await page.screenshot({ path: join(config.outputDir, 'llm-offline-guidance.png'), fullPage: true });
      } finally { await page.unroute('**/api/llm/status', route); }
    });
    return;
  }
  await check('live local LLM returns advisory species without changing annotation', async () => {
    assert.ok(status.server_running && status.model, 'configured real LLM must be running for --llm-mode live');
    await selectView(page, 'peaks');
    await page.locator('.btn-llm').click();
    await page.locator('.llm-desc').fill('Positive nanoTOF depth profile integration audit. Known test species include C, O, Na, Al, Si, K and Ga. Suggest a short list of plausible atomic ions.');
    const pending = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/llm/suggest');
    const [response] = await Promise.all([pending, page.locator('.llm-go').click()]);
    const { job_id: id } = await response.json();
    writeFileSync(join(config.outputDir, 'llm-submission.json'), JSON.stringify({ id, status, submitted: new Date().toISOString() }, null, 2));
    const job = await waitForApi(page, `/api/jobs/${id}`,
      (value) => ['succeeded', 'failed', 'cancelled'].includes(value.status), config.timeout, 500);
    writeFileSync(join(config.outputDir, 'llm-live-result.json'), JSON.stringify(job, null, 2));
    assert.equal(job.status, 'succeeded', job.error || JSON.stringify(job.result));
    await page.waitForFunction(() => document.querySelectorAll('.llm-result tbody tr').length > 0, null, { timeout: config.timeout });
    assert.ok(job.result.species.some((species) => Number.isFinite(species.verified_mz)));
    assert.deepEqual(await apiGet(page, '/api/peaks'), before);
    await screenshot(context, 'llm-live-advisory');
    await page.setViewportSize({ width: 390, height: 844 });
    assert.ok((await layoutEvidence(page)).documentWidth <= 391);
    await screenshot(context, 'llm-live-advisory-390');
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.locator('.llm-apply-depth').click();
    await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length > 0, null, { timeout: config.timeout });
    await screenshot(context, 'llm-live-depth-curves');
  });
}

export async function llm_failure(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.depthRaw);
  const original = await apiGet(page, '/api/peaks');
  const status = await apiGet(page, '/api/llm/status');
  assert.equal(status.model, 'e2e-controlled-llm', 'Use controlled_llm_server.py for this failure-injection case');
  const jobs = [];
  for (const lang of ['en', 'zh']) {
    await check(`${lang} empty model output fails clearly and retry succeeds (controlled HTTP LLM service)`, async () => {
      await setLanguage(page, lang);
      await selectView(page, 'peaks');
      await page.locator('.btn-llm').click();
      const description = 'Controlled HTTP LLM failure and retry integration check: carbon and silicon reference.';
      await page.locator('.llm-desc').fill(description);
      for (const expected of ['failed', 'succeeded']) {
        const pending = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/llm/suggest');
        const [response] = await Promise.all([pending, page.locator('.llm-go').click()]);
        const { job_id: id } = await response.json();
        const job = await waitForApi(page, `/api/jobs/${id}`,
          (value) => ['succeeded', 'failed', 'cancelled'].includes(value.status), config.timeout);
        jobs.push(job);
        writeFileSync(join(config.outputDir, 'llm-controlled-jobs.json'), JSON.stringify(jobs, null, 2));
        assert.equal(job.status, expected, JSON.stringify(job));
        await page.waitForFunction(() => document.querySelector('.llm-go')?.disabled === false);
        assert.equal(await page.locator('.llm-desc').inputValue(), description);
        if (expected === 'failed') {
          assert.match(job.error, /No species suggestions were returned.*retry/i);
          assert.match(await page.locator('.llm-result').textContent(), lang === 'en' ? /retry/i : /重试/);
          assert.equal(await page.locator('.llm-result tbody tr').count(), 0);
          await screenshot(context, `llm-empty-${lang}-failure`);
        } else {
          await page.waitForFunction(() => document.querySelectorAll('.llm-result tbody tr').length === 2);
          assert.ok(job.result.species.every((species) => Number.isFinite(species.verified_mz)));
          await screenshot(context, `llm-empty-${lang}-retry-success`);
        }
        assert.deepEqual(await apiGet(page, '/api/peaks'), original);
      }
      await page.locator('[data-close]').click();
    });
  }
}

export async function llm_actions(context) {
  const { page, config, check } = context;
  await loadDataset(context, config.depthRaw);
  const original = await apiGet(page, '/api/peaks');
  const status = await apiGet(page, '/api/llm/status');
  assert.ok(status.server_running && status.model, 'LLM action audit requires a real configured model');
  const jobs = [];
  for (const action of config.llmAction === 'both' ? ['locate', 'match'] : [config.llmAction]) {
    await check(`390px live LLM table scroll exposes ${action} and its action works`, async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      await selectView(page, 'peaks');
      await page.locator('.btn-llm').click();
      await page.locator('.llm-desc').fill('Positive SIMS carbon and silicon reference. Suggest exactly two simple atomic ions: C+ and Si+. Keep each reason under eight words.');
      const pending = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/llm/suggest');
      const [response] = await Promise.all([pending, page.locator('.llm-go').click()]);
      const { job_id: id } = await response.json();
      const job = await waitForApi(page, `/api/jobs/${id}`,
        (value) => ['succeeded', 'failed', 'cancelled'].includes(value.status), config.timeout, 500);
      jobs.push(job);
      writeFileSync(join(config.outputDir, 'llm-live-actions.json'), JSON.stringify(jobs, null, 2));
      assert.equal(job.status, 'succeeded', job.error || 'live generation failed');
      const index = job.result.species.findIndex((species) => Number.isFinite(species.verified_mz)
        && original.peaks.some((peak) => Math.abs(peak.mass - species.verified_mz) <= 0.35));
      assert.ok(index >= 0, 'real advisor must return at least one fixture peak candidate');
      const species = job.result.species[index];
      const button = page.locator(`.llm-${action}`).nth(index);
      await button.waitFor();
      const scroll = page.locator('.modal-body');
      const box = await scroll.boundingBox();
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
      await page.mouse.wheel(1500, 0);
      await page.waitForFunction(() => {
        const body = document.querySelector('.modal-body');
        return body.scrollWidth <= body.clientWidth + 1 || body.scrollLeft > 0;
      });
      await button.scrollIntoViewIfNeeded();
      const rect = await button.boundingBox();
      assert.ok(rect.x >= 0 && rect.x + rect.width <= 391, `action remains clipped: ${JSON.stringify(rect)}`);
      await screenshot(context, `llm-390-scrolled-${action}`);
      await button.click();
      if (action === 'locate') {
        await page.locator('.chart-box canvas').waitFor();
        const fullRange = (await apiGet(page, '/api/spectrum')).full_range;
        await page.waitForFunction(({ mass, fullSpan }) => {
          const range = document.querySelector('.chart-box canvas')?.getAttribute('data-x-range');
          const [lo, hi] = (range || '').split(',').map(Number);
          return lo < mass && mass < hi && hi - lo < fullSpan * 0.12;
        }, { mass: species.verified_mz, fullSpan: fullRange[1] - fullRange[0] });
        await screenshot(context, 'llm-390-located-spectrum');
      } else {
        const expected = original.peaks.filter((peak) => Math.abs(peak.mass - species.verified_mz) <= 0.35)
          .sort((a, b) => Math.abs(a.mass - species.verified_mz) - Math.abs(b.mass - species.verified_mz) || b.intensity - a.intensity)[0];
        await page.locator('.peaks-table-wrap tbody tr.sel').waitFor();
        const selected = await page.evaluate(async () => {
          const { store } = await import('/js/store.js');
          return { primary: store.selectedPeak?.mass, selected: store.selectedPeaks.map((peak) => peak.mass) };
        });
        assert.deepEqual(selected, { primary: expected.mass, selected: [expected.mass] });
        await screenshot(context, 'llm-390-matched-peak');
        await page.locator('.peaks-table-wrap tbody tr.sel').click();
        assert.equal(await page.locator('.peaks-table-wrap tbody tr.sel').count(), 0);
      }
      assert.deepEqual(await apiGet(page, '/api/peaks'), original);
    });
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

export async function formats(context) {
  const { page, config, check } = context;
  assert.ok(config.formatDir, '--format-dir is required for the opt-in format audit');
  const manifest = JSON.parse(readFileSync(join(config.formatDir, 'manifest.json'), 'utf8'));
  // Format entries intentionally carry explicit expectations, supplied by the
  // fixture generator's real reader/API check, rather than extension guesses.
  const fixtures = Array.isArray(manifest.fixtures) ? manifest.fixtures
    : Object.entries(manifest.fixtures).map(([format, fixture]) => ({ format, web_supported: fixture.expected_web_open === 'succeeded', ...fixture }));
  await check('format browser advertises exactly the supported spectrum readers', async () => {
    const listing = await apiGet(page, `/api/fs?path=${encodeURIComponent(config.formatDir)}`);
    for (const fixture of fixtures) {
      const entry = listing.files.find((file) => file.path === fixture.path);
      assert.ok(entry, fixture.path);
      assert.equal(entry.supported, fixture.web_supported, `${fixture.format} supported flag`);
    }
  });
  for (const fixture of fixtures) {
    await check(`${fixture.format} open matches declared Web support`, async () => {
      const before = await apiGet(page, '/api/dataset');
      await selectView(page, 'spectrum');
      await openPath(page, fixture.path);
      if (fixture.web_supported) {
        await waitForApi(page, '/api/dataset', (dataset) => dataset?.source_path === fixture.path, config.timeout);
        await idle(page, config.timeout);
        const spectrum = await apiGet(page, '/api/spectrum');
        assert.ok(spectrum.mass.length > 0);
        if (fixture.expected_total !== undefined) assert.equal(spectrum.intensity.reduce((sum, count) => sum + count, 0), fixture.expected_total);
        assert.ok(await page.locator('#btn-report').isDisabled());
        assert.ok(await page.locator('#btn-calibration').isDisabled());
        await selectView(page, 'images');
        await page.waitForFunction(() => document.querySelector('.img-label')?.textContent === 'TIC');
        const tic = await apiGet(page, '/api/ion-image?mode=tic');
        if (fixture.expected_total !== undefined) assert.equal(tic.stats.sum, fixture.expected_total);
        await screenshot(context, `format-${fixture.format}`);
      } else {
        await page.locator('.toast.error').first().waitFor();
        await idle(page, config.timeout);
        assert.deepEqual(await apiGet(page, '/api/dataset'), before);
        await page.screenshot({ path: join(config.outputDir, `format-${fixture.format}-unsupported.png`), fullPage: true });
      }
    });
  }
  writeFileSync(join(config.outputDir, 'format-inputs.json'), JSON.stringify(manifest, null, 2));
}
