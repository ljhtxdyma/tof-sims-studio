import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import { Element } from './async-test-dom.mjs';

const STAGES = ['report.qc', 'report.preparing', 'report.source_hash', 'report.spectrum',
  'report.annotation', 'report.ion_images', 'report.figures', 'report.volumes', 'report.pca',
  'report.kmeans', 'report.metadata', 'report.reference', 'report.provenance', 'report.pdf',
  'report.pptx', 'report.html', 'report.publishing'];

function attributes(element) {
  element.setAttribute = (key, value) => { element.attrs[key] = String(value); };
  element.removeAttribute = (key) => { delete element.attrs[key]; };
  for (const child of element.children) attributes(child);
}
class FeedbackElement extends Element {
  set innerHTML(html) { super.innerHTML = html; attributes(this); }
  get innerHTML() { return super.innerHTML; }
}

async function fixture() {
  const preferences = new Map(), timers = new Map(); let timerId = 0, notify;
  const context = vm.createContext({
    document: { createElement: (tag) => new FeedbackElement(tag) },
    localStorage: { getItem: (key) => preferences.get(key) ?? null,
      setItem: (key, value) => preferences.set(key, value) },
    setInterval: (callback) => { timers.set(++timerId, callback); return timerId; },
    clearInterval: (id) => timers.delete(id),
  });
  const load = async (path) => new vm.SourceTextModule(
    await readFile(new URL(`../../tof_sims_studio/web/js/${path}`, import.meta.url), 'utf8'), { context });
  const storage = await load('storage.js'); await storage.link(() => assert.fail('unexpected storage import'));
  const i18n = await load('i18n.js'); await i18n.link((specifier) => {
    assert.equal(specifier, './storage.js'); return storage;
  });
  const lifecycle = await load('async-state.js'); await lifecycle.link(() => assert.fail('unexpected lifecycle import'));
  const feedback = await load('components/job-feedback.js');
  await feedback.link((specifier) => {
    if (specifier === '../i18n.js') return i18n;
    assert.equal(specifier, '../async-state.js'); return lifecycle;
  });
  await feedback.evaluate();
  const host = new FeedbackElement();
  const mounted = feedback.namespace.mountJobFeedback(host, {
    subscribe: (callback) => { notify = callback; callback([]); return () => {}; }, now: () => 2000,
  });
  return { i18n: i18n.namespace, stageLabel: feedback.namespace.stageLabel, host, mounted,
    notify: (records) => notify(records), timers };
}

const activity = (patch = {}) => ({ id: 'report', kind: 'report', status: 'running', progress: 0.73,
  message: 'report.pdf', error: '', startedAt: 0, finishedAt: null, ...patch });

test('all stable report stages use actual bilingual dictionary values and identify concrete work', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  const translated = {};
  for (const language of ['zh', 'en']) {
    f.i18n.setLang(language); translated[language] = {};
    for (const stage of STAGES) {
      const label = f.stageLabel(stage);
      assert.equal(label, f.i18n.t(stage));
      assert.notEqual(label, stage, `${language} must register ${stage}`);
      assert.ok(label.trim().length > 0);
      assert.match(label, language === 'zh' ? /[\u3400-\u9fff]/ : /[A-Za-z]/);
      translated[language][stage] = label;
    }
    assert.match(f.stageLabel('report.qc'), language === 'zh' ? /质量|QC/ : /quality|QC/i);
    assert.match(f.stageLabel('report.source_hash'), language === 'zh' ? /哈希|指纹|SHA/ : /hash|fingerprint|SHA/i);
    assert.match(f.stageLabel('report.pdf'), /PDF/);
    assert.match(f.stageLabel('report.pptx'), language === 'zh' ? /PPTX|演示文稿/ : /PPTX|presentation/i);
    assert.match(f.stageLabel('report.pca'), language === 'zh' ? /PCA|主成分/ : /PCA|principal components/i);
    assert.match(f.stageLabel('report.publishing'), language === 'zh' ? /发布|保存|写入/ : /publish|sav|writ/i);
  }
  for (const stage of STAGES) assert.notEqual(translated.zh[stage], translated.en[stage], stage);
});

test('the two exact legacy report messages translate in both languages while Done stays empty', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  const labels = {};
  for (const language of ['zh', 'en']) {
    f.i18n.setLang(language); labels[language] = [];
    for (const [message, key] of [['Running auto analysis...', 'report.analysis'], ['Packaging report...', 'report.packaging']]) {
      const label = f.stageLabel(message);
      assert.equal(label, f.i18n.t(key)); assert.notEqual(label, key); assert.notEqual(label, message);
      labels[language].push(label);
    }
    assert.equal(f.stageLabel('Done'), '');
  }
  for (let index = 0; index < 2; index++) assert.notEqual(labels.zh[index], labels.en[index]);
});

test('unknown stages and similar report prefixes retain their complete diagnostic text', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  const diagnostics = ['report.unknown', 'report.pdf: font lookup failed', 'report.qc extra diagnostic',
    'report.source_hash_missing', 'Running auto analysis... failed: input unavailable',
    'Packaging report... disk quota exceeded', 'Done: export failed', '<b>report.pdf failed</b>'];
  for (const language of ['zh', 'en']) {
    f.i18n.setLang(language);
    for (const message of diagnostics) assert.equal(f.stageLabel(message), message);
  }
});

test('report language refresh changes the stage and progress note while preserving the actual progress', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  const record = Object.freeze(activity()); f.i18n.setLang('zh'); f.notify([record]);
  const detail = () => f.host.querySelector('.activity-detail').textContent;
  const initial = detail(), noteZh = f.i18n.t('report.progress.note');
  assert.notEqual(noteZh, 'report.progress.note');
  assert.equal(initial, `${f.i18n.t('report.pdf')} · ${noteZh}`);
  assert.match(f.host.querySelector('.activity-time').textContent, /^73%/);
  f.i18n.setLang('en'); f.mounted.refresh();
  const noteEn = f.i18n.t('report.progress.note');
  assert.notEqual(noteEn, 'report.progress.note'); assert.notEqual(noteEn, noteZh);
  assert.equal(detail(), `${f.i18n.t('report.pdf')} · ${noteEn}`); assert.notEqual(detail(), initial);
  assert.equal(record.progress, 0.73); assert.equal(record.status, 'running');
  assert.equal(f.host.querySelector('.activity-track').attrs['aria-valuenow'], '73');
  assert.equal(f.host.querySelector('.activity-fill').style.width, '73%');
  assert.equal(f.host.querySelector('.activity-track').hidden, false);
  assert.match(f.host.querySelector('.activity-time').textContent, /^73%/);
});

test('other running tasks do not acquire the report progress note', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  for (const language of ['zh', 'en']) {
    f.i18n.setLang(language);
    for (const kind of ['open', 'annotate', 'depth', 'depth_batch', 'volume', 'image', 'calibration', 'multivariate', 'analysis']) {
      f.notify([activity({ id: kind, kind, message: 'Retained diagnostic detail' })]);
      assert.equal(f.host.querySelector('.activity-detail').textContent, 'Retained diagnostic detail');
      assert.ok(!f.host.textContent.includes(f.i18n.t('report.progress.note')));
    }
  }
});

test('completed depth work is explicitly labelled as a batch in both languages', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  for (const [language, label] of [['zh', '深度曲线批次'], ['en', 'Depth profile batch']]) {
    f.i18n.setLang(language);
    assert.equal(f.i18n.t('activity.kind.depth_batch'), label);
    f.notify([activity({ id: 'depth-batch', kind: 'depth_batch', status: 'succeeded', progress: 1, finishedAt: 2000 })]);
    assert.equal(f.host.querySelector('.activity-title').textContent, `${label} · ${f.i18n.t('activity.succeeded')}`);
    assert.equal(f.host.querySelector('.activity-track').hidden, true);
  }
});

test('failed report diagnostics and empty-error failures never masquerade as returned results', async (context) => {
  const f = await fixture(); context.after(() => f.mounted.dispose());
  for (const language of ['zh', 'en']) {
    f.i18n.setLang(language);
    for (const error of ['report.pdf: font unavailable', '']) {
      f.notify([activity({ status: 'failed', message: 'report.publishing', progress: 1, finishedAt: 2000, error })]);
      assert.equal(f.host.querySelector('.activity-detail').textContent, error || f.i18n.t('job.failed'));
      assert.ok(f.host.querySelector('.activity-title').textContent.includes(f.i18n.t('activity.failed')));
      assert.equal(f.host.querySelector('.activity-track').hidden, true);
      assert.ok(!f.host.querySelector('.activity-time').textContent.includes('100%'));
      assert.ok(!f.host.textContent.includes(f.i18n.t('activity.result.note')));
      assert.ok(!f.host.textContent.includes(f.i18n.t('report.progress.note')));
    }
  }
});
