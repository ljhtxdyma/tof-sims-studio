import { mkdirSync, writeFileSync, existsSync, createReadStream, statSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { chromium } from 'playwright-core';
import { HELP, parseConfig } from './config.mjs';
import { writeFixtures } from './fixtures.mjs';
import * as cases from './cases.mjs';

const config = parseConfig();
if (config.help) { console.log(HELP); process.exit(0); }
mkdirSync(config.outputDir, { recursive: true });
const fixtureEvidence = {};
if (!config.raw || !config.depthRaw) {
  const fixtures = writeFixtures(join(config.outputDir, 'fixtures'));
  for (const fixture of Object.values(fixtures)) fixtureEvidence[fixture.path] = fixture;
  config.raw ||= fixtures.surface.path;
  config.depthRaw ||= fixtures.depth.path;
}
for (const path of [config.raw, config.depthRaw]) {
  if (!existsSync(path)) throw new Error(`RAW fixture does not exist: ${path}`);
}
const results = [];
const pageErrors = [];
const networkFailures = [];
let currentCase = 'setup';
let browser;
let context;
const started = new Date().toISOString();
writeFileSync(join(config.outputDir, 'run.json'), `${JSON.stringify({ started, config }, null, 2)}\n`);
const inputs = [];
for (const path of new Set([config.raw, config.depthRaw])) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  inputs.push({ path, bytes: statSync(path).size, sha256: hash.digest('hex'),
    provenance: fixtureEvidence[path] ? 'generated-synthetic' : 'user-specified-existing-input' });
}
writeFileSync(join(config.outputDir, 'inputs.json'), `${JSON.stringify(inputs, null, 2)}\n`);
console.log(`Web E2E: ${config.baseURL} -> ${config.outputDir}`);
const check = async (name, action) => {
  const start = Date.now();
  try {
    await action();
    results.push({ case: currentCase, name, status: 'passed', duration_ms: Date.now() - start });
    console.log(`PASS ${currentCase}: ${name}`);
  } catch (error) {
    results.push({ case: currentCase, name, status: 'failed', error: error.stack || String(error), duration_ms: Date.now() - start });
    console.error(`FAIL ${currentCase}: ${name}\n${error.message}`);
    throw error;
  }
};

try {
  browser = await chromium.launch({ headless: !config.headed,
    ...(config.executablePath ? { executablePath: config.executablePath } : { channel: config.channel }) });
  context = await browser.newContext({ baseURL: config.baseURL, viewport: { width: 1440, height: 900 } });
  await context.tracing.start({ screenshots: true, snapshots: true, sources: true });
  const page = await context.newPage();
  if (process.env.TOF_WEB_CPU_THROTTLE) {
    const cdp = await context.newCDPSession(page);
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: Number(process.env.TOF_WEB_CPU_THROTTLE) });
  }
  page.setDefaultTimeout(15000);
  page.on('pageerror', (error) => pageErrors.push({ case: currentCase, message: error.message }));
  page.on('requestfailed', (request) => networkFailures.push({ case: currentCase, url: request.url(), error: request.failure()?.errorText }));
  await page.goto(config.baseURL, { waitUntil: 'domcontentloaded' });
  await page.locator('#topbar').waitFor();
  const testContext = { page, config, check, fixtureEvidence };
  for (const name of config.cases) {
    currentCase = name;
    console.log(`CASE ${name}`);
    const countBefore = results.length;
    try {
      const runCase = name === 'calibration' ? (await import('./calibration.mjs')).calibration
        : name === 'session_integrity' ? (await import('./session_integrity.mjs')).session_integrity
        : ['spectral_tools', 'subspectra'].includes(name) ? (await import('./spectral_workbench.mjs'))[name]
        : ['curation', 'multivariate', 'candidate_review'].includes(name) ? (await import('./followup.mjs'))[name]
        : cases[name] || (await import('./extended.mjs'))[name];
      await runCase(testContext);
    } catch (error) {
      if (results.length === countBefore || results.at(-1).status !== 'failed') {
        results.push({ case: name, name: 'case setup/completion', status: 'failed', error: error.stack || String(error) });
        console.error(`FAIL ${name}: ${error.message}`);
      }
      await page.screenshot({ path: join(config.outputDir, `${name}-failure.png`), fullPage: true }).catch(() => {});
      // A clean page restores UI state while retaining the isolated browser's
      // storage. The next independent case opens its required dataset.
      await page.reload({ waitUntil: 'domcontentloaded' }).catch(() => {});
    }
  }
  currentCase = 'runtime';
  await check('no uncaught page errors', async () => {
    if (pageErrors.length) throw new Error(JSON.stringify(pageErrors, null, 2));
  });
} catch (error) {
  if (!results.some((result) => result.status === 'failed')) {
    results.push({ case: currentCase, name: 'suite execution', status: 'failed', error: error.stack || String(error) });
    console.error(error.message);
  }
} finally {
  if (context) await context.tracing.stop({ path: join(config.outputDir, 'trace.zip') }).catch((error) => {
    results.push({ case: 'artifacts', name: 'trace capture', status: 'failed', error: error.message });
  });
  if (browser) await browser.close();
  const summary = { started, finished: new Date().toISOString(), config, results, pageErrors, networkFailures,
    passed: results.filter((result) => result.status === 'passed').length,
    failed: results.filter((result) => result.status === 'failed').length };
  writeFileSync(join(config.outputDir, 'results.json'), `${JSON.stringify(summary, null, 2)}\n`);
  console.log(`${summary.passed} passed / ${summary.failed} failed. Evidence: ${config.outputDir}`);
  process.exitCode = summary.failed ? 1 : 0;
}
