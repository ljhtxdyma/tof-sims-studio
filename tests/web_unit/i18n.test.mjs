import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

let instance = 0;
async function withStorage(storage, run) {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, get: () => storage() });
  try {
    const i18n = await import(`../../tof_sims_studio/web/js/i18n.js?test=${++instance}`);
    await run(i18n);
  } finally {
    if (original) Object.defineProperty(globalThis, 'localStorage', original);
    else delete globalThis.localStorage;
  }
}

test('blocked browser storage cannot prevent language initialization or switching', async () => {
  await withStorage(() => { throw new Error('Storage denied'); }, (i18n) => {
    assert.equal(i18n.lang(), 'zh');
    assert.equal(i18n.t('cal.title'), '手动质量校准');
    i18n.setLang('en');
    assert.equal(i18n.lang(), 'en');
    assert.equal(i18n.t('cal.title'), 'Manual mass calibration');
  });
});

test('unsupported stored or requested languages never enter active UI state', async () => {
  const writes = [];
  await withStorage(() => ({ getItem: () => '__proto__', setItem: (...args) => writes.push(args) }), (i18n) => {
    assert.equal(i18n.lang(), 'zh');
    i18n.setLang('en');
    for (const invalid of ['xx', '__proto__', null, {}, 'ZH']) i18n.setLang(invalid);
    assert.equal(i18n.lang(), 'en');
    assert.deepEqual(writes, [['tss.lang', 'en']]);
    assert.equal(i18n.t('toString'), 'toString');
  });
});

test('document translation updates both visible text and translated tooltips', async () => {
  await withStorage(() => ({ getItem: () => 'en', setItem() {} }), (i18n) => {
    const text = { getAttribute: () => 'cal.title' };
    const tooltip = { attrs: {}, getAttribute: () => 'action.stop', setAttribute(key, value) { this.attrs[key] = value; } };
    const root = { documentElement: {}, querySelectorAll: (selector) => selector === '[data-i18n]' ? [text] : [tooltip] };
    i18n.applyToDocument(root);
    assert.equal(text.textContent, 'Manual mass calibration');
    assert.equal(tooltip.attrs.title, 'Stop server');
    assert.equal(root.documentElement.lang, 'en');
    i18n.setLang('zh');
    i18n.applyToDocument(root);
    assert.equal(text.textContent, '手动质量校准');
    assert.equal(tooltip.attrs.title, '停止服务');
    assert.equal(root.documentElement.lang, 'zh-CN');
  });
});

test('both dictionaries cover QC, manual calibration and engine warnings without duplicate keys', async () => {
  const [source, dialog, qc, pipeline] = await Promise.all([
    readFile(new URL('../../tof_sims_studio/web/js/i18n.js', import.meta.url), 'utf8'),
    readFile(new URL('../../tof_sims_studio/web/js/components/calibration-dialog.js', import.meta.url), 'utf8'),
    readFile(new URL('../../tof_sims_studio/web/js/views/qc.js', import.meta.url), 'utf8'),
    readFile(new URL('../../tof_sims_studio/pipeline/manual_calibration.py', import.meta.url), 'utf8'),
  ]);
  const dictionaries = ['ZH', 'EN'].map((language) => {
    const body = source.match(new RegExp(`const ${language} = \\{([\\s\\S]*?)\\n\\};`))[1];
    const keys = [...body.matchAll(/'([^']+)'\s*:/g)].map((match) => match[1]);
    assert.equal(keys.length, new Set(keys).size, `${language} has duplicate keys`);
    return new Set(keys);
  });
  assert.deepEqual([...dictionaries[0]].sort(), [...dictionaries[1]].sort());
  const literalKeys = [...`${dialog}\n${qc}`.matchAll(/\bt\('(cal\.[^']+|qc\.[^']+)'\)/g)].map((match) => match[1]);
  const warnings = [...pipeline.matchAll(/warnings\.append\("([^"]+)"\)/g)].map((match) => `cal.warning.${match[1]}`);
  assert.equal(warnings.length, 5);
  for (const dictionary of dictionaries) {
    for (const key of [...literalKeys, ...warnings]) assert.ok(dictionary.has(key), `Missing translation: ${key}`);
  }
});
