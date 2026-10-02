/* Opt-in, read-only RAW acceptance: a dedicated server, six real analysis
 * journeys and one deliberately unsupported legacy file. Never targets the
 * user's running service. Run: node scripts/web_e2e/researcher_samples.mjs
 * --output-dir .validation/<run>/browser_samples [--samples 008,009,...]
 * [--manifest selected-samples.json]. --validate-only performs no analysis. */
import assert from 'node:assert/strict';
import { createReadStream, mkdirSync, openSync, closeSync, writeFileSync, readFileSync, existsSync, statSync, realpathSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { basename, dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { apiGet, canvasHasPixels, loadDataset, selectView } from './helpers.mjs';

const repo = fileURLToPath(new URL('../../', import.meta.url));
const defaultSamples = [
  ['008', '008_TOF_Pos_Sample_led-Sapphire.raw', true, 26.9815],
  ['009', '009_TOF_Pos_Sample_led-Sapphire.raw', false, 26.9815],
  ['003', 'data/20240814/TEST_003_Neg_#SiO2.raw', false],
  ['005', 'data/20240814/TEST_005_Pos_#Cu.raw', false],
  ['006', 'data/20260612/006_Pos_6_#344.raw', true],
  ['007', 'data/20260612/007_Neg_6_#344.raw', true],
  ['legacy', 'Examp.raw', false, null, true],
].map(([id, relative, depth, targetMass, unsupported = false]) => ({
  id, path: join(repo, 'Examples', relative), depth, ...(targetMass ? { targetMass } : {}), unsupported,
}));
let output = resolve(repo, '.validation/researcher_samples'), requested = null, manifestPath = null, validateOnly = false;
const supplied = new Set();
for (let i = 2; i < process.argv.length; i++) {
  const option = process.argv[i];
  assert.ok(!supplied.has(option), `Duplicate option ${option}`); supplied.add(option);
  if (option === '--validate-only') { validateOnly = true; continue; }
  assert.ok(['--output-dir', '--samples', '--manifest'].includes(option), `Unknown option ${option}`);
  const value = process.argv[++i];
  assert.ok(value && !value.startsWith('--'), `Missing value for ${option}`);
  if (option === '--output-dir') output = resolve(value);
  else if (option === '--manifest') manifestPath = resolve(value);
  else requested = value.split(',').map((id) => id.trim());
}
function validatedSamples(input, pathBase) {
  assert.ok(Array.isArray(input) && input.length > 0 && input.length <= 100, 'Manifest samples must contain 1–100 explicit entries');
  const ids = new Set(), paths = new Set();
  return input.map((sample) => {
    assert.ok(sample && typeof sample === 'object' && !Array.isArray(sample), 'Each sample must be an object');
    assert.ok(Object.keys(sample).every((key) => ['id', 'path', 'depth', 'targetMass', 'unsupported'].includes(key)), 'Unknown sample field');
    assert.ok(typeof sample.id === 'string' && /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(sample.id), 'Sample id must be a safe 1–64 character name');
    const idIdentity = sample.id.toLowerCase();
    assert.ok(!ids.has(idIdentity), `Duplicate sample id ${sample.id}`); ids.add(idIdentity);
    assert.ok(typeof sample.path === 'string' && sample.path.trim() && !sample.path.includes('\0'), `Sample ${sample.id} needs a RAW file path`);
    const path = resolve(pathBase, sample.path);
    assert.equal(extname(path).toLowerCase(), '.raw', `Sample ${sample.id} must name a .raw file`);
    assert.ok(existsSync(path) && statSync(path).isFile(), `RAW file does not exist: ${path}`);
    const identity = realpathSync(path).toLowerCase();
    assert.ok(!paths.has(identity), `Duplicate RAW file ${path}`); paths.add(identity);
    assert.equal(typeof sample.depth, 'boolean', `Sample ${sample.id} requires a boolean depth value`);
    assert.ok(sample.unsupported === undefined || typeof sample.unsupported === 'boolean', `Sample ${sample.id} unsupported must be boolean`);
    assert.ok(sample.targetMass === undefined || (typeof sample.targetMass === 'number' && Number.isFinite(sample.targetMass) && sample.targetMass > 0), `Sample ${sample.id} targetMass must be positive and finite`);
    return { ...sample, path, unsupported: sample.unsupported ?? false };
  });
}
let manifest = null;
if (manifestPath) {
  manifest = JSON.parse(readFileSync(manifestPath, 'utf8'));
  assert.ok(manifest && typeof manifest === 'object' && !Array.isArray(manifest), 'Manifest must be an object');
  assert.ok(Object.keys(manifest).every((key) => ['schema', 'samples'].includes(key)), 'Unknown manifest field');
  assert.equal(manifest.schema, 1, 'Manifest schema must be 1');
}
const samples = validatedSamples(manifest ? manifest.samples : defaultSamples, manifestPath ? dirname(manifestPath) : repo);
requested ??= samples.map((sample) => sample.id);
assert.ok(requested.length && requested.every((id) => samples.some((sample) => sample.id === id)), 'Unknown or empty sample ID');
assert.equal(new Set(requested).size, requested.length, 'Duplicate requested sample ID');
const selectedSamples = samples.filter((sample) => requested.includes(sample.id));
assert.ok(!existsSync(join(output, 'results.json')), `Refusing to overwrite prior evidence: ${join(output, 'results.json')}`);
if (validateOnly) {
  console.log(JSON.stringify({ schema: 1, manifestPath, outputDir: output, samples: selectedSamples }, null, 2));
  process.exit(0);
}
mkdirSync(output, { recursive: true });
const evidence = { started: new Date().toISOString(), manifestPath,
  manifestSha256: manifestPath ? createHash('sha256').update(readFileSync(manifestPath)).digest('hex') : null,
  selectedSamples, samples: [], pageErrors: [], failedRequests: [], httpErrors: [] };
const save = () => writeFileSync(join(output, 'results.json'), `${JSON.stringify(evidence, null, 2)}\n`);
const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
async function fileHash(path) {
  const digest = createHash('sha256'); let bytes = 0;
  for await (const chunk of createReadStream(path)) { digest.update(chunk); bytes += chunk.length; }
  return { path, bytes, sha256: digest.digest('hex') };
}
evidence.inputsBefore = await Promise.all(selectedSamples.map((sample) => fileHash(sample.path)));
const socket = createServer();
await new Promise((done) => socket.listen(0, '127.0.0.1', done));
const port = socket.address().port;
await new Promise((done) => socket.close(done));
assert.notEqual(port, 8765);
const baseURL = `http://127.0.0.1:${port}`;
evidence.baseURL = baseURL;
const stdout = openSync(join(output, 'server.stdout.log'), 'w'), stderr = openSync(join(output, 'server.stderr.log'), 'w');
const server = spawn(join(repo, '.venv/Scripts/python.exe'), ['-m', 'tof_sims_studio', 'serve', '--host', '127.0.0.1', '--port', String(port), '--no-browser'], {
  cwd: repo, windowsHide: true, env: { ...process.env, NUMBA_DISABLE_JIT: '1' }, stdio: ['ignore', stdout, stderr],
});
closeSync(stdout); closeSync(stderr); evidence.serverPid = server.pid;
let browser, context, page, current;
const pendingResponses = new Set(), capturedImages = new Map();
const config = { timeout: 300000, outputDir: output };
async function check(name, action) {
  const item = { name, started: new Date().toISOString() }, start = Date.now();
  current.checks.push(item); save();
  try { item.result = await action(); item.passed = true; }
  catch (error) { item.passed = false; item.error = error.stack; process.exitCode = 1; }
  finally { item.duration_ms = Date.now() - start; save(); console.log(`${item.passed ? 'PASS' : 'FAIL'} ${current.id}: ${name} (${item.duration_ms}ms)`); }
  return item.passed;
}
async function canvasShot(name, selector) {
  // Locator screenshots include anything painted over the canvas. A fading
  // completion toast must not impersonate a scientific pixel change (or break
  // an expected gamma-invariant frame). Wait for it; do not mask source pixels.
  await page.waitForFunction(() => !document.querySelector('#toast-root .toast'), null, { timeout: 10000 });
  const path = join(output, `${current.id}-${name}.png`);
  const bytes = await page.locator(selector).screenshot({ path, animations: 'disabled' });
  return { path, sha256: sha(bytes) };
}
async function imageReady(label) {
  await page.waitForFunction((expected) => {
    const label = document.querySelector('.img-label')?.textContent || '';
    return Boolean(label.trim()) && (!expected || label === expected)
      && !document.querySelector('.img-empty') && !document.querySelector('.img-loading');
  }, label || null, { timeout: config.timeout });
  await Promise.all([...pendingResponses]);
  assert.ok(await canvasHasPixels(page, '.img-box canvas'));
}
async function choosePeak(peak) {
  const id = String(peak.peak_id ?? peak.mass);
  const row = page.locator('.peaks-table-wrap tbody tr').filter({ has: page.locator('.peak-select') });
  const index = await row.evaluateAll((rows, id) => rows.findIndex((item) => item.dataset.peakId === id), id);
  assert.ok(index >= 0, `Peak ${peak.mass} is visible in the real table`);
  await row.nth(index).locator('.peak-select').check();
}
function exactRawProjection(payload) {
  assert.ok(payload, 'A scientific RAW image payload must be captured');
  assert.equal(payload.integration_method, 'inclusive_raw_event_mass_bounds', 'Original RAW images must integrate events in the requested mass window, not intersect coarse histogram bins');
  assert.equal(payload.provenance?.sampled, false);
  assert.equal(payload.provenance?.aggregation, 'sum');
  assert.equal(payload.provenance?.n_cycles, current.dataset.n_cycles);
  assert.equal(payload.counts_by_cycle?.length, current.dataset.n_cycles);
  const sum = payload.counts.reduce((total, value) => total + value, 0);
  const selected = payload.counts_by_cycle.reduce((total, value) => total + value, 0);
  assert.equal(sum, payload.stats.sum);
  assert.equal(selected, payload.raw_selected_counts);
  assert.ok(Number.isSafeInteger(payload.invalid_spatial_events) && payload.invalid_spatial_events >= 0);
  assert.equal(sum + payload.invalid_spatial_events, selected,
    'Image counts plus explicitly excluded spatial events must equal the complete selected RAW counts');
  return { integrationMethod: payload.integration_method, sourceWindow: payload.source_window,
    rawSelectedCounts: selected, imageCounts: sum, invalidSpatialEvents: payload.invalid_spatial_events,
    cycles: payload.counts_by_cycle.length };
}
async function roiCheck(expectedChannels) {
  const choices = await page.locator('.rgb-rows select').evaluateAll((nodes) => nodes.map((node) => ({ channel: node.dataset.ch, mass: Number(node.value), label: node.selectedOptions[0]?.textContent })));
  assert.equal(choices.length, 3);
  const activeChoices = choices.filter((choice) => choice.mass > 0);
  assert.equal(activeChoices.length, expectedChannels, 'RGB must expose exactly the selected real ions, excluding empty placeholder channels');
  await Promise.all([...pendingResponses]);
  const available = [...capturedImages.values()];
  const channels = activeChoices.map((choice) => {
    const payload = available.findLast((image) => Number.isFinite(image.mass) && Math.abs(image.mass - choice.mass) < 0.02)
      || available.findLast((image) => choice.label?.startsWith(`${image.label} ·`));
    assert.ok(payload, `Captured actual payload for ${choice.channel} ${choice.label}`);
    exactRawProjection(payload);
    return { ...choice, payload };
  });
  const { width, height } = channels[0].payload;
  const box = await page.locator('.img-box canvas').boundingBox();
  const scale = Math.min((box.width - 58) / width, (box.height - 12) / height);
  await page.mouse.move(box.x + 8 + width * scale * 0.25, box.y + 8 + height * scale * 0.25);
  await page.mouse.down();
  await page.mouse.move(box.x + 8 + width * scale * 0.65, box.y + 8 + height * scale * 0.65, { steps: 12 });
  await page.mouse.up();
  await page.locator('.roi-channel').last().waitFor();
  assert.equal(await page.locator('.roi-channel').count(), expectedChannels);
  const groups = await page.locator('.roi-table tbody').evaluateAll((nodes) => nodes.map((node) => ({
    title: node.querySelector('th')?.textContent,
    rows: [...node.querySelectorAll('tr')].filter((row) => row.cells.length === 2).map((row) => [...row.cells].map((cell) => cell.textContent)),
  })));
  const bounds = groups[0].rows[0][1].match(/\d+/g).map(Number), [x0, y0, x1, y1] = bounds;
  const pixels = (x1 - x0 + 1) * (y1 - y0 + 1), reductions = [];
  assert.equal(Number(groups[0].rows[1][1]), pixels);
  for (const [index, { payload, channel }] of channels.entries()) {
    const values = [];
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) values.push(payload.counts[y * width + x]);
    values.sort((a, b) => a - b);
    const sum = values.reduce((a, b) => a + b, 0), mean = sum / pixels;
    const std = Math.sqrt(values.reduce((total, value) => total + (value - mean) ** 2, 0) / pixels);
    const median = pixels % 2 ? values[(pixels - 1) / 2] : (values[pixels / 2 - 1] + values[pixels / 2]) / 2;
    const expected = [sum.toLocaleString(), mean.toFixed(2), median.toFixed(2), std.toFixed(2), String(values[0]), String(values.at(-1))];
    const displayLabel = payload.provenance ? channels[index].label.split(' · ')[0] : payload.label;
    assert.equal(groups[index + 1].title, `${channel.toUpperCase()} · ${displayLabel}`);
    assert.deepEqual(groups[index + 1].rows.map((row) => row[1]), expected);
    reductions.push({ channel, label: displayLabel, sourceLabel: payload.label, sum, mean, median, std, min: values[0], max: values.at(-1), payload_sha256: sha(JSON.stringify(payload)) });
  }
  return { bounds, pixels, activeChannels: expectedChannels, reductions, screenshot: await canvasShot('rgb-roi', '.img-box canvas') };
}
async function volumeSettled() {
  await page.waitForFunction(() => {
    const data = document.querySelector('.vol-box')?.dataset;
    return data?.phase === 'done' && data.renderPending === 'false' && Number(data.renderedFrames) > 0;
  }, null, { timeout: config.timeout });
  return page.locator('.vol-box').evaluate((node) => ({ ...node.dataset }));
}
async function changedFrame(name, action) {
  await volumeSettled();
  const before = await canvasShot(`${name}-before`, '.vol-box canvas');
  await action(); await volumeSettled();
  const after = await canvasShot(`${name}-after`, '.vol-box canvas');
  assert.notEqual(after.sha256, before.sha256, `${name} must change actual rendered canvas pixels`);
  return { before, after };
}
async function volumeChecks(primary) {
  await selectView(page, 'peaks');
  while (await page.locator('.peak-select:checked').count()) await page.locator('.peak-select:checked').first().uncheck();
  await choosePeak(primary); await selectView(page, '3d');
  const initial = await volumeSettled(), payload = await apiGet(page, '/api/volume-payload');
  const payloadHash = sha(JSON.stringify(payload));
  assert.ok(payload.shape[0] > 1);
  assert.ok(Number(initial.maxVoxel) > 0);
  const postJobs = [], observe = (request) => {
    if (request.method() === 'POST' && ['/api/volume', '/api/annotate', '/api/images'].includes(new URL(request.url()).pathname)) postJobs.push(request.url());
  };
  page.on('request', observe);
  try {
    const frames = {};
    frames.gamma = await changedFrame('3d-gamma', async () => {
      // Trusted key input changes the slider while it retains focus.
      await page.locator('.vol-gamma').press('End');
    });
    frames.contrast = await changedFrame('3d-contrast', async () => {
      await page.locator('.vol-contrast-max').fill(String(Number(initial.contrastMax) * 2));
    });
    frames.opacity = await changedFrame('3d-opacity', () => page.locator('.vol-opacity').press('Home'));
    await page.locator('.vol-opacity').press('End');
    frames.colormap = await changedFrame('3d-colormap', () => page.locator('.vol-colormap').selectOption('viridis'));
    let binary;
    if (Number(initial.maxVoxel) === 1) {
      assert.equal(Number(initial.contrastMax), 2, 'Binary volume defaults to display headroom for useful gamma');
      await page.locator('.vol-contrast-reset').click();
      const state = await volumeSettled(); assert.equal(Number(state.contrastMax), 1);
      assert.ok((await page.locator('.vol-transfer-note').textContent()).trim());
      assert.equal(await page.locator('.vol-contrast-headroom').isVisible(), true);
      await page.locator('.vol-gamma').press('Home'); await volumeSettled();
      const before = await canvasShot('3d-binary-fullrange-gamma-min', '.vol-box canvas');
      await page.locator('.vol-gamma').press('End'); await volumeSettled();
      const after = await canvasShot('3d-binary-fullrange-gamma-max', '.vol-box canvas');
      assert.equal(after.sha256, before.sha256, 'Gamma mathematically leaves endpoints 0 and 1 unchanged at full count range');
      await page.locator('.vol-contrast-headroom').click();
      assert.equal(Number((await volumeSettled()).contrastMax), 2);
      binary = { fullRangeInvariant: true, before, after, restoredHeadroom: true };
    }
    assert.equal(sha(JSON.stringify(await apiGet(page, '/api/volume-payload'))), payloadHash);
    assert.equal((await volumeSettled()).totalCounts, initial.totalCounts);
    assert.deepEqual(postJobs, [], 'Display-only parameters must not submit RAW recomputation');
    return { shape: payload.shape, initial, payloadHash, frames, binary, rawRecomputationRequests: postJobs };
  } finally { page.off('request', observe); }
}
async function inspectOpenedReport(report, sample) {
  const details = { expectedUrl: new URL(report.report_url, baseURL).href,
    pageErrors: [], httpErrors: [], failedRequests: [] };
  current.reportView = details;
  let reportPage;
  const attach = (opened) => {
    if (opened === page) return;
    opened.on('pageerror', (error) => {
      details.pageErrors.push(error.message);
      evidence.pageErrors.push({ sample: sample.id, page: 'report', error: error.message });
    });
    opened.on('response', (response) => {
      if (response.status() >= 400) details.httpErrors.push({ url: response.url(), status: response.status() });
    });
    opened.on('requestfailed', (request) => details.failedRequests.push({ url: request.url(), error: request.failure()?.errorText }));
  };
  context.on('page', attach);
  try {
    const popup = page.waitForEvent('popup');
    await page.locator('#report-ready').click();
    reportPage = await popup;
    await reportPage.waitForLoadState('domcontentloaded');
    assert.equal(reportPage.url(), details.expectedUrl, 'The visible report link must open the current local report');
    assert.equal(new URL(reportPage.url()).origin, baseURL);
    const text = await reportPage.locator('body').innerText();
    assert.ok(text.length > 100);
    assert.ok(text.includes(basename(sample.path, extname(sample.path))), 'Rendered report identifies its real input sample');
    details.url = reportPage.url(); details.title = await reportPage.title(); details.bodyTextExcerpt = text.slice(0, 20000);
    const images = reportPage.locator('img'), count = await images.count();
    assert.ok(count > 0, 'Analysis report must contain scientific image assets');
    // Walking the images also loads any native lazy images exactly as a reader
    // reaching each plot would, before returning to the first screen.
    for (let index = 0; index < count; index++) await images.nth(index).scrollIntoViewIfNeeded();
    await reportPage.waitForFunction(() => [...document.images].every((image) => image.complete), null, { timeout: 20000 });
    details.images = await reportPage.evaluate(async () => Promise.all([...document.images].map(async (image) => {
      let decodeError = null;
      try { await image.decode(); } catch (error) { decodeError = error.message; }
      const src = image.currentSrc || image.src;
      return { src, alt: image.alt, width: image.naturalWidth, height: image.naturalHeight,
        complete: image.complete, local: new URL(src, location.href).origin === location.origin,
        inline: src.startsWith('data:'), decodeError };
    })));
    assert.ok(details.images.every((image) => (image.local || image.inline) && image.complete && image.width > 0 && image.height > 0 && !image.decodeError),
      `Report images must load and decode from local or inline assets: ${JSON.stringify(details.images)}`);
    // A report can load every image it references while silently omitting its
    // ion maps. Cross-check the published records against actual figure cards.
    const provenanceLink = reportPage.getByRole('link', { name: 'Download ion-image windows, counts and provenance', exact: true });
    assert.equal(await provenanceLink.count(), 1, 'Automatic RAW reports must expose their ion-image evidence');
    const provenanceUrl = new URL(await provenanceLink.getAttribute('href'), details.url);
    assert.equal(provenanceUrl.origin, baseURL);
    const provenanceResponse = await reportPage.request.get(provenanceUrl.href);
    assert.ok(provenanceResponse.ok());
    const records = await provenanceResponse.json();
    assert.ok(Array.isArray(records) && records.length > 0, 'A detected RAW spectrum must publish its rendered ion maps');
    details.ionImages = { metadataUrl: provenanceUrl.href, metadataPath: join(output, `${sample.id}-report-ion-images.json`), recordCount: records.length };
    writeFileSync(details.ionImages.metadataPath, `${JSON.stringify(records, null, 2)}\n`);
    const cards = await reportPage.locator('figure').evaluateAll((figures) => figures.map((figure) => ({
      caption: figure.querySelector('figcaption')?.textContent || '', src: figure.querySelector('img')?.src,
    })).filter((figure) => figure.caption.startsWith('Ion image ')));
    details.ionImages.cards = cards;
    assert.equal(cards.length, records.length, 'Each published ion image must appear in the opened report');
    assert.equal(new Set(cards.map((card) => card.src)).size, records.length, 'Distinct ion records must not repeat the same image');
    for (const record of records) {
      const expectedSrc = new URL(record.path, details.url).href;
      const card = cards.find((figure) => figure.src === expectedSrc);
      assert.ok(card, `Missing report ion image ${record.path}`);
      assert.ok(details.images.some((image) => image.src === expectedSrc && image.width > 0 && image.height > 0 && !image.decodeError));
      assert.equal(record.integration_method, 'inclusive_raw_event_mass_bounds');
      assert.equal(record.all_cycles, true);
      assert.equal(record.sampled, false);
      assert.equal(record.aggregation, 'sum');
      assert.equal(record.n_cycles, current.dataset.n_cycles);
      assert.equal(record.provenance.n_cycles, current.dataset.n_cycles);
      assert.equal(record.provenance.sampled, false);
      assert.deepEqual(record.display_window, [record.integration_lo_mass, record.integration_hi_mass]);
      assert.ok(record.display_window[1] > record.display_window[0]);
      assert.ok(record.source_window[1] > record.source_window[0]);
      assert.equal(record.counts_by_cycle.length, current.dataset.n_cycles);
      assert.equal(record.counts_by_cycle.reduce((sum, value) => sum + value, 0), record.raw_selected_counts);
      assert.ok(Number.isSafeInteger(record.invalid_spatial_events) && record.invalid_spatial_events >= 0);
      assert.equal(record.total_counts + record.invalid_spatial_events, record.raw_selected_counts);
      const paired = Object.entries(record.provenance.integration.display_windows)
        .find(([, bounds]) => bounds[0] === record.display_window[0] && bounds[1] === record.display_window[1]);
      assert.ok(paired, 'Report display window must match its recorded projection');
      assert.deepEqual(record.source_window, record.provenance.integration.source_windows[paired[0]]);
      const captionWindow = card.caption.match(/displayed window \[([^,]+),\s*([^\]]+)\] amu/);
      assert.ok(captionWindow, 'Visible report caption must identify the integrated mass window');
      assert.deepEqual(captionWindow.slice(1).map(Number), record.display_window);
      const captionCounts = card.caption.match(/total counts:\s*([\d.eE+-]+)/);
      assert.ok(captionCounts);
      assert.equal(Number(captionCounts[1]), record.total_counts);
      assert.ok(card.caption.includes(`all ${record.n_cycles} cycles, exact RAW events`));
    }
    assert.deepEqual(details.pageErrors, [], 'Report must have no uncaught browser errors');
    assert.deepEqual(details.httpErrors, [], 'Report assets must not return HTTP errors');
    assert.deepEqual(details.failedRequests, [], 'Report asset requests must complete');
    return details;
  } finally {
    context.off('page', attach);
    if (reportPage) {
      try {
        await reportPage.locator('body').press('Control+Home');
        await reportPage.waitForFunction(() => window.scrollY === 0 && document.documentElement.scrollTop === 0, null, { timeout: 5000 });
        details.viewport = await reportPage.evaluate(() => ({ width: innerWidth, height: innerHeight, scrollY }));
        details.screenshot = join(output, `${sample.id}-report-viewport.png`);
        await reportPage.screenshot({ path: details.screenshot, fullPage: false, animations: 'disabled' });
      } catch (error) { details.screenshotError = error.message; }
      finally { await reportPage.close(); }
    }
    save();
    assert.ok(!details.screenshotError, `Required above-fold report capture failed: ${details.screenshotError}`);
  }
}
try {
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    try { const response = await fetch(`${baseURL}/api/health`); if (response.ok) { evidence.health = await response.json(); break; } } catch {}
    if (server.exitCode !== null) throw Error('Own server exited during startup');
    await delay(200);
  }
  assert.equal(evidence.health?.application, 'tof-sims-studio');
  const { chromium } = await import('playwright-core');
  browser = await chromium.launch({ channel: 'msedge', headless: true });
  context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 900 } });
  await context.tracing.start({ screenshots: true, snapshots: true, sources: true });
  page = await context.newPage(); page.setDefaultTimeout(20000);
  page.on('pageerror', (error) => { evidence.pageErrors.push({ sample: current?.id, error: error.message }); save(); });
  page.on('requestfailed', (request) => evidence.failedRequests.push({ sample: current?.id, url: request.url(), error: request.failure()?.errorText }));
  page.on('response', (response) => {
    const path = new URL(response.url()).pathname;
    if (response.status() >= 400) evidence.httpErrors.push({ sample: current?.id, path, status: response.status() });
    if (!response.ok() || !(path === '/api/ion-image' || /^\/api\/images\/[^/]+$/.test(path))) return;
    const task = response.json().then((body) => {
      for (const payload of body.counts ? [body] : [...Object.values(body.images || {}), body.tic].filter(Boolean)) {
        if (!payload.counts) continue;
        const displayWindow = body.provenance?.integration?.display_windows?.[payload.label];
        const requestMass = new URL(response.url()).searchParams.get('mass');
        const mass = payload.mass ?? (displayWindow ? (displayWindow[0] + displayWindow[1]) / 2
          : requestMass === null ? undefined : Number(requestMass));
        capturedImages.set(payload.label === 'TIC' ? 'TIC' : `${mass}:${payload.label}`, {
          ...payload, mass, ...(body.provenance ? { provenance: body.provenance } : {}),
        });
      }
    }).catch(() => {}).finally(() => pendingResponses.delete(task));
    pendingResponses.add(task);
  });
  await page.goto(baseURL, { waitUntil: 'domcontentloaded' }); await page.locator('#topbar').waitFor();
  for (const sample of selectedSamples) {
    current = { ...sample, checks: [] }; evidence.samples.push(current); capturedImages.clear();
    try {
      const loaded = await check('RAW load and deterministic annotation settle', async () => {
        current.dataset = await loadDataset({ page, config }, sample.path, {
          annotate: !sample.unsupported, requireAppliedCalibration: false,
        });
        assert.equal(current.dataset.analysis_supported === false, sample.unsupported);
        if (!sample.unsupported) assert.equal(current.dataset.is_depth_profile, sample.depth);
        return { generation: current.dataset.generation, cycles: current.dataset.n_cycles, total_counts: current.dataset.total_counts };
      });
      if (!loaded) { await page.reload({ waitUntil: 'domcontentloaded' }).catch(() => {}); continue; }
      if (sample.unsupported) {
        await check('Legacy sample clearly reports unsupported analysis', async () => {
          await selectView(page, 'images');
          await page.waitForFunction(() => /legacy|旧|版本|不支持/i.test(document.querySelector('.img-info')?.textContent || ''));
          assert.equal(await page.locator('#btn-report').isDisabled(), true);
          return { supported: false, notice: await page.locator('.img-info').textContent() };
        });
        continue;
      }
      const annotation = await apiGet(page, '/api/peaks');
      assert.ok(annotation.peaks.length >= 1, 'No actual detected ion is available for this analysis journey');
      current.availablePeakCount = annotation.peaks.length;
      current.annotationTotalCounts = annotation.total_counts;
      current.calibration = annotation.calibration;
      const sorted = [...annotation.peaks].sort((a, b) => (b.intensity || 0) - (a.intensity || 0));
      const primary = sample.targetMass ? sorted.find((peak) => Math.abs(peak.mass - sample.targetMass) < 0.03) : sorted[0];
      assert.ok(primary, `Actual target ${sample.targetMass || 'abundant ion'} was detected`);
      current.primary = primary;
      const chosen = [primary, ...sorted.filter((peak) => peak !== primary).slice(0, 2)];
      await check('Selected actual ion has a numeric two-dimensional image', async () => {
        await selectView(page, 'peaks'); await choosePeak(primary); await page.locator('.act-image').click(); await imageReady();
        const label = await page.locator('.img-label').textContent();
        const payload = [...capturedImages.values()].findLast((image) => Math.abs(image.mass - primary.mass) < 0.02);
        assert.ok(payload, `Actual image response for ${label}`);
        assert.ok(payload.stats.sum > 0); assert.equal(payload.counts.length, payload.width * payload.height);
        assert.equal(payload.stats.sum, payload.counts.reduce((a, b) => a + b, 0));
        const integration = exactRawProjection(payload);
        if (sample.targetMass) assert.ok(Math.abs(payload.mass - sample.targetMass) < 0.03);
        return { label, stats: payload.stats, shape: [payload.height, payload.width], integration, provenance: payload.provenance, screenshot: await canvasShot('single-ion-image', '.img-box canvas') };
      });
      await check('TIC image retains full dataset counts', async () => {
        await page.locator('.btn-tic').click(); await imageReady('TIC');
        const payload = capturedImages.get('TIC'); assert.ok(payload);
        assert.equal(payload.stats.sum, payload.counts.reduce((a, b) => a + b, 0));
        const integration = exactRawProjection(payload);
        assert.equal(integration.rawSelectedCounts, current.annotationTotalCounts);
        return { stats: payload.stats, integration, screenshot: await canvasShot('tic-image', '.img-box canvas') };
      });
      await check(`${chosen.length}-ion RGB renders with independently verified ROI counts`, async () => {
        await selectView(page, 'peaks');
        for (const peak of chosen.slice(1)) await choosePeak(peak);
        await page.locator('.act-image').click(); await imageReady();
        await page.locator('input[name="img-mode"][value="rgb"]').check(); await imageReady('RGB');
        return roiCheck(chosen.length);
      });
      await check('QC displays deterministic analysis evidence', async () => {
        await selectView(page, 'qc'); await page.locator('.qc-body .qc-table').first().waitFor();
        const tables = await page.locator('.qc-body .qc-table').allTextContents();
        assert.ok(tables.join('').trim().length > 100); return { tables };
      });
      await check('Completed report opens from its visible link with all scientific images loaded', async () => {
        const submitted = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/report' && response.request().method() === 'POST', { timeout: config.timeout });
        await page.locator('#btn-report').click();
        const response = await submitted; assert.ok(response.ok());
        await page.waitForFunction(() => document.querySelector('#report-ready')?.offsetWidth > 0 && document.querySelector('#progress-wrap')?.hidden,
          null, { timeout: config.timeout });
        const report = await apiGet(page, '/api/report/latest'), htmlResponse = await page.request.get(report.report_url);
        assert.ok(htmlResponse.ok()); const html = await htmlResponse.text(); assert.match(html, /<html|<!doctype html/i); assert.ok(html.length > 1000);
        const reportPath = join(output, `${sample.id}-report.html`); writeFileSync(reportPath, html);
        const rendered = await inspectOpenedReport(report, sample);
        return { ...report, path: reportPath, sha256: sha(html), bytes: Buffer.byteLength(html), rendered };
      });
      if (sample.depth) {
        await check('Selected depth curves contain all source cycles and permit ordinary wheel zoom', async () => {
          await selectView(page, 'profiles');
          await page.waitForFunction(() => document.querySelectorAll('.curve-table-wrap tbody tr').length >= 3, null, { timeout: config.timeout });
          const curves = await apiGet(page, '/api/depth/window-curves');
          assert.ok(Object.keys(curves.curves).length >= 3);
          for (const values of Object.values(curves.curves)) assert.equal(values.length, current.dataset.n_cycles);
          const canvas = page.locator('.depth-box canvas'), before = await canvas.getAttribute('data-x-range'), box = await canvas.boundingBox();
          await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5); await page.mouse.wheel(0, -120);
          await page.waitForFunction((before) => document.querySelector('.depth-box canvas')?.dataset.xRange !== before, before);
          assert.deepEqual(await apiGet(page, '/api/depth/window-curves'), curves);
          return { labels: Object.keys(curves.curves), cycles: current.dataset.n_cycles, screenshot: await canvasShot('depth', '.depth-box canvas') };
        });
        await check('3D gamma, contrast, opacity and colormap change pixels without changing counts', () => volumeChecks(primary));
      } else {
        await check('Surface data explicitly explains why depth 3D is unavailable', async () => {
          await selectView(page, '3d');
          await page.waitForFunction(() => document.querySelector('.vol-box')?.dataset.phase === 'surface');
          const notice = await page.locator('.vol-status').textContent();
          assert.ok(/depth|深度/i.test(notice));
          return { depthRenderingSupported: false, notice };
        });
      }
    } catch (error) {
      current.failure = error.stack; process.exitCode = 1;
      current.checks.push({ name: 'workflow prerequisite or completion', passed: false, error: error.stack });
      const canvas = page.locator('#view-host canvas').first();
      if (await canvas.count()) await canvasShot('failure-canvas', '#view-host canvas').catch(() => {});
      current.failureDom = (await page.locator('#view-host').innerText()).slice(0, 16000);
      await page.reload({ waitUntil: 'domcontentloaded' }).catch(() => {});
    }
    save();
  }
  assert.equal(evidence.pageErrors.length, 0, JSON.stringify(evidence.pageErrors));
} catch (error) {
  evidence.failure = error.stack; process.exitCode = 1; console.error(error.stack);
} finally {
  await Promise.all([...pendingResponses]);
  evidence.inputsAfter = await Promise.all(selectedSamples.map((sample) => fileHash(sample.path)));
  evidence.rawUnchanged = JSON.stringify(evidence.inputsBefore) === JSON.stringify(evidence.inputsAfter);
  if (!evidence.rawUnchanged) process.exitCode = 1;
  if (context) await context.tracing.stop({ path: join(output, 'trace.zip') }).catch((error) => { evidence.traceError = error.message; process.exitCode = 1; });
  if (browser) await browser.close();
  try { const response = await fetch(`${baseURL}/api/shutdown`, { method: 'POST' }); evidence.shutdownStatus = response.status; } catch {}
  const deadline = Date.now() + 10000;
  while (server.exitCode === null && Date.now() < deadline) await delay(100);
  if (server.exitCode === null) { server.kill(); await delay(500); }
  evidence.serverExitCode = server.exitCode;
  try { await fetch(`${baseURL}/api/health`, { signal: AbortSignal.timeout(2000) }); evidence.serverStopped = false; } catch { evidence.serverStopped = true; }
  if (!evidence.serverStopped) process.exitCode = 1;
  evidence.finished = new Date().toISOString();
  const checks = evidence.samples.flatMap((sample) => sample.checks);
  evidence.passed = checks.filter((item) => item.passed).length; evidence.failed = checks.filter((item) => item.passed === false).length;
  save(); console.log(`${evidence.passed} passed / ${evidence.failed} failed; RAW unchanged=${evidence.rawUnchanged}; own server stopped=${evidence.serverStopped}`);
}
